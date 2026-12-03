"""CoverArtGen plugin: reads a song file's tags (plus Songwriter context when linked), draws a
square cover with Z-Image-Turbo, checks the drawing has no lettering or musical instruments,
and writes it into the file as its front cover.

    plugin.py serve                       JSON-RPC session on stdin/stdout (what the host runs)
    plugin.py setup [--import-from DIR]   fetch and verify the pinned weights into data/
    plugin.py status                      is it ready
    plugin.py cover.generate AUDIO [--seed N] [--size PX] [--songwriter-url URL]
                                          draw a cover and write it into AUDIO;
                                          stdout holds only the result JSON

The prompt template, style traditions, compositions, lighting palettes and checks are set in
config.toml (see README.md).
"""
from __future__ import annotations

import argparse
import gc
import json
import os
from pathlib import Path
import sys
import time

_SRC = Path(__file__).resolve().parent
sys.path.insert(0, str(_SRC))
if not (_SRC / "plugin_rpc.py").is_file():  # running from the source tree, not an install
    sys.path.insert(0, str(_SRC.parent.parent / "sdk"))

import plugin_rpc as rpc  # noqa: E402
import artifact  # noqa: E402
import cover_tag  # noqa: E402
import lettering as text_check  # noqa: E402
import prompt as prompts  # noqa: E402
import songwriter  # noqa: E402
import tags  # noqa: E402
import instruments  # noqa: E402

VERSION = "1.2.2"
STEPS = 9  # Z-Image-Turbo is distilled for 9 steps
LORA_SCALE = 0.85  # balanced Z-Aesthetic-Pro strength preserving cross-medium texture variety


def _data_dir() -> Path:
    home = Path(os.environ.get("PLUGIN_HOME", _SRC.parent))
    return Path(os.environ.get("PLUGIN_DATA", home / "data")).expanduser().resolve()


class Painter:
    """Holds the model between jobs while the host keeps the process alive."""

    def __init__(self, data: Path) -> None:
        self.data = data
        self.model = None

    def load(self) -> None:
        if self.model is None:
            from mflux.models.common.config import ModelConfig
            from mflux.models.z_image import ZImage
            self.model = ZImage(model_config=ModelConfig.z_image_turbo(),
                                model_path=str(artifact.model_path(self.data)),
                                lora_paths=[str(artifact.lora_path(self.data))],
                                lora_scales=[LORA_SCALE])

    def unload(self) -> None:
        self.model = None
        gc.collect()
        try:
            import mlx.core as mx
            mx.clear_cache()
        except Exception:  # noqa: BLE001 - freeing memory is best effort
            pass

    def generate(self, params: dict, job: rpc.Job) -> dict:
        path = params.get("audio_path")
        if not isinstance(path, str) or not path:
            raise rpc.PluginError(rpc.INVALID_PARAMS, "audio_path is required")
        audio = Path(path).expanduser().resolve()
        seed = int(params.get("seed", 0)) & 0x7FFFFFFF
        size = int(params.get("size", 1024))
        if size < 256 or size > 2048 or size % 16:
            raise rpc.PluginError(rpc.INVALID_PARAMS, "size must be 256-2048 and a multiple of 16")

        config = prompts.load_config(self.data)
        raw_tags = tags.read(audio)
        file_tags = songwriter.enrich(
            raw_tags,
            url=params.get("songwriter_url"),
            token=params.get("songwriter_token"),
            config=config,
        )
        built = prompts.build(file_tags, seed, config)  # -32002 before any drawing
        artifact.require_ready(self.data)
        attempts = max(1, int(config.get("lettering_attempts", 4)))
        min_confidence = float(config.get("lettering_min_confidence", 0.5))
        instrument_limit = float(config.get("instrument_max_confidence", 0.5))

        started = time.monotonic()
        job.progress("load", None)
        self.load()
        cover: bytes | None = None
        rejected: list[list[str]] = []
        shown: list[list[str]] = []
        attempt_seed = seed
        for attempt in range(attempts):
            attempt_seed = (seed + attempt * 7919) & 0x7FFFFFFF
            if attempt:
                built = prompts.build(file_tags, attempt_seed, config)
            job.progress("draw", attempt / attempts, f"Attempt {attempt + 1} of {attempts}")
            image = self.model.generate_image(seed=attempt_seed, prompt=built["prompt"],
                                              num_inference_steps=STEPS, width=size, height=size)
            job.check()
            candidate = cover_tag.jpeg_bytes(image.image)
            job.progress("check", (attempt + 1) / attempts)
            try:
                words = text_check.find_text(candidate, min_confidence)
                found = instruments.find_instruments(candidate, instrument_limit)
            except Exception as error:  # noqa: BLE001 - Vision failure
                raise rpc.PluginError(rpc.JOB_FAILED, "Image checks failed") from error
            if not words and not found:
                cover = candidate
                break
            rejected.append(words)
            shown.append(found)

        result = {"schema": "cover.generate/2", "audio_path": str(audio),
                  "cover_written": False, "tag": None,
                  "prompt": built["prompt"], "art_style": built["art_style"],
                  "style_family": built["style_family"],
                  "composition": built.get("composition", ""),
                  "lighting": built.get("lighting", ""),
                  "seed": attempt_seed, "size": size,
                  "attempts": len(rejected) + (cover is not None), "lettering": rejected,
                  "instruments": shown,
                  "model": {"repo": artifact.REPO, "revision": artifact.REVISION,
                            "lora": {"repo": artifact.LORA_REPO, "revision": artifact.LORA_REVISION,
                                     "file": artifact.LORA_NAME, "scale": LORA_SCALE}}}
        if cover is None:
            result["cover_error"] = f"All {attempts} drawings had lettering or instruments; the file was not changed"
        else:
            job.progress("save", None)
            try:
                result["tag"] = cover_tag.write_front_cover(audio, cover)
                result["cover_written"] = True
            except rpc.PluginError as error:
                result["cover_error"] = str(error)
        result["elapsed_sec"] = round(time.monotonic() - started, 2)
        return result


