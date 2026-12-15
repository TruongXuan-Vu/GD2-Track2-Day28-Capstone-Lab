"""Offline, OpenAI-compatible quantized MiniLM serving on CPU."""
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
from threading import Lock
from typing import Literal

import numpy as np
import onnxruntime as ort
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from tokenizers import Tokenizer

MODEL_PATH = Path(os.environ.get("MODEL_DIRECTORY", "/models/minilm"))
inference_lock = Lock()


def mean_pool(tokens, mask):
    if tokens.ndim != 3 or tokens.shape[-1] != 384 or tokens.shape[:2] != np.asarray(mask).shape:
        raise ValueError("Invalid token embedding shape")
    mask = np.asarray(mask, dtype=np.float32)[..., None]
    pooled = (tokens * mask).sum(axis=1) / np.maximum(mask.sum(axis=1), 1e-9)
    # Unit normalization keeps cosine search stable; Qdrant uses cosine too.
    pooled /= np.maximum(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-12)
    if pooled.shape[-1] != 384 or not np.isfinite(pooled).all():
        raise ValueError("Invalid model output")
    return pooled


@asynccontextmanager
async def lifespan(app):
    manifest = json.loads((MODEL_PATH / "model-lock.json").read_text())
    if manifest.get("backend") != "onnx" or manifest.get("dimensions") != 384:
        raise RuntimeError("Expected a completed 384-dimensional ONNX model download")
    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    options.inter_op_num_threads = 1
    app.state.session = ort.InferenceSession(
        str(MODEL_PATH / "onnx/model_quint8_avx2.onnx"), sess_options=options,
        providers=["CPUExecutionProvider"],
    )
    app.state.tokenizer = Tokenizer.from_file(str(MODEL_PATH / "tokenizer.json"))
    app.state.inputs = {item.name for item in app.state.session.get_inputs()}
    yield
    del app.state.session


app = FastAPI(lifespan=lifespan)


class EmbeddingRequest(BaseModel):
    model: Literal["embed"]
    input: str | list[str]
    encoding_format: Literal["float"] = "float"
    dimensions: Literal[384] | None = None


@app.get("/health")
def health():
    return {"status": "ok", "backend": "onnx-cpu", "dimensions": 384}


@app.get("/v1/models")
def models():
    return {"object": "list", "data": [{"id": "embed", "object": "model", "owned_by": "local"}]}


@app.post("/v1/embeddings")
def embed(body: EmbeddingRequest):
    texts = [body.input] if isinstance(body.input, str) else body.input
    if not 1 <= len(texts) <= 16 or any(not text.strip() or len(text) > 32000 for text in texts):
        raise HTTPException(422, "Provide 1 to 16 nonempty texts of at most 32000 characters")
    data = []
    token_count = 0
    # Serialize requests and evaluate each text separately to bound peak RAM.
    with inference_lock:
        for index, text in enumerate(texts):
            encoded = app.state.tokenizer.encode(text)
            if len(encoded.ids) > 512:
                raise HTTPException(422, "Text exceeds 512 tokens; split it into smaller chunks")
            token_count += len(encoded.ids)
            arrays = {"input_ids": np.array([encoded.ids], dtype=np.int64),
                      "attention_mask": np.array([encoded.attention_mask], dtype=np.int64),
                      "token_type_ids": np.array([encoded.type_ids], dtype=np.int64)}
            outputs = app.state.session.run(None, {k: v for k, v in arrays.items() if k in app.state.inputs})
            vector = mean_pool(outputs[0], arrays["attention_mask"])[0]
            data.append({"object": "embedding", "index": index, "embedding": vector.tolist()})
    return {"object": "list", "model": "embed", "data": data,
            "usage": {"prompt_tokens": token_count, "total_tokens": token_count}}
