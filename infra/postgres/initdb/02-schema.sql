-- Chạy trong DB capstone (POSTGRES_DB), sau 01-roles-dbs.sh.
CREATE EXTENSION IF NOT EXISTS vector;

CREATE SCHEMA crm;
CREATE SCHEMA erp;
CREATE SCHEMA serving;

-- Trần hạn mức theo phân khúc KHÔNG đặt ở đây: data contract trên Silver phải bắt được dòng vượt trần (CP3).
CREATE TABLE crm.accounts (
    id           text PRIMARY KEY CHECK (id ~ '^C-[0-9]+$'),
    display_name text NOT NULL CHECK (display_name <> ''),
    region       text NOT NULL CHECK (region <> ''),
    segment      text NOT NULL CHECK (segment IN ('sme', 'mid', 'enterprise')),
    status       text NOT NULL CHECK (status IN ('active', 'paused', 'pending')),
    credit_vnd   bigint NOT NULL CHECK (credit_vnd >= 0),
    updated_at   timestamptz NOT NULL DEFAULT now()
);

-- ON DELETE CASCADE: xóa khách phải chạy được (CP3 #3); WAL ghi cả các dòng con bị xóa nên CDC thấy đủ.
CREATE TABLE erp.orders (
    id         text PRIMARY KEY CHECK (id ~ '^O-[0-9]+$'),
    account_id text NOT NULL REFERENCES crm.accounts (id) ON DELETE CASCADE,
    amount_vnd bigint NOT NULL CHECK (amount_vnd >= 0),
    status     text NOT NULL CHECK (status IN ('draft', 'confirmed', 'paid')),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON erp.orders (account_id);

CREATE TABLE erp.credit_requests (
    id              text PRIMARY KEY CHECK (id ~ '^R-[0-9]+$'),
    account_id      text NOT NULL REFERENCES crm.accounts (id) ON DELETE CASCADE,
    requested_vnd   bigint NOT NULL CHECK (requested_vnd > 0),
    reason          text NOT NULL,
    status          text NOT NULL CHECK (status IN ('submitted', 'approved', 'rejected')),
    idempotency_key text NOT NULL UNIQUE,
    updated_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON erp.credit_requests (account_id);

-- Bảng phục vụ do bước publish ghi (một transaction, kèm gold_version).
CREATE TABLE serving.account_features (
    account_id          text PRIMARY KEY,
    display_name        text,
    region              text,
    segment             text,
    status              text,
    credit_vnd          bigint,
    confirmed_orders    integer,
    confirmed_total_vnd bigint,
    open_requests       integer,
    gold_version        bigint NOT NULL,
    published_at        timestamptz NOT NULL
);

-- UPDATE tự đổi updated_at (dùng để đo độ trễ CDC); INSERT giữ giá trị được truyền vào.
CREATE FUNCTION public.touch_updated_at() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    NEW.updated_at := now();
    RETURN NEW;
END $$;
CREATE TRIGGER touch BEFORE UPDATE ON crm.accounts        FOR EACH ROW EXECUTE FUNCTION public.touch_updated_at();
CREATE TRIGGER touch BEFORE UPDATE ON erp.orders          FOR EACH ROW EXECUTE FUNCTION public.touch_updated_at();
CREATE TRIGGER touch BEFORE UPDATE ON erp.credit_requests FOR EACH ROW EXECUTE FUNCTION public.touch_updated_at();

-- Quyền tối thiểu
REVOKE ALL ON SCHEMA public FROM PUBLIC;

GRANT USAGE ON SCHEMA crm, erp TO cdc;
GRANT SELECT ON crm.accounts, erp.orders, erp.credit_requests TO cdc;

GRANT USAGE ON SCHEMA serving TO ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON serving.account_features TO ingest;

-- agent_app: đọc CRM/ERP/serving, ghi DUY NHẤT bằng INSERT vào erp.credit_requests (idempotent bằng ON CONFLICT DO NOTHING)
GRANT USAGE ON SCHEMA crm, erp, serving TO agent_app;
GRANT SELECT ON crm.accounts, erp.orders, erp.credit_requests, serving.account_features TO agent_app;
GRANT INSERT ON erp.credit_requests TO agent_app;

-- Debezium dùng pgoutput với publication có sẵn (publication.autocreate.mode=disabled)
CREATE PUBLICATION day28_publication FOR TABLE crm.accounts, erp.orders, erp.credit_requests;
