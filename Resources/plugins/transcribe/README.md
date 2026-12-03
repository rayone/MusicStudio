# SongTranscribe plugin

Sample-to-cover audio transcription (`docs/PLUGINS.md`, protocol 1). Turns an existing audio file (WAV, MP3, M4A, FLAC, AIFF) into the symbolic inputs YuE2 needs to render a cover or re-arrangement:

1. **ABC musical score** (`melody-full`, `melody-vocal`, or `full` chords + melody) via native MLX `SheetSage2` + `MERT-v2-FullSong`.
2. **Section-tagged lyrics** (`[Intro]`, `[Verse]`, `[Chorus]`, `[Bridge]`, `[Instrumental]`, `[Outro]`) by aligning MLX `Whisper large-v3-turbo` segments onto `SheetSage2`'s structural spans.
3. **Musical hints** (`bpm`, `key`, `scale`, `source_genre`, and `suggested_style`).

## Capability `music.transcribe`

**Params**

| Name | Type | Default | Meaning |
|---|---|---|---|
| `audio_path` | string | required | Absolute path to source audio file |
| `task` | string | `"melody-full"` | `"melody-full"`, `"melody-vocal"`, or `"full"` (chords + melody) |
| `language` | string | `"auto"` | `"auto"` or ISO-639-1 code (`"en"`, `"zh"`, `"ja"`, etc.) |
| `skip_lyrics` | bool | `false` | Skip Whisper ASR and extract only the ABC score |
| `max_seconds` | number | `null` | Optional excerpt limit in seconds |

**Result** (`"schema": "music.transcribe/1"`)

```json
{
  "schema": "music.transcribe/1",
  "audio_path": "/abs/path/source.mp3",
  "duration_sec": 182.4,
  "abc": "X: 1\nM: 4/4\n...",
  "lyrics": "[Verse]\n...",
  "instrumental": false,
  "cot": "melody",
  "task": "melody-full",
  "language": "en",
  "bpm": 122.0,
  "key": "A",
  "scale": "minor",
  "source_title": "source",
  "source_genre": "Indie Rock",
  "suggested_style": "Indie Rock, A minor, 122 BPM",
  "truncated": false,
  "elapsed_sec": 14.2
}
```

**Files written:** None (read-only analysis of `audio_path`; weights verified in `data/`).

**Errors:** `-32001` when weights are not set up, `-32602` on invalid parameters, `-32002` when `audio_path` is unreadable or contains no usable melody, `-32004` on unexpected model failure.
