# Phần 4 · 3 MCP server (mcp-data, mcp-knowledge, mcp-actions)

Triển khai đầy đủ box "4 · MCP" theo [docs/API-SPEC.md](../../docs/API-SPEC.md),
[pseudocode/03-auth-mcp.md](../../pseudocode/03-auth-mcp.md) và
[pseudocode/02-documents-qdrant.md](../../pseudocode/02-documents-qdrant.md).

## Thành phần

| Service | Port host (127.0.0.1) | Tools | Nguồn |
|---|---|---|---|
| `mcp-data` | 28112 | `describe_dataset`, `read_crm`, `read_erp`, `query_gold`, `get_lineage` | Postgres CRM/ERP + API `pipeline` (Gold/lineage) |
| `mcp-knowledge` | 28113 | `search_documents`, `get_document` | LiteLLM alias `embed` → `vllm-embedding` → Qdrant `docs` |
| `mcp-actions` | 28114 | `create_credit_request` | Postgres `erp.credit_requests` (chỉ INSERT, idempotent) |

Mỗi server: MCP SDK (`mcp==2.3.0`), transport **streamable HTTP** tại `/mcp`
(`stateless_http=True`, `json_response=True`), `GET /health`, `GET /metrics`
(Prometheus), `mem_limit: 384m`, bind `127.0.0.1`.

## Bảo mật & phân quyền

- Mọi request trừ `/health`, `/metrics` phải có JWT HS256 (`iss="vin-day28"`,
  bắt buộc `sub`, `role`, `exp`; role ∈ `viewer|analyst|admin|research`).
- **Từng MCP server tự verify JWT** bằng `JWT_SECRET` (không tin agent-api/LiteLLM).
- Token lấy từ header `Authorization: Bearer <jwt>`; hỗ trợ thêm header LiteLLM
  chuyển tiếp: `x-mcp-<server>-authorization` (và `x-mcp-mcp-<server>-authorization`).
- Ma trận quyền (`common/rbac.py`):

| Tool | viewer | analyst | admin | research |
|---|---|---|---|---|
| `describe_dataset` | ✓ | ✓ | ✓ | ✓ |
| `read_crm` | ✓ | ✓ | ✓ | |
| `read_erp` | | ✓ | ✓ | |
| `query_gold` | ✓ | ✓ | ✓ | |
| `get_lineage` | ✓ | ✓ | ✓ | |
| `search_documents` / `get_document` | ✓ | ✓ | ✓ | ✓ |
| `create_credit_request` | | ✓ | ✓ | |

- Gọi `tools/call` không đủ quyền bị chặn ở middleware với **HTTP 403** (JSON-RPC
  error `-32003`), đồng thời tool function kiểm lại lần nữa (phòng thủ 2 lớp).
- `search_documents` lọc `min_role` **ngay trong filter Qdrant** (không lọc sau).
  `get_document` cũng kiểm `min_role`; tài liệu vượt quyền bị từ chối, không trả nội dung.
- Quyết định của nhóm về role `research`: được đọc tài liệu `min_role` ≤ `analyst`
  (`viewer` + `analyst`), không đọc tài liệu `admin` (xem `common/rbac.py`).
  Nếu nhóm muốn khác, sửa `DOC_VISIBLE_ROLES` và ghi vào báo cáo.

## Tool contracts

- `mcp-data`:
  - `describe_dataset(name?)`: mô tả dataset/cột (không trả bản ghi).
  - `read_crm(account_id?, region?, segment?, limit?)`: đọc `crm.accounts`, `limit` 1..200.
  - `read_erp(account_id?, kind=orders|credit_requests, status?, limit?)`: đọc `erp.orders` / `erp.credit_requests`.
  - `query_gold(view=account_facts|region_summary, account_id?)`: gọi pipeline
    (`GET /publication`, `GET /facts/{id}`, `GET /gold/region_summary`) bằng
    `PIPELINE_TOKEN`; kết quả luôn có `gold_version`; `account_id` bắt buộc khi
    `view="account_facts"`.
  - `get_lineage(limit?)`: gọi pipeline `GET /lineage/events?limit=`.
- `mcp-knowledge`:
  - `search_documents(query, top_k?, category?)`: embed câu hỏi qua LiteLLM
    `POST /v1/embeddings` model `embed` (kiểm 384 chiều), tìm Qdrant với filter
    `min_role` theo vai trò + `category` nếu có.
  - `get_document(doc_id)`: đọc tài liệu `DOC-<NHÓM>-<NN>` nếu đủ quyền.
- `mcp-actions`:
  - `create_credit_request(account_id, requested_vnd, reason, idempotency_key)`:
    validate (`C-<số>`, `0 < vnd <= 5.000.000.000`, `reason` ≤ 500 ký tự,
    `idempotency_key` 8–80 ký tự), kiểm tài khoản tồn tại, `id = R-<số>` suy ra
    xác định từ `idempotency_key` (SHA-256), `INSERT ... ON CONFLICT
    (idempotency_key) DO NOTHING`; gửi lại cùng key trả `created=false,
    idempotent_replay=true` và không tạo dòng mới. Dùng role DB `agent_app`
    (chỉ INSERT `erp.credit_requests`).

Lỗi nghiệp vụ (validate, thiếu quyền tài liệu, pipeline/Qdrant lỗi...) được trả
dưới dạng MCP tool error có nguyên văn thông điệp tiếng Việt để mô hình đọc.

