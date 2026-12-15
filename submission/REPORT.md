# Báo cáo phần 3 · Mô hình

Người thực hiện: **hoangnguyenai**, email Git **hoangnguyenlam.work@gmail.com**. Ngày nghiệm thu: **15/12/2026**. Họ tên đầy đủ/MSSV chưa được cung cấp, giữ trường này để nhóm bổ sung. Phạm vi: ô **3 · Mô hình** trong sơ đồ phân công.

**Kết quả:** stack CPU nhẹ đã chạy thật, ba container healthy; **22/22 kiểm thử offline**, **12/12 kiểm tra API qua LiteLLM trong hai lượt**, **7/7 kiểm tra runtime**, batch embedding 16 văn bản và khởi động idempotent đều đạt. Báo cáo này nghiệm thu phần mô hình, không thay báo cáo toàn hệ thống 22 container.

## 1. Tổng quan và khác biệt kiến trúc

Đã triển khai API chat qua LiteLLM alias `llm` đến OpenRouter/model `openai/gpt-4o-mini`; alias `embed` đến MiniLM đa ngôn ngữ cục bộ, vector **384 chiều**. Agent/Research và Pipeline/MCP Knowledge dùng virtual key riêng. Sơ đồ, hợp đồng API và hướng dẫn ghép stack ở [docs/MODELS.md](../docs/MODELS.md).

Máy chỉ có khoảng 3,69 GiB RAM trong Docker. Người dùng chọn phương án embedding nhẹ được SERVICES.md cho phép: **ONNX Runtime CPU + MiniLM INT8**, giữ endpoint OpenAI `/v1/embeddings`, alias và số chiều. Cấu hình vLLM gốc vẫn được giữ, nhưng chưa chạy trên máy này. ONNX quantization có thể cho vector khác float32; phải dùng cùng backend/revision cho tài liệu và truy vấn, re-index Qdrant khi đổi backend.

Image LiteLLM nhẹ tự build từ **gói PyPI chính thức phiên bản 1.111.0**, kèm Prisma **0.11.0**, libatomic/OpenSSL và client đã generate trong build. Điều này tránh lượt kéo image đầy đủ quá chậm. Postgres phát triển ghim `pgvector/pgvector:0.8.7-pg16`. Khi ghép stack nhóm, bỏ compose phát triển và dùng DB `litellm`/role riêng của Platform.

## 2. Môi trường chạy thật

Windows amd64; Python 3.12 trên host; Docker Desktop **4.99.0**, Engine **29.9.3**, Linux x86_64, **8 CPU**, **3.963.269.120 bytes RAM** được Docker báo. Không cần GPU. Venv của tiện ích là `.venv-models`.

Phiên bản runtime lấy trực tiếp từ container: LiteLLM/proxy **1.111.0**, Prisma **0.11.0**; embedding ONNX Runtime **1.22.0**, NumPy **2.2.6**, tokenizers **0.21.1**. Các package còn lại và image ID được lưu ở [trạng thái cuối](../evidence/models-final-state.json). Sandbox/gVisor thuộc phần Agent, chưa được kiểm chứng trong phần này.

## 3. Service và RAM đo thật

Snapshot lúc **2026-12-15T13:32:19.955695+00:00** bằng `docker stats --no-stream`:

| Service | Trạng thái | RAM thực đo | Giới hạn cấu hình | Cổng host |
|---|---|---|---|---|
| postgres | healthy | 79,01 MiB | 512 MiB | không publish |
| vllm-embedding (backend thực tế ONNX CPU) | healthy | 436,7 MiB | 1500 MiB | không publish |
| litellm | healthy | 803,8 MiB | 1 GiB | 127.0.0.1:28108 |

Tổng snapshot khoảng **1,29 GiB**, không phải peak/load benchmark. Cả ba không có cờ OOMKilled tại thời điểm kiểm tra. Một snapshot trước đó khoảng 1,17 GiB được lưu trong [runtime evidence](../evidence/models-runtime-live-20261215T132710348933Z.json); không lấy mem_limit hay số tham khảo của đề làm RAM đo.

## 4. Kiểm thử và bằng chứng

| Bộ kiểm tra | Kết quả | Bằng chứng |
|---|---|---|
| Offline: hợp đồng vector, input, pooling/mask/L2, key idempotence, redaction, YAML, tải range/hash | 22/22 | [offline final](../evidence/models-offline-final.txt) |
| API qua LiteLLM: auth, aliases, embedding, ngữ nghĩa Việt/Anh, giới hạn model của key, chat, tool roundtrip, metrics | 12/12 mỗi lượt | bảng dưới |
| Runtime: ba service healthy, read-only/nonroot/mạng nội bộ, thử egress bị chặn, budgets, restart giữ keys, log không chứa secret được quản lý | 7/7 | [runtime](../evidence/models-runtime-live-20261215T132710348933Z.json) |
| Batch 16 qua alias embed bằng key Pipeline | 16 vector × 384, đạt | [batch live](../evidence/models-batch16-live.json) |
| Gọi lại up-light và keys trên stack đang chạy | cùng container ID, cùng bốn file key, vẫn xác thực được | [idempotence](../evidence/models-idempotent-startup.json) |

