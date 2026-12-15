"""Tài liệu chính sách: docs_bronze -> docs_silver -> docs_contract -> docs_embed (Qdrant)."""
import hashlib
import json
import time
import uuid

import pyarrow as pa

from . import contract
from .lake import now_iso

BRONZE = "bronze/documents"
SILVER = "silver/documents"
MANIFEST = "manifests/docs.json"
COLLECTION = "docs"
DIM = 384
BATCH = 16
FIELDS = ["doc_id", "title", "category", "min_role", "content"]

BRONZE_SCHEMA = pa.schema([("seq", pa.int64()), ("doc_id", pa.string()), ("revision", pa.string()),
                           ("op", pa.string()), ("doc_json", pa.string()), ("ingested_ms", pa.int64())])
SILVER_SCHEMA = pa.schema([(f, pa.string()) for f in FIELDS] + [("revision", pa.string())])
# research = trợ lý nghiên cứu: chỉ đọc tài liệu công khai (viewer). Phải khớp với mcp-knowledge (vùng 4).
VISIBLE = {"viewer": ["viewer"], "research": ["viewer"], "analyst": ["viewer", "analyst"],
           "admin": ["viewer", "analyst", "admin"]}


def point_id(doc_id):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"vin-day28/doc/{doc_id}"))


def _latest(bronze_t):
    """doc_id -> bản ghi bronze mới nhất (theo seq)."""
    latest = {}
    for r in (bronze_t.to_pylist() if bronze_t is not None else []):
        if r["doc_id"] not in latest or r["seq"] > latest[r["doc_id"]]["seq"]:
            latest[r["doc_id"]] = r
    return latest


def docs_bronze(lake, docs_path, run_id):
    with open(docs_path, encoding="utf-8") as f:
        source = json.load(f)
    if not isinstance(source, list):
        raise ValueError("file tài liệu phải là một mảng JSON")
    bronze_t = lake.read(BRONZE)
    latest = _latest(bronze_t)
    seq = max((r["seq"] for r in latest.values()), default=0)
    now_ms = int(time.time() * 1000)
    rows, seen, skipped = [], set(), 0
    for doc in source:
        doc_id = doc.get("id") if isinstance(doc, dict) else None
        if not isinstance(doc_id, str) or doc_id in seen:
            skipped += 1  # không có id hoặc id trùng trong file: không thể theo dõi theo khóa
            continue
        seen.add(doc_id)
        body = json.dumps(doc, ensure_ascii=False, sort_keys=True)
        revision = hashlib.sha256(body.encode()).hexdigest()
        prev = latest.get(doc_id)
        if prev is None or prev["op"] == "delete" or prev["revision"] != revision:
            seq += 1
            rows.append({"seq": seq, "doc_id": doc_id, "revision": revision, "op": "upsert",
                         "doc_json": body, "ingested_ms": now_ms})
    for doc_id, prev in latest.items():  # tài liệu biến mất khỏi nguồn -> bản ghi xóa, nếu không silver không biết
        if prev["op"] == "upsert" and doc_id not in seen:
            seq += 1
            rows.append({"seq": seq, "doc_id": doc_id, "revision": None, "op": "delete",
                         "doc_json": None, "ingested_ms": now_ms})
    if rows:
        lake.write(BRONZE, pa.Table.from_pylist(rows, BRONZE_SCHEMA), "append")
    published = (lake.get_json(MANIFEST) or {}).get("bronze_version")
    behind = published != lake.version(BRONZE)
    return {"changed": bool(rows) or behind, "new_events": len(rows), "skipped": skipped,
            "behind_publication": behind, "rows": len(rows)}


def docs_silver(lake, run_id):
    rows = []
    for r in _latest(lake.read(BRONZE)).values():
        if r["op"] == "upsert":
            doc = json.loads(r["doc_json"])
            rows.append({"doc_id": r["doc_id"], "title": doc.get("title"), "category": doc.get("category"),
                         "min_role": doc.get("min_role"), "content": doc.get("content"), "revision": r["revision"]})
    table = pa.Table.from_pylist(rows, SILVER_SCHEMA).sort_by("doc_id")
    lake.write(SILVER, table, "overwrite")
    return {"ok": True, "rows": {SILVER: table.num_rows}}


def docs_contract(lake, spec, run_id):
    report = contract.run(lake, spec, {"documents": lake.read(SILVER)}, run_id)
    return {"ok": True, "checks": len(report["checks"])}


