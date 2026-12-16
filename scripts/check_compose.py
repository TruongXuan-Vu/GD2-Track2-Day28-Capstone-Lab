"""Kiểm cấu hình compose gộp: mọi service có mem_limit, cổng chỉ bind 127.0.0.1 trong 28101-28116,
service chạy lâu có healthcheck. Dùng: python scripts/check_compose.py (thoát 1 nếu vi phạm)."""
from __future__ import annotations

import sys

PORT_RANGE = range(28101, 28117)


def problems(config: dict) -> list[str]:
    found = []
    for name, svc in sorted(config.get("services", {}).items()):
        if not svc.get("mem_limit"):
            found.append(f"{name}: thiếu mem_limit")
        for port in svc.get("ports", []):
            host_ip, published = port.get("host_ip"), port.get("published")
            if host_ip != "127.0.0.1":
                found.append(f"{name}: cổng {published} bind {host_ip or '0.0.0.0'} thay vì 127.0.0.1")
            if not published or int(published) not in PORT_RANGE:
                found.append(f"{name}: cổng host {published} ngoài dải 28101-28116")
        one_shot = svc.get("restart") == "no"
        healthcheck = svc.get("healthcheck") or {}
        if not one_shot and (not healthcheck or healthcheck.get("disable")):
            found.append(f"{name}: service chạy lâu thiếu healthcheck")
    return found


def main() -> int:
    from stack import config_json

    found = problems(config_json())
    for line in found:
        print("FAIL", line)
    print("check_compose:", "OK" if not found else f"{len(found)} vi phạm")
    return 1 if found else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