| Lượt API live | Đạt | Thời gian |
|---|---|---|
| [models-live-20261215T132508420088Z.json](../evidence/models-live-20261215T132508420088Z.json) | 12/12 | 18.032 s |
| [models-live-20261215T133003357160Z.json](../evidence/models-live-20261215T133003357160Z.json) | 12/12 | 14.297 s |

Cả hai lượt gọi **gateway thật**, provider thật và embedding graph ONNX thật. Key sai trả **401**; key Pipeline/Knowledge không được dùng chat; Agent/Research trả câu tiếng Việt không rỗng với budget output 4096. Tool calling gọi đúng tên/đối số, tiếp nhận tool result và tổng hợp trả lời. **Tool result của probe là tổng hợp**, không chứng minh đọc CRM/MCP thật. Dữ liệu văn bản trong probe ngữ nghĩa/batch cũng là dữ liệu thử.

Probe ngữ nghĩa xếp chính sách phê duyệt hạn mức đầu tiên: cosine tiếng Việt **0,708791**, tiếng Anh **0,733224**; hai tài liệu không liên quan có điểm thấp hơn. Đây là smoke test đa ngôn ngữ, không phải benchmark chất lượng trên bộ tài liệu nhóm.

Chưa chạy ba lượt `make test`/10 case Agent toàn nhóm vì các thành phần đó ngoài phần 3. Không ghi nhận CP1 toàn hệ thống hoặc CP7 đã đạt.

## 5. Bằng chứng model và dữ liệu

Model: `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`, revision **e8f8c211226b894fcb81acc59f3b34ba3efd5f42**. ONNX INT8 artifact `onnx/model_quint8_avx2.onnx`: **118.453.870 bytes**, SHA256 **98a01d88b7de996cdea58c32ca71208c09968d143798814b2ea09d3439dc334f**.

Tải đủ config/tokenizer/pooling/weights bằng curl IPv4, các đoạn 1 MiB song song, kiểm đúng Content-Range/độ dài rồi đối chiếu hash nguồn Hugging Face chính thức. Các file Git nhỏ kiểm Git blob SHA1; artifact LFS kiểm SHA256. Manifest hoàn thành trong `models/minilm-onnx/model-lock.json`; bản public chứa revision/hash nằm trong runtime evidence. Weights/cache không commit.

Model mount chỉ đọc, runtime không tải từ Internet. Pipeline và MCP Knowledge phải gọi cùng `embed`; Qdrant `docs` dùng 384/cosine. CDC, Gold, replay/delete, data contract và lineage thuộc thành viên Data; chưa có bằng chứng cho các phần đó trong báo cáo này.

## 6. An toàn và phân quyền

Chỉ LiteLLM đọc `.llm.env`; API key provider không cấp cho ứng dụng. Bốn virtual key có models/budget riêng, metadata thực tế lưu trong final-state/runtime evidence:

| Key dùng cho | Aliases | Budget lifetime USD |
|---|---|---|
| agent-api | llm, embed | 1,00 |
| research-agent | llm, embed | 0,50 |
| pipeline | embed | 0,05 |
| mcp-knowledge | embed | 0,05 |

Đã xác minh key sai bị từ chối, hai key embedding không được chat, bốn key khác nhau, budget lưu trong DB và giữ nguyên sau restart. Chạy lại `keys` không cấp mới hay tự reset budget. Hạn mức LiteLLM không thay số dư/hạn mức thanh toán tại provider, và spend có thể ghi theo lô.

Embedding chỉ nối mạng `models` có `internal: true`, không publish port, user 65534, root filesystem read-only, model mount read-only, cap_drop ALL, no-new-privileges, tmpfs noexec/nosuid. Thử gọi Internet trong container bị chặn. Cổng gateway chỉ bind loopback. Đã quét log gateway không chứa các secret cục bộ được quản lý. Env/key/weights được gitignore; trên Windows cần bảo vệ NTFS ACL phù hợp, không coi chmod là thay thế ACL.

JWT hai lớp, Qdrant role filter, HITL/idempotency nghiệp vụ và chống prompt injection do Agent/MCP thực thi. Database standalone dùng tài khoản chủ DB chỉ cho phát triển; khi ghép cần role least privilege của Platform.

## 7. Quan sát

Prometheus callback đã bật; endpoint **`/metrics/`** trả metric `litellm_*` trong hai lượt live. Spend của các key được đọc qua endpoint metadata của chính key, không đưa key vào query string hoặc evidence.

