# Báo cáo nhóm · Capstone Day 28

Trạng thái ngày 2026-12-16 trên nhánh `integration/make-up`. Mọi số liệu dưới đây là đầu ra thật của lệnh đã chạy (file trong `evidence/`); mục nào chưa chạy được ghi rõ **chưa chạy** và lý do. Chi tiết từng phần: Phụ lục A (Dữ liệu), Phụ lục B (Mô hình).

## 1. Tổng quan

![Kiến trúc](../assets/diagrams/overview.png)

22 container chạy lâu + 4 job chạy một lần, một project Compose `vin-day28`. `make up` (`scripts/stack.py`) gộp 5 file compose với profile `data`, `observability`:

| File | Service |
|---|---|
| `compose.yaml` | postgres, seed-data*, kafka, minio (RustFS), minio-init*, qdrant, connect, register-cdc*, pipeline, airflow, airflow-scheduler |
| `compose.models.yaml` (+ `compose.models.light.yaml` khi `EMBED_PROFILE=light`) | vllm-embedding, litellm |
| `services/mcp/compose.mcp.yml` | mcp-data, mcp-knowledge, mcp-actions |
| `compose.agent-stack.yaml` | init-agent-db*, agent-api, research-agent, sandbox-runner |
| `compose.observability.yaml` | prometheus, grafana, redis, clickhouse, langfuse-worker, langfuse-web |

(*) job chạy một lần, idempotent.

Thứ tự khởi động: hạ tầng + LiteLLM healthy -> đăng ký virtual key (giá trị sinh sẵn trong `.env`, kèm model, ngân sách, quyền MCP) -> toàn bộ service -> chờ mọi service `healthy` và mọi job thoát 0.

Khác biệt so với đặc tả:

| Đặc tả | Nhóm làm | Lý do |
|---|---|---|
| MinIO | RustFS 1.0.7, giữ tên service `minio` | MinIO ngừng phát hành image cộng đồng (Phụ lục A) |
| vllm-embedding (vLLM CPU) | Mặc định vLLM; máy nhóm chạy `EMBED_PROFILE=light`: ONNX Runtime, cùng mô hình `paraphrase-multilingual-MiniLM-L12-v2`, 384 chiều, cùng alias `embed`, cùng DNS `vllm-embedding` | Docker trên máy nhóm chỉ có 7,4 GiB; riêng vLLM cần ~3,5–5 GiB. Profile vLLM chỉ kiểm bằng `docker compose config`, **chưa chạy** trên máy này |
| LiteLLM image `ghcr.io/berriai/litellm:v1.111.0` | Profile light dùng image tự build từ gói PyPI `litellm[proxy]==1.111.0` (`services/gateway`) | nhẹ hơn; ghim OpenTelemetry 1.38 để callback `langfuse_otel` chạy (mục 9) |
| Giới hạn RAM gợi ý clickhouse 3 GiB, langfuse-web 3 GiB | 1,5 GiB / 1,5 GiB, worker 1 GiB | vừa máy 7,4 GiB; số đo thật ở mục 3 |
| Sandbox gVisor `runsc` | `runc` + đủ cờ cứng hóa | gVisor không có trên Docker Desktop/WSL2 (TROUBLESHOOTING) |
| Tạo dự án Langfuse trên UI | `LANGFUSE_INIT_*` với cặp khóa `pk-lf/sk-lf` sinh trước | máy trống không cần thao tác tay |

## 2. Môi trường chạy thật

Windows 11 Pro, x86_64, Docker Desktop 29.9.3 (backend WSL2, kernel `6.18.58.1-microsoft-standard-WSL2`), Compose v5.7.0, 16 CPU, **7,4 GiB RAM** cấp cho Docker (dưới mức 12 GiB khuyến nghị), Python 3.12 trên host. Runtime sandbox: **runc** cứng hóa (`GET /sandbox/probe` trả `{"runtime": "runc"}`): không mạng, rootfs chỉ đọc, `cap_drop=ALL`, `no-new-privileges`, user 65534, giới hạn pids/RAM/CPU, tmpfs `/tmp` noexec, timeout.

## 3. Bảng service

`docker stats --no-stream` lúc 2026-12-16 ~15:01 UTC, ngay sau `make up` (profile light), mọi container `healthy`, hệ nhàn rỗi:

| Container | RAM đo | `mem_limit` | | Container | RAM đo | `mem_limit` |
|---|---|---|---|---|---|---|
| postgres | 208 MiB | 1 GiB | | litellm | 479 MiB | 1 GiB (*) |
| kafka | 349 MiB | 1,17 GiB | | vllm-embedding (ONNX) | 226 MiB | 1,47 GiB |
| connect | 439 MiB | 1,27 GiB | | mcp-data | 57 MiB | 384 MiB |
| minio (RustFS) | 134 MiB | 800 MiB | | mcp-knowledge | 53 MiB | 384 MiB |
| qdrant | 71 MiB | 1 GiB | | mcp-actions | 57 MiB | 384 MiB |
| pipeline | 138 MiB | 2 GiB | | agent-api | 123 MiB | 512 MiB |
| airflow | 420 MiB | 1,76 GiB | | research-agent | 110 MiB | 512 MiB |
| airflow-scheduler | 494 MiB | 1,76 GiB | | sandbox-runner | 54 MiB | 384 MiB |
| prometheus | 97 MiB | 512 MiB | | clickhouse | 769 MiB | 1,5 GiB |
| grafana | 163 MiB | 512 MiB | | langfuse-web | 877 MiB | 1,5 GiB |
| redis | 14 MiB | 256 MiB | | langfuse-worker | 375 MiB | 1 GiB |

