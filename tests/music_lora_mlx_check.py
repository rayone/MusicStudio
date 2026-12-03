"""Small MLX LoRA residual and restoration check; run with an engine Python."""
import sys
import argparse
import json
import os
import subprocess
import tempfile
from pathlib import Path

import mlx.core as mx
import mlx.nn as nn

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Resources' / 'plugins' / 'sdk'))
from music_lora import AdapterLayout, Projection, bind_adapters, bind_stage
from music_lora import inspect_adapter


class Attention(nn.Module):
    def __init__(self, projection):
        super().__init__()
        self.q_proj = projection


class Layer(nn.Module):
    def __init__(self, projection):
        super().__init__()
        self.self_attn = Attention(projection)


class Backbone(nn.Module):
    def __init__(self, projection):
        super().__init__()
        self.layers = [Layer(projection)]


class Model(nn.Module):
    def __init__(self, projection):
        super().__init__()
        self.model = Backbone(projection)


def check(projection):
    model = Model(projection)
    width = (projection.scales.shape[-1] * projection.group_size
             if isinstance(projection, nn.QuantizedLinear) else projection.weight.shape[1])
    a = mx.arange(2 * width, dtype=mx.float32).reshape(2, width) / (width * 10)
    b = mx.array([[0.3, 0.1], [-0.2, 0.4], [0.5, 0.2]])
    x = mx.arange(width, dtype=mx.float32).reshape(1, width) / width
    original = model.model.layers[0].self_attn.q_proj
    expected = original(x) + 0.7 * ((x @ a.T) @ b.T) + 0.4 * ((x @ a.T) @ b[::-1].T)
    p = Projection('ar', 0, 'self_attn', 'q_proj', 'a', 'b', None, 2, 0, 3, 1.0)
    layout = AdapterLayout('minimax_music3', (p,))
    changes = bind_adapters(model, [(layout, {'a': a, 'b': b}, 0.7),
                                    (layout, {'a': a, 'b': b[::-1]}, 0.4)], 'ar')
    actual = model.model.layers[0].self_attn.q_proj(x)
    assert bool(mx.allclose(actual, expected, atol=1e-5).item())
    for parent, name, base in changes:
        setattr(parent, name, base)
    assert model.model.layers[0].self_attn.q_proj is original
    assert bool(mx.array_equal(model.model.layers[0].self_attn.q_proj(x), original(x)).item())


def fixture_check(home, engine):
    models = Path(os.environ.get('MUSICSTUDIO_MODELS_DIR', Path.home() / '.MusicStudio/models'))
    if engine == 'minimax-music3':
        print('MiniMax MXFP8 real render check skipped (no fixture LoRA)')
    else:
        digest = '67a48492d87949acb3e7abd70021d738e103587425173074e273669fc84f2156'
        directory = home / 'loras/yue2' / digest
        metadata = json.loads((directory / 'adapter.json').read_text())
        descriptor = {k: metadata[k] for k in ('id', 'name', 'sha256', 'source') if k in metadata}
        descriptor.update(strengths={'ar': 1.0, 'nar': 1.0}, path=str(directory / 'adapter.safetensors'))
        model = models / 'vanch007/mlx-Yue2-3B'
        child = Path(__file__).resolve().parents[1] / 'Resources/engines/yue2/src/yue2_lora.py'
        with tempfile.TemporaryDirectory() as work:
            work = Path(work)
            desc = work / 'descriptor.json'
            desc.write_text(json.dumps({'lora': descriptor}))
            request = work / 'request.json'
            request.write_text(json.dumps({'generation_config': {'semantic': {'min_tokens': 25, 'max_tokens': 25}, 'ode_steps': 8}}))
            for precision in ('8bit', 'bf16'):
                if not (model / f'ar-{precision}.safetensors').is_file():
                    print(f'SKIPPED YuE2 {precision}: weights not installed')
                    continue
                output = work / precision
                subprocess.run([sys.executable, str(child), str(desc), 'generate', '--request', str(request),
                                '--model', str(model), '--vae', str(models / 'm-a-p/YuE2-Vae'),
                                '--precision', precision, '--mode', 'off', '--style', 'qtstrm, quiet storm, Rhodes',
                                '--lyrics', '[Instrumental]', '--seed', '4242', '--output', str(output), '--offline'],
                               check=True)
                result = json.loads((output / 'result.json').read_text())
                assert result['weights']['lora']['id'] == descriptor['id']
                check_audio(output / 'audio.flac', 48000)
                print(f'YuE2 {precision} Quiet Storm real render passed')
        from lyra.ar import load_ar
        native = home / 'loras/yue2/e408fd3148b75b1165f7ddbf63db575d83bb6402a0b5f876fcb767dbcb2c5414/adapter.safetensors'
        native_layout = inspect_adapter(native, 'yue2')
        assert native_layout.stages == ('ar',)
        native_model = load_ar(model, precision='bf16', verify=False)
        patches = bind_stage(native_model, native_layout, mx.load(str(native)), 'ar', 1.0)
        assert patches
        for parent, name, original in patches:
            setattr(parent, name, original)
        print('YuE2 Instrumental native AR binding passed')


def check_audio(path, rate):
    import wave
    if Path(path).suffix == '.wav':
        with wave.open(str(path)) as audio:
            assert audio.getframerate() == rate and audio.getnchannels() == 2 and audio.getnframes() > 0
    else:
        import numpy as np
        import soundfile as sf
        audio, sample_rate = sf.read(str(path), always_2d=True)
        assert sample_rate == rate and audio.shape[0] > 0 and audio.shape[1] == 2 and np.isfinite(audio).all()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--fixture-home', type=Path)
    parser.add_argument('--engine', choices=('yue2', 'minimax-music3'))
    args = parser.parse_args()
    if bool(args.fixture_home) != bool(args.engine):
        parser.error('--fixture-home and --engine are required together')
    check(nn.Linear(4, 3))
    for bits in (4, 6, 8):
        check(nn.QuantizedLinear(64, 3, group_size=64, bits=bits))
    check(nn.QuantizedLinear(64, 3, group_size=32, bits=8, mode='mxfp8'))
    print('MLX LoRA residual and restoration passed')
    if args.fixture_home:
        fixture_check(args.fixture_home, args.engine)


if __name__ == '__main__':
    main()
