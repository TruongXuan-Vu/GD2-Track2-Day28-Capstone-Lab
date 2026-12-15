import os
from contextlib import contextmanager
from threading import BoundedSemaphore
from time import monotonic, sleep
from typing import Annotated

import docker
from docker.errors import APIError, DockerException
from docker.types import LogConfig
from fastapi import Depends, FastAPI, Header, HTTPException
from prometheus_client import Counter
from pydantic import BaseModel, Field
from requests.exceptions import RequestException

from .auth import authenticate_service, require_metrics
from .telemetry import metrics_response

app = FastAPI()
RUNS = Counter("day28_sandbox_runs_total", "Sandbox runs by outcome", ["outcome"])
SLOTS = BoundedSemaphore(2)
IMAGE = os.getenv("SANDBOX_IMAGE", "python:3.12-slim")
TIMEOUT = 10


class Run(BaseModel):
    code: str = Field(min_length=1, max_length=8000)


def authorize(authorization: Annotated[str | None, Header()] = None):
    authenticate_service(authorization, "SANDBOX_TOKEN")


def choose_runtime(info: dict) -> str:
    return "runsc" if "runsc" in info.get("Runtimes", {}) else "runc"


@contextmanager
def docker_client():
    client = docker.from_env(timeout=6)
    try:
        yield client
    finally:
        client.close()


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/metrics", dependencies=[Depends(require_metrics)])
def metrics():
    return metrics_response()


@app.get("/probe", dependencies=[Depends(authorize)])
def probe():
    try:
        with docker_client() as client:
            info = client.info()
    except (DockerException, RequestException):
        raise HTTPException(503, "Docker runtime is unavailable") from None
    return {"kernel": info["KernelVersion"], "runtime": choose_runtime(info)}


def execute(code: str) -> dict:
    start = monotonic()
    with docker_client() as client:
        runtime = choose_runtime(client.info())
        container = client.containers.create(
            IMAGE,
            command=["python", "-I", "-u", "-c", code],
            runtime=runtime,
            network_mode="none",
            read_only=True,
            user="65534:65534",
            cap_drop=["ALL"],
            security_opt=["no-new-privileges:true"],
            mem_limit="128m",
            memswap_limit="128m",
            pids_limit=32,
            nano_cpus=500_000_000,
            tmpfs={"/tmp": "rw,nosuid,nodev,noexec,size=16777216,mode=1777"},
            log_config=LogConfig(type="json-file", config={"max-size": "64k", "max-file": "1"}),
            labels={"vin-day28.component": "sandbox-run"},
        )
        try:
            container.start()
            deadline = monotonic() + TIMEOUT
            timed_out = False
            while True:
                container.reload()
                if not container.attrs["State"]["Running"]:
                    break
                remaining = deadline - monotonic()
                if remaining <= 0:
                    try:
                        container.kill()
                        timed_out = True
                    except APIError as error:
                        if error.status_code != 409:
                            raise
                    container.reload()
                    break
                sleep(min(0.2, remaining))
            exit_code = 137 if timed_out else container.attrs["State"]["ExitCode"]
            stdout = container.logs(stdout=True, stderr=False).decode(errors="replace")[:4000]
            stderr = container.logs(stdout=False, stderr=True).decode(errors="replace")[:2000]
            return {
                "exit_code": exit_code, "timed_out": timed_out, "stdout": stdout, "stderr": stderr,
                "oom_killed": container.attrs["State"]["OOMKilled"],
                "runtime": container.attrs["HostConfig"]["Runtime"] or runtime,
                "seconds": round(monotonic() - start, 3),
            }
        finally:
            container.remove(force=True)


@app.post("/run", dependencies=[Depends(authorize)])
def run(body: Run):
    if not SLOTS.acquire(blocking=False):
        RUNS.labels(outcome="busy").inc()
        raise HTTPException(429, "Sandbox concurrency limit reached")
    try:
        result = execute(body.code)
    except (DockerException, RequestException):
        RUNS.labels(outcome="error").inc()
        raise HTTPException(503, "Sandbox runtime or image is unavailable") from None
    finally:
        SLOTS.release()
    outcome = "timeout" if result["timed_out"] else "ok" if result["exit_code"] == 0 else "error"
    RUNS.labels(outcome=outcome).inc()
    return result