**Tổng ~6,0 GiB / 7,4 GiB.** (*) lúc đo LiteLLM còn giới hạn 1 GiB; sau đó bị OOM khi khởi động lại nên đã trả về 2 GiB (mục 9). 4 job (`seed-data`, `minio-init`, `register-cdc`, `init-agent-db`) thoát mã 0. `python scripts/check_compose.py`: mọi service có `mem_limit`, mọi cổng bind `127.0.0.1` trong 28101–28116, mọi service chạy lâu có healthcheck.

`make up` lần hai trên hệ đang chạy: 4 key báo "key đã có, cập nhật quyền và ngân sách", không sinh key mới; chỉ container có cấu hình thay đổi bị tạo lại (log `.work/up3.log`, `.work/up4.log` trên máy chạy).

## 4. Kết quả kiểm thử

**`make test` chưa chạy**: `.llm.env` chưa có `LLM_API_KEY`. Bộ chạy (`tests/acceptance/run.py`) đã có đủ 10 case, mỗi case assert trên ba nguồn, chọn khách/số tiền/lý do/n,m ngẫu nhiên theo seed ghi vào evidence; cuối lần chạy kiểm trace Langfuse theo `sessionId` và log agent-api không lộ khóa. Kết quả 3 lần chạy sẽ ghi ở đây (số case đạt, thời gian, run ID).

| Lần | run_id | seed | Đạt | Thời gian |
|---|---|---|---|---|
| 1 | chưa chạy | | | |
| 2 | chưa chạy | | | |
| 3 | chưa chạy | | | |

Đã chạy (không cần key):
- `make verify` (2026-12-16, không có key LLM): **CP1–CP7 đều đạt** phần không cần key (bước cần key ghi SKIPPED). Lần chạy đầu CP1/CP6 rớt vì LiteLLM `/metrics/` 401 và CP4 rớt vì lệch đồng hồ JWT của script; đã sửa (mục 9) và chạy lại đạt. File: `evidence/cp*-<UTC>.txt` (giữ cả lần rớt).
- Unit test: `tests/` 29 test: 23 đạt, 4 bỏ qua (thiếu phụ thuộc tùy chọn), 2 lỗi có sẵn từ trước do host thiếu `huggingface_hub` (không liên quan thay đổi); `agent_stack/tests` 8/8 (chạy trong image agent); `services/mcp` và `services/pipeline` có bộ test riêng (Phụ lục A, `services/mcp/tests`).

## 5. Bằng chứng dữ liệu

`make verify` (CP2, CP3) trên hệ thật, khách để thử chọn bằng SQL lúc chạy, khách tạm được tạo rồi xóa:

| Bài kiểm | Kết quả |
|---|---|
| Connector `vin-cdc` RUNNING; 3 topic `vin.*`; snapshot `op=r` = số dòng nguồn (200/2000/300) | đạt |
| Sửa `crm.accounts` -> sự kiện trong topic sau 6,9 s; xóa khách có đơn -> `op=d` ở accounts và orders | đạt |
| Sửa nguồn -> `gold_version` 10 -> 11 sau 35 s, `/facts` đổi | đạt |
| Vượt trần sme -> `contract_check` failed (422, `try_number=1`, không retry), `silver_to_gold` upstream_failed, Gold giữ version 11, có 3 file quarantine; sửa lại -> Gold 12 | đạt |
| Thêm khách -> có trong Gold; xóa khách có đơn -> mất khỏi Gold và `serving`, contract không fail oan | đạt |
| Chạy bronze 2 lần -> 2560 -> 2560 dòng; chạy gold lại -> không tạo version mới | đạt |
| Qdrant `docs` 384 chiều, 44/44 tài liệu (embed qua LiteLLM `embed`); "Ai được phê duyệt hạn mức tín dụng?" -> DOC-CREDIT-03 đứng đầu; viewer không thấy tài liệu `min_role=analyst` | đạt |

Lineage OpenLineage START/COMPLETE/FAIL mỗi bước trong `lineage/YYYYMMDD/` (đọc qua `get_lineage`). Chi tiết và các lần chạy trước: Phụ lục A.

## 6. An toàn

