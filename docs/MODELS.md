# Phần 3 · Mô hình (hoangnguyenai)

Phạm vi theo ô “3 · Mô hình” của sơ đồ: API chat từ nhà cung cấp và embedding MiniLM chạy cục bộ, được truy cập thống nhất qua LiteLLM. Các phần CRM/ERP, lakehouse, MCP, Agent, HITL và dashboard do các thành viên khác tích hợp. Đây là gói chạy riêng cho phần mô hình, chưa phải toàn bộ capstone 22 container.

```mermaid
flowchart LR
    A[Agent / Research] -->|alias llm + virtual key| L[LiteLLM :4000]
    L -->|API key chỉ ở LiteLLM| C[OpenRouter / OpenAI / Anthropic]
    P[Pipeline / MCP Knowledge] -->|alias embed + virtual key| L
    L -->|mạng models nội bộ| V[vLLM CPU · MiniLM 384 chiều]
    M[models/minilm · mount chỉ đọc] --> V
    L --> DB[(Postgres · litellm)]
    L --> O[Prometheus / Langfuse tùy chọn]
```

## Chạy riêng trên Windows / Linux (8 bước)

Python 3.11+, Docker Compose v2; Docker Engine phải đang chạy, cấp tối thiểu khoảng 8 GiB RAM cho riêng stack này. Chạy từ thư mục gốc repo. Không cần `make` trên Windows.

**Máy ít RAM:** người thực hiện chọn phương án ONNX CPU nhẹ vì Docker thực tế chỉ được cấp 3,69 GiB RAM. Giữ vLLM làm cấu hình gốc để nhóm tích hợp trên máy mạnh; trên máy này thay bước 5 bằng `.venv-models\Scripts\python scripts/models.py download-light`, bước 6 bằng `python scripts/models.py up-light`. Các bước cấp key/verify giữ nguyên. Lệnh này thêm `compose.models.light.yaml`, tự build server OpenAI-compatible dùng MiniLM ONNX INT8 `onnx/model_quint8_avx2.onnx` (weights 118.453.870 bytes), vẫn service DNS `vllm-embedding:8000`, alias `embed`, 384 chiều, pooling mean theo attention mask và chuẩn hóa L2. Giới hạn cấu hình: embedding 1500 MiB, LiteLLM 1 GiB, Postgres 512 MiB; đây là giới hạn, chưa phải số đo RAM. Không tải image vLLM khi dùng `up-light`.

ONNX chạy `CPUExecutionProvider`, một luồng, xử lý tuần tự từng văn bản để hạn chế peak RAM; input tối đa batch 16, tối đa 512 token mỗi văn bản, dài hơn trả 422 để caller chia chunk. Model được tải trước/mount read-only, runtime không tải từ mạng. Chỉ LiteLLM nối tới service này trên network `models` nội bộ. Quantization có thể làm vector khác bản float32, nên toàn nhóm phải dùng cùng backend/revision cho tài liệu và truy vấn; thay backend phải re-index Qdrant. Khi ghép stack nhóm có thể thêm light override cuối lệnh compose, sau compose mô hình và DB của Platform. Không lấy mức RAM cấu hình làm bằng chứng đã chạy được: phải xem kết quả `verify` và `docker stats`.

1. `python -m venv .venv-models`
2. Windows: `.venv-models\Scripts\python -m pip install -r requirements-models.txt` (Linux dùng `.venv-models/bin/python`).
3. `python scripts/models.py init`
4. Mở `.llm.env` và điền `LLM_MODEL` cùng `LLM_API_KEY` của bạn. Mặc định mẫu `openrouter/openai/gpt-4o-mini`; có thể dùng `openai/gpt-4o-mini` hoặc model khác có tool calling, tiếng Việt và context >= 32k. Kiểm tra model còn được nhà cung cấp hỗ trợ trước khi chạy. Không gửi key vào chat hay commit.
5. `.venv-models\Scripts\python scripts/models.py download` (Linux đổi đường dẫn Python tương ứng).
6. `python scripts/models.py up`
7. `python scripts/models.py keys`
8. `python scripts/models.py verify`

`status` và `stop` là subcommand của cùng script; `stop` giữ nguyên volume và ngân sách. Khi đã kích hoạt venv, dùng các target `make models`, `models-up`, `models-keys`, `models-verify`, `models-test`. Makefile chỉ bao phủ phần mô hình; nhóm cần bổ sung `make up/test/verify` toàn hệ thống khi tích hợp, không thay bộ chấp nhận bằng smoke test này.

