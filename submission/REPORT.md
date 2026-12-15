# Báo cáo phần 3 · Mô hình

Người thực hiện: tài khoản GitHub **hoangnguyenai**, Git email **hoangnguyenlam.work@gmail.com**. Ngày thực hiện: 15/12/2026. Họ tên đầy đủ và MSSV chưa được cung cấp; cần nhóm bổ sung khi nộp. Báo cáo này theo 11 mục của REPORT_TEMPLATE.md nhưng chỉ ghi phạm vi được phân công: ô **3 · Mô hình**. Không đại diện kết quả nghiệm thu toàn nhóm.

## 1. Tổng quan

Triển khai hai tuyến qua LiteLLM: `llm` đến API chat của nhà cung cấp, `embed` đến vLLM CPU chạy `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` đa ngôn ngữ, vector 384 chiều. Sơ đồ và hợp đồng bàn giao ở [docs/MODELS.md](../docs/MODELS.md). Pipeline và MCP Knowledge phải gọi cùng alias embedding. Agent/Research dùng key riêng, không có API key provider. Mô hình không có đường ghi trực tiếp vào ERP.

Tag image giữ theo đặc tả: LiteLLM `v1.111.0`, vLLM CPU `v0.35.0`. Model tải trước rồi mount read-only, runtime offline và network `models` nội bộ. Compose riêng cho phát triển có Postgres, khi tích hợp phải bỏ compose phát triển và dùng DB `litellm` của Platform. Langfuse là override bật khi service của nhóm đã sẵn sàng.

## 2. Môi trường thực tế

Workspace trên Windows amd64, Python 3.12, Docker CLI/Engine 29.9.3, Docker Desktop 4.99.0. Ban đầu Engine chưa chạy; đã khởi động thành công sau khi người dùng điền key. Docker báo 8 CPU và 3.963.269.120 bytes RAM (khoảng 3,69 GiB). Người dùng xác nhận không đủ RAM để tăng lên 8–12 GiB và chọn embedding CPU nhẹ thay vLLM theo ngoại lệ trong SERVICES.md. Đã bổ sung ONNX Runtime CPU, MiniLM INT8 cùng revision (weights 118.453.870 bytes), OpenAI-compatible, alias embed/384 chiều giữ nguyên. Cấu hình vLLM được giữ để nhóm tích hợp trên máy mạnh. `make` chưa có trong PATH; có lệnh Python tương đương. Sandbox không thuộc phần này; không báo cáo đã chạy gVisor/runc.

## 3. Bảng service

| Service | Cấu hình | mem_limit (giới hạn cấu hình, KHÔNG phải RAM đo) | Trạng thái thực tế |
|---|---|---|---|
| vllm-embedding (tên service giữ để tương thích) | VLLM gốc / ONNX INT8 nhẹ, max length 512, alias embed, nội bộ | 5 GiB / 1500 MiB | Chưa chạy container; build ONNX chưa hoàn tất khi tạm dừng |
| litellm | localhost:28108 → 4000, 2 alias, DB-backed keys | 2 GiB / 1 GiB trong light override | Chưa chạy container |
| postgres phát triển | pgvector:pg16, DB litellm, không publish | 1 GiB / 512 MiB trong light override | Chưa chạy container |

Chưa có `docker stats`; không sử dụng số liệu tham khảo của đề làm số đo thật.

## 4. Kiểm thử

Đã chạy **18/18** kiểm thử offline `tests/test_models*.py`: hợp đồng embedding 384 chiều, từ chối vector lỗi/NaN/zero, batch/index, download theo revision và ghi checksum, khởi tạo không đổi secret, cấp key không tự reset ngân sách, không lộ body HTTP chứa secret, kiểm yêu cầu đầu vào trước khi gọi Docker, cấu hình network/route và light override. Phần ONNX kiểm mean pooling bỏ padding, chuẩn hóa L2, shape, giới hạn input và OpenAI response bằng session tổng hợp. HTTP/model session trong unit test được mock, không phải bằng chứng inference model thật. `docker compose config --quiet` đạt cho cả cấu hình gốc và light; đã kiểm thêm URL DB nội suy đúng trong bộ nhớ, không in secret.

Kết quả chạy thật của bộ offline và kiểm tra Compose được lưu ở [evidence/models-offline.txt](../evidence/models-offline.txt). Bộ live `python scripts/models.py verify` chỉ ghi JSON evidence sau khi tất cả kiểm tra thành công. Live gồm chat/embedding/function-call protocol qua gateway thật; kết quả tool của protocol probe là tổng hợp và không chứng minh truy cập dữ liệu nghiệp vụ.

Bộ test mở rộng 18 case được lưu riêng ở [evidence/models-light-offline.txt](../evidence/models-light-offline.txt), cùng trạng thái môi trường/lượt thử ở [evidence/models-runtime-attempt.json](../evidence/models-runtime-attempt.json).

