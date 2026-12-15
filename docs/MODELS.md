# Phần 3 · Mô hình (hoangnguyenai)

Phạm vi theo ô “3 · Mô hình” của sơ đồ: API chat từ nhà cung cấp và embedding MiniLM chạy cục bộ, được truy cập thống nhất qua LiteLLM. Các phần CRM/ERP, lakehouse, MCP, Agent, HITL và dashboard do các thành viên khác tích hợp. Đây là gói chạy riêng cho phần mô hình, chưa phải toàn bộ capstone 22 container.

```mermaid
flowchart LR
    A[Agent / Research] -->|alias llm + virtual key| L[LiteLLM :4000]
    L -->|API key chỉ ở LiteLLM| C[OpenRouter / OpenAI / Anthropic]
    P[Pipeline / MCP Knowledge] -->|alias embed + virtual key| L
    L -->|mạng models nội bộ| V[ONNX CPU / vLLM · MiniLM 384 chiều]
    M[Model tải sẵn · mount chỉ đọc] --> V
    L --> DB[(Postgres · litellm)]
    L --> O[Prometheus / Langfuse tùy chọn]
```

## Chạy bản CPU nhẹ từ máy trống (10 bước)

Điều kiện: Python 3.11+, Docker Desktop/Compose v2 đang chạy, curl có trong PATH, Internet để tải lần đầu. Bản nhẹ đã được nghiệm thu trên Docker Linux amd64, 8 CPU và 3,69 GiB RAM. Chạy từ gốc repo; Windows không cần make. Linux thay `.venv-models\Scripts\python` bằng `.venv-models/bin/python`.

1. `python -m venv .venv-models`
2. `.venv-models\Scripts\python -m pip install -r requirements-models.txt -r services/embedding/requirements.txt`
3. `.venv-models\Scripts\python scripts/models.py init`
4. Mở `.llm.env`, điền `LLM_MODEL` và `LLM_API_KEY`. Model đã kiểm chứng: `openrouter/openai/gpt-4o-mini`. Tài khoản provider cần đủ credit cho request output budget 4096. Khi đổi model, chọn model có tools, tiếng Việt, context >=32k rồi chạy lại kiểm thử.
5. `.venv-models\Scripts\python scripts/models.py download-light-curl`
6. `.venv-models\Scripts\python scripts/models.py up-light`
7. `.venv-models\Scripts\python scripts/models.py keys`
8. `.venv-models\Scripts\python scripts/models.py verify`
9. `.venv-models\Scripts\python scripts/verify_models_runtime.py`
10. `.venv-models\Scripts\python -m unittest discover -s tests -p "test_models*.py" -v`

Bước 9 chủ động restart **chỉ LiteLLM** để thử persistence, rồi chờ healthy và xác minh key/embedding. Bộ test dùng request thật, có phí API chat; không đưa key vào command line hay evidence. Health công khai: `http://127.0.0.1:28108/health/liveliness`.

`up-light` thêm `compose.models.light.yaml`: ONNX Runtime CPU chạy `onnx/model_quint8_avx2.onnx` (weights 118.453.870 bytes), alias `embed`, 384 chiều; service DNS vẫn `vllm-embedding:8000` để nhóm không phải đổi client. Mean pooling dùng attention mask rồi L2-normalize; `CPUExecutionProvider`, một luồng và xử lý từng văn bản tuần tự để giữ peak RAM thấp. API nhận batch 1–16, tối đa 512 token/văn bản; dài hơn trả 422 để caller chia chunk, không cắt ngầm.

Gateway nhẹ build từ **gói PyPI chính thức LiteLLM 1.111.0**, kèm Prisma **0.11.0** (có `prisma.builder` mà proxy dùng), libatomic/OpenSSL và client đã generate trong image. Postgres ghim `pgvector/pgvector:0.8.7-pg16`. Giới hạn: embedding 1500 MiB, LiteLLM 1 GiB, Postgres 512 MiB. RAM đo thật sau các test khoảng **1,29 GiB tổng ba container** tại snapshot trong `evidence/models-final-state.json`; không phải peak tải lớn.

Đã đạt **22/22 offline**, **12/12 API live trong hai lượt**, **7/7 runtime**, batch 16 và startup idempotent. Xem [báo cáo và các link evidence](../submission/REPORT.md). Nội dung/tool result của probe là tổng hợp; graph embedding và provider được gọi thật.

