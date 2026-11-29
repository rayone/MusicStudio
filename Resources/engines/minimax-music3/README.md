# MiniMax Music 3 engine

MiniMax Music 3 song generation (MLX), packaged as a music engine plugin (`docs/ENGINE_PLUGINS.md`). It writes the song as audio tokens, then renders it in chunks with flow matching. Steps only change the render stage.

## Presets

Timed on 2026-11-22 on an Apple M5 Max with 128 GB, MiniMax Music 3 bf16. Same 30 s song (synth-pop, two verses and a chorus) with seeds 4242, 1001 and 2002, run in the engine's own environment. Times are the mean of the three seeds; "sounding" is the share of 100 ms frames louder than −40 dBFS, lowest to highest seed.

| Settings | Time (range) | Sounding |
|---|---|---|
| 1 step | 45 s (45–46) | 31–70% |
| **2 steps (Draft)** | 47 s (36–55) | 33–73% |
| 4 steps | 79 s (56–91) | 38–76% |
| 6 steps | 89 s (72–103) | 42–78% |
| 10 steps | 104 s (82–124) | 52–89% |
| **30 steps, guidance 1.7 (Default)** | 144 s (113–171) | 72–97% |

- **Draft:** 2 steps, about a third of Default's time. 1 step was no faster within run-to-run noise (45 s against 47 s, with 2-step runs from 36 to 55 s) and sounded slightly less. Not checked by ear: the 2-step takes were silent for 27–67% of the song, against 3–28% at 30 steps.
- **Default:** the model's own settings.
- **Quality:** none. The model accepts at most 30 steps (`mlx_audio` rejects more), so no setting is known to sound better than Default.
- Run-to-run time varies about as much as small step changes: seed 4242 took 124 s at 10 steps and 113 s at 30.

To compare by ear, seed 4242 at 2 and 30 steps: `minimax-music3-ab909eeaff8c.wav` and `minimax-music3-523482a1cf36.wav` in the trial output folder.