Sau khi người dùng điền key: đã thử gọi trực tiếp OpenRouter với model `openai/gpt-4o-mini`, HTTP 200, câu trả lời không rỗng; 17 token input + 11 token output. Bằng chứng [provider probe](../evidence/models-provider-probe-20261215T100553Z.json) chỉ lưu trạng thái/usage, không lưu key/nội dung chat. Đây là kiểm chứng key/model trực tiếp, chưa thay kiểm chứng qua LiteLLM. Chưa chạy 3 lần `make test` toàn nhóm, chưa đạt CP1 đầy đủ hoặc CP7.

Sau khi người dùng thay key, request tool calling 512 token vẫn bị HTTP 402. Thông báo provider nêu chỉ còn đủ tối đa 159 token tại thời điểm kiểm tra; vì vậy đã thử [vòng function calling tối giản 32 token/lượt](../evidence/models-provider-tools-20261215T102254Z.json): gọi đúng `describe_dataset`, đối số `crm.accounts`, nhận tool result tổng hợp, trả câu cuối không rỗng với `finish_reason=stop`, HTTP 200. Đây là bằng chứng năng lực protocol trực tiếp của model, không phải MCP hay dữ liệu CRM thật. Người dùng đã chọn **tạm dừng live**, hoàn tất code/báo cáo; các tiến trình tải/build của lượt này đã được dừng. Không giảm mặc định 4096 token của Agent chỉ để vượt lỗi thanh toán của probe.

**Cập nhật key cuối cùng:** sau khi người dùng thay key thêm lần nữa, [probe mới nhất](../evidence/models-provider-latest-20261215T102627Z.json) đạt cả chat tiếng Việt và vòng tool calling với output budget 512 token/lượt: HTTP 200, đúng tên/đối số công cụ, câu trả lời cuối hoàn tất (`finish_reason=stop`). Lỗi 402 của key trước không còn xuất hiện trong probe này. Chỉ kiểm tra lại provider; chưa chạy lại tải/build hoặc nghiệm thu gateway/embedding. Tất cả tool result trong probe này vẫn là tổng hợp.

## 5. Bằng chứng dữ liệu

Không thuộc phần mô hình: CDC replay/delete, contract chặn Gold và lineage cần kết quả từ thành viên Data. Revision đã đối chiếu qua metadata Hugging Face và ghim trong `config/embedding-model.lock.json`: `e8f8c211226b894fcb81acc59f3b34ba3efd5f42`. Đã thử tải thật bản gốc và ONNX nhẹ: cấu hình nhỏ tải được; weights/tokenizer gặp DNS/ReadTimeout. Đã thử transport Xet chính thức nhưng chưa tải đủ trước khi người dùng tạm dừng; chưa có manifest thành công. Script chỉ tạo `models/minilm/model-lock.json` hoặc `models/minilm-onnx/model-lock.json` sau khi tải đủ, ghi revision và checksum từng file. Không thay manifest này bằng bằng chứng Gold.

## 6. An toàn

Chỉ LiteLLM đọc `.llm.env`; master key không cấp cho ứng dụng. Virtual key agent/research/pipeline/knowledge tách riêng, pipeline/knowledge chỉ được alias embed, ngân sách lifetime. `.env`, `.llm.env`, `.secrets/`, weights và venv được gitignore. vLLM không publish port, chỉ nối mạng nội bộ `models`, weights mount read-only, cấm tải model ở runtime. Healthcheck không chứa key; lỗi provider trong script không in response body; không bật debug và tắt message logging trong LiteLLM.

Linux tạo file bí mật mode 600; Windows cần kiểm NTFS ACL riêng theo tài khoản sử dụng. Ngân sách LiteLLM ghi theo lô, không phải trần thanh toán tuyệt đối khi concurrent; nhóm cần đặt thêm hạn mức ở provider. JWT hai lớp, Qdrant role filter, HITL và prompt injection thuộc Agent/MCP, chưa được xác minh bởi unit test mô hình. Postgres phát triển dùng tài khoản chủ DB, chỉ dùng để chạy riêng, cần role least privilege khi tích hợp.

## 7. Quan sát

Cấu hình Prometheus callback, đường scrape `/metrics/`; model embed khai báo chi phí 0. Có override `langfuse_otel` với project keys từ môi trường. Chưa có metrics scrape, trace ID, Grafana screenshot hoặc bằng chứng nối traceparent thực tế. Nhóm Observability cần bật override và xác minh bằng request thật; ảnh/trace chỉ bổ sung sau khi chạy thành công.

## 8. Chi phí LLM