`init` giữ bí mật cũ, chỉ sinh giá trị còn thiếu. `.env` chứa master key và mật khẩu DB; `.llm.env` chỉ LiteLLM đọc. Linux tạo file mới mode 600; trên Windows cần giới hạn ACL các file bí mật cho tài khoản đang sử dụng (vd. Properties → Security), vì `chmod` không thay thế NTFS ACL. Các file này, model nặng và `.secrets/` đều gitignore. Không chạy `docker compose config` rồi lưu toàn bộ đầu ra: nó có thể hiển thị secret đã nội suy.

Tải model lần đầu cần Internet và khoảng 0,5–1 GiB đĩa cho weights/cache. Revision dùng chung được ghim trong `config/embedding-model.lock.json`; script ghi thêm `models/minilm/model-lock.json` kèm SHA256 từng file sau khi tải đủ. Có thể đặt `EMBED_MODEL_REVISION` để thử revision khác, nhưng cần cập nhật lock dùng chung và re-embed trước khi bàn giao. Khi khởi động container, `HF_HUB_OFFLINE=1`, model mount chỉ đọc và mạng `models` có `internal: true`. Không tải model lúc phục vụ request.

## Hợp đồng tích hợp

| Bên gọi | URL trong Compose | Model | File key riêng | Ngân sách USD |
|---|---|---|---|---|
| agent-api | `http://litellm:4000/v1` | `llm`, `embed` | `.secrets/agent-api.env` | 1,00 |
| research-agent | như trên | `llm`, `embed` | `.secrets/research-agent.env` | 0,50 |
| pipeline | như trên | `embed` | `.secrets/pipeline.env` | 0,05 |
| mcp-knowledge | như trên | `embed` | `.secrets/mcp-knowledge.env` | 0,05 |
| Host kiểm thử | `http://127.0.0.1:28108/v1` | theo key | không dùng master key trong app | — |

Trong compose của từng bên gọi, thêm đúng một `env_file: [.secrets/<service>.env]` và network `agents-net`. Chỉ LiteLLM nối vào network `models`; không publish cổng embedding, Postgres. Chat đi ra nhà cung cấp qua LiteLLM. Không gắn `.llm.env` vào agent/pipeline/MCP. Sau khi thêm env_file, recreate container bên gọi để nhận biến mới.

`POST /v1/chat/completions`: `{"model":"llm","messages":[{"role":"user","content":"Xin chào"}],"max_tokens":4096}`. Hỗ trợ trường `tools`, `tool_choice` và phản hồi `tool_calls` theo OpenAI. Chính Agent/MCP thực thi tool, phân quyền và duyệt người; mô hình không được cấp quyền ghi ERP trực tiếp.

`POST /v1/embeddings`: `{"model":"embed","input":["Nội dung chính sách tiếng Việt"],"encoding_format":"float"}`. Dùng batch 16 từ pipeline, kiểm mỗi vector 384 số hữu hạn; truy vấn và tài liệu dùng cùng model/revision. Qdrant collection `docs`: size 384, cosine. Tách văn bản dài thành chunk <= 512 token trước khi gọi; giới hạn này đo bằng tokenizer, không phải 512 ký tự. Đổi model/revision cần re-embed toàn bộ collection.

`keys` tạo key riêng, giới hạn model và ngân sách tổng không tự reset theo chu kỳ. Chạy lại xác minh key đã lưu, không cấp key mới/khôi phục ngân sách. Nếu mất `.secrets/`, thu hồi key cũ trên LiteLLM trước khi cấp lại để tránh ngân sách song song. Đặt thêm hạn mức ở nhà cung cấp: LiteLLM ghi spend theo lô và có thể vượt nhẹ khi có request đồng thời. Embedding giá token 0 nghĩa là không mất phí API; vẫn tốn CPU/RAM/điện. Model chat lạ chưa có giá trong LiteLLM cần khai báo chi phí theo bảng giá thật, không điền 0.

Khi ghép vào compose nhóm: dùng `-f compose.yaml -f compose.models.yaml`, **bỏ** `compose.models.dev.yaml`. Platform tạo role/database `litellm` quyền riêng trong Postgres; đặt `LITELLM_DATABASE_URL` nếu hostname/tài khoản khác mặc định. `up` trong script dành cho chạy độc lập; khi ghép dùng lệnh của Platform, đặt thứ tự DB healthy → embedding healthy → LiteLLM healthy → cấp keys → các bên gọi. Không dùng DB phát triển này làm nguồn CRM/ERP: tài khoản phát triển là chủ DB, chưa đáp ứng least privilege của toàn hệ thống.

## Quan sát và nghiệm thu

