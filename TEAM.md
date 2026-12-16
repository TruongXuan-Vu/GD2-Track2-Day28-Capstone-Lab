# TEAM

Lập từ `git log --format='%an' | sort | uniq -c` và `git log --author=... --stat` trên `main`. Họ tên/MSSV chưa có thì để `(cần bổ sung)`; một người có thể commit bằng nhiều tên tác giả (cần nhóm xác nhận để gộp).

| Họ tên | MSSV | Tên tác giả git | Vai chính | Phần đã làm (theo commit) |
|---|---|---|---|---|
| (cần bổ sung) | (cần bổ sung) | Lehaibac05 | Data + Tích hợp | Postgres init, bộ sinh seed xác định, pipeline Bronze/Silver/Gold/publish (DuckDB, Delta), contract ODCS, lineage, DAG Airflow, `scripts/init_env.py`; ghép thử toàn nhóm; `make up/test/verify` (nhánh `integration/make-up`) |
| (cần bổ sung) | (cần bổ sung) | hoangnguyenai | Phần 3 · Mô hình | LiteLLM alias `llm`/`embed`, vLLM và fallback ONNX, `scripts/models.py`, kiểm runtime, `docs/MODELS.md` |
| (cần bổ sung) | (cần bổ sung) | datlt203357 | Agent + Gateway | `agent_stack/` (agent-api, duyệt người, sandbox-runner, research-agent A2A), cấu hình LiteLLM ban đầu |
| (cần bổ sung) | (cần bổ sung) | TruongVu, TruongXuan-Vu | Gateway/Tools · MCP | 3 MCP server (JWT, RBAC, idempotency) và test trong `services/mcp/` |
| Nguyễn Đức Minh | 2A202603563 | Nguyen Duc Minh, ducminhnwork | Quan sát | Prometheus, SLO, Grafana dashboard, hạ tầng Langfuse |

Tác giả `Haiduongcable` có commit sơ đồ và tài liệu đặc tả (`assets/diagrams`, `docs/SERVICES.md`, `guides/`): (cần xác nhận) là thành viên hay tác giả repo mẫu.

Vai gợi ý của đề bài: Platform (compose, `make up`, secret), Data, Gateway/Tools, Agent, Observability, Tích hợp/Báo cáo.
