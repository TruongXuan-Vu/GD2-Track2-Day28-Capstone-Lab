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