Ma trận quyền đã kiểm (CP4, không cần key): 3 MCP server trả 401 khi thiếu JWT; `tools/list` đủ 8 công cụ; viewer gọi `read_erp` bị **403 ở cả backend** (`/tools/call`) **và MCP trực tiếp**; tool lạ -> 404; `create_credit_request` gọi 2 lần cùng `idempotency_key` -> 1 dòng; `/tools/call` không cho tạo yêu cầu (409, phải qua `/chat` + `/chat/resume`). Sau thay đổi ở nhánh này, `/tools/call` ánh xạ lỗi MCP: từ chối -> 403, không có tool -> 404, lỗi nghiệp vụ -> 422, mất kết nối -> 502 (trước đó trả 200 kèm chuỗi lỗi).

Prompt injection (case 10) và duyệt người (case 4, viewer duyệt -> 403): **chưa chạy** qua `/chat` (thiếu key). Tài liệu độc được bộ test tìm theo nội dung trong `data/documents/documents.json`, không ghi cứng mã.

Sandbox (CP5, đạt): `sum(range(1,101))` -> 5050; gọi `urllib` ra mạng -> lỗi thật (container không có mạng).

Bí mật (CP7, đạt): không có `.env`/`.llm.env` trong git; không file nào trong git chứa giá trị bí mật của `.env`; log 5000 dòng cuối của mọi container không chứa giá trị bí mật. `mcp-knowledge` không còn nhận master key.

Rủi ro còn lại:
- **mcp-actions không xác minh chứng nhận duyệt** (`X-Approval-Token`, ký bằng `APPROVAL_SECRET`): việc chặn ghi khi chưa duyệt chỉ nằm ở agent-api. Một client có JWT analyst gọi thẳng mcp-actions (cổng 28114, chỉ bind 127.0.0.1) vẫn ghi được.
- runc thay vì gVisor: cách ly yếu hơn; sandbox-runner giữ Docker socket.
- Prometheus đọc token từ file `0644` trong `.secrets/prometheus/` (gitignored) để uid 65534 đọc được.

## 7. Quan sát

Prometheus 10 target, 2 recording rule (`day28:availability_1h`, `day28:latency_p95_5m`) và 5 alert (`AgentAvailabilityLow`, `AgentLatencyP95High`, `PipelineStalled` theo nhịp tim bronze, `PipelineErrors`, `ScrapeDown`). Alert có ngưỡng lưu lượng tối thiểu để không báo sai khi nhàn rỗi. Grafana provisioning 1 dashboard **14 panel** (đạt CP6). Langfuse health 200, khóa dự án khởi tạo sẵn dùng được (đạt).

Lần chạy CP6 đầu: 9/10 target up, `ScrapeDown` bắn cho `litellm` vì LiteLLM 1.111 mặc định bắt xác thực `/metrics/` -> đã tắt bằng `require_auth_for_metrics_endpoint: false` (mục 9). Chạy lại: **10/10 up, không alert bắn khi nhàn rỗi**; `verify.py cp6 --chaos`: tắt pipeline -> `ScrapeDown` firing, bật lại -> inactive.

Chưa chạy: trace `agent-chat` có span tool và trace LiteLLM (cần key), panel có dữ liệu sau `make test`. Ảnh Grafana và trace Langfuse: **chưa chụp** (checklist ở cuối báo cáo).

## 8. Chi phí LLM

Embedding cục bộ, giá 0 (spend key pipeline 0,0 USD sau CP1). Chat: chưa chạy `make test` nên chưa có chi phí trong đợt này; ngân sách trần theo virtual key: agent-api 1,00 USD, research-agent 0,50 USD. Chi phí phần mô hình đã chạy trước đó: Phụ lục B. Tổng thật sẽ lấy từ `GET /key/info` (trường `spend`) sau 3 lần `make test`.

## 9. Lỗi thật đã gặp và cách sửa