class Qdrant:
    def __init__(self, http, url, api_key):
        self.http, self.url, self.h = http, url.rstrip("/"), {"api-key": api_key}

    def call(self, method, path, body=None, ok=(200,)):
        r = self.http.request(method, f"{self.url}{path}", json=body, headers=self.h, timeout=30)
        if r.status_code not in ok:
            raise RuntimeError(f"Qdrant {method} {path}: {r.status_code} {r.text[:300]}")
        return r.json() if r.content else {}

    def ensure_collection(self):
        if self.http.get(f"{self.url}/collections/{COLLECTION}", headers=self.h, timeout=30).status_code == 404:
            self.call("PUT", f"/collections/{COLLECTION}", {"vectors": {"size": DIM, "distance": "Cosine"}})
            for field in ("doc_id", "category", "min_role"):
                self.call("PUT", f"/collections/{COLLECTION}/index?wait=true",
                          {"field_name": field, "field_schema": "keyword"})

    def points(self):
        """point id -> payload (doc_id, revision) của mọi point hiện có."""
        out, offset = {}, None
        while True:
            body = {"limit": 256, "with_payload": ["doc_id", "revision"], "with_vector": False}
            if offset is not None:
                body["offset"] = offset
            res = self.call("POST", f"/collections/{COLLECTION}/points/scroll", body)["result"]
            out.update({p["id"]: p["payload"] for p in res["points"]})
            offset = res.get("next_page_offset")
            if offset is None:
                return out


def embed(http, base_url, api_key, texts):
    """Gọi alias `embed` qua LiteLLM (giao thức OpenAI /v1/embeddings), kiểm đúng 384 chiều."""
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    r = http.post(f"{base_url.rstrip('/')}/embeddings", json={"model": "embed", "input": texts},
                  headers=headers, timeout=120)
    if r.status_code != 200:
        raise RuntimeError(f"embed lỗi {r.status_code}: {r.text[:300]}")
    data = sorted(r.json()["data"], key=lambda d: d["index"])
    vectors = [d["embedding"] for d in data]
    if len(vectors) != len(texts) or any(len(v) != DIM for v in vectors):
        raise RuntimeError(f"embed trả sai: {len(vectors)} vector, cần {len(texts)} vector {DIM} chiều")
    return vectors


def docs_embed(lake, qdrant, embed_fn, run_id):
    docs = lake.read(SILVER).to_pylist()
    qdrant.ensure_collection()
    existing = qdrant.points()
    todo = [d for d in docs if existing.get(point_id(d["doc_id"]), {}).get("revision") != d["revision"]]
    for i in range(0, len(todo), BATCH):  # chỉ embed tài liệu mới hoặc đã sửa
        batch = todo[i:i + BATCH]
        vectors = embed_fn([f"{d['title']}\n{d['content']}" for d in batch])
        qdrant.call("PUT", f"/collections/{COLLECTION}/points?wait=true", {"points": [
            {"id": point_id(d["doc_id"]), "vector": v, "payload": d} for d, v in zip(batch, vectors)]})
    keep = {point_id(d["doc_id"]) for d in docs}
    stale = [pid for pid in existing if pid not in keep]
    if stale:
        qdrant.call("POST", f"/collections/{COLLECTION}/points/delete?wait=true", {"points": stale})
    manifest = {"bronze_version": lake.version(BRONZE), "embedded_at": now_iso(), "points": len(docs),
                "embedded": len(todo), "deleted": len(stale), "run_id": run_id}
    lake.put_json(MANIFEST, manifest)
    return {"ok": True, **manifest, "rows": {f"qdrant/{COLLECTION}": len(docs)}}


def search(qdrant, embed_fn, query, role, top_k=5, category=None):
    """Tìm có lọc vai trò NGAY TRONG truy vấn Qdrant (dùng cho tự kiểm; mcp-knowledge làm tương tự)."""
    must = [{"key": "min_role", "match": {"any": VISIBLE[role]}}]
    if category:
        must.append({"key": "category", "match": {"value": category}})
    res = qdrant.call("POST", f"/collections/{COLLECTION}/points/query", {
        "query": embed_fn([query])[0], "filter": {"must": must}, "limit": top_k, "with_payload": True})
    return [{"doc_id": p["payload"]["doc_id"], "title": p["payload"]["title"],
             "min_role": p["payload"]["min_role"], "score": round(p["score"], 4)} for p in res["result"]["points"]]
