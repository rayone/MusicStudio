"""MiniMax Music 3 engine (docs/ENGINE_PLUGINS.md, capability music.generate).

Shares `MusicEngine` (`music_engine.py`) with all other music engines for request/control/LoRA
validation, MLX memory lifecycle, atomic WAV output, result formatting, and JSON-RPC/CLI
serving, diverging only for MiniMax's prompt-token budget, AR LoRA binding, and in-process
`mlx_audio` synthesis.
"""
from __future__ import annotations

import math
from pathlib import Path
import sys
import time

_SRC = Path(__file__).resolve().parent
sys.path.insert(0, str(_SRC))
if not (_SRC / "plugin_rpc.py").is_file():  # running from the source tree, not an install
    sys.path.insert(0, str(_SRC.parents[2] / "plugins" / "sdk"))

from music_engine import MusicEngine, RenderContext, RenderResult  # noqa: E402
import music_lora  # noqa: E402
import plugin_rpc as rpc  # noqa: E402

PROMPT_TOKEN_BUDGET = 4500     # the model rejects prompts over 5000 tokens
CHARS_PER_TOKEN = 3.5          # estimate when the tokenizer file is missing
FIXED_OVERHEAD_TOKENS = 24


class MiniMaxMusic3Engine(MusicEngine):
    prog_name = "minimax-music3-engine"
    required_module = "mlx_audio.music.models.minimax_music3"
    missing_package = "mlx-audio"
    require_caption = True

    def __init__(self, manifest_path: Path) -> None:
        super().__init__(manifest_path)
        self.tokenizer = None

    def check_model_files(self, model_dir: Path, models_dir: Path | None, settings: dict) -> None:
        if not (model_dir / "config.json").is_file():
            raise rpc.PluginError(rpc.NOT_SET_UP, "The MiniMax Music 3 model folder is missing")

    def load_model(self, model_dir: Path):
        from mlx_audio.music.utils import load_model
        self.configure_wired_memory(0.75)
        loaded = load_model(str(model_dir))
        tokenizer_file = model_dir / "tokenizer" / "tokenizer.json"
        if tokenizer_file.is_file():
            from tokenizers import Tokenizer
            self.tokenizer = Tokenizer.from_file(str(tokenizer_file))
        return loaded

    def on_unload(self) -> None:
        self.tokenizer = None

    def count_tokens(self, caption: str, lyrics: str) -> int:
        if self.tokenizer is not None:
            assembled = (
                f"<|im_start|><|caption_start|>{caption.strip()}<|caption_end|>"
                f"<|lyrics_start|>{lyrics.strip()}<|lyrics_end|><|im_end|><|audio_start|>"
            )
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
        trimmed = "\n".join(lines) or self.instrumental_tag
        return trimmed, self.count_tokens(caption, trimmed), dropped

    def synthesize(self, ctx: RenderContext, job: rpc.Job | None) -> RenderResult:
        t_start = time.monotonic()
        if job is not None:
            job.progress("load", None)
        self.load(ctx.model_dir)
        load_sec = time.monotonic() - t_start

        lyrics, tokens, dropped = self.fit_budget(ctx.caption, ctx.lyrics)
        if dropped:
            print(f"Prompt over {PROMPT_TOKEN_BUDGET} tokens: dropped {dropped} lyric line(s)", file=sys.stderr, flush=True)

        import mlx.core as mx
        import mlx_audio.music.models.minimax_music3.ar as ar_module
        import mlx_audio.music.models.minimax_music3.minimax_music3 as mm

        mm.DIT_CFG_SCALE = ctx.settings["guidance"]
        stage_times: dict[str, float] = {"load": load_sec}
        max_frames = max(1, int(ctx.duration * self.model.config.frame_rate))
        original_frames, original_denoise = mm.generate_frame_hiddens, mm.denoise_chunk
        original_one_frame = ar_module.ar_one_frame
        chunks_total = max(1, (max_frames - 100) // 100) if max_frames > 200 else 1
        state = {"chunk": 0, "calls": 0, "t": time.monotonic()}

        def one_frame_with_progress(*args, **kwargs):
            result = original_one_frame(*args, **kwargs)
            state["calls"] += 1
            frame = state["calls"] - 1
            if job is not None and frame > 0 and frame % 25 == 0:
                job.progress("tokens", min(frame / max_frames, 1.0), f"{frame}/{max_frames} frames")
            return result

        def frames_with_progress(*args, **kwargs):
            t0 = time.monotonic()
            if job is not None:
                job.progress("tokens", 0.0, f"0/{max_frames} frames")
            result = original_frames(*args, **kwargs)
            stage_times["tokens"] = time.monotonic() - t0
            state["t"] = time.monotonic()
            return result

        def denoise_with_progress(*args, **kwargs):
            if job is not None:
                job.check()
            result = original_denoise(*args, **kwargs)
            mx.eval(result)
            state["chunk"] += 1
            if job is not None:
                job.progress("render", min(state["chunk"] / chunks_total, 1.0), f"chunk {state['chunk']}")
            return result

        mm.generate_frame_hiddens, mm.denoise_chunk = frames_with_progress, denoise_with_progress
        ar_module.ar_one_frame = one_frame_with_progress
        patches = []
        try:
            if ctx.layouts:
                try:
                    patches = music_lora.bind_adapters(
                        self.model.language_model,
                        (
                            (layout, mx.load(ctx.params[key]["path"]), ctx.params[key]["strengths"]["ar"])
                            for key, layout in ctx.layouts.items()
                            if ctx.params[key]["strengths"]["ar"]
                        ),
                        "ar",
                    )
                except (ValueError, KeyError, AttributeError) as error:
                    raise rpc.PluginError(rpc.JOB_FAILED, rpc.short_message(error)) from error
            results = list(
                self.model.generate(
                    ctx.caption,
                    lyrics=lyrics,
                    duration=ctx.duration,
                    steps=ctx.settings["steps"],
                    seed=ctx.seed,
                )
            )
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
        sample_rate = int(results[0].sample_rate)
        self.commit_wav(ctx.output_path, lambda partial: self.write_pcm24_wav(partial, audio, sample_rate))
        samples = int(audio.shape[0])
        return RenderResult(
            duration_sec=samples / sample_rate,
            sample_rate=sample_rate,
            used_extra={
                "prompt_tokens": tokens,
                "lyric_lines_dropped": dropped,
                "lyrics": lyrics,
            },
            stages=stage_times,
        )


ENGINE_INSTANCE = MiniMaxMusic3Engine(_SRC.parent / "plugin.json")
generate = ENGINE_INSTANCE.generate
status = ENGINE_INSTANCE.status
main = ENGINE_INSTANCE.main


if __name__ == "__main__":
    sys.exit(main())
