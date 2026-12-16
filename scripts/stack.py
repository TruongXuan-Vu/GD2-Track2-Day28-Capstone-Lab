"""Điều khiển toàn hệ thống vin-day28 (Makefile chỉ gọi script này).

Một nguồn sự thật cho danh sách file compose và profile. Chạy được trên Linux, macOS, Windows.
  python scripts/stack.py config|up|stop|status|clean [--yes]
EMBED_PROFILE=light (biến môi trường hoặc dòng EMBED_PROFILE=light trong .env) dùng embedding ONNX nhẹ thay vLLM.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROJECT = "vin-day28"
PROFILES = ["data", "observability"]
BASE_FILES = ["compose.yaml", "compose.models.yaml"]
LIGHT_FILE = "compose.models.light.yaml"
REST_FILES = ["services/mcp/compose.mcp.yml", "compose.agent-stack.yaml", "compose.observability.yaml"]
# Chặng 1: hạ tầng + gateway phải chạy trước khi cấp virtual key (agent-api/pipeline cần key)
STAGE1 = ["postgres", "minio", "minio-init", "qdrant", "kafka", "vllm-embedding", "litellm"]

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")  # console Windows mặc định cp1252
    sys.stderr.reconfigure(encoding="utf-8")


def read_env(path: Path) -> dict[str, str]:
    values = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip().strip("\"'")
    return values


def embed_profile() -> str:
    value = os.environ.get("EMBED_PROFILE") or read_env(ROOT / ".env").get("EMBED_PROFILE") or "vllm"
    if value not in ("vllm", "light"):
        raise SystemExit(f"EMBED_PROFILE phải là vllm hoặc light, nhận {value!r}")
    return value


def compose_files() -> list[str]:
    files = BASE_FILES + ([LIGHT_FILE] if embed_profile() == "light" else []) + REST_FILES
    return files


def compose_cmd(*args: str) -> list[str]:
    cmd = ["docker", "compose", "-p", PROJECT]
    for file in compose_files():
        cmd += ["-f", file]
    for profile in PROFILES:
        cmd += ["--profile", profile]
    return cmd + list(args)


def compose(*args: str, check: bool = True, capture: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(compose_cmd(*args), cwd=ROOT, check=check, text=True, encoding="utf-8",
                          capture_output=capture)


def config_json() -> dict:
    return json.loads(compose("config", "--format", "json", capture=True).stdout)


def one_shot(service: dict) -> bool:
    return service.get("restart") == "no"


def cmd_config(_args) -> int:
    compose("config", "--quiet")
    services = config_json()["services"]
    jobs = sorted(name for name, svc in services.items() if one_shot(svc))
    long_running = sorted(name for name, svc in services.items() if not one_shot(svc))
    print(f"EMBED_PROFILE={embed_profile()}  files={' '.join(compose_files())}")
    print(f"{len(long_running)} container chạy lâu: {', '.join(long_running)}")
    print(f"{len(jobs)} job chạy một lần: {', '.join(jobs)}")
    return 0


def set_env_value(path: Path, name: str, value: str) -> None:
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if not line.startswith(name + "=")]
    path.write_text("\n".join(lines + [f"{name}={value}"]) + "\n", encoding="utf-8")


def check_llm_env() -> None:
    path = ROOT / ".llm.env"
    if not path.exists():
        path.write_text((ROOT / ".llm.env.example").read_text(encoding="utf-8"), encoding="utf-8")
        if os.name != "nt":
            path.chmod(0o600)
    values = read_env(path)
    if values.get("LLM_MODEL") and values.get("LLM_API_KEY"):
        return
    message = ".llm.env thiếu LLM_MODEL hoặc LLM_API_KEY: điền khóa nhà cung cấp của bạn rồi chạy lại make up."
    if os.environ.get("ALLOW_NO_LLM_KEY") == "1":  # chỉ để thử hạ tầng; /chat sẽ lỗi
        print("CẢNH BÁO:", message, "(tiếp tục vì ALLOW_NO_LLM_KEY=1)")
        return
    raise SystemExit(message)


def ensure_model() -> None:
    light = embed_profile() == "light"
    lock = ROOT / "models" / ("minilm-onnx" if light else "minilm") / "model-lock.json"
    if lock.exists():
        return
    print("Chưa có mô hình embedding, tải về ./models (chỉ một lần)...")
    command = "download-light-curl" if light else "download"
    if subprocess.run([sys.executable, "scripts/models.py", command], cwd=ROOT).returncode != 0:
        raise SystemExit("Tải mô hình lỗi. Cài phụ thuộc: pip install -r requirements-models.txt rồi chạy make models.")


def write_prometheus_secrets() -> None:
    """Prometheus không đọc biến môi trường trong prometheus.yml: ghi token ra file, mount read-only."""
    env = read_env(ROOT / ".env")
    folder = ROOT / ".secrets" / "prometheus"
    folder.mkdir(parents=True, exist_ok=True)
    for filename, name in (("metrics_token", "METRICS_TOKEN"), ("qdrant_api_key", "QDRANT_API_KEY")):
        path = folder / filename
        path.write_text(env[name], encoding="utf-8")
        if os.name != "nt":
            # shortcut: 0644 vì Prometheus chạy uid 65534 phải đọc được; .secrets/ gitignored, chỉ máy cục bộ
            path.chmod(0o644)


def wait_ready(services: list[str] | None = None, timeout: float = 900) -> None:
    """Chờ service chạy lâu healthy và job thoát mã 0. (--wait của compose coi job đã thoát là lỗi.)"""
    spec = config_json()["services"]
    names = services or list(spec)
    deadline = time.monotonic() + timeout
    while True:
        rows = {}
        for line in compose("ps", "-a", "--format", "json", capture=True).stdout.splitlines():
            line = line.strip()
            if line:
                for row in (json.loads(line) if line.startswith("[") else [json.loads(line)]):
                    rows[row["Service"]] = row
        pending, failed = [], []
        for name in names:
            row = rows.get(name)
            if row is None:
                pending.append(f"{name}(chưa tạo)")
            elif one_shot(spec[name]):
                if row["State"] == "exited" and row.get("ExitCode") != 0:
                    failed.append(f"{name} thoát mã {row.get('ExitCode')}")
                elif row["State"] != "exited":
                    pending.append(name)
            elif row["State"] in ("exited", "dead") or row.get("Health") == "unhealthy":
                failed.append(f"{name} {row['State']} {row.get('Health', '')}".strip())
            elif row["State"] != "running" or row.get("Health") not in ("healthy", ""):
                pending.append(name)
        if failed:
            raise RuntimeError("Service lỗi: " + ", ".join(failed))
        if not pending:
            return
        if time.monotonic() > deadline:
            raise RuntimeError("Hết thời gian chờ: " + ", ".join(pending))
        time.sleep(5)


def cmd_up(_args) -> int:
    if subprocess.run(["docker", "info"], capture_output=True).returncode != 0:
        raise SystemExit("Docker chưa chạy.")
    check_llm_env()
    if subprocess.run([sys.executable, "scripts/init_env.py"], cwd=ROOT).returncode != 0:
        raise SystemExit("Sinh .env lỗi.")
    if os.environ.get("EMBED_PROFILE"):  # ghi lại để make up/status lần sau dùng cùng cấu hình
        set_env_value(ROOT / ".env", "EMBED_PROFILE", embed_profile())
    ensure_model()
    write_prometheus_secrets()
    up = ["up", "-d", "--build", "--remove-orphans"]
    print(f"[1/3] Hạ tầng + gateway: {', '.join(STAGE1)}")
    compose(*up, *STAGE1)
    wait_ready(STAGE1)
    print("[2/3] Cấp virtual key LiteLLM (idempotent)")
    sys.path.insert(0, str(Path(__file__).parent))
    import models
    models.provision_keys()
    print("[3/3] Toàn bộ service")
    compose(*up)
    wait_ready()
    print("Mọi service healthy, mọi job thoát mã 0.")
    return cmd_status(_args)


def cmd_stop(_args) -> int:
    compose("stop")
    return 0


def cmd_status(_args) -> int:
    compose("ps", "-a", "--format", "table {{.Service}}\t{{.State}}\t{{.Status}}\t{{.Ports}}")
    ids = compose("ps", "-q", capture=True).stdout.split()
    if ids:
        subprocess.run(["docker", "stats", "--no-stream", "--format",
                        "table {{.Name}}\t{{.MemUsage}}\t{{.CPUPerc}}", *ids], check=False)
    return 0


def cmd_clean(args) -> int:
    if not args.yes:
        answer = input(f"Xóa toàn bộ container VÀ volume của {PROJECT} (mất dữ liệu)? gõ 'yes': ")
        if answer.strip() != "yes":
            print("Đã hủy.")
            return 1
    compose("down", "-v", "--remove-orphans")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["config", "up", "stop", "status", "clean"])
    parser.add_argument("--yes", action="store_true", help="clean: không hỏi lại")
    args = parser.parse_args()
    commands = {"config": cmd_config, "up": cmd_up, "stop": cmd_stop, "status": cmd_status, "clean": cmd_clean}
    try:
        return commands[args.command](args)
    except subprocess.CalledProcessError as error:
        print(f"Lệnh docker compose lỗi (mã {error.returncode}). Xem: docker compose -p {PROJECT} logs <service>",
              file=sys.stderr)
        return error.returncode or 1
    except (ValueError, RuntimeError) as error:  # models.ApiError là RuntimeError, đã che thân phản hồi
        print(f"Lỗi: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
