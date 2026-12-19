"""Persistent JSON-RPC 2.0 client & staged batch runner for MusicStudio engines and plugins.

Every bundled music engine (`Resources/engines/<id>/`) and post-processing plugin
(`Resources/plugins/<id>/`) speaks protocol 1 (`src/plugin.py serve`, defined in
`Resources/plugins/sdk/plugin_rpc.py`). Keeping one `serve` process warm per stage
lets multi-song CLI generations and post-processing batches load each heavyweight
model once, process all N items back-to-back, and cleanly `unload` + `shutdown`
before the next stage loads its model.
"""
from __future__ import annotations

from collections import deque
import json
import os
from pathlib import Path
import signal
import subprocess
import threading
import time
from typing import Any, Callable


PLUGIN_ALIASES: dict[str, str] = {
    "songbench": "songbench",
    "song-bench": "songbench",
    "song_bench": "songbench",
    "soundbench": "songbench",
    "eval": "songbench",
    "evaluate": "songbench",
    "coverartgen": "coverartgen",
    "coverart": "coverartgen",
    "cover-art": "coverartgen",
    "cover_art": "coverartgen",
    "cover": "coverartgen",
}

# Post-processing plugins run in this order when `--plugins all` is requested:
# evaluators first (writes SB_* tags + DB rows), then cover art (reads tags and embeds artwork).
POST_PROCESS_CAPABILITIES: dict[str, str] = {
    "songbench": "evaluate.song",
    "coverartgen": "cover.generate",
}
POST_PROCESS_ORDER: tuple[str, ...] = ("songbench", "coverartgen")