Đã cung cấp `compose.models.observability.yaml` và config `langfuse_otel`, SDK Langfuse có trong image nhẹ. Chưa có project/service Langfuse của nhóm nên chưa nghiệm thu trace, traceparent, Grafana hay SLO. Nhóm Quan sát cần ghép project keys và xác minh trace thực tế; không sử dụng callback YAML làm bằng chứng trace đã đến nơi.

## 8. Chi phí LLM

Tại snapshot cuối, tổng **spend LiteLLM đã ghi = 0.00019650 USD**: Agent **0,00017820 USD**, Research **0,00001830 USD**, Pipeline/Knowledge **0 USD**. Giá embedding được khai báo 0, phù hợp inference cục bộ; vẫn dùng CPU/RAM/điện.

Các probe trực tiếp provider từ lượt trước có usage được lưu tổng **0,00008160 USD**. Tổng hai nguồn ghi nhận là **0,00027810 USD**. Có request chẩn đoán cũ không lưu usage; đây không phải tổng phí tuyệt đối của tài khoản/nhóm hay toàn quá trình. Phí nạp tài khoản không suy ra từ token spend. Khi tích hợp cần đối chiếu thêm dashboard provider và các lần chạy của nhóm.

## 9. Lỗi thực tế và nguyên nhân/cách sửa

| Lỗi đã gặp | Nguyên nhân và xử lý |
|---|---|
| Git dubious ownership / không ghi config trong sandbox | SID owner khác tài khoản tiến trình; dùng safe.directory đúng repo và quyền ghi metadata được phê duyệt, cấu hình user/email thành công |
| Docker không có named pipe | Engine chưa chạy; bật Docker Desktop và kiểm phần Server trước khi build |
| pip WinError 10013, thiếu yaml | Socket bị sandbox chặn; cài requirements vào venv qua quyền mạng được phê duyệt |
| Hugging Face DNS/ReadTimeout, TLS đóng giữa transfer | Lượt tải dài không ổn định; chuyển curl IPv4, range 1 MiB với retry/query riêng, resume các đoạn đủ rồi kiểm hash toàn file; đã tải hoàn tất |
| Image đầy đủ/base layer tải rất chậm | Tận dụng cache/mirror Python đã kiểm cùng image; build gateway bằng gói PyPI chính thức cùng phiên bản, dùng image Postgres 16 đã có |
| Docker báo mount path noexec không tuyệt đối | YAML inline list tách chuỗi tmpfs theo dấu phẩy; quote toàn chuỗi `/tmp:size=64m,noexec,nosuid`, thêm regression assertion |
| LiteLLM không tạo DB vì thiếu Prisma CLI | Proxy extras cơ bản chưa kèm CLI; thêm Prisma và generate client trong image |
| Node/Prisma thiếu libatomic.so.1 | Python slim thiếu thư viện hệ thống; cài libatomic1/OpenSSL trong build |
| Prisma 0.15 không có prisma.builder | API client không khớp LiteLLM; đối chiếu wheel, ghim 0.11.0 và kiểm import builder sau generate |
| Key cũ chat ngắn được nhưng tool request 512 token bị 402 | Số dư không đủ output reservation, khác với hạn mức key. Người dùng thay key; key cuối đã qua request 4096 và hai lượt kiểm thử gateway |
| RemoteDisconnected trong lúc gateway chưa ready | Chuẩn hóa ConnectionError thành lỗi retry an toàn; chờ liveness/health, không in response/credential vào lỗi |

## 10. Giới hạn và bàn giao

Phần 3 CPU nhẹ đã nghiệm thu trên máy hiện tại. Chưa kiểm tải lớn, soak test dài hạn, máy ARM64 hoặc profile vLLM gốc. Chưa benchmark truy hồi trên 40+ tài liệu của nhóm; smoke test dùng đoạn thử. Langfuse/Agent/MCP/CDC/Gold và bộ chấp nhận toàn nhóm cần thành viên phụ trách tích hợp.

Thư mục `models/` nặng và các env/key không nằm trong Git: máy clone cần tải model rồi điền key của chính mình. Hướng dẫn khởi động từ máy trống trong 10 bước và hợp đồng bàn giao nằm ở docs/MODELS.md. Stack đang chạy tại `http://127.0.0.1:28108`; `stop` giữ volume/budget để chạy lại.

## 11. Đóng góp

Tài khoản **hoangnguyenai** phụ trách phần 3 một mình theo phân công: cấu hình LiteLLM/vLLM gốc và ONNX CPU nhẹ, image gateway, tải model/checksum/resume, virtual key/budget, kiểm thử offline/live/runtime/restart/idempotence/batch, tài liệu tích hợp và báo cáo này. Commit dùng message tiếng Anh trên nhánh `codex/models-section-3`. Không khai nhận PR/review hay đóng góp người khác khi chưa có dữ liệu.