Gặp khi tích hợp `make up` (nhánh này):
1. **`docker compose up --wait` báo lỗi khi job một lần thoát mã 0** (`container vin-day28-minio-init-1 exited (0)`, mã 1). Nguyên nhân: Compose v5 coi container đã thoát là không đạt `--wait`. Sửa: `up -d` rồi tự chờ trong `stack.py` (service chạy lâu `healthy`, job thoát 0).
2. **ClickHouse luôn `unhealthy` dù đang chạy.** Nguyên nhân: busybox `wget localhost` thử `::1` trước, còn ClickHouse không nghe IPv6 (`Listen [::]:8123 failed`). Sửa: healthcheck gọi `127.0.0.1`.
3. **langfuse-worker `unhealthy`** (`Connection refused` ở 127.0.0.1:3030). Nguyên nhân: server Node chỉ bind IP container theo `HOSTNAME`. Sửa: `HOSTNAME=0.0.0.0` cho cả web và worker.
4. **LiteLLM bị kill (exit 137) mỗi ~37 s sau khi restart.** Nguyên nhân: OOM theo cgroup (`dmesg`: `Memory cgroup out of memory: Killed process (litellm) anon-rss:939212kB`), override light đặt `mem_limit: 1g` trong khi lúc khởi động cần ~940 MiB. Sửa: giữ 2 GiB của file gốc.
5. **LiteLLM `/metrics/` trả 401** nên Prometheus chỉ 9/10 target up và `ScrapeDown` bắn khi nhàn rỗi. Nguyên nhân: LiteLLM 1.111 đặt mặc định `require_auth_for_metrics_endpoint = True`. Sửa: `false` trong config (metric không chứa bí mật, cổng chỉ bind 127.0.0.1).
6. **Callback `langfuse_otel` ném `ImportError: cannot import name 'ConsoleLogExporter'`** trên mỗi request. Nguyên nhân: image gateway tự build kéo `opentelemetry-sdk 1.46.1`, bản >=1.39 đã đổi tên lớp này. Sửa: ghim OpenTelemetry 1.38.0 trong `services/gateway/Dockerfile`.
7. **Script tự kiểm nhận 401 lúc có lúc không từ MCP.** Nguyên nhân: JWT ký trên host Windows có `iat` = giây hiện tại, đồng hồ VM Docker chậm hơn một chút nên PyJWT coi `iat` ở tương lai. Sửa: script lùi `iat` 60 s (token do agent-api ký không bị vì cùng đồng hồ với MCP).
8. **Bật Langfuse làm mất `/mcp`**: có 3 config LiteLLM chồng nhau, bản có `langfuse_otel` không có `mcp_servers`. Sửa: gộp thành một `config/litellm/config.yaml`.
9. **Cấp virtual key hai cách mâu thuẫn**: `models.py keys` ghi `.secrets/*.env` nhưng compose đọc `.env`; script PowerShell cấp quyền MCP riêng (thiếu thì `/mcp` trả 403). Sửa: giá trị key sinh sẵn trong `.env`, `models.py keys` đăng ký đúng giá trị đó kèm quyền MCP, chạy lại chỉ cập nhật.

Gặp trước đó (chi tiết nguyên nhân/cách sửa ở Phụ lục A mục 9 và Phụ lục B mục 9): image MinIO không còn; deltalake từ chối ghi bảng 0 dòng; snapshot Debezium rỗng khi đăng ký trước khi nạp seed; CRLF làm hỏng script `.sh`; override light đổi image Postgres làm scheduler chết khi ghép.

## 10. Hạn chế chưa làm / chưa kiểm chứng

- **Chưa chạy** `make test` (3 lần), các bước CP1/CP4/CP5/CP6 cần key LLM, trace Langfuse; `PipelineStalled` chưa thử (cần dừng Airflow 15 phút): cần `LLM_API_KEY` trong `.llm.env`.
- **Chưa thử máy trống** (`make clean && make up` hai lần, bản clone sạch theo SUBMISSION.md): sẽ chạy sau khi có key.
- Profile vLLM (mặc định của đặc tả) chỉ kiểm cấu hình, chưa chạy trên máy 7,4 GiB; image `ghcr.io/berriai/litellm` của profile này chưa kiểm callback `langfuse_otel`.
- Sửa file được mount (config LiteLLM, Prometheus) không làm `make up` tạo lại container: cần `docker compose restart <service>`.
- mcp-actions chưa xác minh chứng nhận duyệt (mục 6).
- Ảnh Grafana và trace Langfuse chưa chụp; họ tên/MSSV thành viên chưa đủ (TEAM.md).
- Các hạn chế riêng phần Dữ liệu/Mô hình: Phụ lục A mục 10, Phụ lục B mục 10.

## 11. Đóng góp từng thành viên

Theo `git log main --format='%an' | sort | uniq -c` (số commit, không tính merge của nhánh tích hợp này) và `git log --author=... --stat`:

| Tác giả git | Commit trên main | Phần đã làm |
|---|---|---|
| hoangnguyenai | 8 | Phần 3 · Mô hình: LiteLLM, embedding vLLM/ONNX, `scripts/models.py`, kiểm runtime |
| Haiduongcable | 7 | Sơ đồ kiến trúc, đặc tả, guides (cần xác nhận thành viên hay tác giả repo mẫu) |
| Lehaibac05 | 6 (+ nhánh `integration/make-up`) | Dữ liệu (Postgres init, seed, pipeline, contract, lineage, Airflow), ghép thử, `make up/test/verify` |
| Nguyen Duc Minh / ducminhnwork | 3 + 1 | Quan sát: Prometheus, SLO, Grafana, Langfuse |
| datlt203357 | 2 | Agent API, duyệt người, sandbox, research-agent, cấu hình gateway |
| TruongVu / TruongXuan-Vu | 1 + 1 | 3 MCP server, JWT/RBAC, idempotency, test |

Họ tên và MSSV: xem [TEAM.md](../TEAM.md) (còn thiếu, nhóm bổ sung).

### Checklist ảnh cần chụp (lưu `submission/img/`, che thông tin nhạy cảm)

1. Grafana dashboard "Day28 Capstone - CP6 Quan sat" sau một lần `make test` (đủ 14 panel có dữ liệu) -> `grafana-dashboard.png`.
2. Prometheus `/targets` 10/10 up -> `prometheus-targets.png`; `/alerts` khi chạy `verify.py cp6 --chaos` (ScrapeDown firing) -> `prometheus-alert.png`.
3. Langfuse: một trace `agent-chat` có span tool, session `<user>:<thread>` -> `langfuse-agent-chat.png`; một trace của LiteLLM -> `langfuse-litellm.png`.
4. Airflow DAG đỏ ở `contract_check` khi vượt trần -> `airflow-contract-fail.png`.

