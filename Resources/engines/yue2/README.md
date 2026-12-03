# YuE2 engine

YuE2-3B song generation (MLX), packaged as a music engine plugin (`docs/ENGINE_PLUGINS.md`). It plans the song, writes it as tokens and renders the audio. It ends each song itself, at up to about 6 minutes. Instrumentals accept a Time wish as a prompt hint, not a hard limit.

## Presets

Timed on 2026-11-22 on an Apple M5 Max with 128 GB, YuE2-3B bf16. Same song (synth-pop, two verses and a chorus) with seeds 4242 and 1001, run in the engine's own environment. Each song came out 35–58 s long; times are the mean of the two seeds.

| Settings | Time | Seconds per audio second | Silent |
|---|---|---|---|
| **8 steps, planning off (Draft)** | 23 s | 0.50 | 4.7% |
| 8 steps, planning full | 28 s | 0.65 | 2.9% |
| 16 steps, planning off | 27 s | 0.57 | 4.7% |
| 16 steps, planning full | 31 s | 0.74 | 2.8% |
| **32 steps, planning full, CFG 1.0 (Default)** | 37 s | 0.87 | 2.8% |
| 48 steps, planning full | 44 s | 1.03 | 2.8% |
| **64 steps, planning full, CFG 1.0 (Quality)** | 40 s | 0.94 | 2.8% |

- **Draft:** the fastest combination; every take was a full, sounding song. Not checked by ear.
- **Default:** the model's own settings.
- **Quality:** the most steps the engine accepts, within the Draft + Default budget (60 s). Whether it sounds better than Default is unmeasured: silence and gaps were the same at 32, 48 and 64 steps, nobody has listened, and SongBench has not scored them. With two seeds the timings are noisy (64 steps ran faster than 48).
