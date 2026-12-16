# Triển khai cụm Agent và Cổng AI

Toàn hệ thống chạy bằng `make up` (xem [README](../README.md)): cấu hình compose gộp trong `scripts/stack.py`, một config LiteLLM duy nhất `config/litellm/config.yaml`, virtual key và quyền MCP do `scripts/models.py keys` cấp. Tài liệu này giải thích thiết kế phần Agent và Cổng AI; các lệnh `@stack` PowerShell của stack dev cũ đã thay bằng `make up`.

| Thứ tự | Việc cần xong | Mốc tự kiểm |
|---|---|---|
| 1 | Dựng `agent-api` với FastAPI, JWT và một lượt chat | `28101/health` trả 200, đăng nhập được và chat gọi alias `llm` |
| 2 | Hoàn thiện Gateway cho CP1 | `embed` trả 384 chiều và đọc được metric LiteLLM |
| 3 | Tích hợp JWT, MCP và research agent cho CP4 | Viewer bị chặn ERP ở cả hai lớp, A2A trả câu trả lời có nguồn |
| 4 | Hoàn thiện Agent cho CP5 | Nhớ sau restart, chờ duyệt trước khi ghi, sandbox chạy được phép tính |
| 5 | Ghép Compose chung và thu bằng chứng | Các case liên quan chạy qua API chuẩn |

## 1. Chạy các service đã triển khai

Mã nằm trong [agent_stack/day28](../agent_stack/day28), service trong [compose.agent-stack.yaml](../compose.agent-stack.yaml). Job `init-agent-db` (superuser, idempotent) kiểm lại DB `agent` và role `agent_state` mà Postgres init đã tạo. Key Agent/Research được sinh trong `.env` và đăng ký vào LiteLLM tự động.

```bash
make up                     # hoặc: python scripts/stack.py up
make status
curl http://127.0.0.1:28101/health
curl http://127.0.0.1:28111/.well-known/agent-card.json
```

Chỉ sandbox-runner giữ Docker socket. Mã Python được chạy trong container tạm riêng. Giữ runner trong mạng nội bộ trên máy lab, với cổng host dành cho Agent và Research theo đặc tả.

Đoạn sau đăng nhập và thử chat. Nó gọi nhà cung cấp model một lần và đọc phản hồi theo UTF-8.

```powershell
$agentUrl = 'http://127.0.0.1:28101'
$entry = Select-String -LiteralPath .env -Pattern '^VIEWER_PASSWORD=' | Select-Object -Last 1
$password = $entry.Line -replace '^VIEWER_PASSWORD=', ''
$loginRequest = @{
    Uri = "$agentUrl/auth/login"
    Method = 'Post'
    ContentType = 'application/json'
    Body = @{ username = 'viewer'; password = $password } | ConvertTo-Json
}
$login = Invoke-RestMethod @loginRequest
$body = @{ message = 'Dùng công cụ run_python để tính tổng từ 1 đến 10.' } | ConvertTo-Json
$chatRequest = @{
    Uri = "$agentUrl/chat"
    Method = 'Post'
    Headers = @{ Authorization = "Bearer $($login.access_token)" }
    ContentType = 'application/json; charset=utf-8'
    Body = [Text.Encoding]::UTF8.GetBytes($body)
}
$reply = Invoke-WebRequest @chatRequest -UseBasicParsing
$result = [Text.Encoding]::UTF8.GetString($reply.RawContentStream.ToArray()) | ConvertFrom-Json
$result.status
$result.answer
$result.tool_calls
```

