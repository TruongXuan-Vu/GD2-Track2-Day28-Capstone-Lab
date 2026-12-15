"""Verify the running CPU stack, isolation, budgets and restart persistence."""
import json
from pathlib import Path
import subprocess
import sys
import time
from datetime import datetime, timezone

from models import ROOT, SERVICES, Gateway, master_gateway, provision_keys, read_env, validate_embeddings

COMPOSE = ["docker", "compose", "-f", "compose.models.yaml", "-f", "compose.models.dev.yaml", "-f", "compose.models.light.yaml"]


def command(args, input=None):
    result = subprocess.run(args, input=input, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if result.returncode:
        raise RuntimeError("Docker runtime verification command failed; output suppressed")
    return result.stdout.strip()


def verify():
    master = master_gateway()
    checks = []
    services = {}
    container_ids = []
    for name in ("postgres", "vllm-embedding", "litellm"):
        cid = command(COMPOSE + ["ps", "-q", name])
        if not cid:
            raise AssertionError(f"Missing running service: {name}")
        container_ids.append(cid)
        info = json.loads(command(["docker", "inspect", cid]))[0]
        assert info["State"]["Status"] == "running" and info["State"]["Health"]["Status"] == "healthy", name
        assert not info["State"]["OOMKilled"], name
        services[name] = {"image": info["Config"]["Image"], "health": "healthy",
                          "memory_limit_bytes": info["HostConfig"]["Memory"], "oom_killed": False}
        if name == "vllm-embedding":
            assert not info["HostConfig"].get("PortBindings"), "Embedding port exposed"
            assert info["HostConfig"]["ReadonlyRootfs"] and info["Config"]["User"] == "65534:65534"
            assert any(m["Destination"] == "/models/minilm" and not m["RW"] for m in info["Mounts"])
            networks = list(info["NetworkSettings"]["Networks"])
            assert len(networks) == 1
            network = json.loads(command(["docker", "network", "inspect", networks[0]]))[0]
            assert network["Internal"], "Embedding network permits external routing"
            services[name]["internal_network"] = True
            services[name]["model_read_only"] = True
        if name == "litellm":
            bindings = info["HostConfig"]["PortBindings"]["4000/tcp"]
            assert all(p["HostIp"] == "127.0.0.1" and p["HostPort"] == "28108" for p in bindings)
    checks.append("three_healthy_services_without_oom")
    checks.append("embedding_offline_network_readonly_nonroot")
    checks.append("gateway_bound_to_loopback")
    isolation = """import urllib.request
try:
    urllib.request.urlopen('https://example.com', timeout=3)
except Exception:
    print('blocked')
else:
    raise SystemExit('Unexpected outbound network access')
"""
    assert command(COMPOSE + ["exec", "-T", "vllm-embedding", "python", "-"], input=isolation) == "blocked"
    checks.append("embedding_outbound_network_probe_blocked")
    # Inspect each key's own metadata without putting the key in URL/query logs.
    budgets = {}
    for name, (allowed_models, expected_budget) in SERVICES.items():
        key = read_env(ROOT / ".secrets" / (name + ".env"))["LITELLM_API_KEY"]
        payload = Gateway(master.base, key).request("/key/info")
        info = payload.get("info", payload)
        assert float(info["max_budget"]) == expected_budget, name
        assert sorted(info["models"]) == sorted(allowed_models), name
        budgets[name] = {"max_budget_usd": info["max_budget"], "models": info["models"], "spend_usd": info.get("spend", 0)}
    checks.append("four_distinct_service_keys_with_persisted_budgets")
    saved_keys = {name: (ROOT / ".secrets" / (name + ".env")).read_bytes() for name in SERVICES}
    assert len({read_env(ROOT / ".secrets" / (name + ".env"))["LITELLM_API_KEY"] for name in SERVICES}) == 4
    command(COMPOSE + ["restart", "litellm"])
    deadline = time.monotonic() + 120
    while True:
        try:
            master.request("/health/liveliness")
            cid = command(COMPOSE + ["ps", "-q", "litellm"])
            state = json.loads(command(["docker", "inspect", cid]))[0]["State"]
            if state["Health"]["Status"] != "healthy":
                raise RuntimeError("Gateway healthcheck is still starting")
            break
        except RuntimeError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(2)
    provision_keys()
    assert all((ROOT / ".secrets" / (name + ".env")).read_bytes() == saved_keys[name] for name in SERVICES)
    key = read_env(ROOT / ".secrets/pipeline.env")["LITELLM_API_KEY"]
    response = Gateway(master.base, key).request("/v1/embeddings", {"model": "embed", "input": ["Kiểm tra sau khi khởi động lại."]})
    validate_embeddings(response, 1)
    checks.append("gateway_restart_keeps_keys_and_embedding_route")
    for name in SERVICES:
        key = read_env(ROOT / ".secrets" / (name + ".env"))["LITELLM_API_KEY"]
        payload = Gateway(master.base, key).request("/key/info")
        budgets[name]["spend_usd"] = payload.get("info", payload).get("spend", 0)
    # Copy only aggregate resource fields; never save inspect's environment.
    raw = command(["docker", "stats", "--no-stream", "--format", "{{json .}}", *container_ids])
    stats = [{k: row.get(k) for k in ("Name", "MemUsage", "MemPerc", "CPUPerc")}
             for row in map(json.loads, raw.splitlines())]
    logs = command(COMPOSE + ["logs", "--no-color", "litellm"])
    for path in [ROOT / ".env", ROOT / ".llm.env", *(ROOT / ".secrets").glob("*.env")]:
        for name, secret in read_env(path).items():
            if any(marker in name.upper() for marker in ("KEY", "PASSWORD", "SECRET", "TOKEN")) and len(secret) >= 16:
                assert secret not in logs, "Secret found in gateway logs"
    checks.append("no_managed_secrets_in_gateway_logs")
    manifest = json.loads((ROOT / "models/minilm-onnx/model-lock.json").read_text())
    report = {"time_utc": datetime.now(timezone.utc).isoformat(), "scope": "section-3-cpu-runtime",
              "checks": checks, "passed": len(checks), "services": services, "docker_stats": stats,
              "budgets": budgets, "model": manifest,
              "note": "Restart affects only LiteLLM; no provider key or virtual key is stored in this report."}
    path = ROOT / "evidence" / ("models-runtime-live-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + ".json")
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    try:
        verify()
    except Exception as error:
        print(f"Runtime verification failed ({type(error).__name__}); credential-bearing details suppressed.", file=sys.stderr)
        raise SystemExit(1)
