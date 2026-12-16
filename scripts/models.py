"""Section 3 model stack operations. Never print credentials or provider errors."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
MODEL_ID = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
MODEL_DIR = ROOT / "models" / "minilm"
SERVICES = {
    "agent-api": (["llm", "embed"], 1.0),
    "research-agent": (["llm", "embed"], 0.5),
    "pipeline": (["embed"], 0.05),
    "mcp-knowledge": (["embed"], 0.05),
}
# Giá trị key sinh sẵn trong .env (scripts/init_env.py); compose đọc đúng các biến này.
KEY_ENV = {
    "agent-api": "AGENT_LITELLM_API_KEY",
    "research-agent": "RESEARCH_LITELLM_API_KEY",
    "pipeline": "PIPELINE_EMBED_API_KEY",
    "mcp-knowledge": "KNOWLEDGE_EMBED_API_KEY",
}
# require_key_mcp_access_defined: key chỉ gọi được MCP server được cấp ở đây
MCP_GRANTS = {
    "agent-api": ["mcp_data", "mcp_knowledge", "mcp_actions"],
    "research-agent": ["mcp_knowledge"],
}


def read_env(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    result = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise ValueError(f"Invalid env assignment in {path.name}")
        key, value = line.split("=", 1)
        result[key.strip()] = value.strip().strip("\"'")
    return result


def private_write(path: Path, content: str) -> None:
    """Create once, restrict Unix permissions; do not overwrite existing secrets."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as file:
        file.write(content)


def init() -> None:
    path = ROOT / ".env"
    values = read_env(path)
    updates = {}
    if not values.get("LITELLM_MASTER_KEY"):
        updates["LITELLM_MASTER_KEY"] = "sk-" + secrets.token_hex(24)
    if not values.get("LITELLM_DB_PASSWORD"):
        updates["LITELLM_DB_PASSWORD"] = secrets.token_hex(24)
    if updates:
        # Preserve all team settings; replace only empty model-stack variables.
        old_lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
        old_lines = [line for line in old_lines if line.split("=", 1)[0].strip() not in updates]
        content = "\n".join(old_lines + [f"{key}={val}" for key, val in updates.items()]) + "\n"
        if path.exists():
            path.write_text(content, encoding="utf-8")
            if os.name != "nt":
                path.chmod(0o600)
        else:
            private_write(path, content)
    llm = ROOT / ".llm.env"
    if not llm.exists():
        private_write(llm, "# Set a provider-qualified model and your own API key.\n"
                      "LLM_MODEL=openrouter/openai/gpt-4o-mini\nLLM_API_KEY=\n")
    print("Local env files ready; edit .llm.env with your provider key. Existing secrets preserved.")


def download(light: bool = False) -> None:
    from huggingface_hub import HfApi, snapshot_download

    destination = ROOT / "models" / "minilm-onnx" if light else MODEL_DIR
    lock = destination / "model-lock.json"
    revision = os.environ.get("EMBED_MODEL_REVISION")
    shared_lock = ROOT / "config" / "embedding-model.lock.json"
    if not revision and shared_lock.exists():
        revision = json.loads(shared_lock.read_text(encoding="utf-8"))["revision"]
    if lock.exists():
        revision = revision or json.loads(lock.read_text(encoding="utf-8"))["revision"]
    revision = HfApi().model_info(MODEL_ID, revision=revision or "main").sha
    snapshot_download(
        MODEL_ID, revision=revision, local_dir=destination,
        allow_patterns=(["config.json", "tokenizer.json", "1_Pooling/config.json", "onnx/model_quint8_avx2.onnx"] if light else
                        ["*.json", "*.safetensors", "tokenizer.*", "sentencepiece.bpe.model", "*.txt", "1_Pooling/*"]),
    )
    config = json.loads((destination / "config.json").read_text(encoding="utf-8"))
    if config.get("hidden_size") != 384:
        raise ValueError("Downloaded model must have 384 dimensions")
    weights = list(destination.glob("onnx/model_quint8_avx2.onnx" if light else "*.safetensors"))
    if not weights:
        raise ValueError("Model weights missing")
    checksums = {}
    for file in sorted(destination.rglob("*")):
        if file.is_file() and ".cache" not in file.parts and file != lock:
            with file.open("rb") as stream:
                checksums[file.relative_to(destination).as_posix()] = hashlib.file_digest(stream, "sha256").hexdigest()
    lock.write_text(json.dumps({"model": MODEL_ID, "revision": revision, "dimensions": 384,
                                "backend": "onnx" if light else "vllm",
                                "sha256": checksums}, indent=2) + "\n", encoding="utf-8")
    print(f"Model ready: {MODEL_ID}, revision {revision}, dimensions 384")


