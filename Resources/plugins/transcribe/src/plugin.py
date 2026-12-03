"""SongTranscribe plugin: sample-to-cover ABC + structured lyric transcription (docs/PLUGINS.md).

    plugin.py serve                             JSON-RPC session on stdin/stdout
    plugin.py setup [--import-from DIR]         fetch and verify SheetSage2, MERT2 & Whisper weights
    plugin.py status                            is it ready
    plugin.py music.transcribe AUDIO [options]  transcribe one song file; stdout holds result JSON
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

_SRC = Path(__file__).resolve().parent
sys.path.insert(0, str(_SRC))
if not (_SRC / "plugin_rpc.py").is_file():  # running from the source tree, not an install
    sys.path.insert(0, str(_SRC.parent.parent / "sdk"))

import plugin_rpc as rpc  # noqa: E402
import artifact  # noqa: E402
import transcriber  # noqa: E402

VERSION = "1.0.0"


def _data_dir() -> Path:
    home = Path(os.environ.get("PLUGIN_HOME", _SRC.parent))
    return Path(os.environ.get("PLUGIN_DATA", home / "data")).expanduser().resolve()


def main(argv: list[str] | None = None) -> int:
    proto = rpc.claim_stdout()  # before anything that might print
    parser = argparse.ArgumentParser(prog="songtranscribe-plugin")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("serve")
    sub.add_parser("status")
    p_setup = sub.add_parser("setup")
    p_setup.add_argument("--import-from", default=None,
                         help="folder of an earlier install whose verified files can be reused")
    p_tr = sub.add_parser("music.transcribe", help="transcribe one audio file into ABC + lyrics")
    p_tr.add_argument("audio_path")
    p_tr.add_argument("--task", choices=transcriber.VALID_TASKS, default="melody-full")
    p_tr.add_argument("--language", default="auto")
    p_tr.add_argument("--skip-lyrics", action="store_true")
    p_tr.add_argument("--max-seconds", type=float, default=None)
    args = parser.parse_args(argv)

    data = _data_dir()
    engine = transcriber.Transcriber(data)

    def setup(params: dict, job: rpc.Job) -> dict:
        source = params.get("import_from")
        return artifact.setup(data, job, Path(source).expanduser().resolve() if source else None)

    def status(_params: dict, _job: rpc.Job) -> dict:
        return artifact.status(data)

    def run_transcribe(params: dict, job: rpc.Job) -> dict:
        path = params.get("audio_path")
        if not isinstance(path, str) or not path:
            raise rpc.PluginError(rpc.INVALID_PARAMS, "audio_path is required")
        artifact.require_ready(data)
        return engine.transcribe(
            Path(path).expanduser().resolve(),
            job,
            task=str(params.get("task") or "melody-full"),
            language=str(params.get("language") or "auto"),
            skip_lyrics=bool(params.get("skip_lyrics", False)),
            max_seconds=params.get("max_seconds"),
        )

    def load(_params: dict, job: rpc.Job) -> dict:
        artifact.require_ready(data)
        engine.load(job)
        return {}

    def unload(_params: dict, _job: rpc.Job) -> dict:
        engine.unload()
        return {}

    if args.command == "serve":
        info = {
            "id": "transcribe",
            "version": VERSION,
            "capabilities": ["music.transcribe"],
            "models": artifact.MODELS,
        }
        handlers = {
            "setup": setup,
            "status": status,
            "music.transcribe": run_transcribe,
            "load": load,
            "unload": unload,
        }
        return rpc.Server(proto, info, handlers).run()
    if args.command == "status":
        state = artifact.status(data)
        proto.write(json.dumps(state) + "\n")
        return 0 if state["ready"] else 1
    if args.command == "setup":
        return rpc.run_once(proto, setup, {"import_from": args.import_from})
    return rpc.run_once(proto, run_transcribe, {
        "audio_path": args.audio_path,
        "task": args.task,
        "language": args.language,
        "skip_lyrics": args.skip_lyrics,
        "max_seconds": args.max_seconds,
    })


if __name__ == "__main__":
    sys.exit(main())
