# Báo cáo nhóm

> Bản nháp: hiện mới có phần của vùng 5 · Dữ liệu. Các vùng khác điền vào mục tương ứng.

## 1. Tổng quan

_(sơ đồ kiến trúc nhóm: vùng khác điền)_

Khác biệt so với đặc tả ở phần Dữ liệu:

| Đặc tả | Nhóm làm | Lý do |
|---|---|---|
| MinIO | **RustFS 1.0.7** (S3-compatible), giữ tên service `minio`, cổng 28103/28104 | MinIO đã ngừng phát hành image cộng đồng: không còn tag nào trên Docker Hub và quay.io khi nhóm kiểm (2026-12-15). Đặc tả cho phép "image S3-compatible bất kỳ ghim phiên bản" |
| Nạp seed (không quy định) | Job một lần `seed-data`: chỉ nạp khi `crm.accounts` rỗng, seed lấy từ `DATA_SEED` | `make up` từ máy trống phải có dữ liệu; chạy lại không được nạp đè (sẽ lệch Bronze) |
| Mật khẩu Debezium | Đọc qua `EnvVarConfigProvider` (`${env:CDC_PASSWORD}`) | Mật khẩu không nằm trong cấu hình connector, topic `_connect_configs` hay log |

Định nghĩa dữ liệu dùng chung: [docs/DATA-DEFINITIONS.md](../docs/DATA-DEFINITIONS.md) (đơn xác nhận = `confirmed` + `paid`; yêu cầu mở = `submitted`).

## 2. Môi trường chạy thật

Windows 11 Pro, x86_64, Docker Desktop (16 CPU, **7,4 GiB RAM** cấp cho Docker: thấp hơn mức 12 GiB khuyến nghị). Runtime sandbox: _(vùng Agent điền)_.

## 3. Bảng service (phần Dữ liệu)

Đo bằng `docker stats --no-stream` lúc 2026-12-15 ~12:50 UTC, hệ vừa dựng lại từ volume trống với seed 29, mọi container `healthy`.

| Container | RAM đo | `mem_limit` |
|---|---|---|
| postgres | 94 MiB | 1 GiB |
| kafka | 400 MiB | 1,2 GiB |
| connect (Debezium) | 693 MiB | 1,3 GiB |
| minio (RustFS) | 55 MiB | 800 MiB |
| qdrant | 105 MiB | 1 GiB |
| pipeline | 170 MiB | 2 GiB |
| airflow (webserver) | 961 MiB | 1,8 GiB |
| airflow-scheduler | 700 MiB | 1,8 GiB |
| **Tổng vùng 5** | **~3,2 GiB** | |

Job một lần `seed-data`, `minio-init`, `register-cdc` thoát mã 0.

## 4. Kết quả kiểm thử

_(3 lần `make test`: vùng 6 điền)_

## 5. Bằng chứng dữ liệu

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
| Qdrant `docs` 384 chiều đủ 44 tài liệu; "Ai được phê duyệt hạn mức tín dụng?" -> DOC-CREDIT-01, DOC-CREDIT-03 đứng đầu; viewer không thấy tài liệu `min_role=analyst` | đạt (embedding bằng TEI tạm, xem mục 10) | cp3-docs.txt |

Lineage: mỗi bước ghi OpenLineage START/COMPLETE/FAIL kèm `rowCount` vào `lineage/YYYYMMDD/`, xem qua `GET /lineage/events`. Unit test pipeline: 11/11 đạt (`services/pipeline/tests`).

## 6. An toàn

Phần Dữ liệu: role Postgres tối thiểu quyền (bảng ở mục 5); mật khẩu chỉ trong `.env` (gitignored), sinh bởi `scripts/init_env.py`; Debezium đọc mật khẩu từ biến môi trường. _(phần còn lại: vùng khác điền)_

## 7. Quan sát

