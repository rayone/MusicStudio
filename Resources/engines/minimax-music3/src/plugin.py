"""MiniMax Music 3 engine (docs/ENGINE_PLUGINS.md, capability music.generate).

Runs mlx-audio's MiniMax Music 3 in this plugin's own Python environment and keeps the model
loaded between songs while the host keeps the process alive.

    plugin.py serve                    JSON-RPC session on stdin/stdout (what the host runs)
    plugin.py status                   is the engine installed
    plugin.py music.generate PARAMS    one song; PARAMS is a JSON file of music.generate params
"""
from __future__ import annotations

import argparse
import gc
import importlib.util
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time

_SRC = Path(__file__).resolve().parent
sys.path.insert(0, str(_SRC))
if not (_SRC / "plugin_rpc.py").is_file():  # running from the source tree, not an install
    sys.path.insert(0, str(_SRC.parents[2] / "plugins" / "sdk"))

import plugin_rpc as rpc  # noqa: E402
import music_lora  # noqa: E402

MANIFEST = json.loads((_SRC.parent / "plugin.json").read_text(encoding="utf-8"))
VERSION = MANIFEST["version"]
ENGINE = MANIFEST["engine"]
CONTROLS = {c["name"]: c for c in ENGINE["controls"]}
PROMPT_TOKEN_BUDGET = 4500     # the model rejects prompts over 5000 tokens
CHARS_PER_TOKEN = 3.5          # estimate when the tokenizer file is missing
FIXED_OVERHEAD_TOKENS = 24
INSTRUMENTAL = "[instrumental]"


def _settings(params: dict) -> dict:
    preset = params.get("preset", "default")
    if preset not in ENGINE["presets"]:
        raise rpc.PluginError(rpc.INVALID_PARAMS, f"Unknown preset '{preset}'")
    settings = {c["name"]: c["default"] for c in ENGINE["controls"] if "default" in c}
    settings.update(ENGINE["presets"][preset])
    options = params.get("options") or {}
    if not isinstance(options, dict):
        raise rpc.PluginError(rpc.INVALID_PARAMS, "options must be an object")
    for name, value in options.items():
        control = CONTROLS.get(name)
        if control is None:
            raise rpc.PluginError(rpc.INVALID_PARAMS, f"Unknown option '{name}'")
        if not isinstance(value, (int, float)) or not control["min"] <= value <= control["max"]:
            raise rpc.PluginError(rpc.INVALID_PARAMS, f"{name} must be {control['min']}–{control['max']}")
        settings[name] = value
    settings["steps"] = int(settings["steps"])
    settings["guidance"] = float(settings["guidance"])
    settings["preset"] = preset
    return settings