---

# Phụ lục A · Phần Dữ liệu (báo cáo chi tiết 15/12/2026)

### 1. Tổng quan

_(sơ đồ kiến trúc nhóm: vùng khác điền)_

Khác biệt so với đặc tả ở phần Dữ liệu:

| Đặc tả | Nhóm làm | Lý do |
|---|---|---|
| MinIO | **RustFS 1.0.7** (S3-compatible), giữ tên service `minio`, cổng 28103/28104 | MinIO đã ngừng phát hành image cộng đồng: không còn tag nào trên Docker Hub và quay.io khi nhóm kiểm (2026-12-15). Đặc tả cho phép "image S3-compatible bất kỳ ghim phiên bản" |
| Nạp seed (không quy định) | Job một lần `seed-data`: chỉ nạp khi `crm.accounts` rỗng, seed lấy từ `DATA_SEED` | `make up` từ máy trống phải có dữ liệu; chạy lại không được nạp đè (sẽ lệch Bronze) |
| Contract (YAML kiểu ODCS) | ODCS v3: `apiVersion`, `kind: DataContract`, `schema[].properties`, `quality` kiểu `sql` với `mustBe: 0`; thêm check cột khai báo phải có trong bảng | Bộ chạy tự viết (DuckDB) đọc đúng cấu trúc ODCS, mỗi query trả về các dòng vi phạm để ghi quarantine |
| Mật khẩu Debezium | Đọc qua `EnvVarConfigProvider` (`${env:CDC_PASSWORD}`) | Mật khẩu không nằm trong cấu hình connector, topic `_connect_configs` hay log |

Định nghĩa dữ liệu dùng chung: [docs/DATA-DEFINITIONS.md](../docs/DATA-DEFINITIONS.md) (đơn xác nhận = `confirmed` + `paid`; yêu cầu mở = `submitted`).

### 2. Môi trường chạy thật

Windows 11 Pro, x86_64, Docker Desktop (16 CPU, **7,4 GiB RAM** cấp cho Docker: thấp hơn mức 12 GiB khuyến nghị). Runtime sandbox: _(vùng Agent điền)_.

### 3. Bảng service (phần Dữ liệu)

Đo bằng `docker stats --no-stream` lúc 2026-12-15 ~12:50 UTC, hệ vừa dựng lại từ volume trống với seed 29, mọi container `healthy`.

| Container | RAM đo | `mem_limit` |
|---|---|---|
| postgres | 94 MiB | 512 MiB |
| kafka | 400 MiB | 1,2 GiB |
| connect (Debezium) | 693 MiB | 1,3 GiB |
| minio (RustFS) | 55 MiB | 800 MiB |
| qdrant | 105 MiB | 1 GiB |
| pipeline | 170 MiB | 2 GiB |
| airflow (webserver) | 961 MiB | 1,8 GiB |
| airflow-scheduler | 700 MiB | 1,8 GiB |
| **Tổng vùng 5** | **~3,2 GiB** | |

Job một lần `seed-data` (256 MiB), `minio-init`, `register-cdc` (128 MiB) thoát mã 0. RAM khi ghép 16 container chạy lâu của nhóm: mục 12.

### 4. Kết quả kiểm thử

_(3 lần `make test`: vùng 6 điền)_

### 5. Bằng chứng dữ liệu

Chạy bằng `python scripts/verify_data.py <cp1|cp2|cp3|docs>` trên hệ thật (Airflow lập lịch mỗi phút), không hardcode ID: khách để thử chọn bằng SQL lúc chạy, khách tạm được tạo rồi xóa. Kết quả đầy đủ trong `evidence/`.