class ApiError(RuntimeError):
    def __init__(self, status: int):
        self.status = status
        super().__init__(f"Gateway HTTP {status}; response body suppressed to protect secrets")


class Gateway:
    def __init__(self, base: str, key: str):
        self.base = base.rstrip("/")
        self.key = key

    def request(self, path: str, body=None, raw=False):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        request = urllib.request.Request(self.base + path, data=data, headers={
            "Authorization": "Bearer " + self.key, "Content-Type": "application/json",
        })
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                value = response.read().decode("utf-8")
        except urllib.error.HTTPError as error:
            raise ApiError(error.code) from None
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            raise RuntimeError("Gateway unavailable or request timed out") from None
        return value if raw else json.loads(value)


def master_gateway() -> Gateway:
    env = read_env(ROOT / ".env")
    key = os.environ.get("LITELLM_MASTER_KEY") or env.get("LITELLM_MASTER_KEY")
    if not key:
        raise ValueError("Missing master key; run init first")
    return Gateway(os.environ.get("LITELLM_BASE_URL", "http://127.0.0.1:28108"), key)


def service_key(service: str) -> str:
    key = read_env(ROOT / ".env").get(KEY_ENV[service])
    if not key:
        raise ValueError(f"{KEY_ENV[service]} trống trong .env; chạy python scripts/init_env.py")
    return key


def mcp_server_ids(master: Gateway) -> dict[str, str]:
    rows = master.request("/v1/mcp/server")
    ids = {row.get("server_name"): row.get("server_id") for row in rows if isinstance(row, dict)}
    missing = {name for grants in MCP_GRANTS.values() for name in grants} - {k for k, v in ids.items() if v}
    if missing:
        raise RuntimeError(f"LiteLLM chưa nạp MCP server: {', '.join(sorted(missing))}")
    return ids


def provision_keys() -> None:
    """Idempotent: đăng ký đúng giá trị key trong .env vào LiteLLM; key đã có thì chỉ cập nhật quyền/ngân sách."""
    master = master_gateway()
    servers = mcp_server_ids(master)
    for service, (models, budget) in SERVICES.items():
        key = service_key(service)
        alias = "day28-" + service
        body = {"key": key, "key_alias": alias, "models": models, "max_budget": budget,
                "metadata": {"service": service}}
        if service in MCP_GRANTS:
            body["object_permission"] = {"mcp_servers": [servers[name] for name in MCP_GRANTS[service]]}
        try:
            Gateway(master.base, key).request("/key/info")  # chính key tự hỏi: không đưa key vào URL
            exists = True
        except ApiError as error:
            if error.status not in (400, 401, 403, 404):
                raise
            exists = False
        if exists:
            # Không gửi key_alias khi cập nhật: alias đã gắn với key này
            master.request("/key/update", {k: v for k, v in body.items() if k != "key_alias"})
            print(f"{service}: key đã có, cập nhật quyền và ngân sách USD {budget:.2f}")
            continue
        try:  # .env đổi key nhưng DB còn key cũ cùng alias: xóa key cũ để alias không trùng
            master.request("/key/delete", {"key_aliases": [alias]})
        except ApiError:
            pass
        # Không đặt duration: ngân sách trọn đời, không tự reset khi chạy lại
        master.request("/key/generate", body)
        print(f"{service}: đã đăng ký virtual key, ngân sách USD {budget:.2f}")


