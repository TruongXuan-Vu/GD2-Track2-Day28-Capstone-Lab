"""Test các bất biến của pipeline trên filesystem cục bộ với Kafka giả: pytest -q tests"""
import json
import os
from pathlib import Path

import pytest

from app import contract, data_steps as ds, docs_steps as dd
from app.lake import Lake

SPEC = contract.load(Path(__file__).resolve().parent.parent / "contracts" / "silver.yaml")
DOCS_SPEC = contract.load(Path(__file__).resolve().parent.parent / "contracts" / "documents.yaml")


class FakeKafka:
    def __init__(self):
        self.topics = {t: [] for t in ds.TOPICS}

    def emit(self, topic, key_id, op, after=None, tombstone=False):
        key = json.dumps({"id": key_id}).encode()
        value = None if tombstone else json.dumps({"op": op, "after": after, "source": {"ts_ms": 1000}}).encode()
        self.topics[topic].append((key, value))

    def high_watermark(self, topic):
        return len(self.topics[topic])

    def fetch(self, topic, start, end):
        return [(i, *self.topics[topic][i]) for i in range(start, end)]


ACC = "vin.crm.accounts"
ORD = "vin.erp.orders"


def account(i, credit=100_000_000, segment="sme"):
    return {"id": f"C-{i}", "display_name": f"Cty {i}", "region": "Tây Nguyên", "segment": segment,
            "status": "active", "credit_vnd": credit, "updated_at": "2026-01-01T00:00:00Z"}


def order(i, acc, amount, status="paid"):
    return {"id": f"O-{i}", "account_id": f"C-{acc}", "amount_vnd": amount, "status": status,
            "updated_at": "2026-01-01T00:00:00Z"}


@pytest.fixture
def env(tmp_path):
    k = FakeKafka()
    for i in (1, 2):
        k.emit(ACC, f"C-{i}", "r", account(i))
    k.emit(ORD, "O-1", "r", order(1, 1, 5_000_000))
    k.emit(ORD, "O-2", "r", order(2, 1, 7_000_000, "confirmed"))
    k.emit(ORD, "O-3", "r", order(3, 2, 9_000_000, "draft"))
    return Lake(str(tmp_path)), k


def run_all(lake, k, run="r1"):
    b = ds.bronze(lake, k, run)
    ds.silver(lake, run)
    ds.check_contract(lake, SPEC, run)
    g = ds.gold(lake, run)
    # publish cần Postgres: chỉ mô phỏng phần manifest để kiểm logic `changed`
    lake.put_json(ds.MANIFEST, {"gold_version": g["gold_version"], "bronze_offsets": ds._max_offsets(lake.read(ds.BRONZE))})
    return b, g


def facts(lake):
    return {r["account_id"]: r for r in lake.read("gold/account_facts").to_pylist()}


def test_gold_definitions(env):
    lake, k = env
    run_all(lake, k)
    f = facts(lake)
    assert f["C-1"]["confirmed_orders"] == 2 and f["C-1"]["confirmed_total_vnd"] == 12_000_000
    assert f["C-2"]["confirmed_orders"] == 0 and f["C-2"]["confirmed_total_vnd"] == 0  # draft không tính, COALESCE


def test_replay_no_duplicates_no_new_gold_version(env):
    lake, k = env
    _, g1 = run_all(lake, k)
    rows = lake.read(ds.BRONZE).num_rows
    b2, g2 = run_all(lake, k, "r2")
    assert b2["changed"] is False and b2["new_events"] == 0
    assert lake.read(ds.BRONZE).num_rows == rows
    assert g2["changed"] is False and g2["gold_version"] == g1["gold_version"]


def test_update_bumps_gold_version(env):
    lake, k = env
    _, g1 = run_all(lake, k)
    k.emit(ACC, "C-2", "u", account(2, credit=300_000_000))
    b, g2 = run_all(lake, k, "r2")
    assert b["changed"] and g2["gold_version"] == g1["gold_version"] + 1
    assert facts(lake)["C-2"]["credit_vnd"] == 300_000_000


def test_delete_cascade_with_tombstones(env):
    lake, k = env
    run_all(lake, k)
    # Postgres xóa cascade: delete + tombstone ở cả hai topic
    k.emit(ORD, "O-1", "d"); k.emit(ORD, "O-1", None, tombstone=True)
    k.emit(ORD, "O-2", "d"); k.emit(ORD, "O-2", None, tombstone=True)
    k.emit(ACC, "C-1", "d"); k.emit(ACC, "C-1", None, tombstone=True)
    run_all(lake, k, "r2")  # contract khóa ngoại không fail oan
    assert "C-1" not in facts(lake)


def test_new_account_appears(env):
    lake, k = env
    run_all(lake, k)
    k.emit(ACC, "C-3", "c", account(3))
    run_all(lake, k, "r2")
    assert "C-3" in facts(lake)


def test_cap_violation_blocks_gold_and_quarantines(env):
    lake, k = env
    _, g1 = run_all(lake, k)
    k.emit(ACC, "C-2", "u", account(2, credit=900_000_000))  # sme trần 400 triệu
    ds.bronze(lake, k, "r2")
    ds.silver(lake, "r2")
    with pytest.raises(contract.ContractViolation) as e:
        ds.check_contract(lake, SPEC, "r2")
    assert e.value.failed == ["accounts_credit_within_segment_cap"]
    assert lake.list_json("quarantine/silver")
    assert lake.version("gold/account_facts") == g1["gold_version"]  # Gold không đổi
    # chưa công bố -> lượt sau vẫn changed dù không có sự kiện mới (không kẹt vì ShortCircuit)
    assert ds.bronze(lake, k, "r3")["changed"] is True
    k.emit(ACC, "C-2", "u", account(2, credit=400_000_000))
    _, g2 = run_all(lake, k, "r4")
    assert g2["gold_version"] == g1["gold_version"] + 1