| Bài kiểm | Kết quả | File |
|---|---|---|
| Seed xác định: 2 lần seed 28 giống từng byte (sha256 `ccad9f15…`), seed 29 khác | đạt | cp2-seed.txt |
| Phân quyền Postgres: 11 kiểm tra (agent_app chỉ INSERT yêu cầu, cdc chỉ đọc, ingest chỉ ghi serving...) | đạt | cp1-postgres.txt |
| Kho S3 có 3 bucket; Qdrant 401 khi thiếu api-key, 200 khi có | đạt | cp1-core.txt |
| Connector RUNNING; snapshot `op=r` đúng bằng số dòng nguồn (200/2000/300); sửa nguồn -> sự kiện sau ~5 s; xóa khách có đơn -> `op=d` ở cả 2 topic | đạt | cp2-cdc.txt |
| Sửa nguồn -> `gold_version` tăng, `/facts` đổi sau ~45–60 s | đạt | cp3-lakehouse.txt |
| Vượt trần sme -> `contract_check` failed, `silver_to_gold`/`publish` upstream_failed, Gold giữ nguyên, có quarantine; sửa lại -> công bố lại | đạt | cp3-lakehouse.txt |
| Thêm khách mới -> có trong Gold; xóa khách có đơn -> mất khỏi Gold và `serving`, contract không fail oan | đạt | cp3-lakehouse.txt |
| Chạy bronze 2 lần -> số dòng không đổi; chạy gold lại -> không tạo version mới | đạt | cp3-lakehouse.txt |
| Qdrant `docs` 384 chiều đủ 44 tài liệu, embed **qua LiteLLM alias `embed`** (key riêng của pipeline, backend ONNX của vùng 3); "Ai được phê duyệt hạn mức tín dụng?" -> DOC-CREDIT-03, DOC-CREDIT-01 đứng đầu; viewer không thấy tài liệu `min_role=analyst` | đạt | cp3-docs.txt |
| `contract_check` 422 không retry (`try_number=1`) trên Airflow thật | đạt | cp3-lakehouse.txt |
| `up` lần hai trên hệ đang chạy: service chạy lâu không restart, dữ liệu và `gold_version` giữ nguyên, cp1–cp3 chạy lại đạt | đạt | cp1-up-twice.txt |
| Khôi phục OffsetReset: `app.cli reset-bronze` trên RustFS, nạp lại 2536 dòng từ offset 0, Gold chỉ đổi do sự kiện nguồn thật | đạt | cp3-reset-bronze.txt |

Lineage: mỗi bước ghi OpenLineage START/COMPLETE/FAIL kèm `rowCount` vào `lineage/YYYYMMDD/`, xem qua `GET /lineage/events`. Unit test pipeline: 13/13 đạt (`services/pipeline/tests`). Sự thật độc lập cho bộ test chấp nhận: `docker compose exec pipeline python -m app.cli sql "<SQL trên Silver>"`.

### 6. An toàn

Phần Dữ liệu: role Postgres tối thiểu quyền (bảng ở mục 5); mật khẩu chỉ trong `.env` (gitignored), sinh bởi `scripts/init_env.py`; Debezium đọc mật khẩu từ biến môi trường. _(phần còn lại: vùng khác điền)_

### 7. Quan sát

Pipeline xuất `day28_pipeline_steps_total{step,outcome}`, `day28_pipeline_gold_version`, `day28_pipeline_published_seconds`, `day28_pipeline_cdc_delay_seconds`, thêm `day28_pipeline_bronze_heartbeat_seconds` (bronze chạy ok kể cả khi không có sự kiện mới, dùng cho `PipelineStalled` để không báo sai lúc nhàn rỗi). Gauge được khôi phục từ manifest khi restart. _(SLO, alert, panel: vùng 6 điền)_

### 8. Chi phí LLM

Phần Dữ liệu không gọi LLM chat; embedding chạy cục bộ (chi phí 0). _(tổng: vùng 2 điền)_

### 9. Lỗi thật đã gặp (phần Dữ liệu)

1. **Image MinIO không còn tồn tại** (`manifest not found` cho mọi tag trên Docker Hub và quay.io). Nguyên nhân: MinIO ngừng phát hành image. Sửa: RustFS 1.0.7; tạo bucket bằng `curl --aws-sigv4` có sẵn trong image, không cần `mc`.
2. **deltalake 0.22 từ chối ghi bảng 0 dòng** (`No data source supplied to write command`), lộ ra khi `credit_requests` rỗng. Sửa: bảng rỗng tạo bằng `DeltaTable.create`.
3. **Compose báo "depends on undefined service"** khi chỉ bật `--profile data`: service profile `data` phụ thuộc service profile `core`. Sửa: service lõi thuộc cả hai profile.
4. **Nạp seed bằng `<` lỗi trên PowerShell** ("The '<' operator is reserved"), còn pipe qua PowerShell 5.1 làm hỏng tiếng Việt. Sửa: `docker compose cp` + `psql -f`, sau đó thay hẳn bằng job `seed-data`.
5. **Snapshot Debezium có thể rỗng khi dựng từ máy trống** vì connector có thể đăng ký trước khi seed nạp xong (dữ liệu khi đó vào Kafka dạng `op=c`). Sửa: `register-cdc` chờ `seed-data` xong.
6. **Script tự kiểm báo sai "Gold chưa công bố" trên hệ mới**: Delta version đầu tiên là 0, bị coi là giá trị rỗng. Sửa: so với `None`.
7. **Bài "sửa lại sau vi phạm" báo Gold không tăng version**: sửa về đúng giá trị cũ thì nội dung Gold giống bản đã công bố, pipeline (đúng thiết kế) không tạo version mới. Sửa bài kiểm: sửa về một giá trị hợp lệ khác.
8. **TEI bị OOM ở 1 GiB** vì mở 16 luồng tách token theo số CPU. Sửa: `--tokenization-workers 2`, RAM 2 GiB.
9. **Script `.sh` hỏng trong container khi git đổi LF -> CRLF** (`core.autocrlf=true` trên Windows). Sửa: `.gitattributes` ép LF cho `*.sh`, `*.sql`.
10. **Lớp `compose.models.light.yaml` đổi image Postgres** (`pgvector:pg16` -> `0.8.7-pg16`) nên khi ghép, Postgres bị tạo lại; `airflow-scheduler` không có `restart` nên chết hẳn (`the database system is shutting down`), LiteLLM giữ kết nối hỏng (Prisma `P2028`). Sửa: vùng 5 ghim cùng bản `0.8.7-pg16`, service chạy lâu có `restart: unless-stopped`.

