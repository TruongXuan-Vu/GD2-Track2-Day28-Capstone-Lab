# CP6 · Quan sát

Prometheus, Grafana, Langfuse (+ClickHouse, Redis) nằm trong [compose.observability.yaml](../compose.observability.yaml) và lên cùng toàn hệ thống bằng `make up` (profile `observability` được `scripts/stack.py` bật sẵn). Không cần thao tác tay nào.

```
observability/prometheus/prometheus.yml      10 target, bearer đọc từ file
observability/prometheus/slo.yml             2 recording + 5 alert
observability/grafana/provisioning/...       datasource Prometheus, provider dashboard
observability/grafana/dashboards/capstone-overview.json   14 panel
```

## Prometheus (28106)

- Scrape 10s: agent-api, litellm (`/metrics/`), mcp-data, mcp-knowledge, mcp-actions, pipeline, research-agent, sandbox-runner, qdrant, prometheus.
- Prometheus nối vào `obs-net`, `core-net`, `agents-net`, `default` và `sandbox` (mạng nội bộ của sandbox-runner) để tới mọi target.
- `/metrics` của agent-api, research-agent, sandbox-runner cần `Authorization: Bearer $METRICS_TOKEN`; Qdrant cần API key. `prometheus.yml` không đọc biến môi trường, nên `make up` ghi hai file `.secrets/prometheus/metrics_token` và `qdrant_api_key` (gitignored) và mount read-only vào `/etc/prometheus/secrets`.
- SLO (`slo.yml`): `day28:availability_1h` (alert < 99% khi >= 10 chat/giờ), `day28:latency_p95_5m` (alert > 20 s khi >= 5 chat), `PipelineStalled` (bước bronze không có lần `ok` trong 15 phút: nhịp tim Airflow), `PipelineErrors`, `ScrapeDown` (`up == 0` trong 1 phút). Không cảnh báo theo "thời gian từ lần publish cuối" vì Gold chỉ đổi khi nguồn đổi, hệ nhàn rỗi sẽ báo sai.

## Grafana (28105)

User `admin`, mật khẩu `GRAFANA_ADMIN_PASSWORD` trong `.env`. Datasource và dashboard "Day28 Capstone - CP6 Quan sat" (14 panel) được provisioning từ file: target up/down, chi phí LLM, phiên bản Gold, độ tươi, p95 agent và LiteLLM, token vào/ra, gọi tool theo tên, tool bị từ chối theo vai trò, CDC delay, sandbox. Panel có dữ liệu khi hệ thống có traffic thật (chạy `make test`).

## Langfuse (28109)

- `init_env.py` sinh sẵn `LANGFUSE_PUBLIC_KEY` (`pk-lf-...`), `LANGFUSE_SECRET_KEY` (`sk-lf-...`), `LANGFUSE_ADMIN_PASSWORD`; langfuse-web tạo org, project và cặp khóa đó bằng `LANGFUSE_INIT_*` ở lần khởi động đầu. Đăng nhập `admin@day28.local`.
- Sự kiện được lưu vào bucket `langfuse` trên RustFS (`LANGFUSE_S3_EVENT_UPLOAD_*`, user `lakeadmin`); ClickHouse chạy đơn node (`CLICKHOUSE_CLUSTER_ENABLED=false`), migration qua `CLICKHOUSE_MIGRATION_URL`.
- agent-api tạo trace `agent-chat` mỗi lượt với `sessionId = <user>:<thread>` và span cho từng tool; LiteLLM gửi trace riêng qua callback `langfuse_otel` (cấu hình trong `config/litellm/config.yaml`, cùng file với `mcp_servers`).

## Tự kiểm

```bash
make verify                          # mọi chặng; riêng CP6: python scripts/verify.py cp6
python scripts/verify.py cp6 --chaos # tắt pipeline -> ScrapeDown firing -> bật lại -> hết (~3 phút)
```

CP6 kiểm: 10/10 target up, rule đã nạp, không alert bắn khi nhàn rỗi, dashboard >= 12 panel, Langfuse health và khóa dự án dùng được, có trace `agent-chat` và trace LiteLLM (cần key LLM). Kết quả ghi vào `evidence/cp6-observability-<UTC>.txt`. Ảnh Grafana và trace Langfuse do người chụp, lưu vào `submission/img/`.

`mem_limit` đặt thấp hơn gợi ý của đặc tả (ClickHouse 1,5 GiB, langfuse-web 1,5 GiB, worker 1 GiB) vì máy nhóm chỉ cấp ~7,4 GiB cho Docker; số đo thật ghi trong REPORT.
