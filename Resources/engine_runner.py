"""Runs a music engine plugin (docs/ENGINE_PLUGINS.md) for one song, in the engine's own
Python environment, and turns its progress into the worker's progress events.

Engines ship as source in the app bundle (Resources/engines/<id>/) and are installed by the
app's setup into <engines dir>/<id>/<version>/ with their own venv. An install is complete
when its `.installed` marker exists. Engines are found from their manifests, so a new engine
needs no change here: its manifest's `engine.family` names the model family it serves.
"""
from __future__ import annotations

from collections import deque
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile
import time
from typing import Callable

# Standalone progress lines from plugin_rpc.run_once: "[render] 40% chunk 2"
_PROGRESS = re.compile(r"^\[(?P<stage>[a-z]+)\](?: (?P<pct>\d+)%)?(?: (?P<msg>.*))?$")


def bundled_engines(bundle_dir: Path) -> dict[str, dict]:
    """Engine manifests shipped with this build, by the model family each one serves."""
    found: dict[str, dict] = {}
    if bundle_dir.is_dir():
        for folder in sorted(bundle_dir.iterdir()):
            try:
                manifest = json.loads((folder / "plugin.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            engine = manifest.get("engine")
            if isinstance(engine, dict) and engine.get("family"):
                found[engine["family"]] = manifest
    return found


def installed_folder(engines_dir: Path, bundle_dir: Path, family: str) -> tuple[Path, dict] | None:
    """(version folder, manifest) of the family's installed engine, or None when it is not
    installed at the version bundled with this build."""
    manifest = bundled_engines(bundle_dir).get(family)
    if manifest is None:
        return None
    folder = engines_dir / manifest["id"] / manifest["version"]
    ready = (folder / ".installed").is_file() and (folder / "venv" / "bin" / "python3").is_file()
    return (folder, manifest) if ready else None


def engine_problem(engines_dir: Path, bundle_dir: Path, family: str) -> str | None:
    """None when the family's engine is installed; otherwise a one-line reason."""
    manifest = bundled_engines(bundle_dir).get(family)
    if manifest is None:
        return f"This build has no music engine for {family} models"
    if installed_folder(engines_dir, bundle_dir, family) is None:
        return f"The {manifest['name']} engine is not installed; reopen MusicStudio to install it"
    return None


def _invoke_engine(*, family: str, method: str, expected_schema: str, params: dict,
                   engines_dir: Path, bundle_dir: Path, emit: Callable[..., None],
                   job_id: int | None) -> tuple[str, dict]:
    found = installed_folder(engines_dir, bundle_dir, family)
    if found is None:
        raise RuntimeError(engine_problem(engines_dir, bundle_dir, family))
    folder, manifest = found
    engine = manifest["name"]
    if method not in (manifest.get("capabilities") or ["music.generate"]):
        raise RuntimeError(f"The {engine} engine does not support {method}")
    steps = int((params.get("options") or {}).get("steps") or 0)
    env = {**os.environ, "PLUGIN_HOME": str(folder), "PLUGIN_DATA": str(folder.parent / "data"),
           "PYTHONUNBUFFERED": "1", "HF_HUB_DISABLE_PROGRESS_BARS": "1", "TQDM_DISABLE": "1"}
    workdir = Path(tempfile.mkdtemp(prefix="music-generate-"))
    params_file, result_file = workdir / "params.json", workdir / "result.json"
    params_file.write_text(json.dumps(params), encoding="utf-8")
    tail: deque[str] = deque(maxlen=30)
    previous = signal.getsignal(signal.SIGTERM)
    try:
        # The result goes to a file: a second pipe nobody reads could fill and stall the engine.
        with result_file.open("w", encoding="utf-8") as result_out:
            # Own process group: YuE2's plugin starts lyra.cli as a child, so stopping only the
            # plugin would leave lyra running on the GPU.
            proc = subprocess.Popen(
                [str(folder / "venv" / "bin" / "python3"), "src/plugin.py", method, str(params_file)],
                cwd=folder, env=env, stdout=result_out, stderr=subprocess.PIPE, text=True, bufsize=1,
                start_new_session=True)

            # Stopping the worker (the app's Stop button) must stop the engine too, or it keeps
            # the GPU busy after the job is gone.
            def stop(signum, frame):
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                # The worker exits next, before the `finally` below runs: clean up here.
                for f in (params_file, result_file):
                    f.unlink(missing_ok=True)
                try:
                    workdir.rmdir()
                except OSError:
                    pass
                signal.signal(signal.SIGTERM, previous)
                if callable(previous):
                    previous(signum, frame)
                else:
                    os.kill(os.getpid(), signal.SIGTERM)

            signal.signal(signal.SIGTERM, stop)
            relay_state: dict = {"tokens_started": None}
            for raw in proc.stderr:
                line = raw.strip()
                if line:
                    tail.append(line)
                    _relay(line, steps, emit, relay_state)
            proc.wait()
        reply = None
        for text in reversed(result_file.read_text(encoding="utf-8").splitlines()):
            try:
                reply = json.loads(text)
                break
            except ValueError:
                continue
    finally:
        signal.signal(signal.SIGTERM, previous)
        for f in (params_file, result_file):
            f.unlink(missing_ok=True)
        workdir.rmdir()

    if proc.returncode != 0 or not isinstance(reply, dict) or "error" in reply:
        error = reply.get("error") if isinstance(reply, dict) else None
        detail = error.get("message") if isinstance(error, dict) else (tail[-1] if tail else f"exit {proc.returncode}")
        message = f"{engine} failed: {detail}"[:500]
        emit("error", component="worker", level="error", message=message, job_id=job_id)
        raise RuntimeError(message)
    if reply.get("schema") != expected_schema:
        raise RuntimeError(f"{engine} returned an unknown result version: {reply.get('schema')}")
    return engine, reply


def run_engine(*, family: str, params: dict, engines_dir: Path, bundle_dir: Path,
               emit: Callable[..., None], label: str, job_id: int | None) -> dict:
    """Runs music.generate once and returns its result. Raises RuntimeError on failure."""
    engine, reply = _invoke_engine(
        family=family, method="music.generate", expected_schema="music.generate/1",
        params=params, engines_dir=engines_dir, bundle_dir=bundle_dir, emit=emit, job_id=job_id,
    )
    emit("log", component="model", level="info",
         message=f"{label} [{engine}] Finished: {reply['duration_sec']:.1f} s of audio in {reply['elapsed_sec']:.1f} s",
         detail=json.dumps(reply.get("stages") or {}))
    return reply


def run_engine_plan(*, family: str, params: dict, engines_dir: Path, bundle_dir: Path,
                    emit: Callable[..., None], job_id: int | None = None) -> dict:
    """Runs music.plan once (symbolic score only) and returns its result."""
    engine, reply = _invoke_engine(
        family=family, method="music.plan", expected_schema="music.plan/1",
        params=params, engines_dir=engines_dir, bundle_dir=bundle_dir, emit=emit, job_id=job_id,
    )
    emit("log", component="cot", level="info",
         message=f"[{engine}] Composed symbolic score in {reply['elapsed_sec']:.1f} s",
         detail=json.dumps(reply.get("stages") or {}))
    return reply


def _relay(line: str, steps: int, emit: Callable[..., None], state: dict) -> None:
    """One engine stderr line -> the progress or log event the app already understands.
    Engines report contract stages (plan, tokens, render, decode); the message says which
    kind of progress it is: "N/M frames" while writing tokens, "chunk N" while rendering."""
    m = _PROGRESS.match(line)
    if not m:
        emit("log", component="model", level="debug", message=line)
        return
    stage, message = m.group("stage"), (m.group("msg") or "").strip()
    fraction = int(m.group("pct")) / 100 if m.group("pct") else None
    if stage == "plan":
        emit("progress", component="cot", level="info", stage="plan", message=message)
    elif stage == "tokens":
        frames = re.search(r"(\d+)/(\d+) frames", message)
        if frames:
            now = time.monotonic()
            state["tokens_started"] = state["tokens_started"] or now
            frame, total = int(frames.group(1)), int(frames.group(2))
            fps = frame / max(now - state["tokens_started"], 1e-6)
            emit("progress", component="ar", level="debug", stage="ar", frame=frame,
                 max_frames=total, fps=round(fps, 1), message=message)
        else:
            emit("progress", component="ar", level="debug", stage="semantic", message=message)
    elif stage == "render":
        chunk = re.search(r"\bchunk (\d+)", message)
        if chunk:
            emit("progress", component="flow", level="debug", stage="dit", chunk=int(chunk.group(1)), message=message)
        else:
            step = round(fraction * steps) if fraction is not None and steps else None
            emit("progress", component="nar", level="debug", stage="nar", step=step,
                 total_steps=steps or None, message=message)
    elif stage == "decode":
        emit("progress", component="vae", level="info", stage="vae", message=message)
    else:
        emit("log", component="model", level="info", message=f"[{stage}] {message}".strip())
