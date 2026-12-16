"""Hai DAG điều phối pipeline. Dữ liệu KHÔNG đi qua Airflow: mỗi task là một lời gọi HTTP idempotent."""
import os
from datetime import datetime, timedelta

import requests
from airflow import DAG
from airflow.exceptions import AirflowFailException
from airflow.operators.python import PythonOperator, ShortCircuitOperator

PIPELINE_URL = os.environ.get("PIPELINE_URL", "http://pipeline:8000")


def call_step(step, **context):
    resp = requests.post(f"{PIPELINE_URL}/steps/{step}", json={"airflow_run_id": context["run_id"]},
                         headers={"Authorization": f"Bearer {os.environ['PIPELINE_TOKEN']}"}, timeout=300)
    if resp.status_code == 422:  # vi phạm contract: fail ngay, KHÔNG retry (retries=2 chỉ cho lỗi tạm thời)
        raise AirflowFailException(f"{step}: vi phạm hợp đồng dữ liệu: {resp.text[:1000]}")
    if resp.status_code != 200:
        raise RuntimeError(f"{step}: HTTP {resp.status_code}: {resp.text[:1000]}")
    body = resp.json()
    print(f"{step}: {body}")
    return body


def has_changes(step, **context):
    """ShortCircuit: changed = có sự kiện mới HOẶC bronze còn phần chưa được công bố."""
    return bool(call_step(step, **context)["changed"])


DEFAULTS = {"owner": "data", "retries": 2, "retry_delay": timedelta(seconds=20)}


def build(dag_id, schedule, steps, description):
    with DAG(dag_id, description=description, schedule=schedule, start_date=datetime(2026, 1, 1),
             catchup=False, max_active_runs=1, default_args=DEFAULTS,
             dagrun_timeout=timedelta(minutes=10), tags=["day28", "data"]) as dag:
        first, *rest = steps
        prev = ShortCircuitOperator(task_id=first[0], python_callable=has_changes, op_kwargs={"step": first[1]})
        for task_id, step in rest:
            task = PythonOperator(task_id=task_id, python_callable=call_step, op_kwargs={"step": step})
            prev >> task
            prev = task
    return dag


data_pipeline = build("day28_data_pipeline", "* * * * *", [
    ("cdc_to_bronze", "bronze"), ("bronze_to_silver", "silver"), ("contract_check", "contract"),
    ("silver_to_gold", "gold"), ("publish", "publish"),
], "CDC -> Bronze -> Silver -> contract -> Gold -> publish, mỗi phút")

docs_pipeline = build("day28_docs_pipeline", "*/10 * * * *", [
    ("docs_to_bronze", "docs_bronze"), ("docs_to_silver", "docs_silver"),
    ("docs_contract_check", "docs_contract"), ("embed_to_qdrant", "docs_embed"),
], "Tài liệu chính sách -> Bronze -> Silver -> contract -> embed -> Qdrant, mỗi 10 phút")
