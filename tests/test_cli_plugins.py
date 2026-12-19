"""Tests for persistent JSON-RPC engine/plugin sessions and CLI staged batching."""
from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

RESOURCES = Path(__file__).resolve().parent.parent / "Resources"
SDK = RESOURCES / "plugins" / "sdk"
sys.path.insert(0, str(RESOURCES))

import bootstrap  # noqa: E402
import engine_runner  # noqa: E402
import plugin_client  # noqa: E402


def _write_mock_plugin(
    root: Path,
    *,
    plugin_id: str,
    version: str,
    capabilities: list[str],
    script_body: str,
    extra_manifest: dict | None = None,
) -> Path:
    folder = root / plugin_id / version
    (folder / "src").mkdir(parents=True, exist_ok=True)
    (folder / "venv" / "bin").mkdir(parents=True, exist_ok=True)
    # Symlink current python3 into the mock plugin's venv/bin/python3
    py_link = folder / "venv" / "bin" / "python3"
    if not py_link.exists():
        py_link.symlink_to(sys.executable)
    manifest = {
        "id": plugin_id,
        "name": f"Mock {plugin_id}",
        "version": version,
        "protocol": 1,
        "capabilities": capabilities,
        "run": ["venv/bin/python3", "src/plugin.py", "serve"],
        **(extra_manifest or {}),
    }
    (folder / "plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
    (folder / "src" / "plugin.py").write_text(script_body, encoding="utf-8")
    (folder / ".installed").write_text("ok\n", encoding="utf-8")
    return folder


MOCK_PLUGIN_SCRIPT = f"""
import json, os, sys
from pathlib import Path
sys.path.insert(0, {str(SDK)!r})
import plugin_rpc as rpc

LOG_PATH = Path(os.environ["MOCK_LIFECYCLE_LOG"])
PLUGIN_ID = Path(os.environ["PLUGIN_HOME"]).parent.name
LOAD_COUNT = 0
CALL_COUNT = 0

def _log(event, **extra):
    with LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps({{"plugin": PLUGIN_ID, "pid": os.getpid(), "event": event, **extra}}) + "\\n")

def _ensure_loaded():
    global LOAD_COUNT
    if LOAD_COUNT == 0:
        LOAD_COUNT += 1
        _log("load")

def eval_song(params, job):
    global CALL_COUNT
    _ensure_loaded()
    CALL_COUNT += 1
    job.progress("score", 0.5, "scoring")
    _log("call", method="evaluate.song", audio=params["audio_path"], call_num=CALL_COUNT)
    return {{
        "schema": "evaluate.song/1",
        "overall": 8.4,
        "melody": 8.5,
        "arrangement": 8.3,
        "evaluator_version": "mock-v1",
        "elapsed_sec": 0.01,
    }}

def gen_cover(params, job):
    global CALL_COUNT
    _ensure_loaded()
    CALL_COUNT += 1
    job.progress("paint", 0.5, "painting")
    _log("call", method="cover.generate", audio=params["audio_path"], call_num=CALL_COUNT)
    return {{
        "schema": "cover.generate/2",
        "cover_written": True,
        "style_family": "minimalist-print",
    }}

def gen_music(params, job):
    global CALL_COUNT
    _ensure_loaded()
    CALL_COUNT += 1
    job.progress("render", 0.5, "rendering")
    _log("call", method="music.generate", seed=params["seed"], call_num=CALL_COUNT)
    return {{
        "schema": "music.generate/1",
        "duration_sec": 30.0,
        "elapsed_sec": 0.05,
        "stages": {{"render": 0.05}},
        "used": {{}},
    }}

def unload(_params, _job):
    _log("unload")
    return {{}}

proto = rpc.claim_stdout()
info = {{"id": PLUGIN_ID, "version": "1.0.0", "capabilities": ["evaluate.song", "cover.generate", "music.generate"]}}
handlers = {{
    "evaluate.song": eval_song,
    "cover.generate": gen_cover,
    "music.generate": gen_music,
    "unload": unload,
}}
sys.exit(rpc.Server(proto, info, handlers).run())
"""


class CliPluginsAndBatchingTests(unittest.TestCase):
    def test_resolve_plugin_selection_handles_aliases_order_and_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plugins_dir = root / "plugins"
            bundle_dir = root / "bundle"
            bundle_dir.mkdir()
            _write_mock_plugin(plugins_dir, plugin_id="songbench", version="1.1.0",
                               capabilities=["evaluate.song"], script_body=MOCK_PLUGIN_SCRIPT)
            _write_mock_plugin(plugins_dir, plugin_id="coverartgen", version="1.2.2",
                               capabilities=["cover.generate"], script_body=MOCK_PLUGIN_SCRIPT)

            self.assertEqual(
                plugin_client.resolve_plugin_selection("none", plugins_dir=plugins_dir, bundle_dir=bundle_dir),
                [],
            )
            self.assertEqual(
                plugin_client.resolve_plugin_selection("all", plugins_dir=plugins_dir, bundle_dir=bundle_dir),
                ["songbench", "coverartgen"],
            )
            # Aliases and reverse order are normalized canonically (songbench before coverartgen)
            self.assertEqual(
                plugin_client.resolve_plugin_selection("cover-art,soundbench", plugins_dir=plugins_dir, bundle_dir=bundle_dir),
                ["songbench", "coverartgen"],
            )
            self.assertEqual(
                plugin_client.resolve_plugin_selection(None, plugins_dir=plugins_dir, bundle_dir=bundle_dir, cover_art=True),
                ["coverartgen"],
            )
            with self.assertRaises(ValueError):
                plugin_client.resolve_plugin_selection("nonexistent", plugins_dir=plugins_dir, bundle_dir=bundle_dir)

    def test_staged_plugin_batch_loads_each_model_once_and_unloads_between_stages(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plugins_dir = root / "plugins"
            bundle_dir = root / "bundle"
            bundle_dir.mkdir()
            lifecycle_log = root / "lifecycle.jsonl"

            _write_mock_plugin(plugins_dir, plugin_id="songbench", version="1.1.0",
                               capabilities=["evaluate.song"], script_body=MOCK_PLUGIN_SCRIPT)
            _write_mock_plugin(plugins_dir, plugin_id="coverartgen", version="1.2.2",
                               capabilities=["cover.generate"], script_body=MOCK_PLUGIN_SCRIPT)

            # Create 3 dummy audio files
            items = []
            for idx in (1, 2, 3):
                p = root / f"track_{idx}.mp3"
                p.write_bytes(b"fake-audio")
                items.append({"id": idx, "output_file": str(p)})

            con = sqlite3.connect(":memory:")
            recorded: list[tuple[int, dict | None, str | None]] = []
            events: list[tuple[str, dict]] = []

            prev_env = plugin_client.os.environ.get("MOCK_LIFECYCLE_LOG")
            plugin_client.os.environ["MOCK_LIFECYCLE_LOG"] = str(lifecycle_log)
            try:
                summary = plugin_client.run_plugin_batch(
                    con,
                    plugin_ids=["songbench", "coverartgen"],
                    items=items,
                    plugins_dir=plugins_dir,
                    bundle_dir=bundle_dir,
                    emit=lambda ev, **kw: events.append((ev, kw)),
                    record_songbench_fn=lambda _c, gid, _p, res, err: (recorded.append((gid, res, err)) or True),
                )
            finally:
                if prev_env is None:
                    plugin_client.os.environ.pop("MOCK_LIFECYCLE_LOG", None)
                else:
                    plugin_client.os.environ["MOCK_LIFECYCLE_LOG"] = prev_env
                con.close()

            self.assertEqual(summary["stages"]["songbench"]["ok"], 3)
            self.assertEqual(summary["stages"]["coverartgen"]["ok"], 3)
            self.assertEqual([gid for gid, _, _ in recorded], [1, 2, 3])

            log_entries = [json.loads(ln) for ln in lifecycle_log.read_text(encoding="utf-8").splitlines() if ln.strip()]
            sb_entries = [e for e in log_entries if e["plugin"] == "songbench"]
            ca_entries = [e for e in log_entries if e["plugin"] == "coverartgen"]

            # Each plugin loaded ONCE and stayed in a single PID for all 3 tracks
            self.assertEqual([e["event"] for e in sb_entries], ["load", "call", "call", "call", "unload"])
            self.assertEqual([e["event"] for e in ca_entries], ["load", "call", "call", "call", "unload"])
            self.assertEqual(len({e["pid"] for e in sb_entries}), 1)
            self.assertEqual(len({e["pid"] for e in ca_entries}), 1)

            # SongBench unloaded completely BEFORE CoverArtGen loaded
            sb_unload_idx = next(i for i, e in enumerate(log_entries) if e["plugin"] == "songbench" and e["event"] == "unload")
            ca_load_idx = next(i for i, e in enumerate(log_entries) if e["plugin"] == "coverartgen" and e["event"] == "load")
            self.assertLess(sb_unload_idx, ca_load_idx)

    def test_engine_session_reuses_warm_process_and_unloads_on_family_switch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            engines_dir = root / "engines"
            bundle_dir = root / "bundle_engines"
            lifecycle_log = root / "engine_lifecycle.jsonl"

            for fam in ("acemusic", "yue2"):
                extra = {"engine": {"family": fam}}
                _write_mock_plugin(engines_dir, plugin_id=fam, version="1.0.0",
                                   capabilities=["music.generate"], script_body=MOCK_PLUGIN_SCRIPT,
                                   extra_manifest=extra)
                bdir = bundle_dir / fam
                bdir.mkdir(parents=True, exist_ok=True)
                (bdir / "plugin.json").write_text(
                    (engines_dir / fam / "1.0.0" / "plugin.json").read_text(encoding="utf-8"),
                    encoding="utf-8",
                )

            events: list[tuple[str, dict]] = []
            prev_env = plugin_client.os.environ.get("MOCK_LIFECYCLE_LOG")
            plugin_client.os.environ["MOCK_LIFECYCLE_LOG"] = str(lifecycle_log)
            try:
                with engine_runner.EngineSession(
                    engines_dir=engines_dir,
                    bundle_dir=bundle_dir,
                    emit=lambda ev, **kw: events.append((ev, kw)),
                ) as session:
                    engine_runner.run_engine(
                        family="acemusic",
                        params={"seed": 1, "options": {"steps": 15}},
                        engines_dir=engines_dir,
                        bundle_dir=bundle_dir,
                        emit=lambda ev, **kw: events.append((ev, kw)),
                        label="[Song 1/2]",
                        job_id=None,
                        session=session,
                    )
                    engine_runner.run_engine(
                        family="acemusic",
                        params={"seed": 2, "options": {"steps": 15}},
                        engines_dir=engines_dir,
                        bundle_dir=bundle_dir,
                        emit=lambda ev, **kw: events.append((ev, kw)),
                        label="[Song 2/2]",
                        job_id=None,
                        session=session,
                    )
                    engine_runner.run_engine(
                        family="yue2",
                        params={"seed": 3, "options": {"steps": 32}},
                        engines_dir=engines_dir,
                        bundle_dir=bundle_dir,
                        emit=lambda ev, **kw: events.append((ev, kw)),
                        label="[Song 3]",
                        job_id=None,
                        session=session,
                    )
            finally:
                if prev_env is None:
                    plugin_client.os.environ.pop("MOCK_LIFECYCLE_LOG", None)
                else:
                    plugin_client.os.environ["MOCK_LIFECYCLE_LOG"] = prev_env

            entries = [json.loads(ln) for ln in lifecycle_log.read_text(encoding="utf-8").splitlines() if ln.strip()]
            ace = [e for e in entries if e["plugin"] == "acemusic"]
            yue = [e for e in entries if e["plugin"] == "yue2"]

            # acemusic loaded ONCE for 2 back-to-back songs, then unloaded before yue2 loaded
            self.assertEqual([e["event"] for e in ace], ["load", "call", "call", "unload"])
            self.assertEqual(len({e["pid"] for e in ace}), 1)
            self.assertEqual([e["event"] for e in yue], ["load", "call", "unload"])
            ace_unload_idx = next(i for i, e in enumerate(entries) if e["plugin"] == "acemusic" and e["event"] == "unload")
            yue_load_idx = next(i for i, e in enumerate(entries) if e["plugin"] == "yue2" and e["event"] == "load")
            self.assertLess(ace_unload_idx, yue_load_idx)

    def test_bootstrap_auto_selects_model_by_ram_and_resolves_plugins(self):
        engines = bootstrap.load_bundled_engines(RESOURCES / "engines")
        plugins = bootstrap.load_bundled_plugins(RESOURCES / "plugins")

        self.assertEqual(bootstrap.auto_select_model(64.0, engines)[1]["id"], "acemusic:ACE-Music-V1-Flash-bf16")
        self.assertEqual(bootstrap.auto_select_model(32.0, engines)[1]["id"], "minimax_music3:MiniMax-Music3-mxfp8")
        self.assertEqual(bootstrap.auto_select_model(24.0, engines)[1]["id"], "yue2:YuE2-3B-8bit")
        self.assertEqual(bootstrap.auto_select_model(16.0, engines)[1]["id"], "minimax_music3:MiniMax-Music3-4bit")

        # Explicit model overrides auto
        targets = bootstrap.resolve_engine_targets(
            engine_spec="auto",
            model_ids=["yue2:YuE2-3B-bf16"],
            ram_gb=64.0,
            engines=engines,
        )
        self.assertEqual([(e, v["id"]) for e, v in targets], [("yue2", "yue2:YuE2-3B-bf16")])

        # Plugin alias and shorthand resolution
        self.assertEqual(
            bootstrap.resolve_plugin_targets(plugins_spec="cover-art,soundbench", songbench=False, cover_art=False, plugins=plugins),
            ["coverartgen", "songbench"],
        )
        self.assertEqual(
            bootstrap.resolve_plugin_targets(plugins_spec="none", songbench=False, cover_art=True, plugins=plugins),
            ["coverartgen"],
        )


if __name__ == "__main__":
    unittest.main()
