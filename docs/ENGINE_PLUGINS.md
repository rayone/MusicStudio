# Music engine plugins

A music engine is a plugin (see `PLUGINS.md`) that turns a text description and lyrics into an audio file. Each engine ships in its own folder, `Resources/engines/<id>/`, with its own Python version and pinned packages, so YuE2, MiniMax Music 3 and later models (for example ACE-Step v2) can each use whatever runtime and architecture they need.

Adding an engine needs no app change. Its `plugin.json` gives everything the app needs: the model list and its variants, the Create tab's controls and presets, the prompt style, the instrumental and lyric tags, and a time estimate. Setup installs it into `~/.MusicStudio/engines/<id>/<version>/`, and the worker runs it through `music.generate`.

## Capability `music.generate`

**Params**

| Name | Type | Meaning |
|---|---|---|
| `caption` | string | Style and production description, in the engine's `prompt_format` |
| `lyrics` | string | Structured lyrics, or empty for an instrumental |
| `instrumental` | bool | Render without vocals. The engine decides how (tag, flag or empty lyrics); the host never edits the lyrics or caption for this |
| `seed` | integer | Same seed and settings give the same song |
| `max_duration_sec` | number | Upper limit on length. The engine stops at or before it |
| `preset` | string | `draft`, `default` or `quality` (see Presets) |
| `options` | object | Values for the engine's own controls, keyed by the names in its manifest, plus the selected variant's `options` |
| `model_dir` | string | Absolute path of the selected variant's weights |
| `models_dir` | string | The app's models folder, for shared weights such as a separate VAE |
| `output_path` | string | Absolute path of the WAV file to write |

**Result** (`"schema": "music.generate/1"`)

```json
{
  "schema": "music.generate/1",
  "output_path": "/abs/path/song.wav",
  "duration_sec": 184.2,
  "sample_rate": 44100,
  "seed": 4242,
  "preset": "default",
  "used": {"steps": 30, "guidance": 1.7, "max_duration_sec": 185},
  "stages": {"plan": 41.0, "tokens": 610.5, "render": 702.3, "decode": 18.9},
  "model": {"repo": "...", "revision": "..."}
}
```

`used` lists the values the engine actually ran with, not the ones requested. The host stores these, so the library records what happened. `stages` gives seconds per stage, so the host can show where time went.

**Progress**: `stage` is one of `plan`, `tokens`, `render`, `decode`; `fraction` is 0–1 when known.

## Manifest `engine` block

```json
"engine": {
  "family": "yue2",
  "display_name": "YuE2-3B",
  "description": "Plans the song, writes it as tokens, then renders the audio",
  "icon": "music.quarternote.3",
  "accent": "yellow",
  "order": 20,
  "prompt_format": "tagline",
  "songwriter_key": "yue2",
  "instrumental_tag": "[Instrumental]",
  "lyric_tags": ["[Intro]", "[Verse]", "[Chorus]", "[Bridge]", "[Outro]"],
  "estimate": {"seconds_per_audio_second": 1.5, "typical_audio_sec": 210},
  "max_duration_sec": 360,
  "sample_rate": 48000,
  "supports": {"lyrics": true, "instrumental": true, "seed": true, "duration": false},
  "variants": [
    {"id": "yue2:YuE2-3B-8bit", "name": "YuE2-3B (8-bit MLX)", "quantization": "8bit",
     "repo_id": "vanch007/mlx-Yue2-3B", "weights_path": "vanch007/mlx-Yue2-3B",
     "size_gb": 5.58, "recommended_min_ram_gb": 24, "recommended": true,
     "required_file": "ar-8bit.safetensors", "options": {"precision": "8bit"}}
  ],
  "presets": {
    "draft":   {"steps": 8, "cot": "off"},
    "default": {"steps": 32, "cot": "full", "guidance": 1.0},
    "quality": {"steps": 64, "cot": "full", "guidance": 1.0}
  },
  "controls": [
    {"name": "steps", "label": "Steps", "type": "number", "min": 8, "max": 64, "step": 2, "default": 32},
    {"name": "guidance", "label": "CFG scale", "type": "number", "min": 1.0, "max": 3.0, "step": 0.05, "default": 1.0},
    {"name": "cot", "label": "Planning", "type": "choice", "values": ["full", "melody", "off"], "default": "full"},
    {"name": "abc", "label": "ABC score", "type": "text"}
  ]
}
```

| Field | Meaning |
|---|---|
| `family` | Stable id of the model family. Model ids are `<family>:<variant>` |
| `display_name`, `description`, `icon`, `accent` | How the family appears in the model picker and Settings. `icon` is an SF Symbol name; `accent` is one of `blue`, `cyan`, `purple`, `green`, `yellow`, `orange` |
| `order` | Sort position among engines; the lowest is the app's default family |
| `prompt_format` | `structured` (multi-line caption) or `tagline` (one comma-separated style line). The app renders style presets into this format |
| `songwriter_key` | Key of this engine's prompt in a Songwriter song's `engine_prompts` |
| `songwriter_fallback_keys` | Optional. Other `engine_prompts` keys to use, in order, when a song has no prompt under `songwriter_key` |
| `attribution` | Optional `{"text", "url"}`: a link the model license requires on the create screen. It is shown beside the family name in Generation Parameters |
| `instrumental_tag` | What the lyrics field holds for an instrumental take |
| `lyric_tags` | Section tags offered as buttons in the lyrics editor |
| `estimate.seconds_per_audio_second` | Time estimate before this Mac has history for the model; measured on a reference Mac |
| `estimate.typical_audio_sec` | Typical song length, for engines that set their own length (`supports.duration: false`) |
| `max_duration_sec`, `min_duration_sec` | Range of the Duration control |
| `supports.duration` | `false` hides Duration everywhere: the engine ends songs itself |
| `variants` | The models this engine runs. `required_file` (optional) must exist in `weights_path` for the variant to count as downloaded. `include` (optional) lists the repository paths the variant needs, with folders ending in `/`; only those are downloaded, and each folder needs its `config.json` before the variant counts as downloaded. `options` (optional) are passed to the engine with every job for that variant |
| `presets`, `controls` | See below |

The Create tab is built from this: it shows the engine's presets and only the controls it lists. A control the engine does not list is not shown, so a setting can never be displayed that the engine ignores. `steps`, `guidance`, `cot`, `abc` and `precision` have dedicated fields. Any other `choice` control is drawn generically as a menu. Any other `number` control is a slider under a collapsible Advanced section. Both are filled in by presets and sent with each job in `options`; the worker passes on only controls the manifest declares. A `cot` control may offer a subset of `full`, `melody` and `off`; when a supplied score needs planning, the app picks Melody if offered, else Full. A variant is recommended for a Mac when it has the largest `recommended_min_ram_gb` that fits the Mac's memory.

## Presets

| Preset | Rule |
|---|---|
| `draft` | The fastest settings that still produce an audible test take of the song |
| `default` | The model's own default settings |
| `quality` | Higher quality than `default`, taking no longer than `draft`'s time plus `default`'s time for the same song. Omitted if no setting sounds better within that budget |

Preset values come from timed same-seed test songs, recorded in the engine's README with the date and machine.

## Errors

As in `PLUGINS.md`. In addition, a value outside a control's range returns `-32602` before any model loads.

## Host responsibilities

- Convert the WAV to the requested format, tag it, analyse it and run the after-song plugins.
- Keep only one heavyweight job at a time across engines and plugins.
- Never pass a setting the manifest does not declare.