def validate_embeddings(response: dict, count: int) -> None:
    rows = response.get("data", [])
    if len(rows) != count or sorted(row.get("index", -1) for row in rows) != list(range(count)):
        raise ValueError("Embedding batch size/index mismatch")
    for row in rows:
        vec = row.get("embedding", [])
        if len(vec) != 384 or any(type(x) not in (int, float) or not math.isfinite(x) for x in vec):
            raise ValueError("Embedding must contain exactly 384 finite numbers")
        if not any(x != 0 for x in vec):
            raise ValueError("Embedding vector is zero")


def verify() -> None:
    started = time.monotonic()
    master = master_gateway()
    checks = []
    master.request("/health/liveliness")
    checks.append("gateway_liveness")
    try:
        Gateway(master.base, "invalid-key-for-auth-probe").request("/v1/models")
    except ApiError as error:
        if error.status != 401:
            raise
    else:
        raise AssertionError("Gateway accepted invalid key")
    checks.append("invalid_key_401")
    model_names = {row["id"] for row in master.request("/v1/models")["data"]}
    if not {"llm", "embed"} <= model_names:
        raise AssertionError("Required model aliases missing")
    checks.append("model_aliases")
    clients = {}
    for service in SERVICES:
        clients[service] = Gateway(master.base, service_key(service))
    texts = ["Ai được phê duyệt hạn mức tín dụng?", "Điều kiện nâng hạn mức cho khách hàng."]
    for service in ("pipeline", "mcp-knowledge"):
        validate_embeddings(clients[service].request("/v1/embeddings", {
            "model": "embed", "input": texts, "encoding_format": "float",
        }), len(texts))
        checks.append(service + "_embedding_384")
    semantic_texts = [
        "Ai phê duyệt nâng hạn mức tín dụng?",
        "Who approves a credit limit increase?",
        "Việc nâng hạn mức tín dụng phải được người có thẩm quyền phê duyệt.",
        "Hướng dẫn thay mực và vệ sinh máy in.",
        "Lịch nghỉ lễ của nhân viên.",
    ]
    semantic = clients["mcp-knowledge"].request("/v1/embeddings", {
        "model": "embed", "input": semantic_texts, "encoding_format": "float",
    })
    validate_embeddings(semantic, len(semantic_texts))
    vectors = [row["embedding"] for row in sorted(semantic["data"], key=lambda row: row["index"])]
    def cosine(left, right):
        return sum(a * b for a, b in zip(left, right)) / math.sqrt(sum(a * a for a in left) * sum(b * b for b in right))
    semantic_scores = [[round(cosine(query, doc), 6) for doc in vectors[2:]] for query in vectors[:2]]
    if any(max(range(3), key=lambda i: scores[i]) != 0 for scores in semantic_scores):
        raise AssertionError("Vietnamese/cross-language semantic retrieval probe failed")
    checks.append("vietnamese_and_english_semantic_retrieval_probe")
    for service in ("pipeline", "mcp-knowledge"):
        try:
            clients[service].request("/v1/chat/completions", {
                "model": "llm", "messages": [{"role": "user", "content": "Xin chào"}], "max_tokens": 64,
            })
        except ApiError as error:
            if error.status not in (401, 403):
                raise
        else:
            raise AssertionError("Embedding-only key was allowed to use chat")
        checks.append(service + "_chat_denied")
    for service in ("agent-api", "research-agent"):
        reply = clients[service].request("/v1/chat/completions", {
            "model": "llm", "messages": [{"role": "user", "content": "Chào tôi bằng tiếng Việt, một câu."}],
            "temperature": 0, "max_tokens": 4096,
        })
        if not (reply["choices"][0]["message"].get("content") or "").strip():
            raise AssertionError("Chat answer is empty")
        checks.append(service + "_chat_nonempty")
    # Exercise actual function-calling protocol without writing business data.
    tools = [{"type": "function", "function": {"name": "describe_dataset", "description": "Mô tả dữ liệu",
              "parameters": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}}}]
    messages = [{"role": "user", "content": "Dùng công cụ mô tả dữ liệu crm.accounts."}]
    reply = clients["agent-api"].request("/v1/chat/completions", {
        "model": "llm", "messages": messages, "tools": tools,
        "tool_choice": {"type": "function", "function": {"name": "describe_dataset"}},
        "temperature": 0, "max_tokens": 4096,
    })
    message = reply["choices"][0]["message"]
    calls = message.get("tool_calls", [])
    if len(calls) != 1 or calls[0]["function"]["name"] != "describe_dataset":
        raise AssertionError("Model failed function calling")
    if json.loads(calls[0]["function"]["arguments"]).get("name") != "crm.accounts":
        raise AssertionError("Tool arguments do not match the question")
    # Synthetic tool result is explicitly a protocol probe, not CRM evidence.
    messages += [{"role": "assistant", "content": message.get("content"), "tool_calls": calls},
                 {"role": "tool", "tool_call_id": calls[0]["id"], "content": '{"probe":true,"columns":["id","credit_vnd"]}'}]
    final = clients["agent-api"].request("/v1/chat/completions", {
        "model": "llm", "messages": messages, "tools": tools, "tool_choice": "none", "max_tokens": 4096,
    })
    if not (final["choices"][0]["message"].get("content") or "").strip():
        raise AssertionError("Model failed tool-result roundtrip")
    checks.append("function_call_roundtrip_protocol_probe")
    metrics = master.request("/metrics/", raw=True)
    if "litellm_" not in metrics:
        raise AssertionError("LiteLLM metrics missing")
    checks.append("prometheus_metrics")
    report = {"time_utc": datetime.now(timezone.utc).isoformat(), "scope": "section-3-live-models",
              "checks": checks, "passed": len(checks), "seconds": round(time.monotonic() - started, 3),
              "semantic_probe": {"synthetic_texts": True, "languages": ["vi", "en"], "cosine_scores": semantic_scores},
              "note": "Real gateway/provider checks; synthetic tool result only for protocol probe. Not full CP1 or acceptance suite."}
    path = ROOT / "evidence" / ("models-live-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + ".json")
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


def compose(action: str, light: bool = False) -> None:
    if action == "up":
        env = read_env(ROOT / ".llm.env")
        if not env.get("LLM_MODEL") or not env.get("LLM_API_KEY"):
            raise ValueError("Fill LLM_MODEL and LLM_API_KEY in .llm.env before startup")
        destination = ROOT / "models" / "minilm-onnx" if light else MODEL_DIR
        if not (destination / "model-lock.json").exists():
            raise ValueError("Download the embedding model first")
    args = {"up": ["up", "-d", "--wait", "--wait-timeout", "900"],
            "stop": ["stop"], "status": ["ps"]}[action]
    files = ["-f", "compose.models.yaml", "-f", "compose.models.dev.yaml"]
    if light:
        files += ["-f", "compose.models.light.yaml"]
        if action == "up":
            args.append("--build")
    subprocess.run(["docker", "compose", *files, *args],
                   cwd=ROOT, check=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["init", "download", "download-light", "download-light-curl", "up", "up-light", "keys", "verify", "status", "stop"])
    args = parser.parse_args()
    try:
        commands = {"init": init, "download": download, "keys": provision_keys, "verify": verify}
        if args.command in commands:
            commands[args.command]()
        elif args.command == "download-light":
            download(light=True)
        elif args.command == "download-light-curl":
            from download_models_curl import download as download_curl
            download_curl()
        elif args.command == "up-light":
            compose("up", light=True)
        else:
            compose(args.command)
    except (ApiError, ValueError, RuntimeError) as error:
        print(str(error), file=sys.stderr)
        return 1
    except Exception as error:
        # Provider/SDK exceptions can include headers, URLs and credentials.
        print(f"Operation failed ({type(error).__name__}); details suppressed. See docs/MODELS.md.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