### 10. Hạn chế chưa làm / chưa kiểm chứng (phần Dữ liệu)

- Embedding đã kiểm qua LiteLLM với backend ONNX nhẹ; chưa kiểm với profile vLLM gốc (máy không đủ RAM). Đổi backend phải index lại Qdrant (runbook trong DATA-DEFINITIONS).
- **Mô hình `paraphrase-multilingual-MiniLM-L12-v2` chỉ huấn luyện tới 128 token** (TEI báo `Maximum number of tokens per request: 128`). Khi kiểm bằng TEI phải bật `--auto-truncate`, nên phần tài liệu sau 128 token không vào vector. vLLM `--max-model-len 512` nhận đầu vào dài hơn nhưng chất lượng sau 128 token chưa kiểm.
- Pipeline giả định mỗi topic 1 partition (báo lỗi rõ nếu khác).
- `AWS_S3_ALLOW_UNSAFE_RENAME=true`: chỉ an toàn vì mỗi bảng Delta có đúng một writer.
- Pipeline dùng tài khoản gốc của kho S3, chưa tạo user S3 riêng.
- Docker chỉ có 7,4 GiB RAM: 16 container chạy lâu (chưa có cụm quan sát) đã dùng 5,3 GiB, nên khó chạy đủ 22 container trên máy này.


---

# Phụ lục B · Phần 3 · Mô hình (báo cáo nghiệm thu 15/12/2026)


Người thực hiện: **hoangnguyenai**, email Git **hoangnguyenlam.work@gmail.com**. Ngày nghiệm thu: **15/12/2026**. Họ tên đầy đủ/MSSV chưa được cung cấp, giữ trường này để nhóm bổ sung. Phạm vi: ô **3 · Mô hình** trong sơ đồ phân công.

**Kết quả:** stack CPU nhẹ đã chạy thật, ba container healthy; **22/22 kiểm thử offline**, **12/12 kiểm tra API qua LiteLLM trong hai lượt**, **7/7 kiểm tra runtime**, batch embedding 16 văn bản và khởi động idempotent đều đạt. Báo cáo này nghiệm thu phần mô hình, không thay báo cáo toàn hệ thống 22 container.

### 1. Tổng quan và khác biệt kiến trúc

Đã triển khai API chat qua LiteLLM alias `llm` đến OpenRouter/model `openai/gpt-4o-mini`; alias `embed` đến MiniLM đa ngôn ngữ cục bộ, vector **384 chiều**. Agent/Research và Pipeline/MCP Knowledge dùng virtual key riêng. Sơ đồ, hợp đồng API và hướng dẫn ghép stack ở [docs/MODELS.md](../docs/MODELS.md).

Máy chỉ có khoảng 3,69 GiB RAM trong Docker. Người dùng chọn phương án embedding nhẹ được SERVICES.md cho phép: **ONNX Runtime CPU + MiniLM INT8**, giữ endpoint OpenAI `/v1/embeddings`, alias và số chiều. Cấu hình vLLM gốc vẫn được giữ, nhưng chưa chạy trên máy này. ONNX quantization có thể cho vector khác float32; phải dùng cùng backend/revision cho tài liệu và truy vấn, re-index Qdrant khi đổi backend.

Image LiteLLM nhẹ tự build từ **gói PyPI chính thức phiên bản 1.111.0**, kèm Prisma **0.11.0**, libatomic/OpenSSL và client đã generate trong build. Điều này tránh lượt kéo image đầy đủ quá chậm. Postgres phát triển ghim `pgvector/pgvector:0.8.7-pg16`. Khi ghép stack nhóm, bỏ compose phát triển và dùng DB `litellm`/role riêng của Platform.

### 2. Môi trường chạy thật

Windows amd64; Python 3.12 trên host; Docker Desktop **4.99.0**, Engine **29.9.3**, Linux x86_64, **8 CPU**, **3.963.269.120 bytes RAM** được Docker báo. Không cần GPU. Venv của tiện ích là `.venv-models`.

Phiên bản runtime lấy trực tiếp từ container: LiteLLM/proxy **1.111.0**, Prisma **0.11.0**; embedding ONNX Runtime **1.22.0**, NumPy **2.2.6**, tokenizers **0.21.1**. Các package còn lại và image ID được lưu ở [trạng thái cuối](../evidence/models-final-state.json). Sandbox/gVisor thuộc phần Agent, chưa được kiểm chứng trong phần này.

### 3. Service và RAM đo thật

Snapshot lúc **2026-12-15T13:32:19.955695+00:00** bằng `docker stats --no-stream`:

