# Định nghĩa dữ liệu của nhóm (dùng chung cho Gold, serving, agent và bộ test)

| Khái niệm | Định nghĩa |
|---|---|
| Đơn xác nhận | `erp.orders.status IN ('confirmed','paid')` |
| `confirmed_orders` | số đơn xác nhận của khách |
| `confirmed_total_vnd` | tổng `amount_vnd` của đơn xác nhận |
| `open_requests` | số `erp.credit_requests` có `status = 'submitted'` |
| Khách chưa có đơn/yêu cầu | các cột đếm/tổng = 0 (`COALESCE`) |
| `gold_version` | Delta version của `gold/account_facts` đã **công bố** (ghi trong `manifests/latest.json`) |
| `cdc_delay_seconds` | `published_at` trừ `source_ms` lớn nhất trong các sự kiện bronze đã công bố |
| Trần hạn mức | sme 400.000.000; mid 2.000.000.000; enterprise 10.000.000.000 VND |
| Giới hạn mỗi yêu cầu | 0 < `requested_vnd` <= 5.000.000.000 VND |

Các API đọc của pipeline (`/facts`, `/gold/region_summary`) luôn trả số liệu tại `gold_version` đã công bố, không phải bản Gold mới nhất chưa công bố.

## Vận hành (vùng 5)

| Tình huống | Dấu hiệu | Cách xử lý |
|---|---|---|
| Offset Kafka bị reset (topic tạo lại, volume `kafkadata` mất, Debezium snapshot lại) | task `cdc_to_bronze` đỏ, log `OffsetReset: <topic>: Kafka high watermark … < offset đã xử lý …` | `docker compose exec pipeline python -m app.cli reset-bronze`. Lượt DAG sau nạp lại từ offset 0; Silver và Gold dựng lại từ snapshot, nếu dữ liệu không đổi thì `gold_version` không tăng. |
| Contract đỏ (422) | `contract_check` failed, `try_number=1`, Gold giữ bản cũ | Xem `quarantine/silver/<ngày>/*.json` trên bucket `lake`, sửa dữ liệu nguồn; lượt kế tiếp tự công bố lại |
| Cần đối chiếu số liệu Gold | | `docker compose exec pipeline python -m app.cli sql "<SQL trên accounts, orders, credit_requests>"` (đọc Silver, không ghi được) |
| Đổi seed dữ liệu mẫu | `seed-data` in `bỏ qua: crm.accounts đã có …` | `docker compose down -v` rồi dựng lại với `DATA_SEED=<n>` |

Giới hạn: phát hiện reset dựa trên high watermark nhỏ hơn offset đã xử lý; nếu topic tạo lại có nhiều message hơn bronze đã có thì không phát hiện được, khi đó chạy `reset-bronze` thủ công.

Đổi backend embedding (ví dụ vLLM float32 <-> ONNX INT8) làm vector cũ và vector truy vấn lệch nhau: xóa collection rồi chạy lại các bước docs (`curl -X DELETE -H "api-key: …" http://127.0.0.1:28107/collections/docs`, sau đó DAG `day28_docs_pipeline` hoặc `POST /steps/docs_embed`). `docs_embed` chỉ embed tài liệu đổi revision nên không tự phát hiện việc đổi model.
