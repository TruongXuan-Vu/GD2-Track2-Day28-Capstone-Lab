# CP6 · Quan sát — hướng dẫn tích hợp

File này đi kèm 3 phần, chỉ ghép vào repo chung của nhóm (không chạy độc lập vì
cần chung network/Postgres/MinIO với các CP khác):

```
observability/prometheus/prometheus.yml
observability/prometheus/slo.yml
observability/grafana/provisioning/datasources/datasource.yml
observability/grafana/provisioning/dashboards/dashboard.yml
observability/grafana/dashboards/capstone-overview.json
compose.observability.yaml   <- copy nội dung "services:" vào compose.yaml gốc (cùng quy ước đặt tên compose.*.yaml của nhóm)
```

## Cách ghép vào repo của nhóm

1. Copy thư mục `observability/` vào thư mục gốc repo.
2. Mở `compose.observability.yaml`, copy từng service (`prometheus`,
   `grafana`, `redis`, `clickhouse`, `langfuse-worker`, `langfuse-web`) dán vào
   mục `services:` của `compose.yaml` chung (hoặc dùng `-f compose.yaml -f
   compose.observability.yaml` như `compose.models.observability.yaml` nhóm
   đã làm) — **giữ nguyên tên service** vì `prometheus.yml` đang trỏ tới các
   target bằng tên service (DNS nội bộ Docker Compose).
3. Thêm 2 network `obs-net` và các network đã có (`core-net`, `agents-net`)
   vào mục `networks:` gốc nếu chưa có.
4. Thêm các biến môi trường còn thiếu vào `.env` (không có sẵn trong
   `.env.example` gốc vì đó là phần riêng của CP6):
   ```
   GRAFANA_ADMIN_PASSWORD=
   REDIS_PASSWORD=
   CLICKHOUSE_PASSWORD=
   LANGFUSE_SALT=
   LANGFUSE_ENCRYPTION_KEY=
   LANGFUSE_NEXTAUTH_SECRET=
   ```
   Sinh ngẫu nhiên bằng `openssl rand -hex 16` như các secret khác, **không
   commit `.env`**.
5. **Nối với phần Phần 3 · Mô hình đã có sẵn**: file `compose.models.observability.yaml`
   (do bạn phụ trách Mô hình làm) đã chờ sẵn 3 biến `LANGFUSE_HOST`,
   `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` để gắn LiteLLM vào Langfuse.
   Thứ tự đúng: bật stack `observability` của CP6 trước (`langfuse-web` lên
   healthy) → vào `http://localhost:28109` tạo project → copy public/secret
   key của project đó → dán vào `.env` làm `LANGFUSE_PUBLIC_KEY`/
   `LANGFUSE_SECRET_KEY` → báo bạn Mô hình bật thêm override
   `compose.models.observability.yaml`. Không có xung đột tên biến giữa 2
   file (CP6 chỉ cấu hình hạ tầng Langfuse — DB/salt/encryption; override
   của Phần 3 là phía client — LiteLLM dùng key đó để gửi trace).
6. **Sửa `prometheus.yml`** cho đúng port container thật mà các bạn làm
   agent-api/mcp-*/pipeline/research-agent/sandbox-runner đã `EXPOSE` trong
   Dockerfile của họ — file mình gửi đang để cổng giả định (8000 cho các
   service Python, 4000 cho LiteLLM, 6333 cho Qdrant) vì mình không có
   quyền truy cập code của các CP khác để xác nhận.
6. Agent-api (CP5) cần tự thêm code gửi trace Langfuse (`agent-chat`,
   span theo tool) — phần đó thuộc code của agent-api, CP6 chỉ dựng **hạ
   tầng** Langfuse (ClickHouse + Redis + web + worker), không viết hộ
   instrumentation trong agent-api.

## Chạy và tự kiểm (theo guides/PHASES.md CP6)

```
docker compose --profile observability up -d
```

Tự kiểm bắt buộc:
- `http://localhost:28106/targets` → đúng 10/10 target ở trạng thái **UP**.
- `http://localhost:28105` (Grafana, user `admin` / `GRAFANA_ADMIN_PASSWORD`)
  → dashboard "Day28 Capstone - CP6 Quan sat" có 14 panel đều có dữ liệu
  (không panel nào "No data" — nghĩa là các CP khác phải đang chạy và có
  traffic thật, không hardcode).
- Tắt service `pipeline` (hoặc dừng Airflow DAG) → trong vòng ~15 phút
  thấy alert `PipelineStalled` chuyển `firing` ở
  `http://localhost:28106/alerts`; tắt luôn 1 target bất kỳ → `ScrapeDown`
  chuyển `firing` trong ~1 phút. Bật lại → cả hai hết `firing`.
- Vào Langfuse (`http://localhost:28109`), tạo project, lấy public/secret
  key dán vào `.env` cho LiteLLM/agent-api dùng; sau khi agent-api chạy vài
  lượt chat, kiểm tra thấy trace `agent-chat` có span cho từng tool.

Lưu bằng chứng (log thật, không chụp giả) vào
`evidence/cp6-quan-sat.txt` (+ ảnh chụp dashboard/alert nếu cần), theo đúng
mẫu các CP khác đã làm.

## Vì sao không thể "xong trong 1 lần chạy độc lập"

CP6 chỉ có dữ liệu thật khi CP1–CP5 đã chạy (Prometheus cần có gì để
scrape, Grafana cần traffic thật để vẽ, Langfuse cần agent-api gửi trace
thật). Phần mình gửi ở đây là **cấu hình + hạ tầng** đúng đặc tả — phần
"xong" thật sự (10/10 up, dashboard có dữ liệu, alert đổi trạng thái khi
tắt/bật) chỉ xảy ra khi bạn chạy chung với các nhánh CP khác trên máy thật.
