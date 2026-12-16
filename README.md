# Capstone Day 28 · Trợ lý dữ liệu nội bộ

Trợ lý trả lời bằng tiếng Việt về khách hàng, đơn hàng, hạn mức tín dụng và chính sách nội bộ; được đề xuất **nâng hạn mức** nhưng chỉ ghi vào ERP sau khi người có quyền duyệt. Toàn bộ chạy bằng Docker Compose (project `vin-day28`): **22 container chạy lâu + 4 job chạy một lần**.

![Tổng quan kiến trúc](assets/diagrams/overview.png)

```
Postgres(CRM,ERP) --Debezium--> Kafka --> Bronze -> Silver -> [contract] -> Gold -> publish   (Delta trên MinIO/RustFS, Airflow điều phối)
Tài liệu chính sách --> embed (LiteLLM -> embedding 384 chiều) --> Qdrant (lọc theo vai trò trong truy vấn)
agent-api (FastAPI + LangChain/LangGraph, nhớ hội thoại trong Postgres, duyệt người trước khi ghi)
   -> LiteLLM (alias llm, embed; virtual key có ngân sách) -> /mcp -> mcp-data / mcp-knowledge / mcp-actions
   -> sandbox-runner (Python không mạng) ; research-agent (A2A)
Prometheus + Grafana (SLO) ; Langfuse (+ClickHouse, Redis) trace
```

## Chạy từ máy trống

Yêu cầu: Docker Desktop/Engine có Compose v2, Python 3.10+ trên máy host, `make`, Git. RAM cấp cho Docker: **>= 12 GiB** với embedding vLLM; máy ít RAM (~8 GiB) dùng `EMBED_PROFILE=light` (embedding ONNX, cùng mô hình MiniLM 384 chiều, cùng alias `embed`).

```bash
git clone <repo> && cd <repo>
cp .llm.env.example .llm.env              # điền LLM_MODEL và LLM_API_KEY của bạn (chỉ LiteLLM đọc)
pip install -r requirements-models.txt    # cho bước tải mô hình embedding (một lần)
make up                                   # hoặc: EMBED_PROFILE=light make up
make test                                 # 10 case chấp nhận, ghi evidence/make-test-<UTC>.json
make verify                               # tự kiểm CP1-CP7, ghi evidence/cpN-*.txt
```

`make up` tự làm hết: sinh `.env` với mọi bí mật ngẫu nhiên (`scripts/init_env.py`, không ghi đè giá trị đã có), tải mô hình nếu thiếu, khởi động hạ tầng + LiteLLM, cấp virtual key cho từng service (idempotent), rồi khởi động toàn bộ và chờ mọi service healthy. Chạy lại trên hệ đang chạy không tạo thêm key hay container. Không cần thao tác UI nào (dự án và khóa Langfuse được tạo sẵn).

| Lệnh | Việc |
|---|---|
| `make up` | khởi động theo thứ tự phụ thuộc, chờ healthy |
| `make test` | bộ chấp nhận 10 case (cần key LLM) |
| `make verify` | tự kiểm CP1-CP7 (`python scripts/verify.py cp6 --chaos` để thử alert) |
| `make status` | trạng thái + RAM từng container |
| `make stop` / `make clean` | dừng (giữ volume) / xóa container và volume (hỏi xác nhận) |
| `make check` | kiểm mem_limit, cổng 127.0.0.1, healthcheck trên cấu hình gộp |
| `make models` | tải mô hình embedding vào `./models` (một lần) |

Danh sách file compose và profile nằm ở một chỗ: `scripts/stack.py`. Xem trực tiếp: `python scripts/stack.py config`.

## Cổng (chỉ bind 127.0.0.1)

| Cổng | Service | URL | Xác thực |
|---|---|---|---|
| 28101 | agent-api | http://127.0.0.1:28101 | JWT (`POST /auth/login`, user `analyst`/`viewer`, mật khẩu trong `.env`) |
| 28102 | Airflow | http://127.0.0.1:28102 | `admin` / `AIRFLOW_ADMIN_PASSWORD` |
| 28103 / 28104 | Kho S3 (RustFS) API / console | http://127.0.0.1:28104 | `lakeadmin` / `MINIO_ROOT_PASSWORD` |
| 28105 | Grafana | http://127.0.0.1:28105 | `admin` / `GRAFANA_ADMIN_PASSWORD` |
| 28106 | Prometheus | http://127.0.0.1:28106 | không |
| 28107 | Qdrant | http://127.0.0.1:28107 | header `api-key` = `QDRANT_API_KEY` |
| 28108 | LiteLLM | http://127.0.0.1:28108 | virtual key / `LITELLM_MASTER_KEY` |
| 28109 | Langfuse | http://127.0.0.1:28109 | `admin@day28.local` / `LANGFUSE_ADMIN_PASSWORD` |
| 28111 | research-agent (A2A) | http://127.0.0.1:28111/.well-known/agent-card.json | card công khai; tác vụ cần `A2A_TOKEN` |
| 28112 / 28113 / 28114 | mcp-data / mcp-knowledge / mcp-actions | http://127.0.0.1:28112/mcp | JWT |
| 28115 | Debezium Connect | http://127.0.0.1:28115/connectors | không |
| 28116 | pipeline | http://127.0.0.1:28116 | bearer `PIPELINE_TOKEN` (trừ `/health`, `/metrics`) |

Không publish: postgres, kafka, vllm-embedding (mạng nội bộ `models`), sandbox-runner (mạng nội bộ `sandbox`), clickhouse, redis, langfuse-worker.

## Bí mật

`.env`, `.llm.env`, `.secrets/` nằm trong `.gitignore` và không bao giờ được commit. `.env.example` chỉ liệt kê tên biến. Khóa nhà cung cấp mô hình chỉ có trong `.llm.env` và chỉ container LiteLLM đọc; mọi service khác dùng virtual key riêng có ngân sách.

## Thành viên

Xem [TEAM.md](TEAM.md) (vai trò và phần việc theo lịch sử git).

## Tài liệu

- Kiến trúc và hợp đồng: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/SERVICES.md](docs/SERVICES.md), [docs/API-SPEC.md](docs/API-SPEC.md), [docs/DATA-SPEC.md](docs/DATA-SPEC.md)
- Dữ liệu: [docs/DATA-DEFINITIONS.md](docs/DATA-DEFINITIONS.md); mô hình: [docs/MODELS.md](docs/MODELS.md); agent/gateway: [guides/AGENT-GATEWAY-SETUP.md](guides/AGENT-GATEWAY-SETUP.md); quan sát: [docs/OBSERVABILITY.md](docs/OBSERVABILITY.md)
- Chặng và tự kiểm: [guides/PHASES.md](guides/PHASES.md), [tests/ACCEPTANCE.md](tests/ACCEPTANCE.md)
- Báo cáo: [submission/REPORT.md](submission/REPORT.md); sự cố nền tảng: [TROUBLESHOOTING.md](TROUBLESHOOTING.md)
