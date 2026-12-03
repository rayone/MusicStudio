# CoverArtGen plugin

Reads a song file's tags (plus Songwriter story and imagery when `GEN_SONGWRITER_ID` is present), composes a varied multi-axis art-direction prompt across 18 visual traditions, camera compositions and lighting palettes, draws a square cover with Z-Image-Turbo (4-bit, MLX) plus the Z-Aesthetic-Pro v1.15 LoRA (`bunnycore/Z-Art-2.1`, pinned, scale 0.85), verifies the drawing has no lettering or musical instruments, and embeds it into the audio file as its front cover. Follows the plugin specification (`docs/PLUGINS.md`, protocol 1).

## `cover.generate`

**Params**

| Name | Type | Default | Meaning |
|---|---|---|---|
| `audio_path` | string | required | Absolute path of an MP3, WAV, M4A or FLAC file |
| `seed` | integer | `0` | Drawing seed. The same file and seed give the same cover. |
| `size` | integer | `1024` | Width and height in pixels, 256–2048, a multiple of 16 |
| `songwriter_url` | string | optional | Songwriter API base URL (e.g. `http://10.0.5.211:8000`) used when `GEN_SONGWRITER_ID` is present |
| `songwriter_token` | string | optional | Bearer token for `songwriter_url` |

**Tags & creative context read**:
- Standard tags: title (`TIT2`), album (`TALB`), genre (`TCON`), comment (`COMM`), and lyrics (`USLT` / `©lyr` / `LYRICS`).
- Custom tags: `TARGET_GENRE`, style (`STYLE`, `SUBGENRE`, `TARGET_SUBGENRE`), mood (`MOOD`, `TARGET_MOODS`, `DSP_MOOD_DESCRIPTOR`), story (`STORY`, `TARGET_STORY`), imagery (`IMAGERY`, `TARGET_IMAGERY`), explicit cover prompt (`COVER_PROMPT`, `TARGET_COVER_PROMPT`), and Songwriter provenance (`GEN_SONGWRITER_ID`, `GEN_SONGWRITER_REVISION`).
- Live Songwriter enrichment: when `GEN_SONGWRITER_ID` is present and `songwriter_url` (or `SONGWRITER_API_URL`) is configured, CoverArtGen queries `GET /v1/songs/{id}` to pull any explicit `cover_prompt` / `engine_prompts.cover`, `Application Scenarios & Imagery` (even for YuE2 renders), `story`, `brief`, and `moods`, falling back cleanly to embedded tags when offline.

**Files written**

`audio_path` itself: a JPEG front cover, replacing any existing front cover. Every other tag is kept.

| Format | Where |
|---|---|
| MP3, WAV | ID3v2.4 `APIC` frame, picture type 3 (front cover) |
| M4A | `covr` atom |
| FLAC | `PICTURE` block, type 3 |

The file is changed on a copy, which replaces the original only after the audio reads back unchanged and the cover reads back byte for byte.

**Lettering & instrument checks**: every drawing is checked with macOS Vision text recognition and image classification. Drawings containing text above `lettering_min_confidence` or a prominent musical instrument above `instrument_max_confidence` are redrawn with a strided seed (`seed + attempt * 7919`) so retries explore a fresh visual combination, up to `lettering_attempts` times.

**Result** (`"schema": "cover.generate/2"`)

```json
{
  "schema": "cover.generate/2",
  "audio_path": "/abs/path/song.mp3",
  "cover_written": true,
  "tag": "ID3v2.4 APIC (front cover)",
  "prompt": "Square full-bleed artwork in Boris Vallejo-inspired heroic fantasy oil painting…",
  "art_style": "Boris Vallejo-inspired heroic fantasy oil painting…",
  "style_family": "heroic_fantasy",
  "composition": "Heroic low-angle worm's-eye framing…",
  "lighting": "molten forge-gold rim light clashing against deep storm-indigo shadows",
  "seed": 238,
  "size": 1024,
  "attempts": 1,
  "lettering": [],
  "instruments": [],
  "model": {"repo": "mflux-community/z-image-turbo-mflux-q4", "revision": "f427e25…"},
  "elapsed_sec": 15.2
}
```

**Errors**: `-32001` weights not set up; `-32002` file missing or unsupported, or its tags describe nothing to draw; `-32004` drawing or Vision checks failed.

## Prompt & variety settings (`config.toml`)

| Key | Meaning |
|---|---|
| `templates` / `template` | List of prompt structures (or a single `template` string). Supports `[art_style]`, `[composition]`, `[lighting]`, `[title]`, `[album]`, `[genre]`, `[style]`, `[mood]`, `[scene]`, `[comments]`, and `[lyrics]`. |
| `exploration_weight` | Baseline weight given to every style family so single-genre albums still span varied visual traditions (default `1.5`; `0` disables exploration). |
| `affinity_power` | Sublinear exponent (`0.25–2.0`, default `0.75`) applied to keyword match scores so fitting styles are boosted without monopolising selection. |
| `compositions` | List of camera / framing angles sampled independently per `(song, seed)`. |
| `lightings` | List of lighting and palette descriptions (plain strings or `{mood = [...], text = "..."}` tables). |
| `max_comment_chars` | Longest scene / comment text placed into the prompt. |
| `lettering_attempts` | Maximum drawings tried before leaving the file unchanged. |
| `lettering_min_confidence` | Recognised text below this confidence is ignored. |
| `instrument_max_confidence` | Drawings with an instrument label above this confidence (0–1) are redrawn. |
| `families.<name>.*` | `match` (genre/style keywords), `mood` (mood words), `scene` (story/lyric keywords), and `styles` (18 bundled traditions: `heroic_fantasy`, `epic_fantasy`, `gta_pop_crime`, `comic_pulp`, `retro_scifi`, `dark_surreal`, `cyberpunk_synth`, `cinema_photo`, `album_iconic`, `fine_painting`, `modern_movements`, `painted_media`, `print_craft`, `street_urban`, `tactile_3d`, `digital_retro`, `eastern_traditions`, and `anime_manga`). |

To customise, copy `config.toml` into the plugin's data folder (`PLUGIN_DATA`). That copy is used instead and survives updates.

**Command line**: `plugin.py cover.generate song.mp3 --seed 7 --songwriter-url http://10.0.5.211:8000` prints the same result JSON.
