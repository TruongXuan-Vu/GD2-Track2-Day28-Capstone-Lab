"""Optional lightweight backend tests: install services/embedding/requirements.txt."""
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[1]
AVAILABLE = all(importlib.util.find_spec(name) for name in ("numpy", "onnxruntime", "fastapi", "tokenizers"))
if AVAILABLE:
    import numpy as np
    from fastapi import HTTPException
    spec = importlib.util.spec_from_file_location("embedding_cpu", ROOT / "services/embedding/app.py")
    cpu = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cpu)


@unittest.skipUnless(AVAILABLE, "Install optional CPU embedding dependencies")
class LightweightEmbeddingTests(unittest.TestCase):
    def test_masked_mean_pooling_and_unit_normalization(self):
        tokens = np.zeros((1, 3, 384), dtype=np.float32)
        tokens[0, 0, 0] = 2
        tokens[0, 1, 1] = 2
        tokens[0, 2, :] = 100  # Padding must have no effect.
        result = cpu.mean_pool(tokens, [[1, 1, 0]])
        self.assertAlmostEqual(float(result[0, 0]), 2 ** -0.5, places=6)
        self.assertAlmostEqual(float(result[0, 1]), 2 ** -0.5, places=6)
        self.assertEqual(float(result[0, 2]), 0)
        self.assertAlmostEqual(float(np.linalg.norm(result[0])), 1, places=6)

    def test_reject_invalid_output_shapes(self):
        with self.assertRaises(ValueError):
            cpu.mean_pool(np.ones((1, 384)), [[1]])

    def test_input_validation(self):
        for value in ([], [" "], ["x"] * 17, "x" * 32001):
            with self.subTest(value=str(value)[:20]), self.assertRaises(HTTPException) as caught:
                cpu.embed(cpu.EmbeddingRequest(model="embed", input=value))
            self.assertEqual(caught.exception.status_code, 422)

    def test_openai_contract_with_synthetic_session(self):
        tokenizer, session = MagicMock(), MagicMock()
        encoded = MagicMock(ids=[1, 2], attention_mask=[1, 1], type_ids=[0, 0])
        tokenizer.encode.return_value = encoded
        session.run.return_value = [np.ones((1, 2, 384), dtype=np.float32)]
        cpu.app.state.tokenizer = tokenizer
        cpu.app.state.session = session
        cpu.app.state.inputs = {"input_ids", "attention_mask"}
        response = cpu.embed(cpu.EmbeddingRequest(model="embed", input=["a", "b"]))
        self.assertEqual(response["model"], "embed")
        self.assertEqual(response["usage"]["total_tokens"], 4)
        self.assertEqual([row["index"] for row in response["data"]], [0, 1])
        self.assertEqual(len(response["data"][0]["embedding"]), 384)
        self.assertEqual(set(session.run.call_args.args[1]), cpu.app.state.inputs)
        encoded.ids = list(range(513))
        with self.assertRaises(HTTPException):
            cpu.embed(cpu.EmbeddingRequest(model="embed", input="long"))


if __name__ == "__main__":
    unittest.main()
