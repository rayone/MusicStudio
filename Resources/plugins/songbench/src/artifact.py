"""Pinned SongBench and MuQ weights: download, import from an existing install, verify."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import urllib.error
import urllib.request

from plugin_rpc import JOB_FAILED, NOT_SET_UP, Job, PluginError

SONGBENCH_REVISION = "9361b55ebff3fffcefbbc9a4653936ae6789c3c8"
MUQ_REPO = "OpenMuQ/MuQ-large-msd-iter"
MUQ_REVISION = "0562a57814f6f8bbd9fdea0a25921a2fce1a841a"

# file name in data/ -> (url, size in bytes, sha256)
WEIGHTS = {
    "songbench.safetensors": (
        f"https://raw.githubusercontent.com/Tencent/SongBench/{SONGBENCH_REVISION}/ckpt/songbench.safetensors",
        100_808_636, "ca27966a6d2b3312587b9e1d53ee3adf6bde8ac68a7d339e6f962206cbfde312"),
    "model.safetensors": (
        f"https://huggingface.co/{MUQ_REPO}/resolve/{MUQ_REVISION}/model.safetensors",
        1_333_825_096, "273febab2be02872c37d2c37e48a9d6c52c1c9392f3eeeabd498efa281ccb7a6"),
}
CONFIG_NAME = "config.json"
CONFIG_URL = f"https://huggingface.co/{MUQ_REPO}/resolve/{MUQ_REVISION}/config.json"
CONFIG_GIT_BLOB_SHA = "fec6c73f7b811281b440462fcf4d98c7953c3d94"
MARKER = "verified.json"
MODELS = [
    {"repo": "Tencent/SongBench", "revision": SONGBENCH_REVISION, "file": "ckpt/songbench.safetensors"},
    {"repo": MUQ_REPO, "revision": MUQ_REVISION, "file": "model.safetensors"},
]
_FILES = [*WEIGHTS, CONFIG_NAME]


def _sha256(path: Path, job: Job | None) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(8 * 1024 * 1024), b""):
            if job is not None:
                job.check()
            digest.update(block)
    return digest.hexdigest()


def _git_blob_sha(body: bytes) -> str:
    return hashlib.sha1(b"blob " + str(len(body)).encode() + b"\0" + body).hexdigest()


def _fingerprint(path: Path) -> dict | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns}


def status(data: Path) -> dict:
    """Ready once setup has verified every file and none has changed since. Cheap: the
    1.3 GB checkpoint is hashed by setup, not on every call."""
    try:
        recorded = json.loads((data / MARKER).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        recorded = {}
    missing = [name for name in _FILES
               if _fingerprint(data / name) is None or recorded.get(name) != _fingerprint(data / name)]
    ready = not missing
    return {"ready": ready, "missing": missing, "data": str(data),
            "message": "SongBench is ready" if ready else "SongBench weights are not set up"}


def require_ready(data: Path) -> None:
    if not status(data)["ready"]:
        raise PluginError(NOT_SET_UP, "SongBench weights are not set up")


def _place(source: Path, target: Path) -> None:
    """Hard-link a verified file from an existing install (no extra disk), else copy it."""
    temporary = target.with_name(target.name + ".part")
    temporary.unlink(missing_ok=True)
    try:
        os.link(source, temporary)
    except OSError:
        shutil.copyfile(source, temporary)
    os.replace(temporary, target)


def _download(url: str, target: Path, size: int, digest: str, job: Job) -> None:
    partial = target.with_name(target.name + ".part")
    have = partial.stat().st_size if partial.is_file() else 0
    if have > size:
        partial.unlink()
        have = 0
    headers = {"User-Agent": "songbench-plugin/1"}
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
                job.progress(f"download {target.name}", done / size)
    except (OSError, urllib.error.URLError) as error:
        raise PluginError(JOB_FAILED, f"Download failed for {target.name}") from error
    if partial.stat().st_size != size or _sha256(partial, job) != digest:
        partial.unlink(missing_ok=True)
        raise PluginError(JOB_FAILED, f"Verification failed for {target.name}")
    os.replace(partial, target)


def setup(data: Path, job: Job, import_from: Path | None = None) -> dict:
    """Fetch every file into data/, verified against its pinned digest. `import_from` is a
    folder holding the same files (an earlier install) to reuse instead of downloading."""
    data.mkdir(parents=True, exist_ok=True)
    for name, (url, size, digest) in WEIGHTS.items():
        target = data / name
        job.progress(f"verify {name}", None)
        if target.is_file() and target.stat().st_size == size and _sha256(target, job) == digest:
            continue
        source = import_from / name if import_from else None
        if source and source.is_file() and source.stat().st_size == size and _sha256(source, job) == digest:
            _place(source, target)
        else:
            _download(url, target, size, digest, job)
    config = data / CONFIG_NAME
    if not (config.is_file() and _git_blob_sha(config.read_bytes()) == CONFIG_GIT_BLOB_SHA):
        source = import_from / CONFIG_NAME if import_from else None
        body = source.read_bytes() if source and source.is_file() else b""
        if _git_blob_sha(body) != CONFIG_GIT_BLOB_SHA:
            try:
                body = urllib.request.urlopen(CONFIG_URL, timeout=60).read()
            except (OSError, urllib.error.URLError) as error:
                raise PluginError(JOB_FAILED, "Download failed for config.json") from error
        if _git_blob_sha(body) != CONFIG_GIT_BLOB_SHA:
            raise PluginError(JOB_FAILED, "Verification failed for config.json")
        config.write_bytes(body)
    marker = {name: _fingerprint(data / name) for name in _FILES}
    (data / MARKER).write_text(json.dumps(marker, indent=2) + "\n", encoding="utf-8")
    job.progress("done", 1.0)
    return status(data)
