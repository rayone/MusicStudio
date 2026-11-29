"""Private Lyra CLI entry point for a single adapter-enabled generation."""
from __future__ import annotations

import json
from pathlib import Path
import sys
_src = Path(__file__).resolve().parent
if not (_src / 'music_lora.py').is_file():
    sys.path.insert(0, str(_src.parents[2] / 'plugins' / 'sdk'))


import mlx.core as mx
import music_lora
import lyra.cli
import lyra.pipeline


def main():
    adapters = json.loads(Path(sys.argv[1]).read_text())
    layouts = music_lora.request_layouts(adapters, 'yue2')
    tensors = {key: mx.load(adapters[key]['path']) for key in layouts
               if any(adapters[key]['strengths'].values())}
    provenance = music_lora.adapter_provenance(adapters, layouts)
    base = lyra.pipeline.YuE2Pipeline

    class AdaptedPipeline(base):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.weights.update(provenance)
            self._lora_bound = set()

        def _bind(self, model, stage, *, conditioning=False):
            marker = '_music_lora_' + stage
            if getattr(model, marker, None) is not None:
                return
            active = {key: (layout, tensors[key], adapters[key]['strengths'][stage])
                      for key, layout in layouts.items()
                      if adapters[key]['strengths'].get(stage, 0)
                      and not (conditioning and key == 'particle')}
            if active:
                patches = music_lora.bind_adapters(model, active.values(), stage)
                object.__setattr__(model, marker, patches)
                self._lora_bound.update((key, stage) for key in active)

        def _load_model(self, for_nar=False):
            if not for_nar:
                model = super()._load_model(for_nar=False)
                self._bind(model, 'ar')
                return model
            if self._nar is not None:
                return super()._load_model(for_nar=True)
            shared = self._ar if self.precision == 'bf16' and self._nar is None else None
            patches = getattr(shared, '_music_lora_ar', []) if shared is not None else []
            wrappers = [(parent, name, getattr(parent, name)) for parent, name, _ in patches]
            for parent, name, original in patches:
                setattr(parent, name, original)
            try:
                model = super()._load_model(for_nar=True)
            finally:
                for parent, name, wrapper in wrappers:
                    setattr(parent, name, wrapper)
            # Particle distills target composition, not the renderer's BF16 conditioning.
            if shared is not None and adapters.get('particle', {}).get('strengths', {}).get('ar'):
                for parent, name, original in patches:
                    setattr(parent, name, original)
                object.__setattr__(shared, '_music_lora_ar', None)
            self._bind(self._bf16_ar, 'ar', conditioning=True)
            self._bind(model, 'nar')
            return model

        def __call__(self, *args, **kwargs):
            result = super().__call__(*args, **kwargs)
            required = {(key, stage) for key, descriptor in adapters.items()
                        for stage, strength in descriptor['strengths'].items() if strength}
            if not required <= self._lora_bound:
                raise RuntimeError('Requested LoRA stages were not applied')
            return result

    lyra.pipeline.YuE2Pipeline = AdaptedPipeline
    return lyra.cli.main(sys.argv[2:])


if __name__ == '__main__':
    sys.exit(main())
