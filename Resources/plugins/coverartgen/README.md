# CoverArtGen plugin

Reads a song file's tags, draws a square cover with Z-Image-Turbo (4-bit, MLX) plus the Z-Aesthetic-Pro v1.15 style LoRA (`bunnycore/Z-Art-2.1`, pinned, 199 MB, scale 1.0), checks the drawing has no lettering and no musical instrument and writes it into the file as its front cover. Follows the plugin specification (`docs/PLUGINS.md`, protocol 1).

## `cover.generate`

**Params**

| Name | Type | Default | Meaning |
|---|---|---|---|
| `audio_path` | string | required | Absolute path of an MP3, WAV, M4A or FLAC file |
| `seed` | integer | `0` | Drawing seed. The same file and seed give the same cover. |
| `size` | integer | `1024` | Width and height in pixels, 256–2048, a multiple of 16 |

**Tags read**: title, album, genre and comment (ID3 `TIT2`, `TALB`, `TCON`, `COMM`, or the MP4 and Vorbis equivalents), plus two optional free-form tags: style (`STYLE`, `SUBGENRE` or `TARGET_SUBGENRE`) and mood (`MOOD` or `DSP_MOOD_DESCRIPTOR`).

**Files written**

`audio_path` itself: a JPEG front cover, replacing any existing front cover. Every other tag is kept.

| Format | Where |
|---|---|
| MP3, WAV | ID3v2.4 `APIC` frame, picture type 3 (front cover) |
| M4A | `covr` atom |
| FLAC | `PICTURE` block, type 3 |

The file is changed on a copy, which replaces the original only after the audio reads back unchanged and the cover reads back byte for byte.

**Lettering check**: every drawing is read with macOS Vision text recognition. A drawing with text is drawn again with the next seed, up to `lettering_attempts` times. If every attempt has text, the file is not changed.

**Instrument check**: every drawing is also classified with macOS Vision. A drawing in which a piano, keyboard, guitar, drum, string, brass or similar label scores above `instrument_max_confidence` counts as a failed attempt, like one with text. The two checks share the `lettering_attempts` budget.

**Result** (`"schema": "cover.generate/2"`)

```json
{
  "schema": "cover.generate/2",
  "audio_path": "/abs/path/song.mp3",
  "cover_written": true,
  "tag": "ID3v2.4 APIC (front cover)",
  "prompt": "A square track cover painting in …",
  "art_style": "Watercolour anime with wet-on-wet blooms, …",
  "style_family": "painted",
  "seed": 238,
  "size": 1024,
  "attempts": 1,
  "lettering": [],
  "instruments": [],
  "model": {"repo": "mflux-community/z-image-turbo-mflux-q4", "revision": "f427e25…"},
  "elapsed_sec": 15.2
}
```

When `cover_written` is `false`, `cover_error` says why and the file is untouched. `lettering` and `instruments` list, for each rejected drawing, the words and the instrument labels found, and `seed` is the last seed tried.

**Errors**: `-32001` weights not set up; `-32002` file missing or unsupported, or its tags describe nothing to draw; `-32004` drawing or text recognition failed.

## Prompt settings (`config.toml`)

| Key | Meaning |
|---|---|
| `template` | The prompt. `[art_style]`, `[title]`, `[album]`, `[genre]`, `[style]`, `[mood]` and `[comments]` are filled from the tags. A line whose placeholder has no value is left out. |
| `max_comment_chars` | Longest comment text put into the prompt |
| `lettering_attempts` | Drawings tried before giving up |
| `lettering_min_confidence` | Recognised text below this confidence is ignored |
| `instrument_max_confidence` | A drawing with an instrument label above this confidence (0-1) is drawn again |
| `families.<name>.match` | Genre and style keywords for a group of art styles |
| `families.<name>.mood` | Mood words for the group |
| `families.<name>.scene` | Words looked for in the comment, along with the group's `match` keywords |
| `families.<name>.styles` | The art styles in the group |

To customise, copy `config.toml` into the plugin's data folder (`PLUGIN_DATA`). That copy is used instead and survives updates.

**Command line**: `plugin.py cover.generate song.mp3 --seed 7` prints the same result JSON.
