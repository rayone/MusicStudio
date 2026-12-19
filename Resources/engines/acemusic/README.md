# ACE Music V1 Flash engine

ACE Music V1 Flash song generation (MLX), packaged as a music engine plugin (`docs/ENGINE_PLUGINS.md`). A looped language model writes a plan (tempo, key, meter, length, language), optionally an ABC score, then music tokens; a DiT and an audio decoder render them in 30.72 s windows while the song is still being written. Songs run up to 600 s at 48 kHz stereo. Built on [ACE Music](https://acemusic.ai).

The engine runs the `acemusic` package (pinned to commit `db0a216` in `engine-requirements.txt`) in its own Python 3.14.7 environment. Weights come from `ACE-Music/ACE-Music-V1-Flash` at revision `24af681c`. Only the BF16 model ships: it downloads the `lm` folder plus the `drafter`, `dit` and `decoder` folders.

## Controls

Every request field ACE Music accepts is a control:

| Control | ACE Music field | Notes |
|---|---|---|
| Steps, Guidance | `steps`, `cfg_scale` | DiT solver steps and guidance. 15 steps, guidance 1.0 is the evaluated recipe |
| Score first (`cot`) | `abc` | Full writes an ABC score before the music; Off goes straight to music |
| ABC score | `score` | A score to follow (a cover). Its tempo, key and meter go into the plan |
| Length | `duration` or `max_duration` | Target aims for the Duration; Auto lets the plan choose, up to the Duration |
| Key, Meter, BPM | `keyscale`, `timesignature`, `bpm` | Auto (or BPM 0) leaves the value to the plan |
| Solver | `sampler` | `ab3`, `euler`, `euler16`, `euler50` |
| Loop passes | `ACEMUSIC_LOOP_DEPTH` | Passes through the recurrent block: 1, 2 (default) or 3 |
| Render | `streaming` | Streamed windows, or one render after the last music token |
| Seam frames, Score bars | `redo`, `score_batch` | Frames recomputed at each window seam; bars per score update |
| Memory | `--staged` | Staged unloads the language model before the audio models, for small-memory Macs |
| Draft text, Draft music | `--draft-text`, `--draft-music` | Draft-model proposals per round; 0 turns drafting off |
| Plan / Score / Music sampling | `sampling.{plan,abc,music}` | Temperature, top-k, top-p, penalty and window per stage |

## Presets

Timed on 2026-12-13 on an Apple M5 Max with 128 GB through `src/plugin.py music.generate` (each run starts the model workers, so load time is included). Same 60 s request (cinematic trance, two sung lines) with seeds 7 and 11; times are the mean of the two seeds. These timings used the 4-bit language model, which has since been removed; only BF16 ships now. A 300 s BF16 song with the Quality settings took 110 s (0.37 seconds per audio second).

| Settings | Time | Seconds per audio second |
|---|---|---|
| **8 steps, score off, 1 loop pass (Draft)** | 11.4 s | 0.19 |
| **15 steps, score full, 2 loop passes, AB3, guidance 1.0 (Default)** | 15.7 s | 0.26 |
| **15 steps, score full, 3 loop passes, AB3, guidance 1.0 (Quality)** | 17.4 s | 0.29 |

- **Draft:** the fastest settings that still produced a full-length take every time. Not checked by ear.
- **Default:** the model's evaluated recipe.
- **Quality:** three loop passes, which the model card reports as the highest WildSongBench mean (6.509 against 6.484 at two). It fits within the Draft + Default budget (27 s). Not checked by ear on this Mac.

## License

Weights: ACE Music v1 Flash Community License Agreement. Code: Apache-2.0. Both texts are in `LICENSE.txt`. ACE Music v1 Flash is licensed under the ACE Music v1 Flash Community License Agreement, Copyright © 2026 TimeDomain, Inc. All Rights Reserved. Products that use it must show "ACE Music" linked to https://acemusic.ai; MusicStudio shows it in Generation Parameters while an ACE Music model is selected.