Các probe thành công có usage được lưu: chat đầu **0,00000915 USD**, 28 token; function calling tối giản hai request tổng **0,00003210 USD**, 157 token; probe key cuối gồm ba request **0,00004035 USD**, 185 token. Tổng chi phí có evidence usage là **0,00008160 USD**, 370 token. Có thêm request chẩn đoán chat rất ngắn không lưu usage, nên đây không phải tổng phí tuyệt đối của phiên, tài khoản hay nhóm. Các request này chưa đi qua gateway nên không nằm trong spend LiteLLM. Sau khi chạy gateway cần đối chiếu spend LiteLLM với dashboard provider. Ngân sách cấu hình: agent-api 1 USD, research-agent 0,5 USD, pipeline/knowledge mỗi bên 0,05 USD; embedding cục bộ có phí token API bằng 0 nhưng vẫn dùng tài nguyên máy.

## 9. Sự cố thực tế và xử lý

| Sự cố quan sát được | Nguyên nhân / xử lý |
|---|---|
| Git từ chối repo do dubious ownership | Owner SID của thư mục khác tài khoản tiến trình; dùng `-c safe.directory=<đúng repo>` cho lệnh cần thiết, không mở trust cho mọi repo |
| Không ghi được `.git/config` trong sandbox | Metadata Git ở vùng chỉ đọc; cấu hình user.name/email bằng quyền được phê duyệt, thành công |
| Docker không kết nối named pipe | Engine chưa chạy; đã khởi động Docker Desktop và xác minh có phần Server trong docker version |
| pip không kết nối được mạng (WinError 10013) | Sandbox chặn socket; chạy cài dependency vào venv bằng quyền được phê duyệt |
| Không import được `yaml` khi test ban đầu | Dependency chưa cài do lỗi mạng phía trên; bổ sung requirements và cài vào venv trước khi chạy lại |
| Không có API key chat ban đầu | Người dùng đã điền key vào `.llm.env`; provider probe HTTP 200, không in/lưu key vào evidence |
| Docker chỉ có 3,69 GiB RAM | Người dùng chọn phương án CPU nhẹ; bổ sung ONNX INT8 thay vLLM, giữ đúng hợp đồng OpenAI embeddings/384 chiều và mạng nội bộ |
| Weights/tokenizer Hugging Face tải không xong | CDN `us.aws.cdn.hf.co` ReadTimeout; kiểm tra độc lập artifact nhận ReadTimeout sau khoảng 15 giây, dừng retry, giữ download cache cục bộ để thử lại khi mạng ổn định |
| Key trước trả HTTP 402 cho tool calling 512 token | Số dư tài khoản chỉ đủ output budget nhỏ; hạn mức key không phải credit đã nạp. Probe 32 token/lượt đạt. Sau khi người dùng thay key lần cuối, probe chat/tool calling 512 token cũng đạt; chưa kiểm 4096 token qua gateway |
| Build ONNX chậm ở bước tải base image | Docker lấy được metadata Python, nhưng các layer chỉ tải vài MiB sau hơn 450 giây; chưa tới bước pip/install app khi dừng theo yêu cầu người dùng |

## 10. Hạn chế và phần cần xác minh khi tích hợp

Đã có Docker Engine và key cuối đã qua chat/tool calling trực tiếp với budget 512 token. Người dùng đã chọn tạm dừng toàn bộ live; sau đó chỉ kiểm tra riêng key thay mới. Còn cần tải đủ model/image để kiểm chứng gateway và embedding end-to-end; lượt tải/build đã dừng, không có container được nghiệm thu. Việc tải Hugging Face gặp DNS/ReadTimeout, image Docker tải layer rất chậm; đã thử Xet và chuyển sang model ONNX INT8 nhỏ hơn theo lựa chọn người dùng. Chưa xác minh RAM thực đo, startup latency, chất lượng truy hồi tiếng Việt, spend gateway, Langfuse hoặc semantic search trên bộ chính sách của nhóm. Chưa có bộ dữ liệu/MCP/Agent để chạy 10 case chấp nhận. Các mục này là bước nghiệm thu còn lại, không được tính đã đạt từ YAML/unit test.

Bàn giao đầy đủ mã cấu hình, CLI, kiểm thử offline/live, hướng dẫn chạy độc lập và ghép stack ở docs/MODELS.md. Không thực hiện thay phần việc của các thành viên khác. Báo cáo nhóm cuối cùng cần bổ sung số đo thật, ảnh Grafana, trace Langfuse và 3 lần `make test` từ máy tích hợp.

## 11. Đóng góp

Tài khoản **hoangnguyenai** phụ trách toàn bộ thay đổi phần 3: Compose LiteLLM/vLLM và DB phát triển, config route/metrics/tracing, init env, download model với revision/checksum, cấp keys/ngân sách, smoke test live, unit test, hướng dẫn tích hợp và báo cáo này. Commit dùng message tiếng Anh; xem lịch sử Git để đối chiếu. Không khai nhận review/PR hay đóng góp của người khác khi chưa có dữ liệu thực tế.
