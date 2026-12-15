"""Download pinned public ONNX artifacts with curl/IPv4 and verify HF hashes."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed

from huggingface_hub import HfApi

ROOT = Path(__file__).resolve().parents[1]
FILES = ("config.json", "tokenizer.json", "1_Pooling/config.json", "onnx/model_quint8_avx2.onnx")
BLOCK = 1024 * 1024


def download_ranges(curl, url, partial, size):
    """Resume small independent HTTP ranges when long TLS transfers are cut off."""
    chunks = partial.with_name(partial.name + ".chunks")
    chunks.mkdir(exist_ok=True)
    count = (size + BLOCK - 1) // BLOCK

    def fetch(index):
        start, end = index * BLOCK, min((index + 1) * BLOCK, size) - 1
        path = chunks / f"{index:05d}"
        expected = end - start + 1
        if path.exists() and path.stat().st_size == expected:
            return
        temporary, headers = path.with_suffix(".tmp"), path.with_suffix(".headers")
        for attempt in range(4):
            result = subprocess.run([
                curl, "-4", "--http1.1", "--location", "--fail", "--connect-timeout", "15",
                "--max-time", "90", "--silent", "--show-error", "--range", f"{start}-{end}",
                "--max-filesize", str(max(expected, 8192)), "--dump-header", str(headers),
                "--output", str(temporary), url + f"&range_start={start}&attempt={attempt}",
            ], capture_output=True)
            received = temporary.stat().st_size if temporary.exists() else 0
            response_headers = headers.read_text(errors="replace").lower() if headers.exists() else ""
            correct_range = f"content-range: bytes {start}-{end}/{size}" in response_headers
            whole_small_file = count == 1 and received == size
            # Some TLS peers close without close_notify after the full body.
            # Exact range/length plus the final official digest still verify it.
            if received == expected and (correct_range or whole_small_file):
                temporary.replace(path)
                return
        raise RuntimeError(f"Artifact block {index + 1}/{count} failed after 4 transfer attempts")

    with ThreadPoolExecutor(max_workers=6) as pool:
        pending = [pool.submit(fetch, index) for index in range(count)]
        for done, future in enumerate(as_completed(pending), 1):
            future.result()
            if done % 8 == 0 or done == count:
                print(f"Verified transfer ranges: {done}/{count}", flush=True)
    with partial.open("wb") as output:
        for index in range(count):
            with (chunks / f"{index:05d}").open("rb") as source:
                shutil.copyfileobj(source, output)


def matches(path, metadata):
    if not path.is_file() or path.stat().st_size != metadata.size:
        return False
    with path.open("rb") as stream:
        if metadata.lfs:
            return hashlib.file_digest(stream, "sha256").hexdigest() == metadata.lfs.sha256
        digest = hashlib.sha1(b"blob " + str(metadata.size).encode() + b"\0")
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
        return digest.hexdigest() == metadata.blob_id


def download():
    config = json.loads((ROOT / "config/embedding-model.lock.json").read_text())
    revision = os.environ.get("EMBED_MODEL_REVISION", config["revision"])
    # Public metadata only: never send a cached Hugging Face credential.
    info = HfApi(token=False).model_info(config["model"], revision=revision, files_metadata=True, timeout=30)
    metadata = {row.rfilename: row for row in info.siblings}
    destination = ROOT / "models/minilm-onnx"
    curl = shutil.which("curl.exe" if os.name == "nt" else "curl")
    if not curl:
        raise RuntimeError("curl is required for the IPv4 download transport")
    for filename in FILES:
        path = destination / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        if matches(path, metadata[filename]):
            print(f"Verified cached artifact: {filename}", flush=True)
            continue
        partial = path.with_name(path.name + ".partial")
        print(f"Downloading {filename} ({metadata[filename].size} bytes)", flush=True)
        url = f"https://huggingface.co/{config['model']}/resolve/{info.sha}/{filename}?download=true"
        download_ranges(curl, url, partial, metadata[filename].size)
        if not matches(partial, metadata[filename]):
            raise ValueError(f"Official artifact checksum mismatch: {filename}")
        partial.replace(path)
        print(f"Verified official checksum: {filename}", flush=True)
    if json.loads((destination / "config.json").read_text())["hidden_size"] != 384:
        raise ValueError("Expected 384-dimensional model")
    checksums = {}
    for filename in FILES:
        with (destination / filename).open("rb") as stream:
            checksums[filename] = hashlib.file_digest(stream, "sha256").hexdigest()
    manifest = {"model": config["model"], "revision": info.sha, "dimensions": 384,
                "backend": "onnx", "transport": "curl-ipv4", "sha256": checksums}
    (destination / "model-lock.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print("ONNX model ready; all artifacts match official Hugging Face hashes.", flush=True)


if __name__ == "__main__":
    download()
