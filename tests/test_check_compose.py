"""Test offline cho scripts/check_compose.py (không cần Docker)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from check_compose import problems  # noqa: E402

GOOD = {"mem_limit": "512m", "healthcheck": {"test": ["CMD", "true"]},
        "ports": [{"host_ip": "127.0.0.1", "published": "28101", "target": 8000}]}


class CheckComposeTests(unittest.TestCase):
    def test_clean_config_passes(self):
        self.assertEqual(problems({"services": {"a": GOOD, "job": {"mem_limit": "1m", "restart": "no"}}}), [])

    def test_each_violation_is_reported(self):
        bad = {"ports": [{"host_ip": "", "published": "8080", "target": 80}]}
        found = problems({"services": {"b": bad}})
        self.assertEqual(len(found), 4)  # mem_limit, bind, dải cổng, healthcheck
        self.assertTrue(all(line.startswith("b:") for line in found))

    def test_disabled_healthcheck_counts_as_missing(self):
        svc = dict(GOOD, healthcheck={"disable": True})
        self.assertEqual(problems({"services": {"c": svc}}), ["c: service chạy lâu thiếu healthcheck"])


if __name__ == "__main__":
    unittest.main()