Profile vLLM gốc vẫn có trong `compose.models.yaml`, dành cho máy mạnh hơn: thay `download-light-curl` bằng `download`, thay `up-light` bằng `up`. Profile này chưa được chạy trên máy 4 GB. ONNX quantization có thể cho vector khác float32: dùng cùng backend/revision cho tài liệu và truy vấn, re-index Qdrant khi đổi backend. Khi ghép stack nhóm, đặt light override sau compose mô hình và dùng DB của Platform, bỏ compose phát triển.

`status` và `stop` là subcommand của cùng script; `stop` giữ nguyên volume và ngân sách. Khi đã kích hoạt venv, dùng các target `make models`, `models-light`, `models-up-light`, `models-keys`, `models-verify`, `models-runtime-verify`, `models-test`. Makefile chỉ bao phủ phần mô hình; nhóm cần bổ sung `make up/test/verify` toàn hệ thống khi tích hợp, không thay bộ chấp nhận bằng smoke test này.

`init` giữ bí mật cũ, chỉ sinh giá trị còn thiếu. `.env` chứa master key và mật khẩu DB; `.llm.env` chỉ LiteLLM đọc. Linux tạo file mới mode 600; trên Windows cần giới hạn ACL các file bí mật cho tài khoản đang sử dụng (vd. Properties → Security), vì `chmod` không thay thế NTFS ACL. Các file này, model nặng và `.secrets/` đều gitignore. Không chạy `docker compose config` rồi lưu toàn bộ đầu ra: nó có thể hiển thị secret đã nội suy.

Tải model lần đầu cần Internet và khoảng 0,5–1 GiB đĩa cho weights/cache. Revision dùng chung được ghim trong `config/embedding-model.lock.json`; script ghi thêm `models/minilm/model-lock.json` (vLLM) hoặc `models/minilm-onnx/model-lock.json` (ONNX) kèm SHA256 từng file sau khi tải đủ. Bản curl dùng IPv4/range 1 MiB, kiểm Content-Range và độ dài; đối chiếu Git blob SHA1 cho file thường, SHA256 cho LFS từ metadata Hugging Face chính thức. Chỉ công bố manifest sau khi mọi file khớp hash; không gửi HF token trong đường tải curl. Có thể đặt `EMBED_MODEL_REVISION` để thử revision khác, nhưng cần cập nhật lock dùng chung và re-embed trước khi bàn giao. Khi khởi động container, `HF_HUB_OFFLINE=1`, model mount chỉ đọc và mạng `models` có `internal: true`. Không tải model lúc phục vụ request.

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

`verify` có 12 kiểm tra qua gateway thật bằng virtual key: health, key sai 401, aliases, embedding 384 chiều từ Pipeline/Knowledge, truy hồi ngữ nghĩa Việt/Anh trên đoạn thử, hai key embedding không được chat, hai key chat trả nội dung, một vòng function calling và `/metrics/`. Kết quả tool trong vòng này là **probe tổng hợp**, không phải dữ liệu CRM/ERP thật. Lệnh có phát sinh chi phí chat, chỉ ghi evidence JSON khi tất cả kiểm tra đạt. Đầu ra không lưu khóa hay nội dung phản hồi provider. Không chứng minh prompt injection/HITL/RBAC của Agent, không thay CP1 đầy đủ hoặc 10 acceptance case.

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

Nguồn đối chiếu: [LiteLLM Virtual Keys](https://docs.litellm.ai/docs/proxy/virtual_keys), [LiteLLM config](https://docs.litellm.ai/docs/proxy/configs), [Langfuse OTel](https://docs.litellm.ai/docs/observability/langfuse_otel_integration), [vLLM pooling](https://docs.vllm.ai/en/latest/models/pooling_models/), [MiniLM config](https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2/blob/main/config.json). Bản CPU nhẹ đã chạy thật với package/image ID trong evidence; profile vLLM gốc và trace Langfuse chưa được nghiệm thu trên máy này.


Runtime verifier còn kiểm ba container healthy/không OOM, cổng loopback, model/root filesystem read-only, user không phải root, network nội bộ và egress bị chặn, bốn budget lưu trong DB, keys giữ nguyên sau restart và log không chứa secret được quản lý. `keys`/`up-light` chạy lại giữ key, budget và volume; đã kiểm cùng container IDs khi cấu hình không thay đổi. Không đưa API key vào URL `/key/info`: verifier dùng bearer của chính key và chỉ lưu metadata an toàn.
