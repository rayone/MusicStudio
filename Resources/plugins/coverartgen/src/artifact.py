"""Pinned 4-bit Z-Image-Turbo weights (mflux layout): download, import, verify."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import urllib.error
import urllib.request

from plugin_rpc import JOB_FAILED, NOT_SET_UP, Job, PluginError

REPO = "mflux-community/z-image-turbo-mflux-q4"
REVISION = "f427e257d8e6ffa03edd4d9ac554a05809da456c"
MODEL_DIR = "z-image-turbo-q4"

# path in the repo -> (size in bytes, digest). LFS files are checked by sha256, small git
# files by their git blob sha1 ("git:" prefix), exactly as the Hub lists them.
FILES = {
    "text_encoder/0.safetensors": (2_135_435_241, "ecf4b7e89098b92e79e8910ff6ddef8e7fbc1c5d6dffc930faf903bde06c9d07"),
    "text_encoder/1.safetensors": (127_582_075, "8b32bbec7881a83ca6f9de71c131c20881447e31f1d46cebb2d3720591026be8"),
    "text_encoder/model.safetensors.index.json": (51_332, "git:cc4b89edc0ce82cda966bc89f67896edeefa749e"),
    "tokenizer/chat_template.jinja": (4_168, "git:01be9b307daa2d425f7c168c9fb145a286e0afb4"),
    "tokenizer/tokenizer.json": (11_422_650, "be75606093db2094d7cd20f3c2f385c212750648bd6ea4fb2bf507a6a4c55506"),
    "tokenizer/tokenizer_config.json": (692, "git:9a87e3822403fb40a9524bb75edb66c6f0585750"),
    "transformer/0.safetensors": (2_140_225_820, "6dd1c55ab672d2148171b13b9c6e719465aecf12743ccb6d97d5ee1978f7e9ba"),
    "transformer/1.safetensors": (1_323_528_823, "135062103c799495abe92f9966b163f39498b590a2244954679c0d709acb8b61"),
    "transformer/model.safetensors.index.json": (61_606, "git:1455bc3cbf51198d9b5fbf50eb2d9e0b6d43e995"),
    "vae/0.safetensors": (164_654_177, "531f8197f218382e2f5d300bee1a0b42edbc50ad7f181e37e994b9d1ca471a58"),
    "vae/model.safetensors.index.json": (17_378, "git:33dfe32850bad435088bd6cfb11aa6adfdbaa585"),
}
MARKER = "verified.json"

# Style LoRA applied on top of the weights (Z-Aesthetic-Pro v1.15), pinned like them.
LORA_REPO = "bunnycore/Z-Art-2.1"
LORA_REVISION = "62bd545365203bed671ee42ebf523c580ad0ff88"
LORA_NAME = "Z-Aesthetic-Pro-v1_15.safetensors"
LORA_SIZE = 198_509_280
LORA_SHA256 = "e43852c155506f55459269bfe69bbaa8c6fba189f18bd6aab0c70b0542de434c"
LORA_DIR = "loras"
MODELS = [{"repo": REPO, "revision": REVISION}, {"repo": LORA_REPO, "revision": LORA_REVISION}]


def model_path(data: Path) -> Path:
    return data / MODEL_DIR


def lora_path(data: Path) -> Path:
    return data / LORA_DIR / LORA_NAME


def _tracked(data: Path) -> dict[str, Path]:
    """Marker key -> file, for every file setup verifies."""
    root = model_path(data)
    return {**{name: root / name for name in FILES}, f"{LORA_DIR}/{LORA_NAME}": lora_path(data)}


def _digest(path: Path, expected: str, job: Job | None) -> str:
    if expected.startswith("git:"):
        body = path.read_bytes()
        return "git:" + hashlib.sha1(b"blob " + str(len(body)).encode() + b"\0" + body).hexdigest()
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(8 * 1024 * 1024), b""):
            if job is not None:
                job.check()
            digest.update(block)
    return digest.hexdigest()


def _valid(path: Path, size: int, expected: str, job: Job | None) -> bool:
    return path.is_file() and path.stat().st_size == size and _digest(path, expected, job) == expected


def _fingerprint(path: Path) -> dict | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns}


def status(data: Path) -> dict:
    """Ready once setup has verified every file and none has changed since (no hashing)."""
    tracked = _tracked(data)
    try:
        recorded = json.loads((data / MARKER).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        recorded = {}
    missing = [key for key, path in tracked.items()
               if _fingerprint(path) is None or recorded.get(key) != _fingerprint(path)]
    ready = not missing
    return {"ready": ready, "missing": missing, "data": str(data),
            "message": "CoverArtGen is ready" if ready else "CoverArtGen weights are not set up"}


def require_ready(data: Path) -> None:
    if not status(data)["ready"]:
        raise PluginError(NOT_SET_UP, "CoverArtGen weights are not set up")


def _download(url: str, name: str, target: Path, size: int, expected: str, job: Job, done_before: int, total: int) -> None:
    partial = target.with_name(target.name + ".part")
    have = partial.stat().st_size if partial.is_file() else 0
    if have > size:
        partial.unlink()
        have = 0
    headers = {"User-Agent": "coverartgen-plugin/1"}
    if have:
        headers["Range"] = f"bytes={have}-"
    try:
        response = urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60)
        if have and getattr(response, "status", 200) != 206:
            have = 0  # server ignored the range: start over
        with response, partial.open("ab" if have else "wb") as output:
            done = have
            while block := response.read(4 * 1024 * 1024):
                output.write(block)
                done += len(block)
                job.progress("download weights", (done_before + done) / total, name)
    except (OSError, urllib.error.URLError) as error:
        raise PluginError(JOB_FAILED, f"Download failed for {name}") from error
    if partial.stat().st_size != size or _digest(partial, expected, job) != expected:
        partial.unlink(missing_ok=True)
        raise PluginError(JOB_FAILED, f"Verification failed for {name}")
    os.replace(partial, target)


def setup(data: Path, job: Job, import_from: Path | None = None) -> dict:
    """Fetch every file into `data`, each verified against its pinned digest: the weights in
    z-image-turbo-q4 and the LoRA in loras. `import_from` is a folder with the same layout
    whose verified files are reused instead of downloading."""
    root = model_path(data)
    files = [(name, root / name, size, digest, f"https://huggingface.co/{REPO}/resolve/{REVISION}/{name}")
             for name, (size, digest) in FILES.items()]
    files.append((f"{LORA_DIR}/{LORA_NAME}", lora_path(data), LORA_SIZE, LORA_SHA256,
                  f"https://huggingface.co/{LORA_REPO}/resolve/{LORA_REVISION}/{LORA_NAME}"))
    total = sum(size for _, _, size, _, _ in files)
    done = 0
    for name, target, size, expected, url in files:
        target.parent.mkdir(parents=True, exist_ok=True)
        job.progress("verify weights", done / total, name)
        if not _valid(target, size, expected, job):
            source = import_from / name if import_from else None
            if source is not None and _valid(source, size, expected, job):
                temporary = target.with_name(target.name + ".part")
                temporary.unlink(missing_ok=True)
                try:
                    os.link(source, temporary)
                except OSError:
                    shutil.copyfile(source, temporary)
                os.replace(temporary, target)
            else:
                _download(url, name, target, size, expected, job, done, total)
        done += size
    marker = {key: _fingerprint(path) for key, path in _tracked(data).items()}
    (data / MARKER).write_text(json.dumps(marker, indent=2) + "\n", encoding="utf-8")
    job.progress("done", 1.0)
    return status(data)
