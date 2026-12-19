# Agent Guide — Generating Music with MusicStudio

MusicStudio runs local MLX text-to-music engines and post-processing plugins on Apple Silicon Macs (`arm64`, macOS 14+).

## 1. One-Command Setup (Fresh or Existing Mac)

Run from the repository root. Uses the repo's vendored `./bin/uv` — no pre-installed Python needed and safe to re-run (idempotent):

```sh
# Auto-pick the best music model for this Mac's unified RAM + install CoverArtGen & SongBench
./setup.command --engine auto --plugins all

# Or choose a specific engine / commercial-safe plugin set (SongBench is academic/non-commercial only)
./setup.command --engine acemusic --cover-art
./setup.command --engine yue2 --plugins coverartgen
./setup.command --engine minimax-music3 --plugins none
```

`./setup.command` outputs a JSON summary with `python`, `studio_cli`, `models`, and `plugins`.

Verify installed models and plugins at any time:

```sh
PY=~/.MusicStudio/venv/bin/python3
STUDIO=./Resources/studio.py

"$PY" "$STUDIO" models
"$PY" "$STUDIO" plugins list
```

## 2. Generate Music (Staged & Memory-Safe)

**Hard rule:** Never run concurrent MLX renders or plugin jobs — each heavyweight model uses ~13–34 GB unified memory.

### Multiple takes of one song (warm engine + staged plugins)
```sh
"$PY" "$STUDIO" generate \
  --model acemusic:ACE-Music-V1-Flash-bf16 \
  --title "Neon Drift" \
  --caption "Dark atmospheric synthwave with pulsing analog bass, shimmering arpeggios, and ethereal female alto vocals, 118 BPM, F minor." \
  --lyrics $'[Intro]\n\n[Verse 1]\nCity glass reflects the static sky\n\n[Chorus]\nDrift across the midnight wire\n\n[Outro]' \
  --bpm 118 --keyscale "F minor" --timesignature "4/4" \
  --duration 180 --count 3 --plugins songbench,coverartgen
```
With `--count > 1`, the music engine stays warm in a single JSON-RPC `serve` session across all takes, unloads cleanly, then boots `songbench` once for all takes, unloads, and boots `coverartgen` once for all takes.

### Multiple distinct songs (avoid redundant model loads!)
1. Generate all songs **audio-only** first (`--plugins none` is the default):
   ```sh
   "$PY" "$STUDIO" generate --model <MODEL_ID> --title "<Song 1>" --caption "<Prompt 1>" --lyrics "<Lyrics 1>" --duration 180
   "$PY" "$STUDIO" generate --model <MODEL_ID> --title "<Song 2>" --caption "<Prompt 2>" --lyrics "<Lyrics 2>" --duration 210
   ```
   Parse the `"event": "complete"` JSON line from stdout to capture `item.id` and `output_file`.
2. Run **one** staged post-processing pass across all generated IDs (or `--missing` to backfill everything):
   ```sh
   "$PY" "$STUDIO" post-process --plugins songbench,coverartgen --generation-ids <id1,id2,...>
   ```

## 3. Prompt & Lyric Rules per Engine

| Engine (`--model`) | RAM | Prompt format (`--caption`) | Lyrics (`--lyrics`) | Extra controls |
|---|---|---|---|---|
| **ACE Music V1 Flash** (`acemusic:ACE-Music-V1-Flash-bf16`) | 48 GB+ | Rich natural prose describing genre, mood, instrumentation, vocals, and dynamic arc | Title-case tags (`[Intro]`, `[Verse 1]`, `[Chorus]`, `[Outro]`). Empty = instrumental. | `--bpm`, `--keyscale`, `--timesignature`, `--duration` (10–600 s), `--steps` (default 15, 24 recommended), `--guidance` (default 1.0), `--cot full\|off`, `--option sampler=ab3` |
| **MiniMax Music 3** (`minimax_music3:MiniMax-Music3-mxfp8` / `-4bit`) | 16–32 GB+ | Multi-line structured prompt (`Global Metadata`, `Vocal Details`, `Arrangement`) or descriptive text | Lowercase tags (`[intro]`, `[verse]`, `[chorus]`, `[outro]`). Empty = `[instrumental]`. | `--duration` (10–360 s), `--steps` (2–30), `--guidance` (1.0–3.0) |
| **YuE2-3B** (`yue2:YuE2-3B-8bit` / `-bf16`) | 24–48 GB+ | Concise comma-separated tagline: language, genre, vocal character, instruments, mood, BPM | Title-case tags (`[Intro]`, `[Verse]`, `[Chorus]`, `[Outro]`). Empty = `[Instrumental]`. | `--steps` (8–64), `--guidance` (1.0), `--cot full\|melody\|off`, `--option time_wish_sec=180` (instrumentals) |

Every completed generation automatically:
- Normalizes audio to −14 LUFS / −1 dBTP (keeping `<stem>_raw.wav`),
- Runs DSP analysis, writes metadata tags, and records the track in `~/.MusicStudio/studio.db`,
- Saves its vibe, prompt, lyric segment blueprint, model, and parameters as a reusable template in the library.

For full command and flag reference, see [docs/CLI.md](docs/CLI.md).