def main() -> int:
    proto = rpc.claim_stdout()  # before anything that might print
    parser = argparse.ArgumentParser(prog="coverartgen-plugin")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("serve")
    sub.add_parser("status")
    p_setup = sub.add_parser("setup")
    p_setup.add_argument("--import-from", default=None,
                         help="folder with the same weight layout whose verified files can be reused")
    p_gen = sub.add_parser("cover.generate", help="draw a cover from the file's tags and write it into the file")
    p_gen.add_argument("audio_path")
    p_gen.add_argument("--seed", type=int, default=0)
    p_gen.add_argument("--size", type=int, default=1024)
    p_gen.add_argument("--songwriter-url", default=None)
    p_gen.add_argument("--songwriter-token", default=None)
    args = parser.parse_args()

    data = _data_dir()
    painter = Painter(data)

    def setup(params: dict, job: rpc.Job) -> dict:
        source = params.get("import_from")
        return artifact.setup(data, job, Path(source).expanduser().resolve() if source else None)

    def status(_params: dict, _job: rpc.Job) -> dict:
        return artifact.status(data)

    def load(_params: dict, _job: rpc.Job) -> dict:
        artifact.require_ready(data)
        painter.load()
        return {}

    def unload(_params: dict, _job: rpc.Job) -> dict:
        painter.unload()
        return {}

    if args.command == "serve":
        info = {"id": "coverartgen", "version": VERSION, "capabilities": ["cover.generate"],
                "models": artifact.MODELS}
        handlers = {"setup": setup, "status": status, "cover.generate": painter.generate,
                    "load": load, "unload": unload}
        return rpc.Server(proto, info, handlers).run()
    if args.command == "status":
        state = artifact.status(data)
        proto.write(json.dumps(state) + "\n")
        return 0 if state["ready"] else 1
    if args.command == "setup":
        return rpc.run_once(proto, setup, {"import_from": args.import_from})
    return rpc.run_once(proto, painter.generate, {
        "audio_path": args.audio_path,
        "seed": args.seed,
        "size": args.size,
        "songwriter_url": args.songwriter_url,
        "songwriter_token": args.songwriter_token,
    })


if __name__ == "__main__":
    sys.exit(main())
