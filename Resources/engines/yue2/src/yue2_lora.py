"""Private Lyra CLI entry point for adapter-enabled and Euler/clamped YuE2 runs."""
from __future__ import annotations

import json
from pathlib import Path
import sys

_src = Path(__file__).resolve().parent
if not (_src / "music_lora.py").is_file():
    sys.path.insert(0, str(_src.parents[2] / "plugins" / "sdk"))

import mlx.core as mx
import numpy as np
import music_lora
import yue2.protocol as yproto
import lyra.cli
import lyra.nar as lyra_nar
import lyra.pipeline

_ACTIVE_ODE_METHOD = "midpoint"


def _patched_config_post_init(self) -> None:
    if (
        self.context != yproto.CONTEXT
        or self.ode_method not in {"midpoint", "euler"}
        or type(self.ode_steps) is not int
        or self.ode_steps < 1
    ):
        raise ValueError("Require context=24576, ode_method in {'midpoint', 'euler'}, and positive integer steps")


def _patched_solve(self, steps=32, cancelled=None, on_progress=None) -> np.ndarray:
    """Midpoint (2 evaluations/step) or Euler (1 evaluation/step) solver with finite latent clamp."""
    if self._closed:
        raise RuntimeError("CachedNAR is closed")
    steps = lyra_nar._positive_integer(steps, "steps")
    if cancelled is not None and not callable(cancelled):
        raise TypeError("cancelled must be callable")
    if on_progress is not None and not callable(on_progress):
        raise TypeError("on_progress must be callable")

    method = _ACTIVE_ODE_METHOD
    state = self._initial_state
    dt = 1.0 / steps
    half_dt = mx.array(dt / 2.0, dtype=mx.float32)
    full_dt = mx.array(dt, dtype=mx.float32)
    mx.eval(half_dt, full_dt)
    for step in range(steps):
        if cancelled is not None and cancelled():
            raise InterruptedError("Cancelled during acoustic flow matching")
        t = 1.0 - step * dt
        raw = lyra_nar._logit(t)
        first = self.velocity(state, raw)
        if method == "euler":
            state = state - (first.astype(mx.float32) * full_dt).astype(mx.bfloat16)
            mx.eval(state)
        else:
            mx.eval(first)
            midpoint = state - (first.astype(mx.float32) * half_dt).astype(mx.bfloat16)
            if cancelled is not None and cancelled():
                raise InterruptedError("Cancelled during acoustic flow matching")
            raw_mid = lyra_nar._logit(t - dt / 2.0)
            velocity = self.velocity(midpoint, raw_mid)
            state = state - (velocity.astype(mx.float32) * full_dt).astype(mx.bfloat16)
            mx.eval(state)
        if on_progress is not None:
            on_progress(step + 1, steps)

    result = np.array(state.astype(mx.float32), dtype=np.float32, copy=True)
    if result.shape != (self.nar_length - 2, lyra_nar._LATENT_DIM):
        raise RuntimeError("Acoustic solver returned an invalid latent shape")
    if not np.isfinite(result).all():
        print("[YuE2] Notice: latents contained numerical edge values; applying finite clamp.",
              file=sys.stderr, flush=True)
        result = np.nan_to_num(result, nan=0.0, posinf=1.0, neginf=-1.0)
    return result


def main() -> int:
    adapters = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")) if sys.argv[1] else {}
    layouts = music_lora.request_layouts(adapters, "yue2") if adapters else {}
    tensors = {
        key: mx.load(adapters[key]["path"])
        for key in layouts
        if any(adapters[key]["strengths"].values())
    }
    provenance = music_lora.adapter_provenance(adapters, layouts) if layouts else {}

    yproto.GenerationConfig.__post_init__ = _patched_config_post_init
    lyra_nar.CachedNAR.solve = _patched_solve
    base = lyra.pipeline.YuE2Pipeline

    class AdaptedPipeline(base):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            if provenance:
                self.weights.update(provenance)
            self._lora_bound = set()

        def _bind(self, model, stage):
            if not layouts:
                return
            marker = "_music_lora_" + stage
            if getattr(model, marker, None) is not None:
                return
            active = {
                key: (layout, tensors[key], adapters[key]["strengths"][stage])
                for key, layout in layouts.items()
                if adapters[key]["strengths"].get(stage, 0)
            }
            if active:
                patches = music_lora.bind_adapters(model, active.values(), stage)
                object.__setattr__(model, marker, patches)
                self._lora_bound.update((key, stage) for key in active)

        def _load_model(self, for_nar=False):
            if not layouts:
                return super()._load_model(for_nar=for_nar)
            if not for_nar:
                model = super()._load_model(for_nar=False)
                self._bind(model, "ar")
                return model
            if self._nar is not None:
                return super()._load_model(for_nar=True)
            shared = self._ar if self.precision == "bf16" and self._nar is None else None
            patches = getattr(shared, "_music_lora_ar", []) if shared is not None else []
            wrappers = [(parent, name, getattr(parent, name)) for parent, name, _ in patches]
            for parent, name, original in patches:
                setattr(parent, name, original)
            try:
                model = super()._load_model(for_nar=True)
            finally:
                for parent, name, wrapper in wrappers:
                    setattr(parent, name, wrapper)
            self._bind(self._bf16_ar, "ar")
            self._bind(model, "nar")
            return model

        def synthesize(self, *args, **kwargs):
            global _ACTIVE_ODE_METHOD
            previous = _ACTIVE_ODE_METHOD
            _ACTIVE_ODE_METHOD = self.generation_config.ode_method
            try:
                return super().synthesize(*args, **kwargs)
            finally:
                _ACTIVE_ODE_METHOD = previous

        def plan(self, *args, **kwargs):
            result = super().plan(*args, **kwargs)
            if layouts and result.request.cot != "off" and result.request.abc is None:
                required_ar = {
                    (key, "ar")
                    for key, descriptor in adapters.items()
                    if descriptor["strengths"].get("ar")
                }
                if not required_ar <= self._lora_bound:
                    raise RuntimeError("Requested AR LoRA stage was not applied during planning")
            return result

        def __call__(self, *args, **kwargs):
            result = super().__call__(*args, **kwargs)
            if layouts:
                required = {
                    (key, stage)
                    for key, descriptor in adapters.items()
                    for stage, strength in descriptor["strengths"].items()
                    if strength
                }
                if not required <= self._lora_bound:
                    raise RuntimeError("Requested LoRA stages were not applied")
            return result

    lyra.pipeline.YuE2Pipeline = AdaptedPipeline
    return lyra.cli.main(sys.argv[2:])


if __name__ == "__main__":
    sys.exit(main())
