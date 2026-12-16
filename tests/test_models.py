"""Offline checks; these do not claim real LLM or Docker availability."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, MagicMock
import urllib.error

import yaml

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("models_ops", ROOT / "scripts" / "models.py")
ops = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ops)


class ModelsTests(unittest.TestCase):
    def test_embedding_contract(self):
        ops.validate_embeddings({"data": [{"index": 0, "embedding": [0.1] * 384}]}, 1)

    def test_reject_invalid_vectors_and_indices(self):
        for vector in ([0.1] * 383, [0] * 384, [float("nan")] * 384, [True] * 384, ["x"] * 384):
            with self.subTest(kind=str(type(vector[0]))), self.assertRaises(ValueError):
                ops.validate_embeddings({"data": [{"index": 0, "embedding": vector}]}, 1)
        with self.assertRaises(ValueError):
            ops.validate_embeddings({"data": [{"index": 2, "embedding": [0.1] * 384}]}, 1)

    def test_batch_size_checked(self):
        with self.assertRaises(ValueError):
            ops.validate_embeddings({"data": []}, 2)

    def test_download_uses_shared_revision_and_records_checksums(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            destination = root / "models" / "minilm"
            destination.mkdir(parents=True)
            (root / "config").mkdir()
            (root / "config" / "embedding-model.lock.json").write_text('{"revision":"pinned-revision"}')
            (destination / "config.json").write_text('{"hidden_size":384}')
            (destination / "model.safetensors").write_bytes(b"unit-test-weight-placeholder")
            with patch.object(ops, "ROOT", root), patch.object(ops, "MODEL_DIR", destination), \
                 patch.dict(ops.os.environ, {}, clear=True), \
                 patch("huggingface_hub.HfApi") as api, patch("huggingface_hub.snapshot_download") as snapshot:
                api.return_value.model_info.return_value.sha = "resolved-revision"
                with contextlib.redirect_stdout(io.StringIO()):
                    ops.download()
                self.assertEqual(api.return_value.model_info.call_args.kwargs["revision"], "pinned-revision")
                self.assertEqual(snapshot.call_args.kwargs["revision"], "resolved-revision")
            lock = json.loads((destination / "model-lock.json").read_text())
            self.assertEqual(lock["dimensions"], 384)
            self.assertEqual(len(lock["sha256"]["model.safetensors"]), 64)

    def test_init_preserves_secrets_and_team_settings(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(ops, "ROOT", Path(directory)):
            env = Path(directory) / ".env"
            env.write_text("TEAM_SETTING=keep\nLITELLM_MASTER_KEY=\n", encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                ops.init()
                first = env.read_text(encoding="utf-8")
                llm = Path(directory) / ".llm.env"
                llm.write_text("LLM_MODEL=chosen\nLLM_API_KEY=private-test-value\n", encoding="utf-8")
                ops.init()
            self.assertEqual(first, env.read_text(encoding="utf-8"))
            self.assertIn("TEAM_SETTING=keep", first)
            self.assertTrue(ops.read_env(env)["LITELLM_MASTER_KEY"].startswith("sk-"))
            self.assertIn("private-test-value", llm.read_text(encoding="utf-8"))

    def test_secret_file_never_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "private.env"
            ops.private_write(path, "original")
            with self.assertRaises(FileExistsError):
                ops.private_write(path, "changed")
            self.assertEqual(path.read_text(), "original")

    def test_service_keys_budget_and_idempotency(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(ops, "ROOT", Path(directory)):
            (Path(directory) / ".env").write_text("".join(
                f"{name}=sk-test-only-{service}\n" for service, name in ops.KEY_ENV.items()))
            master = MagicMock()
            master.base = "http://gateway"
            servers = [{"server_name": n, "server_id": "id-" + n} for n in ("mcp_data", "mcp_knowledge", "mcp_actions")]
            master.request.side_effect = lambda path, body=None: servers if path == "/v1/mcp/server" else {}
            with patch.object(ops, "master_gateway", return_value=master), patch.object(ops, "Gateway") as client:
                client.return_value.request.side_effect = ops.ApiError(401)  # lần 1: key chưa có trong LiteLLM
                with contextlib.redirect_stdout(io.StringIO()) as output:
                    ops.provision_keys()
                    client.return_value.request.side_effect = None  # lần 2: key đã có
                    ops.provision_keys()
                self.assertNotIn("sk-test", output.getvalue())
                paths = [c.args[0] for c in master.request.call_args_list]
                self.assertEqual(paths.count("/key/generate"), 4)
                self.assertEqual(paths.count("/key/update"), 4)
                generated = [c.args[1] for c in master.request.call_args_list if c.args[0] == "/key/generate"]
                for body, (service, (models, budget)) in zip(generated, ops.SERVICES.items()):
                    self.assertEqual(body["key"], f"sk-test-only-{service}")
                    self.assertEqual(body["models"], models)
                    self.assertEqual(body["max_budget"], budget)
                    self.assertNotIn("budget_duration", body)
                    grants = body.get("object_permission", {}).get("mcp_servers")
                    self.assertEqual(grants, ["id-" + n for n in ops.MCP_GRANTS[service]] if service in ops.MCP_GRANTS else None)

    def test_http_error_does_not_leak_body_or_key(self):
        error = urllib.error.HTTPError("http://gateway", 401, "sensitive", {}, io.BytesIO(b"secret-body"))
        with patch.object(ops.urllib.request, "urlopen", side_effect=error):
            with self.assertRaises(ops.ApiError) as caught:
                ops.Gateway("http://gateway", "private-token").request("/v1/models")
        self.assertEqual(caught.exception.status, 401)
        self.assertNotIn("secret-body", str(caught.exception))
        self.assertNotIn("private-token", str(caught.exception))

    def test_disconnected_gateway_has_retryable_sanitized_error(self):
        with patch.object(ops.urllib.request, "urlopen", side_effect=ConnectionResetError("private internal detail")):
            with self.assertRaises(RuntimeError) as caught:
                ops.Gateway("http://gateway", "private-token").request("/health/liveliness")
        self.assertNotIn("private internal detail", str(caught.exception))

    def test_start_requires_credentials_before_docker(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(ops, "ROOT", Path(directory)):
            with patch.object(ops.subprocess, "run") as docker:
                with self.assertRaises(ValueError):
                    ops.compose("up")
                docker.assert_not_called()

    def test_yaml_routes_and_embedding_cost(self):
        config = yaml.safe_load((ROOT / "config/litellm/config.yaml").read_text(encoding="utf-8"))
        routes = {row["model_name"]: row for row in config["model_list"]}
        self.assertEqual(set(routes), {"llm", "embed"})
        self.assertEqual(routes["llm"]["litellm_params"]["api_key"], "os.environ/LLM_API_KEY")
        self.assertEqual(routes["llm"]["litellm_params"]["model"], "os.environ/LLM_MODEL")
        self.assertEqual(routes["embed"]["model_info"], {
            "mode": "embedding", "input_cost_per_token": 0, "output_cost_per_token": 0})

    def test_embedding_network_and_offline_weights(self):
        config = yaml.safe_load((ROOT / "compose.models.yaml").read_text())
        embedding = config["services"]["vllm-embedding"]
        self.assertNotIn("ports", embedding)
        self.assertEqual(embedding["networks"], ["models"])
        self.assertTrue(config["networks"]["models"]["internal"])
        self.assertTrue(embedding["volumes"][0].endswith(":ro"))
        self.assertEqual(embedding["environment"]["HF_HUB_OFFLINE"], "1")
        for service in config["services"].values():
            self.assertIn("mem_limit", service)
        self.assertEqual(config["services"]["litellm"]["env_file"], [".llm.env"])
        self.assertTrue(config["services"]["litellm"]["ports"][0].startswith("127.0.0.1:"))

    def test_single_config_has_tracing_and_mcp(self):
        # Một config duy nhất: bật Langfuse không được làm mất /mcp
        config = yaml.safe_load((ROOT / "config/litellm/config.yaml").read_text(encoding="utf-8"))
        self.assertIn("langfuse_otel", config["litellm_settings"]["callbacks"])
        self.assertEqual(set(config["mcp_servers"]), {"mcp_data", "mcp_knowledge", "mcp_actions"})
        self.assertTrue(config["general_settings"]["require_key_mcp_access_defined"])

    def test_light_override_preserves_embedding_contract(self):
        config = yaml.safe_load((ROOT / "compose.models.light.yaml").read_text())
        embedding = config["services"]["vllm-embedding"]
        self.assertEqual(embedding["mem_limit"], "1500m")
        self.assertEqual(embedding["user"], "65534:65534")
        self.assertTrue(embedding["read_only"])
        self.assertEqual(embedding["tmpfs"], ["/tmp:size=64m,noexec,nosuid"])
        self.assertEqual(embedding["volumes"], ["./models/minilm-onnx:/models/minilm:ro"])
        self.assertNotIn("ports", embedding)
        self.assertNotIn("networks", embedding)  # Inherit internal models network.

    def test_gateway_sends_unicode_json_and_authorization(self):
        response = MagicMock()
        response.__enter__.return_value.read.return_value = b'{"ok":true}'
        with patch.object(ops.urllib.request, "urlopen", return_value=response) as opener:
            result = ops.Gateway("http://gateway/", "test-token").request("/v1/embeddings", {"input": "tiếng Việt"})
        request = opener.call_args.args[0]
        self.assertEqual(request.full_url, "http://gateway/v1/embeddings")
        self.assertEqual(request.get_header("Authorization"), "Bearer test-token")
        self.assertEqual(json.loads(request.data)["input"], "tiếng Việt")
        self.assertTrue(result["ok"])


if __name__ == "__main__":
    unittest.main()