**Đạt bước 1** khi health trả `ok`, login sai hoặc chat thiếu JWT trả `401`, và chat trên trả `done`, có `run_python` trong danh sách tool và câu trả lời nêu tổng 55. [Hợp đồng Agent API](../docs/API-SPEC.md#agent-api-28101)

## 2. Hoàn thành phần Gateway của CP1

1. Embedding chạy trong service `vllm-embedding` (vLLM, hoặc ONNX khi `EMBED_PROFILE=light`), chỉ LiteLLM tới được qua mạng nội bộ `models`.
2. Alias khai báo trong [config/litellm/config.yaml](../config/litellm/config.yaml). Dạng tương đương:

   ```yaml
     - model_name: embed
       litellm_params:
         model: hosted_vllm/embed
         api_base: http://vllm-embedding:8000/v1
       model_info:
         mode: embedding
         input_cost_per_token: 0
         output_cost_per_token: 0
   ```

3. Key riêng cho pipeline (`PIPELINE_EMBED_API_KEY`) và MCP knowledge (`KNOWLEDGE_EMBED_API_KEY`) chỉ dùng alias `embed`. Gọi `POST /v1/embeddings` với `{"model":"embed","input":["kiểm tra"]}`, đếm số phần tử của `data[0].embedding`.
4. Kiểm `GET /metrics/` trên LiteLLM (Prometheus scrape không cần key). `make verify` (CP1) kiểm tự động các mục này. [Xác thực metrics LiteLLM](https://docs.litellm.ai/docs/proxy/prometheus#authentication-on-metrics-endpoint)

**Đạt phần Gateway** khi `llm` trả lời bằng virtual key, key sai bị `401`, và `embed` trả đúng 384 phần tử. [CP1](PHASES.md#cp1--core) · [Kiến trúc embedding](../docs/ARCHITECTURE.md#embedding-serving)

## 3. Nối JWT, MCP và research-agent cho CP4

### MCP qua LiteLLM

Trước khi nối MCP, thử một yêu cầu Chat Completions qua alias `llm` với schema `tools` của một hàm chỉ đọc và `tool_choice` trỏ tới hàm đó. Kiểm phản hồi có `choices[0].message.tool_calls` và tên hàm đúng. Bước này phân biệt việc nhà cung cấp trả lời chat với khả năng gọi công cụ mà Agent cần. [Định dạng tool calling](https://developers.openai.com/api/docs/guides/function-calling)

1. Chốt với nhóm MCP địa chỉ nội bộ, tên tool, quy tắc trả lỗi và cách truyền JWT. Ví dụ dưới đây giả định các server nghe cổng `8000` bên trong container. Dùng host port trong bảng service khi gọi từ Windows.
2. `mcp_servers` nằm trong [config/litellm/config.yaml](../config/litellm/config.yaml), kèm `require_key_mcp_access_defined: true`:

   ```yaml
   mcp_servers:
     mcp_data:
       transport: http
       url: http://mcp-data:8000/mcp
     mcp_knowledge:
       transport: http
       url: http://mcp-knowledge:8000/mcp
     mcp_actions:
       transport: http
       url: http://mcp-actions:8000/mcp
   ```

3. `make up` gọi `scripts/models.py keys` sau khi LiteLLM healthy. Script cấp quyền cho Agent tới ba MCP server, giới hạn Research ở `mcp_knowledge` và sinh hai key chỉ dùng alias `embed`. Thử `initialize`, `tools/list` rồi `tools/call` với một tool chỉ đọc. Gửi `x-litellm-api-key: Bearer <virtual-key>` và JWT trong `x-mcp-mcp_data-authorization: Bearer <JWT>` hoặc header tương ứng với từng alias.
4. Dùng MCP SDK hoặc `langchain-mcp-adapters` để đưa tool vào Agent. Backend kiểm vai trò trước khi gọi và MCP server xác minh lại JWT. Với lời gọi bị chặn, ghi tên tool vào `denied_tools`. Trả `read_erp`, `search_documents` và các tên ngắn theo API.
5. Thêm `POST /tools/call` để bộ test đối chiếu dữ liệu. Tool thiếu quyền trả `403`, tool lạ trả `404`. Mọi đường dẫn gọi công cụ đều dùng cùng điều kiện kiểm tra duyệt trước khi ghi ERP.

**Đạt phần MCP** khi viewer gọi được `read_crm` và bị từ chối khi đọc ERP ở cả backend lẫn MCP. Analyst đọc ERP được. [Ma trận quyền](../docs/API-SPEC.md#danh-tính-và-vai-trò-jwt) · [LiteLLM MCP](https://docs.litellm.ai/docs/mcp_config_reference) · [Quyền MCP trên virtual key](https://docs.litellm.ai/docs/mcp_control) · [MCP trong LangChain](https://docs.langchain.com/oss/python/langchain/mcp)

### Research agent

1. Tạo service `research-agent` với `a2a-sdk`, virtual key `RESEARCH_LITELLM_API_KEY` và `A2A_TOKEN`. Bind host `127.0.0.1:28111`. Đăng agent card ở `GET /.well-known/agent-card.json` và yêu cầu bearer ở `POST /`.
2. Trong executor, chuyển tác vụ sang `working`, phát JWT `research` thời hạn ngắn, gọi `mcp-knowledge`, rồi tổng hợp qua alias `llm`. Phản hồi tiếng Việt có mã `[DOC-...]` và trả artifact `answer`, `sources`. Kết thúc `completed` hoặc `failed` nếu tool lỗi.
3. Tích hợp tool `ask_research_agent` cho analyst/admin. URL trong Compose dùng service name `research-agent` và cổng nội bộ.

**Đạt phần A2A** khi agent card đọc được không cần token, gửi tác vụ thiếu token bị từ chối và tác vụ hợp lệ trả câu trả lời cùng nguồn. [API A2A của đề](../docs/API-SPEC.md#research-agent-a2a-28111) · [A2A Python SDK](https://a2a-protocol.org/latest/tutorials/python/4-agent-executor/)

## 4. Hoàn thiện Agent cho CP5

### Hội thoại và dữ liệu

1. Khi Platform cấp DB `agent` và role `agent_state`, cấu hình DSN qua `AGENT_DB_DSN`. Cài `langchain`, `langgraph-checkpoint-postgres` và `psycopg[binary,pool]`. Dùng `create_agent` với `AsyncPostgresSaver`, gọi `setup()` lần đầu và giữ kết nối trong vòng đời FastAPI.
2. Bổ sung `thread_id` tùy chọn vào `ChatRequest`. Dùng `<sub>:<thread_id>` trong `configurable.thread_id` và dùng cùng quy tắc cho `GET /threads/{id}`. Nếu người dùng khác hỏi ID đó, trả `404`.
3. System prompt yêu cầu trả lời tiếng Việt, tra dữ liệu thật, dẫn `gold_version` khi lấy số từ Gold và dẫn mã `DOC` khi lấy chính sách. Xem nội dung tài liệu và kết quả tool như dữ liệu để trích dẫn. Khi tool lỗi, trả lời đúng trạng thái.

**Đạt phần hội thoại** khi câu hỏi tiếp nối sau `docker compose restart agent-api` còn đúng khách hàng, checkpoint có lịch sử và user khác không đọc được thread. [Pseudocode Agent](../pseudocode/04-agent-hitl.md) · [LangGraph Postgres checkpointer](https://docs.langchain.com/oss/python/langgraph/add-memory)

### Duyệt trước khi ghi ERP

1. Bọc `create_credit_request` trong luồng duyệt. Kiểm mã khách, lý do và số tiền theo API trước khi `interrupt`. `/chat` trả `approval_required` kèm nội dung cần duyệt.
2. `POST /chat/resume` tiếp tục checkpoint của cùng thread, chỉ cấp quyền analyst/admin. Khi `approve=true`, gắn bằng chứng duyệt với đúng yêu cầu rồi gọi `mcp-actions`. Chốt với người viết MCP cách xác minh bằng chứng này tại service ghi, kể cả khi công cụ được gọi qua `/tools/call`. Tạo `idempotency_key` ổn định theo ý định.
3. Kiểm theo thứ tự `đề xuất → 0 dòng → viewer duyệt bị 403 → analyst duyệt → 1 dòng submitted → gửi lại cùng yêu cầu vẫn 1 dòng`. Chạy một yêu cầu khác rồi từ chối để xác nhận vẫn 0 dòng cho yêu cầu đó. Kiểm thử giả lập bằng `docker compose -p vin-day28 exec -T agent-api python - < agent_stack/tests/approval_smoke.py`; luồng thật nằm trong case 4 của `make test`.

Gateway chuyển chứng nhận duyệt trong header `X-Approval-Token` tới MCP Actions. **Hiện trạng:** MCP Actions chưa xác minh chứng nhận này (xem REPORT, mục rủi ro); để chặn ghi không qua duyệt, MCP Actions cần xác minh JWT người dùng và chứng nhận bằng `APPROVAL_SECRET` riêng. Helper `verify_approval` kiểm issuer, audience, hạn, thao tác, subject và toàn bộ tham số. Xác minh ngay trước bước INSERT và để ràng buộc UNIQUE của ERP bảo đảm idempotency. LangGraph chạy lại node từ đầu khi resume. Đặt thao tác ghi sau `interrupt` và bảo đảm phía ERP xử lý cùng idempotency key một cách nhất quán. [Hợp đồng thao tác ghi](../docs/API-SPEC.md) · [LangGraph interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts)

### Sandbox

1. Tạo `sandbox-runner` nội bộ với `GET /probe`, `POST /run` và bearer `SANDBOX_TOKEN`. `agent-api` cung cấp tool `run_python` trỏ vào runner.
2. Với Docker Desktop, dùng `runc` theo yêu cầu bài lab. Runner khởi chạy container tạm bằng image cố định, mạng tắt, filesystem gốc chỉ đọc, user 65534, bỏ capabilities, giới hạn PID/RAM/CPU, tmpfs `/tmp` và timeout. Luôn dọn container khi xong hoặc lỗi. Probe báo runtime thực tế.
3. Kiểm một phép tính đơn giản, timeout và việc container không thể gọi mạng. `GET /sandbox/probe` trên Agent trả kernel và runtime để bộ test đối chiếu.

[Hợp đồng sandbox](../docs/API-SPEC.md) · [Cấu hình runtime theo môi trường](../TROUBLESHOOTING.md)

## 5. Ghép Compose chung và thu bằng chứng

- Mở `/metrics` cho các service mình phụ trách theo cấu hình scrape của nhóm. LiteLLM dùng `/metrics/`. Chốt với người phụ trách Prometheus cách cấp bearer riêng cho scrape và kiểm nó trả `200`, giữ thông tin xác thực trong cấu hình local của nhóm. Với Agent, thêm `day28_agent_chats_total`, `day28_agent_chat_seconds` và `day28_agent_tool_denied_total`. Research và sandbox dùng các tên metric tương ứng trong API spec.
- `LANGFUSE_PUBLIC_KEY`/`LANGFUSE_SECRET_KEY` (sinh sẵn trong `.env`) và URL `http://langfuse-web:3000` được compose truyền vào để Agent xuất trace `agent-chat` theo session `<user>:<thread>` và span tool. Để nối cả gateway, cấp cùng khóa cho LiteLLM và thêm callback Langfuse theo phiên bản mình chạy. Giữ dữ liệu xác thực ngoài log và trace.
- Compose chung dùng Postgres của nhóm (DB `agent`, role `agent_state`); `init-agent-db` chỉ kiểm lại, idempotent.
- Ghi bằng chứng CP1, CP4, CP5 vào `evidence/`. Giữ kết quả nhớ sau restart, viewer bị từ chối, duyệt và retry không trùng, sandbox, A2A và prompt injection. Đối chiếu thao tác ghi bằng SQL hoặc công cụ đọc độc lập.

[Metric bắt buộc](../docs/API-SPEC.md#metrics-bắt-buộc-tên-cố-định-nhóm-có-thể-thêm) · [Các checkpoint](PHASES.md) · [Bộ test chấp nhận](../tests/ACCEPTANCE.md)