class PluginRPCError(RuntimeError):
    """Error returned by a plugin or engine JSON-RPC session."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def default_plugins_dir(home_dir: Path) -> Path:
    custom = os.environ.get("MUSICSTUDIO_PLUGINS_DIR", "").strip()
    if custom:
        return Path(custom).expanduser().resolve()
    return (home_dir / "plugins").expanduser().resolve()


def _parse_version(ver: str) -> tuple[int, ...]:
    parts: list[int] = []
    for tok in str(ver).split("."):
        try:
            parts.append(int(tok))
        except ValueError:
            parts.append(0)
    return tuple(parts)


def bundled_plugins(bundle_dir: Path) -> dict[str, dict[str, Any]]:
    """Plugin manifests shipped with the app bundle (`Resources/plugins/<id>/plugin.json`)."""
    found: dict[str, dict[str, Any]] = {}
    if not bundle_dir.is_dir():
        return found
    for folder in sorted(bundle_dir.iterdir()):
        manifest_path = folder / "plugin.json"
        if not manifest_path.is_file():
            continue
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        pid = manifest.get("id")
        if isinstance(pid, str) and pid:
            found[pid] = manifest
    return found


def installed_plugin_folder(
    plugins_dir: Path,
    bundle_dir: Path,
    plugin_id: str,
) -> tuple[Path, dict[str, Any]] | None:
    """Return `(version_folder, manifest)` for an installed plugin, or None if not installed.

    Prefers the bundled version when installed; otherwise picks the highest installed version
    under `plugins_dir/<plugin_id>/<version>/` that has `.installed` + a runnable command.
    """
    bundled = bundled_plugins(bundle_dir).get(plugin_id)
    plugin_root = plugins_dir / plugin_id

    def _valid(folder: Path) -> tuple[Path, dict[str, Any]] | None:
        manifest_path = folder / "plugin.json"
        if not (folder / ".installed").is_file() or not manifest_path.is_file():
            return None
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        run_cmd = manifest.get("run") or ["venv/bin/python3", "src/plugin.py", "serve"]
        exe = folder / run_cmd[0]
        if not exe.is_file():
            return None
        return folder, manifest

    if bundled and bundled.get("version"):
        exact = _valid(plugin_root / str(bundled["version"]))
        if exact is not None:
            return exact

    if not plugin_root.is_dir():
        return None
    candidates: list[tuple[tuple[int, ...], Path, dict[str, Any]]] = []
    for child in plugin_root.iterdir():
        if not child.is_dir() or child.name == "data":
            continue
        hit = _valid(child)
        if hit is not None:
            ver = hit[1].get("version") or child.name
            candidates.append((_parse_version(str(ver)), hit[0], hit[1]))
    if not candidates:
        return None
    candidates.sort(key=lambda c: c[0], reverse=True)
    return candidates[0][1], candidates[0][2]


def discover_plugins(plugins_dir: Path, bundle_dir: Path) -> list[dict[str, Any]]:
    """Discover all bundled and installed plugins with install & post-process metadata."""
    bundled = bundled_plugins(bundle_dir)
    all_ids = set(bundled.keys())
    if plugins_dir.is_dir():
        for child in plugins_dir.iterdir():
            if child.is_dir() and not child.name.startswith("."):
                all_ids.add(child.name)

    results: list[dict[str, Any]] = []
    for pid in sorted(all_ids):
        inst = installed_plugin_folder(plugins_dir, bundle_dir, pid)
        manifest = inst[1] if inst is not None else bundled.get(pid) or {}
        if not manifest:
            continue
        caps = list(manifest.get("capabilities") or [])
        results.append({
            "id": pid,
            "name": manifest.get("name") or pid,
            "version": manifest.get("version") or "",
            "installed": inst is not None,
            "folder": str(inst[0]) if inst is not None else None,
            "capabilities": caps,
            "post_process": pid in POST_PROCESS_CAPABILITIES,
            "memory_estimate_bytes": manifest.get("memory_estimate_bytes"),
            "description": manifest.get("description") or "",
        })
    return results


def resolve_plugin_selection(
    plugins_spec: str | None,
    *,
    plugins_dir: Path,
    bundle_dir: Path,
    songbench: bool = False,
    cover_art: bool = False,
) -> list[str]:
    """Resolve `--plugins`, `--songbench`, and `--cover-art` into an ordered list of plugin IDs.

    Returns an empty list when no plugins were requested. Raises ValueError for unknown IDs
    or explicitly requested plugins that are not installed.
    """
    selected: list[str] = []
    raw = (plugins_spec or "").strip()
    tokens = [t.strip().lower() for t in raw.split(",") if t.strip()] if raw else []

    if songbench:
        tokens.append("songbench")
    if cover_art:
        tokens.append("coverartgen")

    if not tokens or tokens == ["none"] or tokens == ["off"]:
        return []

    installed_post = [
        pid for pid in POST_PROCESS_ORDER
        if installed_plugin_folder(plugins_dir, bundle_dir, pid) is not None
    ]

    for tok in tokens:
        if tok in ("none", "off"):
            continue
        if tok == "all":
            for pid in installed_post:
                if pid not in selected:
                    selected.append(pid)
            continue
        canonical = PLUGIN_ALIASES.get(tok, tok)
        if canonical not in POST_PROCESS_CAPABILITIES:
            valid = ", ".join(sorted(POST_PROCESS_CAPABILITIES.keys()))
            raise ValueError(f"Unknown post-processing plugin '{tok}'. Supported: {valid}, all, none")
        if installed_plugin_folder(plugins_dir, bundle_dir, canonical) is None:
            raise ValueError(
                f"Plugin '{canonical}' is not installed in {plugins_dir}. "
                f"Install it in MusicStudio Settings > Plugins first."
            )
        if canonical not in selected:
            selected.append(canonical)

    # Order canonically (e.g., songbench before coverartgen) so downstream plugins see upstream tags.
    order_rank = {pid: idx for idx, pid in enumerate(POST_PROCESS_ORDER)}
    selected.sort(key=lambda pid: order_rank.get(pid, 999))
    return selected


class PluginClient:
    """Persistent JSON-RPC 2.0 client talking to one engine or plugin `serve` process."""

    def __init__(
        self,
        *,
        folder: Path,
        manifest: dict[str, Any],
        on_stderr: Callable[[str], None] | None = None,
        extra_env: dict[str, str] | None = None,
    ) -> None:
        self.folder = Path(folder)
        self.manifest = manifest
        self.plugin_id = str(manifest.get("id") or self.folder.parent.name)
        self.name = str(manifest.get("name") or self.plugin_id)
        self._on_stderr = on_stderr
        self._extra_env = dict(extra_env or {})
        self._proc: subprocess.Popen[str] | None = None
        self._stderr_thread: threading.Thread | None = None
        self._stderr_tail: deque[str] = deque(maxlen=40)
        self._req_id = 0
        self.server_info: dict[str, Any] = {}

    @property
    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def start(self) -> dict[str, Any]:
        if self.is_running:
            return self.server_info
        run_cmd = list(self.manifest.get("run") or ["venv/bin/python3", "src/plugin.py", "serve"])
        cmd = [str(self.folder / run_cmd[0]), *run_cmd[1:]]
        env = {
            **os.environ,
            "PLUGIN_HOME": str(self.folder),
            "PLUGIN_DATA": str(self.folder.parent / "data"),
            "PYTHONUNBUFFERED": "1",
            "HF_HUB_DISABLE_PROGRESS_BARS": "1",
            "TQDM_DISABLE": "1",
            **self._extra_env,
        }
        self._stderr_tail.clear()
        self._proc = subprocess.Popen(
            cmd,
            cwd=self.folder,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            start_new_session=True,
        )
        self._stderr_thread = threading.Thread(target=self._drain_stderr, daemon=True)
        self._stderr_thread.start()
        try:
            self.server_info = self.call("initialize", {})
        except Exception:
            self.close(unload=False)
            raise
        return self.server_info

    def _drain_stderr(self) -> None:
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        try:
            for raw in proc.stderr:
                line = raw.rstrip("\r\n")
                if not line:
                    continue
                self._stderr_tail.append(line)
                if self._on_stderr is not None:
                    try:
                        self._on_stderr(line)
                    except Exception:
                        pass
        except ValueError:
            pass

    def call(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        on_progress: Callable[[str, float | None, str], None] | None = None,
    ) -> dict[str, Any]:
        if not self.is_running:
            self.start()
        proc = self._proc
        assert proc is not None and proc.stdin is not None and proc.stdout is not None

        self._req_id += 1
        req_id = self._req_id
        payload = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}
        try:
            proc.stdin.write(json.dumps(payload, separators=(",", ":")) + "\n")
            proc.stdin.flush()
        except BrokenPipeError as exc:
            tail = self._stderr_tail[-1] if self._stderr_tail else "process exited unexpectedly"
            raise PluginRPCError(-32004, f"{self.name} closed stdin: {tail}") from exc

        while True:
            raw = proc.stdout.readline()
            if not raw:
                rc = proc.wait(timeout=5) if proc.poll() is None else proc.returncode
                tail = self._stderr_tail[-1] if self._stderr_tail else f"exit {rc}"
                raise PluginRPCError(-32004, f"{self.name} exited during {method}: {tail}")
            raw = raw.strip()
            if not raw:
                continue
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(msg, dict):
                continue
            if msg.get("method") == "progress" and "id" not in msg:
                p = msg.get("params") or {}
                if on_progress is not None and (p.get("request_id") in (None, req_id)):
                    on_progress(
                        str(p.get("stage") or ""),
                        p.get("fraction"),
                        str(p.get("message") or ""),
                    )
                continue
            if msg.get("id") != req_id:
                continue
            if "error" in msg and isinstance(msg["error"], dict):
                err = msg["error"]
                raise PluginRPCError(int(err.get("code", -32004)), str(err.get("message") or "Plugin error"))
            result = msg.get("result")
            return result if isinstance(result, dict) else {"value": result}

    def close(self, *, unload: bool = True) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        if proc.poll() is None:
            if unload:
                try:
                    self._send_best_effort(proc, "unload")
                except Exception:
                    pass
            try:
                self._send_best_effort(proc, "shutdown")
            except Exception:
                pass
            try:
                if proc.stdin and not proc.stdin.closed:
                    proc.stdin.close()
            except Exception:
                pass
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                self._terminate_group(proc)
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            try:
                if stream and not stream.closed:
                    stream.close()
            except Exception:
                pass
        if self._stderr_thread is not None and self._stderr_thread.is_alive():
            self._stderr_thread.join(timeout=1.0)
        self._stderr_thread = None

    def _send_best_effort(self, proc: subprocess.Popen[str], method: str) -> None:
        if proc.stdin is None or proc.stdout is None or proc.poll() is not None:
            return
        self._req_id += 1
        req_id = self._req_id
        msg = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": {}}
        proc.stdin.write(json.dumps(msg, separators=(",", ":")) + "\n")
        proc.stdin.flush()
        # Wait briefly for the shutdown/unload ack without blocking forever.
        deadline = time.time() + 5.0
        while time.time() < deadline and proc.poll() is None:
            line = proc.stdout.readline()
            if not line:
                break
            try:
                parsed = json.loads(line)
            except ValueError:
                continue
            if isinstance(parsed, dict) and parsed.get("id") == req_id:
                break

    @staticmethod
    def _terminate_group(proc: subprocess.Popen[str]) -> None:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=3)
            except Exception:
                pass
        except ProcessLookupError:
            pass

    def __enter__(self) -> PluginClient:
        self.start()
        return self

    def __exit__(self, _exc_type, _exc, _tb) -> None:
        self.close()


def has_embedded_cover(audio_path: Path) -> bool:
    """Quick best-effort check for whether an audio file already contains embedded cover art."""
    if not audio_path.is_file():
        return False
    try:
        from mutagen import File as MutagenFile  # type: ignore
        mf = MutagenFile(str(audio_path))
        if mf is None or mf.tags is None:
            return False
        suffix = audio_path.suffix.lower()
        if suffix == ".mp3":
            return any(k.startswith("APIC") for k in mf.tags.keys())
        if suffix in (".m4a", ".mp4"):
            return bool(mf.tags.get("covr"))
        if suffix == ".flac":
            return bool(getattr(mf, "pictures", None))
    except Exception:
        return False
    return False


def run_plugin_batch(
    con,
    *,
    plugin_ids: list[str],
    items: list[dict[str, Any]],
    plugins_dir: Path,
    bundle_dir: Path,
    emit: Callable[..., None],
    record_songbench_fn: Callable[[Any, int, Path, dict | None, str | None], bool],
    report_songwriter_fn: Callable[[Any, int], Any] | None = None,
    songwriter_url: str | None = None,
    songwriter_token: str | None = None,
    cover_size: int = 1024,
) -> dict[str, Any]:
    """Run requested post-processing plugins in staged batches.

    Each plugin process starts ONCE, stays warm in `serve` mode across all `items`,
    and cleanly unloads + exits before the next plugin loads its model weights.
    """
    summary: dict[str, Any] = {
        "plugins": list(plugin_ids),
        "total_items": len(items),
        "stages": {},
    }
    if not plugin_ids or not items:
        return summary

    for pid in plugin_ids:
        found = installed_plugin_folder(plugins_dir, bundle_dir, pid)
        if found is None:
            msg = f"Plugin '{pid}' is not installed in {plugins_dir}"
            emit("log", component="plugin", level="warn", message=msg)
            summary["stages"][pid] = {"ok": 0, "failed": len(items), "error": msg}
            continue

        folder, manifest = found
        stage_start = time.time()
        ok_count = 0
        fail_count = 0
        stage_results: list[dict[str, Any]] = []

        emit(
            "plugin_stage_start",
            component="plugin",
            level="info",
            plugin=pid,
            count=len(items),
            message=f"Starting {manifest.get('name', pid)} batch for {len(items)} track(s)",
        )

        def _log_stderr(line: str, _pid: str = pid) -> None:
            emit("log", component="plugin", level="debug", message=f"[{_pid}] {line}")

        with PluginClient(folder=folder, manifest=manifest, on_stderr=_log_stderr) as client:
            for idx, item in enumerate(items, start=1):
                audio_path = Path(str(item["output_file"])).expanduser().resolve()
                gen_id = item.get("id")
                gen_id_int = int(gen_id) if gen_id is not None else None

                if pid == "songbench":
                    emit("eval_start", component="eval", level="info",
                         generation_id=gen_id_int, output_file=str(audio_path),
                         index=idx, total=len(items))
                    try:
                        res = client.call(
                            "evaluate.song",
                            {"audio_path": str(audio_path)},
                            on_progress=lambda st, fr, msg, _gid=gen_id_int: emit(
                                "progress", component="eval", level="debug",
                                generation_id=_gid, stage=st, fraction=fr, message=msg,
                            ),
                        )
                        if gen_id_int is not None:
                            record_songbench_fn(con, gen_id_int, audio_path, res, None)
                            if report_songwriter_fn is not None:
                                report_songwriter_fn(con, gen_id_int)
                        ok_count += 1
                        stage_results.append({"generation_id": gen_id_int, "output_file": str(audio_path), "ok": True, "result": res})
                        emit("eval_complete", component="eval", level="info",
                             generation_id=gen_id_int, evaluation=res,
                             index=idx, total=len(items))
                    except Exception as exc:
                        err_msg = str(exc)
                        if gen_id_int is not None:
                            record_songbench_fn(con, gen_id_int, audio_path, None, err_msg)
                        fail_count += 1
                        stage_results.append({"generation_id": gen_id_int, "output_file": str(audio_path), "ok": False, "error": err_msg})
                        emit("eval_failed", component="eval", level="warn",
                             generation_id=gen_id_int, error=err_msg,
                             index=idx, total=len(items))

                elif pid == "coverartgen":
                    seed_val = (gen_id_int if gen_id_int is not None else idx) & 0x7FFF_FFFF
                    params: dict[str, Any] = {
                        "audio_path": str(audio_path),
                        "seed": seed_val,
                        "size": int(cover_size),
                    }
                    if songwriter_url:
                        params["songwriter_url"] = songwriter_url
                    if songwriter_token:
                        params["songwriter_token"] = songwriter_token

                    emit("cover_start", component="plugin", level="info",
                         generation_id=gen_id_int, output_file=str(audio_path),
                         index=idx, total=len(items))
                    try:
                        res = client.call(
                            "cover.generate",
                            params,
                            on_progress=lambda st, fr, msg, _gid=gen_id_int: emit(
                                "progress", component="plugin", level="debug",
                                plugin="coverartgen", generation_id=_gid,
                                stage=st, fraction=fr, message=msg,
                            ),
                        )
                        written = bool(res.get("cover_written"))
                        if written:
                            ok_count += 1
                            emit("cover_complete", component="plugin", level="info",
                                 generation_id=gen_id_int, output_file=str(audio_path),
                                 style_family=res.get("style_family"),
                                 result=res, index=idx, total=len(items))
                        else:
                            fail_count += 1
                            emit("cover_failed", component="plugin", level="warn",
                                 generation_id=gen_id_int, output_file=str(audio_path),
                                 error=res.get("cover_error") or "Cover not saved",
                                 index=idx, total=len(items))
                        stage_results.append({
                            "generation_id": gen_id_int,
                            "output_file": str(audio_path),
                            "ok": written,
                            "result": res,
                        })
                    except Exception as exc:
                        err_msg = str(exc)
                        fail_count += 1
                        stage_results.append({"generation_id": gen_id_int, "output_file": str(audio_path), "ok": False, "error": err_msg})
                        emit("cover_failed", component="plugin", level="warn",
                             generation_id=gen_id_int, output_file=str(audio_path),
                             error=err_msg, index=idx, total=len(items))

        elapsed = round(time.time() - stage_start, 2)
        summary["stages"][pid] = {
            "ok": ok_count,
            "failed": fail_count,
            "elapsed_sec": elapsed,
            "items": stage_results,
        }
        emit(
            "plugin_stage_complete",
            component="plugin",
            level="info",
            plugin=pid,
            ok=ok_count,
            failed=fail_count,
            elapsed_sec=elapsed,
            message=f"Finished {manifest.get('name', pid)} batch: {ok_count} ok, {fail_count} failed ({elapsed:.1f}s)",
        )

    return summary