class Engine:
    """Owns the loaded model; reloads only when a different model folder is requested."""

    def __init__(self) -> None:
        self.model = None
        self.model_dir: Path | None = None
        self.tokenizer = None

    def load(self, model_dir: Path) -> None:
        if self.model is not None and self.model_dir == model_dir:
            return
        self.unload()
        import mlx.core as mx
        from mlx_audio.music.utils import load_model
        try:  # leave a quarter of memory to the system, as the app always has
            total = int(subprocess.check_output(["sysctl", "-n", "hw.memsize"]).decode().strip())
            mx.set_wired_limit(int(total * 0.75))
        except Exception as error:  # noqa: BLE001 - the limit is an optimisation only
            print(f"Could not set the wired memory limit: {error}", file=sys.stderr, flush=True)
        self.model = load_model(str(model_dir))
        self.model_dir = model_dir
        tokenizer_file = model_dir / "tokenizer" / "tokenizer.json"
        if tokenizer_file.is_file():
            from tokenizers import Tokenizer
            self.tokenizer = Tokenizer.from_file(str(tokenizer_file))

    def unload(self) -> None:
        self.model = None
        self.model_dir = None
        self.tokenizer = None
        gc.collect()
        try:
            import mlx.core as mx
            mx.clear_cache()
        except Exception:  # noqa: BLE001 - freeing memory is best effort
            pass

    def count_tokens(self, caption: str, lyrics: str) -> int:
        if self.tokenizer is not None:
            assembled = (f"<|im_start|><|caption_start|>{caption.strip()}<|caption_end|>"
                         f"<|lyrics_start|>{lyrics.strip()}<|lyrics_end|><|im_end|><|audio_start|>")
            return len(self.tokenizer.encode(assembled).ids)
        return math.ceil(len(caption + lyrics) / CHARS_PER_TOKEN) + FIXED_OVERHEAD_TOKENS

    def fit_budget(self, caption: str, lyrics: str) -> tuple[str, int, int]:
        """(lyrics, tokens, dropped lines): drops lyric lines from the end until the prompt fits."""
        if self.count_tokens(caption, lyrics) <= PROMPT_TOKEN_BUDGET:
            return lyrics, self.count_tokens(caption, lyrics), 0
        lines, dropped = lyrics.splitlines(), 0
        while lines and self.count_tokens(caption, "\n".join(lines)) > PROMPT_TOKEN_BUDGET:
            lines.pop()
            dropped += 1
            while lines and (not lines[-1].strip() or (lines[-1].strip().startswith("[") and lines[-1].strip().endswith("]"))):
                lines.pop()
                dropped += 1
        trimmed = "\n".join(lines) or INSTRUMENTAL
        return trimmed, self.count_tokens(caption, trimmed), dropped

    def generate(self, params: dict, job: rpc.Job) -> dict:
        output = params.get("output_path")
        if not isinstance(output, str) or not output.lower().endswith(".wav"):
            raise rpc.PluginError(rpc.INVALID_PARAMS, "output_path must be a .wav path")
        output_path = Path(output).expanduser().resolve()
        model_dir = Path(str(params.get("model_dir") or "")).expanduser().resolve()
        if not (model_dir / "config.json").is_file():
            raise rpc.PluginError(rpc.NOT_SET_UP, "The MiniMax Music 3 model folder is missing")
        seed = params.get("seed", 0)
        if not isinstance(seed, int) or seed < 0:
            raise rpc.PluginError(rpc.INVALID_PARAMS, "seed must be a whole number of 0 or more")
        caption = str(params.get("caption") or "").strip()
        if not caption:
            raise rpc.PluginError(rpc.BAD_INPUT, "A music description is required")
        duration = params.get("max_duration_sec", ENGINE["max_duration_sec"])
        if not isinstance(duration, (int, float)):
            raise rpc.PluginError(rpc.INVALID_PARAMS, "max_duration_sec must be a number")
        duration = float(min(max(duration, ENGINE["min_duration_sec"]), ENGINE["max_duration_sec"]))
        settings = _settings(params)
        lyrics = str(params.get("lyrics") or "").strip()
        instrumental = bool(params.get("instrumental")) or not lyrics
        lyrics = INSTRUMENTAL if instrumental else lyrics
        descriptor = params.get("lora")
        layout = None
        if descriptor is not None:
            try:
                layout = music_lora.validate_descriptor(descriptor, "minimax_music3")
            except FileNotFoundError as error:
                raise rpc.PluginError(rpc.NOT_SET_UP, rpc.short_message(error)) from error
            except (ValueError, OSError) as error:
                raise rpc.PluginError(rpc.INVALID_PARAMS, rpc.short_message(error)) from error


        started = time.monotonic()
        job.progress("load", None)
        self.load(model_dir)
        loaded = time.monotonic()
        lyrics, tokens, dropped = self.fit_budget(caption, lyrics)
        if dropped:
            print(f"Prompt over {PROMPT_TOKEN_BUDGET} tokens: dropped {dropped} lyric line(s)", file=sys.stderr, flush=True)

        import mlx.core as mx
        import mlx_audio.music.models.minimax_music3.ar as ar_module
        import mlx_audio.music.models.minimax_music3.minimax_music3 as mm
        from mlx_audio.audio_io import write as audio_write

        # The model module keeps its own copy of the flow guidance; set the copy it reads.
        mm.DIT_CFG_SCALE = settings["guidance"]
        stage_times: dict[str, float] = {}
        max_frames = max(1, int(duration * self.model.config.frame_rate))
        original_frames, original_denoise = mm.generate_frame_hiddens, mm.denoise_chunk
        original_one_frame = ar_module.ar_one_frame
        chunks_total = max(1, (max_frames - 100) // 100) if max_frames > 200 else 1
        state = {"chunk": 0, "calls": 0, "t": time.monotonic()}

        def one_frame_with_progress(*args, **kwargs):
            # One call per audio frame; the first call primes the cache and yields no frame.
            result = original_one_frame(*args, **kwargs)
            state["calls"] += 1
            frame = state["calls"] - 1
            if frame > 0 and frame % 25 == 0:
                job.progress("tokens", min(frame / max_frames, 1.0), f"{frame}/{max_frames} frames")
            return result

        def frames_with_progress(*args, **kwargs):
            t0 = time.monotonic()
            job.progress("tokens", 0.0, f"0/{max_frames} frames")
            result = original_frames(*args, **kwargs)
            stage_times["tokens"] = time.monotonic() - t0
            state["t"] = time.monotonic()
            return result

        def denoise_with_progress(*args, **kwargs):
            job.check()
            result = original_denoise(*args, **kwargs)
            mx.eval(result)
            state["chunk"] += 1
            job.progress("render", min(state["chunk"] / chunks_total, 1.0), f"chunk {state['chunk']}")
            return result

        mm.generate_frame_hiddens, mm.denoise_chunk = frames_with_progress, denoise_with_progress
        ar_module.ar_one_frame = one_frame_with_progress
        patches = []
        try:
            if layout is not None:
                try:
                    patches = music_lora.bind_stage(self.model.language_model, layout, mx.load(descriptor["path"]),
                                                    "ar", descriptor["strengths"]["ar"])
                except (ValueError, KeyError, AttributeError) as error:
                    raise rpc.PluginError(rpc.JOB_FAILED, rpc.short_message(error)) from error
            results = list(self.model.generate(caption, lyrics=lyrics, duration=duration,
                                               steps=settings["steps"], seed=seed))
        except ValueError as error:
            raise rpc.PluginError(rpc.BAD_INPUT, rpc.short_message(error)) from error
        finally:
            for parent, name, original in patches:
                setattr(parent, name, original)
            mm.generate_frame_hiddens, mm.denoise_chunk = original_frames, original_denoise
            ar_module.ar_one_frame = original_one_frame
        stage_times["render"] = time.monotonic() - state["t"]
        if not results:
            raise rpc.PluginError(rpc.JOB_FAILED, "MiniMax Music 3 produced no audio")
        audio = results[0].audio if len(results) == 1 else mx.concatenate([r.audio for r in results], axis=0)
        sample_rate = results[0].sample_rate
        output_path.parent.mkdir(parents=True, exist_ok=True)
        partial = output_path.with_name(output_path.stem + ".part.wav")
        audio_write(partial, audio, sample_rate)
        os.replace(partial, output_path)
        samples = int(audio.shape[0])
        return {
            "schema": "music.generate/1",
            "output_path": str(output_path),
            "duration_sec": round(samples / sample_rate, 3),
            "sample_rate": int(sample_rate),
            "seed": seed,
            "preset": settings["preset"],
            "instrumental": instrumental,
            "truncated": False,
            "used": {"steps": settings["steps"], "guidance": settings["guidance"], "max_duration_sec": duration,
                     "prompt_tokens": tokens, "lyric_lines_dropped": dropped, "lyrics": lyrics,
                     **({"lora": {k: v for k, v in descriptor.items() if k != "path"}} if descriptor else {})},
            "stages": {"load": round(loaded - started, 2),
                       **{k: round(v, 2) for k, v in stage_times.items()}},
            "sidecar_files": [],
            "model": {"path": str(model_dir)},
            "elapsed_sec": round(time.monotonic() - started, 2),
        }


def status(_params: dict, _job: rpc.Job | None) -> dict:
    ready = importlib.util.find_spec("mlx_audio.music.models.minimax_music3") is not None
    return {"ready": ready, "missing": [] if ready else ["mlx-audio"],
            "message": "MiniMax Music 3 engine is installed" if ready else "The mlx-audio package is not installed"}


def main() -> int:
    proto = rpc.claim_stdout()  # before anything that might print
    parser = argparse.ArgumentParser(prog="minimax-music3-engine")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("serve")
    sub.add_parser("status")
    p_gen = sub.add_parser("music.generate", help="one song (the music.generate capability)")
    p_gen.add_argument("params", help="JSON file holding the music.generate params")
    args = parser.parse_args()

    engine = Engine()
    if args.command == "serve":
        info = {"id": MANIFEST["id"], "version": VERSION, "capabilities": ["music.generate"], "models": []}

        def load(params: dict, _job: rpc.Job) -> dict:
            if params.get("model_dir"):
                engine.load(Path(params["model_dir"]).expanduser().resolve())
            return {}

        def unload(_params: dict, _job: rpc.Job) -> dict:
            engine.unload()
            return {}

        # Weights are managed by the host's model manager, so setup only reports readiness.
        handlers = {"music.generate": engine.generate, "status": status, "setup": status,
                    "load": load, "unload": unload}
        return rpc.Server(proto, info, handlers).run()
    if args.command == "status":
        state = status({}, None)
        proto.write(json.dumps(state) + "\n")
        return 0 if state["ready"] else 1
    params = json.loads(Path(args.params).read_text(encoding="utf-8"))
    return rpc.run_once(proto, engine.generate, params)


if __name__ == "__main__":
    sys.exit(main())
