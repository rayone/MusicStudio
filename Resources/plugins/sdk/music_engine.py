"""Shared base class for MusicStudio music engine plugins (docs/ENGINE_PLUGINS.md).

Unifies manifest loading, preset and control validation, request & LoRA validation, MLX
memory lifecycle, atomic WAV output commits, canonical `music.generate/1` result assembly,
readiness checks, and the JSON-RPC / CLI runner so concrete engines (`YuE2Engine`,
`MiniMaxMusic3Engine`, etc.) only implement the model-specific divergence.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
import argparse
from dataclasses import dataclass, field
import gc
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Callable

import music_lora
import plugin_rpc as rpc


@dataclass(frozen=True)
class RenderContext:
    """Validated, normalized inputs common to every `music.generate` job."""
    params: dict
    output_path: Path
    model_dir: Path
    models_dir: Path | None
    seed: int
    caption: str
    lyrics: str
    instrumental: bool
    duration: float
    settings: dict
    layouts: dict
    provenance: dict


@dataclass
class RenderResult:
    """Model-specific synthesis output returned by `MusicEngine.synthesize`."""
    duration_sec: float
    sample_rate: int
    used_extra: dict = field(default_factory=dict)
    stages: dict[str, float] = field(default_factory=dict)
    sidecar_files: list[str] = field(default_factory=list)
    model_info: dict = field(default_factory=dict)
    truncated: bool = False
    instrumental: bool | None = None


class MusicEngine(ABC):
    """Template-method base class shared by all `music.generate` engine plugins."""

    prog_name: str = "music-engine"
    required_module: str = ""
    missing_package: str = ""
    require_caption: bool = False
    resolve_model_dir: bool = True

    def __init__(self, manifest_path: Path) -> None:
        self.manifest_path = manifest_path
        self.manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.plugin_id: str = self.manifest["id"]
        self.plugin_name: str = self.manifest["name"]
        self.version: str = self.manifest["version"]
        self.engine_spec: dict = self.manifest["engine"]
        self.family: str = self.engine_spec["family"]
        self.controls: dict[str, dict] = {c["name"]: c for c in self.engine_spec.get("controls", [])}
        self.presets: dict[str, dict] = self.engine_spec.get("presets", {})
        self.instrumental_tag: str = self.engine_spec.get("instrumental_tag", "[instrumental]")

        self.model = None
        self.model_dir: Path | None = None

    # --- Shared validation & configuration ------------------------------------

    def resolve_settings(self, params: dict) -> dict:
        preset = params.get("preset", "default")
        if preset not in self.presets:
            raise rpc.PluginError(rpc.INVALID_PARAMS, f"Unknown preset '{preset}'")
        settings = {c["name"]: c["default"] for c in self.engine_spec.get("controls", []) if "default" in c}
        settings.update(self.presets[preset])
        options = params.get("options") or {}
        if not isinstance(options, dict):
            raise rpc.PluginError(rpc.INVALID_PARAMS, "options must be an object")
        for name, value in options.items():
            control = self.controls.get(name)
            if control is None:
                raise rpc.PluginError(rpc.INVALID_PARAMS, f"Unknown option '{name}'")
            ctype = control.get("type")
            if ctype == "number":
                if not isinstance(value, (int, float)) or isinstance(value, bool) or not (control["min"] <= value <= control["max"]):
                    raise rpc.PluginError(rpc.INVALID_PARAMS, f"{name} must be {control['min']}–{control['max']}")
            elif ctype == "choice" and value not in control["values"]:
                raise rpc.PluginError(rpc.INVALID_PARAMS, f"{name} must be one of {', '.join(control['values'])}")
            settings[name] = value
        if "steps" in settings:
            steps_val = settings["steps"]
            if isinstance(steps_val, bool) or not isinstance(steps_val, (int, float)) or int(steps_val) != steps_val:
                raise rpc.PluginError(rpc.INVALID_PARAMS, "steps must be a whole number")
            settings["steps"] = int(steps_val)
        if "guidance" in settings:
            settings["guidance"] = float(settings["guidance"])
        settings["preset"] = preset
        return settings

    def validate_request(self, params: dict) -> RenderContext:
        output = params.get("output_path")
        if not isinstance(output, str) or not output.lower().endswith(".wav"):
            raise rpc.PluginError(rpc.INVALID_PARAMS, "output_path must be a .wav path")
        output_path = Path(output).expanduser().resolve()

        raw_model_dir = Path(str(params.get("model_dir") or "")).expanduser()
        model_dir = raw_model_dir.resolve() if self.resolve_model_dir else raw_model_dir
        models_dir = Path(params["models_dir"]).expanduser() if params.get("models_dir") else None

        seed = params.get("seed", 0)
        if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
            raise rpc.PluginError(rpc.INVALID_PARAMS, "seed must be a whole number of 0 or more")

        caption = str(params.get("caption") or "").strip()
        if self.require_caption and not caption:
            raise rpc.PluginError(rpc.BAD_INPUT, "A music description is required")

        max_dur = self.engine_spec.get("max_duration_sec", 360)
        min_dur = self.engine_spec.get("min_duration_sec", 1)
        raw_duration = params.get("max_duration_sec", max_dur)
        if isinstance(raw_duration, bool) or not isinstance(raw_duration, (int, float)):
            raise rpc.PluginError(rpc.INVALID_PARAMS, "max_duration_sec must be a number")
        duration = float(min(max(raw_duration, min_dur), max_dur))

        settings = self.resolve_settings(params)

        raw_lyrics = str(params.get("lyrics") or "").strip()
        instrumental = bool(params.get("instrumental")) or raw_lyrics.lower() in ("", "[instrumental]")
        lyrics = self.instrumental_tag if instrumental else raw_lyrics

        self.check_model_files(model_dir, models_dir, settings)

        try:
            layouts = music_lora.request_layouts(params, self.family)
        except FileNotFoundError as error:
            raise rpc.PluginError(rpc.NOT_SET_UP, rpc.short_message(error)) from error
        except (ValueError, OSError) as error:
            raise rpc.PluginError(rpc.INVALID_PARAMS, rpc.short_message(error)) from error
        provenance = music_lora.adapter_provenance(params, layouts)

        return RenderContext(
            params=params,
            output_path=output_path,
            model_dir=model_dir,
            models_dir=models_dir,
            seed=seed,
            caption=caption,
            lyrics=lyrics,
            instrumental=instrumental,
            duration=duration,
            settings=settings,
            layouts=layouts,
            provenance=provenance,
        )

    # --- Shared MLX lifecycle & atomic I/O helpers ----------------------------

    @staticmethod
    def configure_wired_memory(fraction: float = 0.75) -> None:
        """Reserve up to `fraction` of physical RAM for MLX wired buffers."""
        try:
            import mlx.core as mx
            total = int(subprocess.check_output(["sysctl", "-n", "hw.memsize"]).decode().strip())
            mx.set_wired_limit(int(total * fraction))
        except Exception as error:  # noqa: BLE001 - best-effort optimisation
            print(f"Could not set the wired memory limit: {error}", file=sys.stderr, flush=True)

    def load(self, model_dir: Path) -> None:
        """Warm or switch the in-process model weights; no-op for out-of-process engines."""
        if self.model is not None and self.model_dir == model_dir:
            return
        self.unload()
        loaded = self.load_model(model_dir)
        if loaded is not None:
            self.model = loaded
            self.model_dir = model_dir

    def unload(self) -> None:
        """Release cached weights and clear the MLX Metal buffer cache."""
        self.on_unload()
        self.model = None
        self.model_dir = None
        gc.collect()
        try:
            import mlx.core as mx
            mx.clear_cache()
        except Exception:  # noqa: BLE001 - freeing memory is best effort
            pass

    @staticmethod
    def write_pcm24_wav(path: Path, samples, sample_rate: int) -> None:
        """Write floating-point samples in [-1, 1] as 24-bit little-endian PCM WAV."""
        import wave
        import numpy as np

        arr = np.asarray(samples, dtype=np.float32)
        channels = 1 if arr.ndim == 1 else int(arr.shape[1])
        scaled = np.round(np.clip(arr, -1.0, 1.0) * 8_388_607.0).astype("<i4")
        packed = np.ascontiguousarray(scaled.reshape(-1).view(np.uint8).reshape(-1, 4)[:, :3]).tobytes()
        with wave.open(str(path), "wb") as wf:
            wf.setnchannels(channels)
            wf.setsampwidth(3)
            wf.setframerate(int(sample_rate))
            wf.writeframes(packed)

    @staticmethod
    def commit_wav(output_path: Path, write_fn: Callable[[Path], None]) -> None:
        """Write to a sibling `.part.wav` file and atomically replace `output_path`."""
        output_path.parent.mkdir(parents=True, exist_ok=True)
        partial = output_path.with_name(f"{output_path.stem}.part.wav")
        try:
            write_fn(partial)
            os.replace(partial, output_path)
        except BaseException:
            partial.unlink(missing_ok=True)
            raise

    # --- Template method & divergence hooks -----------------------------------

    def check_model_files(self, model_dir: Path, models_dir: Path | None, settings: dict) -> None:
        """Override to verify required weight files before LoRA or model loading."""

    def load_model(self, model_dir: Path):
        """Override for in-process engines that hold loaded weights between jobs."""
        return None

    def on_unload(self) -> None:
        """Override to clear additional per-engine state (tokenizers, caches) on unload."""

    @abstractmethod
    def synthesize(self, ctx: RenderContext, job: rpc.Job | None) -> RenderResult:
        """Model-specific synthesis step: write WAV to `ctx.output_path` and return metadata."""

    def plan_score(self, params: dict, job: rpc.Job | None) -> dict:
        """Optional `music.plan` capability for symbolic score-only composition."""
        raise rpc.PluginError(rpc.INVALID_PARAMS, f"{self.plugin_name} does not support score-only planning")

    def generate(self, params: dict, job: rpc.Job | None) -> dict:
        ctx = self.validate_request(params)
        started = time.monotonic()
        res = self.synthesize(ctx, job)
        elapsed = round(time.monotonic() - started, 2)
        final_instrumental = ctx.instrumental if res.instrumental is None else res.instrumental
        used = {
            "steps": ctx.settings.get("steps"),
            "guidance": ctx.settings.get("guidance"),
            "max_duration_sec": ctx.duration,
            **res.used_extra,
            **ctx.provenance,
        }
        return {
            "schema": "music.generate/1",
            "output_path": str(ctx.output_path),
            "duration_sec": round(res.duration_sec, 3),
            "sample_rate": int(res.sample_rate),
            "seed": ctx.seed,
            "preset": ctx.settings["preset"],
            "instrumental": final_instrumental,
            "truncated": bool(res.truncated),
            "used": {k: v for k, v in used.items() if v is not None},
            "stages": {k: round(v, 2) for k, v in res.stages.items() if isinstance(v, (int, float))},
            "sidecar_files": list(res.sidecar_files),
            "model": res.model_info or {"path": str(ctx.model_dir)},
            "elapsed_sec": elapsed,
        }

    # --- Shared status & CLI / JSON-RPC server --------------------------------

    def status(self, _params: dict | None = None, _job: rpc.Job | None = None) -> dict:
        ready = importlib.util.find_spec(self.required_module) is not None if self.required_module else True
        pkg = self.missing_package or self.required_module
        return {
            "ready": ready,
            "missing": [] if ready else [pkg],
            "message": (
                f"{self.plugin_name} engine is installed"
                if ready else f"The {pkg} package is not installed"
            ),
        }

    def main(self, argv: list[str] | None = None) -> int:
        proto = rpc.claim_stdout()  # before anything that might print
        capabilities = list(self.manifest.get("capabilities") or ["music.generate"])
        parser = argparse.ArgumentParser(prog=self.prog_name)
        sub = parser.add_subparsers(dest="command", required=True)
        sub.add_parser("serve")
        sub.add_parser("status")
        p_gen = sub.add_parser("music.generate", help="one song (the music.generate capability)")
        p_gen.add_argument("params", help="JSON file holding the music.generate params")
        if "music.plan" in capabilities:
            p_plan = sub.add_parser("music.plan", help="symbolic score plan only (the music.plan capability)")
            p_plan.add_argument("params", help="JSON file holding the music.plan params")
        args = parser.parse_args(argv)

        if args.command == "serve":
            info = {
                "id": self.plugin_id,
                "version": self.version,
                "capabilities": capabilities,
                "models": [],
            }

            def handle_load(params: dict, _job: rpc.Job) -> dict:
                if params.get("model_dir"):
                    path = Path(params["model_dir"]).expanduser()
                    self.load(path.resolve() if self.resolve_model_dir else path)
                return {}

            def handle_unload(_params: dict, _job: rpc.Job) -> dict:
                self.unload()
                return {}

            handlers = {
                "music.generate": self.generate,
                "status": self.status,
                "setup": self.status,
                "load": handle_load,
                "unload": handle_unload,
            }
            if "music.plan" in capabilities:
                handlers["music.plan"] = self.plan_score
            return rpc.Server(proto, info, handlers).run()

        if args.command == "status":
            state = self.status({}, None)
            proto.write(json.dumps(state) + "\n")
            return 0 if state["ready"] else 1

        params = json.loads(Path(args.params).read_text(encoding="utf-8"))
        handler = self.plan_score if args.command == "music.plan" else self.generate
        return rpc.run_once(proto, handler, params)
