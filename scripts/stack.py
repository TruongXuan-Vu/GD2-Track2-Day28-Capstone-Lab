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
    commands = {"config": cmd_config, "stop": cmd_stop, "status": cmd_status, "clean": cmd_clean}
    if args.command == "up":
        from up import cmd_up  # tách riêng: logic khởi động theo chặng
        return cmd_up(args)
    try:
        return commands[args.command](args)
    except subprocess.CalledProcessError as error:
        print(f"Lệnh docker compose lỗi (mã {error.returncode}).", file=sys.stderr)
        return error.returncode or 1


if __name__ == "__main__":
    raise SystemExit(main())