def test_bad_envelope_quarantined_once(env):
    lake, k = env
    k.topics[ACC].append((b'{"id": "X-9"}', b'{"op": "c", "after": {"id": "X-9"}}'))
    assert ds.bronze(lake, k, "r1")["quarantined"] == 1
    assert ds.bronze(lake, k, "r2")["quarantined"] == 0  # offset đã xử lý, không quarantine lại


def test_offset_reset_detected(env, tmp_path):
    lake, k = env
    run_all(lake, k)
    with pytest.raises(ds.OffsetReset):
        ds.bronze(lake, FakeKafka(), "r2")  # Kafka mới tinh, bronze đã có offset


def test_docs_bronze_tracks_updates_and_deletes(tmp_path):
    lake = Lake(str(tmp_path / "lake"))
    path = tmp_path / "docs.json"
    doc = {"id": "DOC-CREDIT-01", "title": "t", "category": "credit", "min_role": "viewer", "content": "c"}
    path.write_text(json.dumps([doc, {**doc, "id": "DOC-CREDIT-02"}]), encoding="utf-8")
    assert dd.docs_bronze(lake, str(path), "r1")["new_events"] == 2
    assert dd.docs_bronze(lake, str(path), "r2")["new_events"] == 0
    path.write_text(json.dumps([{**doc, "content": "mới"}]), encoding="utf-8")
    assert dd.docs_bronze(lake, str(path), "r3")["new_events"] == 2  # 1 sửa + 1 xóa
    dd.docs_silver(lake, "r3")
    dd.docs_contract(lake, DOCS_SPEC, "r3")
    rows = lake.read(dd.SILVER).to_pylist()
    assert [(r["doc_id"], r["content"]) for r in rows] == [("DOC-CREDIT-01", "mới")]


class FakeQdrant:
    def __init__(self):
        self.store = {}

    def ensure_collection(self):
        pass

    def points(self):
        return {pid: {"doc_id": p["doc_id"], "revision": p["revision"]} for pid, p in self.store.items()}

    def call(self, method, path, body=None):
        if path.endswith("/points?wait=true"):
            self.store.update({p["id"]: p["payload"] for p in body["points"]})
        elif path.endswith("/points/delete?wait=true"):
            for pid in body["points"]:
                self.store.pop(pid)


def test_docs_embed_only_changed_and_removes_stale(tmp_path):
    lake = Lake(str(tmp_path / "lake"))
    path = tmp_path / "docs.json"
    doc = {"id": "DOC-CREDIT-01", "title": "t", "category": "credit", "min_role": "viewer", "content": "c"}
    path.write_text(json.dumps([doc, {**doc, "id": "DOC-CREDIT-02"}]), encoding="utf-8")
    calls = []
    fake_embed = lambda texts: calls.append(len(texts)) or [[0.0] * dd.DIM for _ in texts]
    q = FakeQdrant()
    for run in ("r1", "r2"):
        dd.docs_bronze(lake, str(path), run); dd.docs_silver(lake, run)
        dd.docs_embed(lake, q, fake_embed, run)
    assert calls == [2] and len(q.store) == 2  # lần 2 không embed lại
    path.write_text(json.dumps([doc]), encoding="utf-8")
    dd.docs_bronze(lake, str(path), "r3"); dd.docs_silver(lake, "r3")
    assert dd.docs_embed(lake, q, fake_embed, "r3")["deleted"] == 1
    assert list(q.store) == [dd.point_id("DOC-CREDIT-01")]


def test_real_documents_pass_contract(tmp_path):
    lake = Lake(str(tmp_path / "lake"))
    docs = Path(os.environ["DOCS_PATH"]) if "DOCS_PATH" in os.environ else \
        Path(__file__).resolve().parents[3] / "data/documents/documents.json"
    if not docs.exists():
        pytest.skip("không tìm thấy file tài liệu")
    dd.docs_bronze(lake, str(docs), "r"); dd.docs_silver(lake, "r")
    dd.docs_contract(lake, DOCS_SPEC, "r")
    assert lake.read(dd.SILVER).num_rows >= 40


def test_contract_schema_drift_detected(tmp_path):
    import pyarrow as pa
    lake = Lake(str(tmp_path / "lake"))
    doc = {f: "x" for f in dd.FIELDS} | {"doc_id": "DOC-CREDIT-01", "category": "credit", "min_role": "viewer"}
    with pytest.raises(contract.ContractViolation) as e:
        contract.run(lake, DOCS_SPEC, {"documents": pa.Table.from_pylist([doc])}, "r")  # thiếu cột revision
    assert e.value.failed == ["documents_schema_columns"]


def test_reset_bronze_recovers_without_new_gold_version(env):
    lake, k = env
    _, g1 = run_all(lake, k)
    fresh = FakeKafka()  # topic tạo lại, Debezium snapshot lại cùng dữ liệu từ offset 0
    fresh.topics = {t: list(v) for t, v in k.topics.items()}
    fresh.topics[ORD] = fresh.topics[ORD][:2]  # ít offset hơn bronze đã có
    with pytest.raises(ds.OffsetReset):
        ds.bronze(lake, fresh, "r2")
    ds.reset_bronze(lake)
    fresh.topics[ORD] = list(k.topics[ORD])
    _, g2 = run_all(lake, fresh, "r3")
    assert g2["gold_version"] == g1["gold_version"]
    assert facts(lake)["C-1"]["confirmed_orders"] == 2