Pipeline xuất `day28_pipeline_steps_total{step,outcome}`, `day28_pipeline_gold_version`, `day28_pipeline_published_seconds`, `day28_pipeline_cdc_delay_seconds`, thêm `day28_pipeline_bronze_heartbeat_seconds` (bronze chạy ok kể cả khi không có sự kiện mới, dùng cho `PipelineStalled` để không báo sai lúc nhàn rỗi). Gauge được khôi phục từ manifest khi restart. _(SLO, alert, panel: vùng 6 điền)_

## 8. Chi phí LLM

Phần Dữ liệu không gọi LLM chat; embedding chạy cục bộ (chi phí 0). _(tổng: vùng 2 điền)_

## 9. Lỗi thật đã gặp (phần Dữ liệu)

1. **Image MinIO không còn tồn tại** (`manifest not found` cho mọi tag trên Docker Hub và quay.io). Nguyên nhân: MinIO ngừng phát hành image. Sửa: RustFS 1.0.7; tạo bucket bằng `curl --aws-sigv4` có sẵn trong image, không cần `mc`.
2. **deltalake 0.22 từ chối ghi bảng 0 dòng** (`No data source supplied to write command`), lộ ra khi `credit_requests` rỗng. Sửa: bảng rỗng tạo bằng `DeltaTable.create`.
3. **Compose báo "depends on undefined service"** khi chỉ bật `--profile data`: service profile `data` phụ thuộc service profile `core`. Sửa: service lõi thuộc cả hai profile.
4. **Nạp seed bằng `<` lỗi trên PowerShell** ("The '<' operator is reserved"), còn pipe qua PowerShell 5.1 làm hỏng tiếng Việt. Sửa: `docker compose cp` + `psql -f`, sau đó thay hẳn bằng job `seed-data`.
5. **Snapshot Debezium có thể rỗng khi dựng từ máy trống** vì connector có thể đăng ký trước khi seed nạp xong (dữ liệu khi đó vào Kafka dạng `op=c`). Sửa: `register-cdc` chờ `seed-data` xong.
6. **Script tự kiểm báo sai "Gold chưa công bố" trên hệ mới**: Delta version đầu tiên là 0, bị coi là giá trị rỗng. Sửa: so với `None`.
7. **Bài "sửa lại sau vi phạm" báo Gold không tăng version**: sửa về đúng giá trị cũ thì nội dung Gold giống bản đã công bố, pipeline (đúng thiết kế) không tạo version mới. Sửa bài kiểm: sửa về một giá trị hợp lệ khác.
8. **TEI bị OOM ở 1 GiB** vì mở 16 luồng tách token theo số CPU. Sửa: `--tokenization-workers 2`, RAM 2 GiB.
9. **Script `.sh` hỏng trong container khi git đổi LF -> CRLF** (`core.autocrlf=true` trên Windows). Sửa: `.gitattributes` ép LF cho `*.sh`, `*.sql`.

## 10. Hạn chế chưa làm / chưa kiểm chứng (phần Dữ liệu)

- **Embedding mới kiểm bằng TEI tạm thời** (`text-embeddings-inference:cpu-1.8`, chạy ngoài compose), chưa qua LiteLLM alias `embed` và `vllm-embedding` của vùng 2/3. Cần chạy lại `verify_data.py docs` khi có.
- **Mô hình `paraphrase-multilingual-MiniLM-L12-v2` chỉ huấn luyện tới 128 token** (TEI báo `Maximum number of tokens per request: 128`). Khi kiểm bằng TEI phải bật `--auto-truncate`, nên phần tài liệu sau 128 token không vào vector. vLLM `--max-model-len 512` nhận đầu vào dài hơn nhưng chất lượng sau 128 token chưa kiểm.
- Pipeline giả định mỗi topic 1 partition (báo lỗi rõ nếu khác).
- `AWS_S3_ALLOW_UNSAFE_RENAME=true`: chỉ an toàn vì mỗi bảng Delta có đúng một writer.
- Pipeline dùng tài khoản gốc của kho S3, chưa tạo user S3 riêng.
- Docker chỉ có 7,4 GiB RAM: chưa chạy được vùng 5 cùng toàn bộ 22 container trên máy này.

## 11. Đóng góp từng thành viên

_(điền theo TEAM.md và lịch sử git)_
