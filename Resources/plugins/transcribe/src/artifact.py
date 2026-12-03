"""Pinned SheetSage2, MERT-v2-FullSong, and Whisper weights: download, import, verify."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import urllib.error
import urllib.request

from plugin_rpc import JOB_FAILED, NOT_SET_UP, Job, PluginError

SHEETSAGE_REPO = "m-a-p/SheetSage2"
SHEETSAGE_REVISION = "eab522a8168e8b8b8c4856bf8609cd86198f01fe"
SHEETSAGE_DIR = "sheetsage2"

MERT_REPO = "m-a-p/MERT-v2-FullSong"
MERT_REVISION = "d8ba1c745e733b3908ce6ad16ebeb17ac7600a42"
MERT_DIR = "mert-v2"

WHISPER_REPO = "mlx-community/whisper-large-v3-turbo"
WHISPER_REVISION = "a4aaeec0636e6fef84abdcbe3544cb2bf7e9f6fb"
WHISPER_DIR = "whisper-large-v3-turbo"

# (local relative path under data/, repo, revision, repo filename, size in bytes, digest)
# LFS files are checked by sha256, small git files by git blob sha1 ("git:" prefix).
FILES: tuple[tuple[str, str, str, str, int, str], ...] = (
    (f"{SHEETSAGE_DIR}/config.json", SHEETSAGE_REPO, SHEETSAGE_REVISION, "config.json",
     2_060, "git:e8eb3dc877ce5dcac60b3570e343634e0afbc44e"),
    (f"{SHEETSAGE_DIR}/model.safetensors", SHEETSAGE_REPO, SHEETSAGE_REVISION, "model.safetensors",
     228_738_564, "b235f68091a5f5b644000f2b5acb57d1e70432aca2b34ab1b9cf27236e1f4274"),
    (f"{MERT_DIR}/config.json", MERT_REPO, MERT_REVISION, "config.json",
     882, "git:e6adbdaf587c162a7d1e03a252372f90ce0efe8f"),
    (f"{MERT_DIR}/model.safetensors", MERT_REPO, MERT_REVISION, "model.safetensors",
     2_529_812_848, "e6dd2ab187d6dd62b6521cd7d8f932e237acf0c5757745a7232082e28391350d"),
    (f"{WHISPER_DIR}/config.json", WHISPER_REPO, WHISPER_REVISION, "config.json",
     268, "git:6ac9a52a28f70a2e5681c250a470eca6e9c8cc3e"),
    (f"{WHISPER_DIR}/weights.safetensors", WHISPER_REPO, WHISPER_REVISION, "weights.safetensors",
     1_613_977_612, "951ed3fc1203e6a62467abb2144a96ce7eafca8fa77e3704fdb8635ff3e7f8a6"),
)

MARKER = "verified.json"
MODELS = [
    {"repo": SHEETSAGE_REPO, "revision": SHEETSAGE_REVISION},
    {"repo": MERT_REPO, "revision": MERT_REVISION},
    {"repo": WHISPER_REPO, "revision": WHISPER_REVISION},
]


def sheetsage_path(data: Path) -> Path:
    return data / SHEETSAGE_DIR


def mert_path(data: Path) -> Path:
    return data / MERT_DIR


def whisper_path(data: Path) -> Path:
    return data / WHISPER_DIR


def _tracked(data: Path) -> dict[str, Path]:
    return {rel: data / rel for rel, *_ in FILES}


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
    return {
        "ready": ready,
        "missing": missing,
        "data": str(data),
        "message": "SongTranscribe is ready" if ready else "SongTranscribe weights are not set up",
    }


def require_ready(data: Path) -> None:
    if not status(data)["ready"]:
        raise PluginError(NOT_SET_UP, "SongTranscribe weights are not set up")


def _download(url: str, name: str, target: Path, size: int, expected: str,
              job: Job, done_before: int, total: int) -> None:
    partial = target.with_name(target.name + ".part")
    have = partial.stat().st_size if partial.is_file() else 0
    if have > size:
        partial.unlink()
        have = 0
    headers = {"User-Agent": "songtranscribe-plugin/1"}
    if have:
        headers["Range"] = f"bytes={have}-"
    try:
        response = urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60)
        if have and getattr(response, "status", 200) != 206:
            have = 0
        with response, partial.open("ab" if have else "wb") as output:
            done = have
            while block := response.read(4 * 1024 * 1024):
                job.check()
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
    """Fetch and verify SheetSage2, MERT2, and Whisper weights into `data/`."""
    total = sum(size for *_, size, _ in FILES)
    done = 0
    for rel, repo, rev, repo_file, size, expected in FILES:
        target = data / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        job.progress("verify weights", done / total, rel)
        if not _valid(target, size, expected, job):
            source = import_from / rel if import_from else None
            if source is not None and _valid(source, size, expected, job):
                temporary = target.with_name(target.name + ".part")
                temporary.unlink(missing_ok=True)
                try:
                    os.link(source, temporary)
                except OSError:
                    shutil.copyfile(source, temporary)
                os.replace(temporary, target)
            else:
                url = f"https://huggingface.co/{repo}/resolve/{rev}/{repo_file}"
                _download(url, rel, target, size, expected, job, done, total)
        done += size
    marker = {key: _fingerprint(path) for key, path in _tracked(data).items()}
    (data / MARKER).write_text(json.dumps(marker, indent=2) + "\n", encoding="utf-8")
    job.progress("done", 1.0)
    return status(data)