| Service | Trạng thái | RAM thực đo | Giới hạn cấu hình | Cổng host |
|---|---|---|---|---|
| postgres | healthy | 79,01 MiB | 512 MiB | không publish |
| vllm-embedding (backend thực tế ONNX CPU) | healthy | 436,7 MiB | 1500 MiB | không publish |
| litellm | healthy | 803,8 MiB | 1 GiB | 127.0.0.1:28108 |

Tổng snapshot khoảng **1,29 GiB**, không phải peak/load benchmark. Cả ba không có cờ OOMKilled tại thời điểm kiểm tra. Một snapshot trước đó khoảng 1,17 GiB được lưu trong [runtime evidence](../evidence/models-runtime-live-20261215T132710348933Z.json); không lấy mem_limit hay số tham khảo của đề làm RAM đo.

### 4. Kiểm thử và bằng chứng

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

### 5. Bằng chứng model và dữ liệu

Model: `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`, revision **e8f8c211226b894fcb81acc59f3b34ba3efd5f42**. ONNX INT8 artifact `onnx/model_quint8_avx2.onnx`: **118.453.870 bytes**, SHA256 **98a01d88b7de996cdea58c32ca71208c09968d143798814b2ea09d3439dc334f**.

Tải đủ config/tokenizer/pooling/weights bằng curl IPv4, các đoạn 1 MiB song song, kiểm đúng Content-Range/độ dài rồi đối chiếu hash nguồn Hugging Face chính thức. Các file Git nhỏ kiểm Git blob SHA1; artifact LFS kiểm SHA256. Manifest hoàn thành trong `models/minilm-onnx/model-lock.json`; bản public chứa revision/hash nằm trong runtime evidence. Weights/cache không commit.

Model mount chỉ đọc, runtime không tải từ Internet. Pipeline và MCP Knowledge phải gọi cùng `embed`; Qdrant `docs` dùng 384/cosine. CDC, Gold, replay/delete, data contract và lineage thuộc thành viên Data; chưa có bằng chứng cho các phần đó trong báo cáo này.

### 6. An toàn và phân quyền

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

### 7. Quan sát

Prometheus callback đã bật; endpoint **`/metrics/`** trả metric `litellm_*` trong hai lượt live. Spend của các key được đọc qua endpoint metadata của chính key, không đưa key vào query string hoặc evidence.

Đã cung cấp `compose.models.observability.yaml` và config `langfuse_otel`, SDK Langfuse có trong image nhẹ. Chưa có project/service Langfuse của nhóm nên chưa nghiệm thu trace, traceparent, Grafana hay SLO. Nhóm Quan sát cần ghép project keys và xác minh trace thực tế; không sử dụng callback YAML làm bằng chứng trace đã đến nơi.

### 8. Chi phí LLM

Tại snapshot cuối, tổng **spend LiteLLM đã ghi = 0.00019650 USD**: Agent **0,00017820 USD**, Research **0,00001830 USD**, Pipeline/Knowledge **0 USD**. Giá embedding được khai báo 0, phù hợp inference cục bộ; vẫn dùng CPU/RAM/điện.

Các probe trực tiếp provider từ lượt trước có usage được lưu tổng **0,00008160 USD**. Tổng hai nguồn ghi nhận là **0,00027810 USD**. Có request chẩn đoán cũ không lưu usage; đây không phải tổng phí tuyệt đối của tài khoản/nhóm hay toàn quá trình. Phí nạp tài khoản không suy ra từ token spend. Khi tích hợp cần đối chiếu thêm dashboard provider và các lần chạy của nhóm.

### 9. Lỗi thực tế và nguyên nhân/cách sửa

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

### 10. Giới hạn và bàn giao

Phần 3 CPU nhẹ đã nghiệm thu trên máy hiện tại. Chưa kiểm tải lớn, soak test dài hạn, máy ARM64 hoặc profile vLLM gốc. Chưa benchmark truy hồi trên 40+ tài liệu của nhóm; smoke test dùng đoạn thử. Langfuse/Agent/MCP/CDC/Gold và bộ chấp nhận toàn nhóm cần thành viên phụ trách tích hợp.

Thư mục `models/` nặng và các env/key không nằm trong Git: máy clone cần tải model rồi điền key của chính mình. Hướng dẫn khởi động từ máy trống trong 10 bước và hợp đồng bàn giao nằm ở docs/MODELS.md. Stack đang chạy tại `http://127.0.0.1:28108`; `stop` giữ volume/budget để chạy lại.

### 11. Đóng góp

Tài khoản **hoangnguyenai** phụ trách phần 3 một mình theo phân công: cấu hình LiteLLM/vLLM gốc và ONNX CPU nhẹ, image gateway, tải model/checksum/resume, virtual key/budget, kiểm thử offline/live/runtime/restart/idempotence/batch, tài liệu tích hợp và báo cáo này. Commit dùng message tiếng Anh trên nhánh `codex/models-section-3`. Không khai nhận PR/review hay đóng góp người khác khi chưa có dữ liệu.