Prometheus scrape `litellm:4000/metrics/` (dấu `/` cuối), xem các metric `litellm_*` về request, token, latency, spend. Nếu scrape yêu cầu xác thực ở phiên bản triển khai, dùng key giám sát riêng và secret file của Prometheus, không ghi master key vào YAML công khai.

Khi Langfuse của nhóm sẵn sàng: đặt `LANGFUSE_HOST`, `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` trong `.env`, thêm `-f compose.models.observability.yaml` ở cuối lệnh compose. Cấu hình này bật `langfuse_otel`; trace qua `obs-net`. Mặc định tắt log nội dung message, không bật debug. Cần xác minh trace thực tế trên đúng image được giao; không coi việc có callback trong YAML là bằng chứng Langfuse đã nhận trace. Agent phụ trách session `<user>:<thread>`, tool span và traceparent; nhóm Observability phụ trách kiểm nối trace.

`python -m unittest discover -s tests -p "test_models*.py" -v` là kiểm thử offline cho hợp đồng vector, xử lý lỗi không lộ key, khởi tạo idempotent, quyền key và cấu hình mạng. Các HTTP trong unit test được mock.

Để kiểm thử mã ONNX trực tiếp trên host, cài thêm `.venv-models\Scripts\python -m pip install -r services/embedding/requirements.txt`, rồi chạy cùng bộ unittest. `test_models_light.py` kiểm pooling bỏ padding, normalization, shape, giới hạn input và phản hồi OpenAI-compatible bằng session tổng hợp; được skip nếu chưa cài dependency tùy chọn. Inference model thật chỉ được tính khi chạy live thành công. Nguồn: [Sentence Transformers ONNX](https://www.sbert.net/docs/sentence_transformer/usage/efficiency.html), [ONNX Runtime Python](https://onnxruntime.ai/docs/api/python/api_summary.html).

`verify` gọi gateway thật bằng virtual key: health, key sai 401, aliases, embedding 384 chiều từ pipeline và knowledge, key embedding không được chat, hai key chat trả nội dung, một vòng function calling và `/metrics/`. Kết quả tool trong vòng này là **probe tổng hợp**, không phải dữ liệu CRM/ERP thật. Lệnh có phát sinh chi phí chat, chỉ ghi evidence JSON khi tất cả kiểm tra đạt. Đầu ra không lưu khóa hay nội dung phản hồi provider. Không chứng minh prompt injection/HITL/RBAC của Agent, không thay CP1 đầy đủ hoặc 10 acceptance case.

## Gỡ lỗi

| Hiện tượng | Kiểm tra / cách xử lý |
|---|---|
| Không nối được Docker named pipe | Mở Docker Desktop, đợi Engine ready; `docker version` phải có Server |
| Pull image không có tag / platform | Tag giữ đúng đặc tả; cần Platform xác minh registry, chọn tag thay thế chỉ sau khi chạy thử và ghi báo cáo |
| vLLM khởi động chậm/OOM | Chờ healthcheck tối đa 900 giây; kiểm RAM, AVX của CPU, logs; model đã tải đủ chưa |
| vLLM không hỗ trợ model trên CPU cụ thể | Theo SERVICES.md được thay OpenAI-compatible server giữ `embed` + 384 chiều; phải kiểm lại embedding/semantic search và ghi khác biệt |
| Chat 401/429 | Kiểm key/provider balance, `LLM_MODEL`, ngân sách; không dán key vào evidence |
| Chat ngắn được nhưng Agent/tool calling 402 | Kiểm số dư tài khoản provider và output budget; hạn mức key không phải credit đã nạp. Request 4096 token cần đủ credit để provider chấp nhận. Không giảm budget mặc định chỉ để vượt probe vì có thể làm câu trả lời bị cắt |
| Chat không có tool_calls / content rỗng | Model phải hỗ trợ tools, context >=32k; giữ output budget 4096, xác minh bằng `verify` |
| Spend chưa đổi ngay | Chờ batch ghi khoảng 1 phút rồi xem spend trong LiteLLM; không tự reset key |
| Postgres đổi mật khẩu nhưng không login được | Volume giữ credential khởi tạo cũ; đổi bằng migration/SQL có kiểm soát, không tự xóa volume |

Nguồn đối chiếu: [LiteLLM Virtual Keys](https://docs.litellm.ai/docs/proxy/virtual_keys), [LiteLLM config](https://docs.litellm.ai/docs/proxy/configs), [Langfuse OTel](https://docs.litellm.ai/docs/observability/langfuse_otel_integration), [vLLM pooling](https://docs.vllm.ai/en/latest/models/pooling_models/), [MiniLM config](https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2/blob/main/config.json). Phiên bản image giữ theo đặc tả repo; chưa tuyên bố đã chạy khi Engine chưa sẵn sàng.