## Biến môi trường

| Biến | Service | Ý nghĩa |
|---|---|---|
| `JWT_SECRET`, `JWT_ISSUER` | cả 3 | Ký/verify JWT (`JWT_ISSUER` mặc định `vin-day28`) |
| `PGHOST`, `PGPORT`, `PGDATABASE`, `MCP_DB_USER`, `APP_DB_PASSWORD` | data, actions | Kết nối Postgres; mặc định `postgres:5432/capstone`, user `agent_app`. Có thể dùng `MCP_DB_DSN` để ghi đè toàn bộ |
| `PIPELINE_URL`, `PIPELINE_TOKEN` | data | Base URL nội bộ của pipeline (mặc định `http://pipeline:8000`) và bearer token |
| `LITELLM_URL`, `LITELLM_API_KEY` (compose truyền `KNOWLEDGE_EMBED_API_KEY`, chỉ alias `embed`) | knowledge | Gọi alias `embed` |
| `QDRANT_URL`, `QDRANT_API_KEY`, `QDRANT_COLLECTION`, `EMBED_MODEL`, `EMBED_DIM` | knowledge | Mặc định `http://qdrant:6333`, `docs`, `embed`, `384` |

`LITELLM_API_KEY` nên là virtual key riêng của `mcp-knowledge` (chi phí embed = 0).
`JWT_SECRET` phải trùng với agent-api và research-agent.

## Chạy & tích hợp

1. Gộp fragment compose vào compose nền của nhóm (giả định có network
   `agents-net`, `core-net` và các service `postgres`, `pipeline`, `litellm`, `qdrant`):

   ```bash
   docker compose -f docker-compose.yml -f services/mcp/compose.mcp.yml up -d --build mcp-data mcp-knowledge mcp-actions
   ```

   Chỉnh `PIPELINE_URL`, `LITELLM_URL`, `QDRANT_URL` hoặc tên service nếu compose
   nền dùng hostname/cổng nội bộ khác.

2. Cấu hình LiteLLM: khai báo 3 MCP server phía sau endpoint `/mcp` của LiteLLM,
   chuyển tiếp JWT người dùng qua header `x-mcp-<server>-authorization`
   (`data` / `knowledge` / `actions`); agent-api gọi LiteLLM `/mcp` và gắn JWT
   người dùng. MCP server chấp nhận cả `Authorization` lẫn header chuyển tiếp này.

3. Thêm 3 target Prometheus `mcp-data:8000`, `mcp-knowledge:8000`,
   `mcp-actions:8000` (hoặc qua host port 28112–28114), path `/metrics`.

### Điều kiện phía các phần khác

- Postgres: schema `crm.accounts`, `erp.orders`, `erp.credit_requests` (có
  `idempotency_key UNIQUE`), role `agent_app` (SELECT CRM/ERP/serving, chỉ INSERT
  `erp.credit_requests`), dữ liệu mẫu đã nạp.
- Pipeline: các endpoint `/publication`, `/facts/{account_id}`,
  `/gold/region_summary`, `/lineage/events?limit=` và `PIPELINE_TOKEN`.
- Qdrant: collection `docs` (vector 384, cosine, payload `doc_id/title/category/
  min_role/content`) đã được pipeline `docs_embed` nạp; `vllm-embedding` + LiteLLM
  alias `embed` hoạt động.
- JWT: cùng `JWT_SECRET`/claims với agent-api; cách phát token `analyst`/`viewer`.

## Kiểm thử

```bash
cd services/mcp
python -m pip install -r requirements-dev.txt
python -m pytest -q tests
```

- Unit test: JWT (hết hạn, sai issuer/chữ ký, alg none, thiếu claim), ma trận RBAC,
  validate tham số, middleware 401/403 + metric denied, filter Qdrant theo vai trò,
  kiểm số chiều embedding, idempotency key → `R-<số>`.
- Integration test Postgres (tùy chọn): đặt `TEST_MCP_PG_DSN` trỏ tới Postgres có
  schema `crm`/`erp` rồi chạy pytest; test tạo 1 khách tạm, gọi
  `create_credit_request` 2 lần cùng key, kiểm đúng 1 dòng và dọn dữ liệu.
- Kiểm thủ công nhanh (không cần LiteLLM/Qdrant/DB):
  `GET /health` trả `{"status":"ok"}`, thiếu token `POST /mcp` → 401,
  viewer gọi `read_erp`/`create_credit_request` → 403, `tools/list` đủ tool.

## Ghi chú triển khai

- MCP server chạy `stateless_http=True, json_response=True` để dễ đi sau LiteLLM
  gateway/proxy; client MCP chuẩn (kể cả LiteLLM) vẫn gọi initialize → tools/list →
  tools/call bình thường (đã kiểm với client MCP Python 2.3.0).
- `mcp-actions` dùng `ON CONFLICT (idempotency_key)` nên cần ràng buộc UNIQUE trên
  cột này (đúng DATA-SPEC). Nếu `id` `R-<số>` bị trùng cực hiếm với key khác,
  service báo lỗi rõ ràng để dùng key khác.
- Không log token, mật khẩu hay nội dung bí mật; lỗi HTTP từ pipeline/Qdrant/LiteLLM
  chỉ trả status + đoạn thông điệp ngắn.
