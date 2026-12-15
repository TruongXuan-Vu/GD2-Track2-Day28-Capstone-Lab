import contextlib
import hashlib
import importlib.util
import io
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("model_curl", Path(__file__).resolve().parents[1] / "scripts/download_models_curl.py")
download = importlib.util.module_from_spec(spec)
spec.loader.exec_module(download)


class ArtifactIntegrityTests(unittest.TestCase):
    def test_git_blob_and_lfs_digest_validation(self):
        data = b"official test artifact"
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "artifact"
            path.write_bytes(data)
            git = SimpleNamespace(size=len(data), lfs=None, blob_id=hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest())
            lfs = SimpleNamespace(size=len(data), lfs=SimpleNamespace(sha256=hashlib.sha256(data).hexdigest()))
            self.assertTrue(download.matches(path, git))
            self.assertTrue(download.matches(path, lfs))
            path.write_bytes(b"X" * len(data))
            self.assertFalse(download.matches(path, git))
            self.assertFalse(download.matches(path, lfs))
            path.write_bytes(b"short")
            self.assertFalse(download.matches(path, lfs))

    def test_range_assembly_resume_and_complete_tls_body(self):
        data = b"0123456789"
        def fetch(args, **kwargs):
            start, end = map(int, args[args.index("--range") + 1].split("-"))
            Path(args[args.index("--dump-header") + 1]).write_text(f"HTTP/1.1 206 Partial Content\nContent-Range: bytes {start}-{end}/{len(data)}\n")
            Path(args[args.index("--output") + 1]).write_bytes(data[start:end + 1])
            return SimpleNamespace(returncode=56)  # Complete body, absent TLS close_notify.
        with tempfile.TemporaryDirectory() as folder, patch.object(download, "BLOCK", 4), \
             patch.object(download.subprocess, "run", side_effect=fetch) as curl:
            target = Path(folder) / "artifact.partial"
            with contextlib.redirect_stdout(io.StringIO()):
                download.download_ranges("curl", "https://example.invalid/model?download=true", target, len(data))
                self.assertEqual(target.read_bytes(), data)
                self.assertEqual(curl.call_count, 3)
                download.download_ranges("curl", "https://example.invalid/model?download=true", target, len(data))
            self.assertEqual(curl.call_count, 3)

    def test_wrong_content_range_is_rejected(self):
        def fetch(args, **kwargs):
            Path(args[args.index("--dump-header") + 1]).write_text("HTTP/1.1 206\nContent-Range: bytes 10-13/8\n")
            Path(args[args.index("--output") + 1]).write_bytes(b"ABCD")
            return SimpleNamespace(returncode=0)
        with tempfile.TemporaryDirectory() as folder, patch.object(download, "BLOCK", 4), \
             patch.object(download.subprocess, "run", side_effect=fetch), self.assertRaises(RuntimeError):
            download.download_ranges("curl", "https://example.invalid/model?download=true", Path(folder) / "bad", 8)
