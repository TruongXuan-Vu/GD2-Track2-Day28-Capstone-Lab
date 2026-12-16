"""API của pipeline (cổng 8000 trong container, 28116 trên host)."""
import os
import secrets
import threading
import time
from functools import lru_cache
from pathlib import Path

import httpx
import psycopg
from confluent_kafka import Consumer, KafkaError, TopicPartition
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse, PlainTextResponse
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, generate_latest
from pydantic import BaseModel

from . import contract, data_steps, docs_steps
from .lake import Lake, lineage

CONTRACTS = Path(__file__).resolve().parent.parent / "contracts"

STEPS = Counter("day28_pipeline_steps_total", "Số lần chạy mỗi bước", ["step", "outcome"])
GOLD_VERSION = Gauge("day28_pipeline_gold_version", "gold_version đã công bố")
PUBLISHED = Gauge("day28_pipeline_published_seconds", "Unix time của lần công bố Gold gần nhất")
CDC_DELAY = Gauge("day28_pipeline_cdc_delay_seconds", "published_at - source_ms mới nhất trong lần công bố")
HEARTBEAT = Gauge("day28_pipeline_bronze_heartbeat_seconds", "Unix time bước bronze chạy thành công gần nhất "
                  "(kể cả khi không có sự kiện mới): dùng cho alert PipelineStalled")
DOC_POINTS = Gauge("day28_pipeline_docs_points", "Số tài liệu trong Qdrant sau lần embed gần nhất")


class KafkaSource:
    def __init__(self, bootstrap):
        self.consumer = Consumer({"bootstrap.servers": bootstrap, "group.id": "pipeline-bronze",
                                  "enable.auto.commit": False, "auto.offset.reset": "earliest",
                                  "enable.partition.eof": True})

    def high_watermark(self, topic):
        meta = self.consumer.list_topics(topic, timeout=10).topics.get(topic)
        if meta is None or meta.error is not None:
            return None
        # shortcut: 1 partition mỗi topic (KAFKA_NUM_PARTITIONS=1); nhiều partition thì phải lưu offset theo partition
        if len(meta.partitions) != 1:
            raise RuntimeError(f"{topic} có {len(meta.partitions)} partition, pipeline chỉ hỗ trợ 1")
        return self.consumer.get_watermark_offsets(TopicPartition(topic, 0), timeout=10)[1]

    def fetch(self, topic, start, end):
        if start >= end:
            return []
        self.consumer.assign([TopicPartition(topic, 0, start)])
        out, deadline = [], time.time() + 60
        while time.time() < deadline:
            msg = self.consumer.poll(1.0)
            if msg is None:
                continue
            if msg.error():
                if msg.error().code() == KafkaError._PARTITION_EOF:
                    break
                raise RuntimeError(f"Kafka {topic}: {msg.error()}")
            if msg.offset() >= end:
                break
            out.append((msg.offset(), msg.key(), msg.value()))
            if msg.offset() >= end - 1:
                break
        else:
            raise TimeoutError(f"Kafka {topic}: đọc {start}..{end} quá 60 s")
        self.consumer.unassign()
        return out


@lru_cache
def lake():
    return Lake.s3(os.environ["S3_ENDPOINT"], os.environ["S3_ACCESS_KEY"], os.environ["S3_SECRET_KEY"],
                   os.environ.get("LAKE_BUCKET", "lake"))


@lru_cache
def kafka():
    return KafkaSource(os.environ["KAFKA_BOOTSTRAP"])


@lru_cache
def http():
    return httpx.Client()


def qdrant():
    return docs_steps.Qdrant(http(), os.environ["QDRANT_URL"], os.environ["QDRANT_API_KEY"])


def embed_fn(texts):
    return docs_steps.embed(http(), os.environ["EMBED_BASE_URL"], os.environ.get("EMBED_API_KEY", ""), texts)


def pg_connect():
    return psycopg.connect(os.environ["PG_DSN"])


SILVER_SPEC = contract.load(CONTRACTS / "silver.yaml")
DOCS_SPEC = contract.load(CONTRACTS / "documents.yaml")
LOCKS = {"data": threading.Lock(), "docs": threading.Lock()}  # một bước mỗi pipeline tại một thời điểm

STEP_FUNCS = {
    "bronze": ("data", lambda run: data_steps.bronze(lake(), kafka(), run)),
    "silver": ("data", lambda run: data_steps.silver(lake(), run)),
    "contract": ("data", lambda run: data_steps.check_contract(lake(), SILVER_SPEC, run)),
    "gold": ("data", lambda run: data_steps.gold(lake(), run)),
    "publish": ("data", lambda run: data_steps.publish(lake(), pg_connect, run)),
    "docs_bronze": ("docs", lambda run: docs_steps.docs_bronze(lake(), os.environ["DOCS_PATH"], run)),
    "docs_silver": ("docs", lambda run: docs_steps.docs_silver(lake(), run)),
    "docs_contract": ("docs", lambda run: docs_steps.docs_contract(lake(), DOCS_SPEC, run)),
    "docs_embed": ("docs", lambda run: docs_steps.docs_embed(lake(), qdrant(), embed_fn, run)),
}


def set_publication_gauges(manifest):
    if manifest:
        GOLD_VERSION.set(manifest["gold_version"])
        PUBLISHED.set(manifest["published_ms"] / 1000)
        if manifest.get("cdc_delay_seconds") is not None:
            CDC_DELAY.set(manifest["cdc_delay_seconds"])


app = FastAPI(title="vin-day28 pipeline")


@app.on_event("startup")
def restore_gauges():  # sau restart, metric phải phản ánh trạng thái trong lake, không về 0
    try:
        set_publication_gauges(lake().get_json(data_steps.MANIFEST))
    except Exception:  # MinIO chưa sẵn sàng: gauge sẽ được đặt ở lần publish sau
        pass


def auth(authorization: str = Header(default="")):
    expected = f"Bearer {os.environ['PIPELINE_TOKEN']}"
    if not secrets.compare_digest(authorization.encode(), expected.encode()):
        raise HTTPException(401, "thiếu hoặc sai bearer token")


class StepBody(BaseModel):
    airflow_run_id: str = "manual"


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/metrics")
def metrics():  # không cần token: chỉ bind 127.0.0.1, không chứa bí mật
    return PlainTextResponse(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.post("/steps/{step}", dependencies=[Depends(auth)])
def run_step(step: str, body: StepBody):
    if step not in STEP_FUNCS:
        raise HTTPException(404, f"bước lạ: {step}")
    group, func = STEP_FUNCS[step]
    with LOCKS[group]:
        lineage(lake(), step, body.airflow_run_id, "START")
        try:
            result = func(body.airflow_run_id)
        except contract.ContractViolation as e:
            STEPS.labels(step, "contract_violation").inc()
            lineage(lake(), step, body.airflow_run_id, "FAIL", error=str(e))
            return JSONResponse(status_code=422, content={"message": str(e), "failed": e.failed})
        except Exception as e:
            STEPS.labels(step, "error").inc()
            lineage(lake(), step, body.airflow_run_id, "FAIL", error=f"{type(e).__name__}: {e}")
            return JSONResponse(status_code=500, content={"message": f"{type(e).__name__}: {e}"})
        rows = result.get("rows")
        lineage(lake(), step, body.airflow_run_id, "COMPLETE",
                outputs=rows if isinstance(rows, dict) else {step: rows or 0})
        STEPS.labels(step, "ok").inc()  # bronze changed=false vẫn là ok: nhịp tim cho alert
        if step == "bronze":
            HEARTBEAT.set(time.time())
        elif step == "publish":
            set_publication_gauges(result)
        elif step == "docs_embed":
            DOC_POINTS.set(result["points"])
        return result


def _published():
    manifest = lake().get_json(data_steps.MANIFEST)
    if not manifest:
        raise HTTPException(404, "Gold chưa được công bố")
    return manifest


@lru_cache(maxsize=8)
def _gold_rows(name, version):
    return lake().read(name, version).to_pylist()


@app.get("/publication", dependencies=[Depends(auth)])
def publication():
    return _published()


@app.get("/facts/{account_id}", dependencies=[Depends(auth)])
def facts(account_id: str):
    m = _published()  # số liệu tại gold_version ĐÃ công bố, không phải bản Gold mới nhất
    for row in _gold_rows("gold/account_facts", m["gold_version"]):
        if row["account_id"] == account_id:
            return {**row, "gold_version": m["gold_version"], "published_at": m["published_at"]}
    raise HTTPException(404, f"không có khách {account_id} trong Gold version {m['gold_version']}")


@app.get("/gold/account_facts", dependencies=[Depends(auth)])
def account_facts():
    m = _published()
    return {"gold_version": m["gold_version"], "published_at": m["published_at"],
            "rows": _gold_rows("gold/account_facts", m["gold_version"])}


@app.get("/gold/region_summary", dependencies=[Depends(auth)])
def region_summary():
    m = _published()
    return {"gold_version": m["gold_version"], "published_at": m["published_at"],
            "rows": _gold_rows("gold/region_summary", m["region_summary_version"])}


TABLES = [data_steps.BRONZE, data_steps.BRONZE_QUARANTINE, "silver/accounts", "silver/orders",
          "silver/credit_requests", "gold/account_facts", "gold/region_summary", docs_steps.BRONZE, docs_steps.SILVER]


@app.get("/tables", dependencies=[Depends(auth)])
def tables():
    out = []
    for name in TABLES:
        version = lake().version(name)
        out.append({"table": name, "version": version,
                    "rows": lake().read(name).num_rows if version is not None else None})
    return {"tables": out}


@app.get("/lineage/events", dependencies=[Depends(auth)])
def lineage_events(limit: int = 20):
    keys = lake().list_json("lineage")[-max(1, min(limit, 200)):]
    return {"events": [lake().get_json(k) for k in reversed(keys)]}
