# Changelog

All notable changes to MusicStudio are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- **Redesigned Style & Template Library (schemas v19–v21):**
  - Replaced ~5,600 mismatched factory presets with a clean, curated starter library (32 Universal, ACE Music V1 Flash, MiniMax Music 3, and YuE2 templates) while preserving all user-created and favorited presets.
  - Every generated song automatically saves its vibe, mood, style prompt, lyric segment blueprint (section tags only), target model, and model parameters as a reusable template — named by genre/music style/vibe (never by the song's title), with deduplication across batch takes and exact creation timestamps.
  - Selecting a model-specific template automatically switches to its installed model family and loads its native prompt and parameters; selecting a Universal template adapts prompt formatting (prose for ACE Music, structured metadata for MiniMax 3, concise tagline for YuE2) and engine parameters for whichever model is active, without overwriting your `SONG TITLE` or clobbering custom lyrics (offers a one-click **Load Sections** banner when custom lyrics are present).
  - Full-size resizable **Template Browser** (`⌘L`) with split-pane inspector, live cross-model preview, and **Lyric Segments / Structure** editor in **New / Edit Style Template**.
  - Dynamic metadata-only filter pills (Model counts, dynamic Genre counts, optional `★` Favorites when present, plus metadata-driven Key/Scale/Vocal/Meter/Register/Language dropdowns) with synchronous count updates on create/delete/favorite.
  - Made template library list, prompt editor, Template Browser, New Style Template, Settings, Songwriter, and Console windows/sheets natively resizable (`ResizableSheetWindow`).
- **CLI plugin selection & staged batching (`Resources/plugin_client.py`, `Resources/engine_runner.py`, `Resources/studio.py`):**
  - Added `--count N`, `--plugins none|all|songbench,coverartgen`, `--songbench`, `--cover-art`, and `--cover-size` to `studio.py generate`, plus `--plugins`, `--songbench`, `--cover-art`, and `--batch-plugins` to `studio.py worker`.
  - Added `studio.py plugins list` and `studio.py post-process` (`--generation-ids`, `--audio`, `--missing`, `--limit`, `--force`) for standalone staged batch post-processing.
  - Added `--bpm`, `--keyscale`, `--timesignature`, and repeatable `--option KEY=VALUE` flags on `studio.py generate` so engine-specific controls (e.g. ACE Music tempo/key/meter/solver or YuE2 `time_wish_sec`) can be passed directly from the CLI.
  - Added `./setup.command` (`Resources/bootstrap.py`) for 1-command headless setup on fresh Apple Silicon Macs (bootstraps Python 3.14.7 venv via vendored `bin/uv`, initializes `studio.db`, installs RAM-matched or chosen engines & HuggingFace weights, and installs/configures requested plugins) plus root `AGENTS.md`.
  - Multi-take generation and batched post-processing keep one persistent JSON-RPC `serve` session warm per stage (`EngineSession` → unload → `songbench` → unload → `coverartgen` → unload), reducing `3 × N` model load/unload cycles to 1 load per stage while bounding peak unified RAM to a single model.
- ACE Music V1 Flash engine (`Resources/engines/acemusic`): the BF16 MLX model of `ACE-Music/ACE-Music-V1-Flash`, up to 600 s at 48 kHz. Every option the model takes appears in Generation Parameters: DiT steps and guidance, score-first planning, a score to follow, length mode, key, meter, BPM, solver, loop passes, streamed or whole-song render, seam frames, score bars, staged memory, drafting, and plan/score/music sampling. Its score, plan and settings are recorded with each take. Songwriter songs use their `acemusic` prompt, falling back to the YuE2 style line.
- Engine manifests can list a variant's repository paths (`include`), so a variant downloads only the folders it needs. They can also name Songwriter prompt fallbacks (`songwriter_fallback_keys`) and a license attribution link shown in Generation Parameters (`attribution`).
- Generation Parameters fold numeric engine controls into a collapsible Advanced section, and the Steps slider follows each engine's own step size.
- A Title field above the lyrics in the Create tab names the song's files, tags, queue row and history row. A Songwriter import, a reloaded render or a selected preset fills it in, and a typed title takes priority over the Songwriter or preset title. Editing a queued job's title renames it before it renders. The queue now lists each job by its title instead of the first line of its prompt.
- Direct `studio.py generate` runs publish a PID-tracked status file beside the selected database, allowing the open app to show them in its queue. The UI refreshes History when external processes update the database.
- Delete a song or individual take from Songwriter using the red trash button in the Songwriter window. Local recordings and queued jobs are kept.
- YuE2 instrumentals have an optional Time wish. Songwriter imports and direct queueing use each take's duration hint. The wish is not a hard cutoff.
- Manage local music adapters in Settings › Models & Weights. Queue and history retain the exact effect and strength; Songwriter imports do not replace the selection. Removing an adapter does not remove recordings.
- One LoRA Pack download per model family in Settings › Models & Weights includes every bundled adapter, including all 16 Particle Effects. Model pickers list downloaded models only. Particle Effect is the only adapter picker in Generation Parameters and appears only with compatible local effects.
- YuE2 uses the native routed Particle Effects from the published demos, not the distilled approximations. Download the updated YuE2 LoRA Pack in Models & Weights. Effects no longer rewrite the prompt or override a supplied ABC score.
- Compact, sortable generation-history table with leading colored action icons, title and unformatted seed in one cell, model, Eval, Score, duration, size and timestamp. ABC and Steps are no longer separate columns.
- The Generation History trash button deletes immediately. The History actions menu can also delete tracks with measured audio shorter than 90 seconds.
- The player reports missing or unreadable audio files instead of silently ignoring Play.
- Your own score for each track, 0.0 to 10.0 in steps of 0.1, typed in place in the history table's Score column: click it, type a number such as `5.4`, and press Return; a blank box clears it. It is separate from the Eval (SongBench) score. MP3s also get it as an ID3 `POPM` rating (email `MusicStudio`, byte `round(1 + score × 254 / 10)`, so 0.0 is 1, 5.4 is 138 and 10.0 is 255; byte 0 means unrated) through `studio.py rate`. Other apps' ratings, the play counter, cover art, SongBench tags and the audio are kept, and the file keeps its ID3v2.3 or v2.4 tag (older or untagged files get v2.3). A score write and a plugin job on the same file never run at once. Schemas v15 and v16 move the earlier decimal score into the new column with its decimal kept; earlier scores reach the file the next time you set them.
- Per-song numbered audio filenames (`Song Title.1.mp3`, `Song Title.2.mp3`) with matching companion stems, canonical stored titles and collision-safe take reservations in schema v12.
- Explicit `rename-outputs` preview/apply command for existing libraries, with path updates, database backups, no-clobber moves and a durable recovery manifest. `rename-outputs --recover` finishes or undoes interrupted renames; apply runs recovery first.
- Plugins: optional features installed per Mac into `~/.MusicStudio/plugins`, each with its own Python environment and process. `docs/PLUGINS.md` is the generic plugin specification; each plugin documents its capability in its own README. A plugin takes a file path, changes the file itself and returns what it did; MusicStudio updates its database and UI from that reply and never writes to the file afterwards. One plugin job runs at a time and never while a song generates: an Eval clicked during generation waits, and idle plugin processes exit when the next song starts.
- SongBench plugin: scores a song file on seven dimensions, writes the scores into the file as `SB_*` tags and returns them. If the file cannot be changed (read-only, disk full), the scores are still returned and stored, with `tags_written: false`. Install, enable or remove it in Settings › Plugins; an install reuses weights the earlier built-in evaluator already downloaded. The Eval pill shows the job's own stage ("Waiting", "Scoring 40%", "Saving").
- CoverArtGen plugin: reads a song file's title, album, genre, style, mood and comment tags, draws a 1024 px square cover with Z-Image-Turbo (4-bit MLX, Apache-2.0, 5.9 GB download) plus the Z-Aesthetic-Pro v1.15 style LoRA (199 MB, pinned) and writes it into the file's front-cover tag (ID3v2.4 `APIC` type 3, MP4 `covr`, FLAC `PICTURE`). The prompt template and 110 anime art styles in eleven families, including a cyberpunk and synthwave family, are in the plugin's `config.toml`; the style is picked from the genre, mood and comment. The prompt asks for a landscape, sky, weather, water, creature or natural still life, and comma-separated style comments lose their instrument, vocal and production tags before they reach it. Every drawing is checked with macOS text recognition and image classification: a drawing with lettering or a prominent piano, keyboard, guitar, drum, string or brass instrument (confidence above `instrument_max_confidence`, 0.5) is redrawn up to four times in total, and a cover that still fails is not written. While the plugin is enabled, each queued song gets a cover after SongBench.
- `build.command` installs every build into `/Applications`, quitting and reopening a running copy. It refuses, and exits non-zero, while a song is generating or a plugin job is running. The previous copy is kept as `~/.MusicStudio/app-backup/MusicStudio.app` (one copy, replaced each time) and put back if the install fails. `DEPLOY=0` skips the install; the release workflow sets it.
- Plugin memory scheduling: after each job the host records the plugin's peak memory on this Mac in `measurements.json`, and uses it in place of the manifest estimate. Before a job starts, if it needs more memory than is free, the host ends other plugins' idle processes first. A plugin stays loaded for 60 s after its job, so back-to-back jobs skip the cold load.
- Music engines as plugins: MiniMax Music 3 and YuE2 ship as packages in `Resources/engines/<id>` (`docs/ENGINE_PLUGINS.md`), each installed by setup into `~/.MusicStudio/engines/<id>/<version>` with its own Python 3.14.7 environment and pinned packages. Everything the app knows about an engine comes from its `plugin.json`: its models, controls, presets, prompt style, instrumental and lyric tags, and time estimate, so a new engine such as ACE-Step v2 is added by dropping in its folder. Controls the app has no dedicated field for (a scheduler, say) appear in the Create tab and reach the engine. The worker runs a song through the engine's `music.generate` command instead of built-in code, and Stop ends the engine's whole process group, including YuE2's `lyra.cli`. Presets come from timed same-seed songs, recorded in each engine's README: YuE2 Draft 8 steps without planning (23 s), Default 32 steps (37 s), Quality 64 steps (40 s); MiniMax Draft 2 steps (47 s for a 30 s song) and Default 30 steps (144 s), with no Quality because the model stops at 30 steps. `Resources/catalog.json` is gone.

### Fixed
- Tagged audio keeps its year. Generation now writes the take's year as ID3 `TDRC` (MP4 `©day`, FLAC `DATE`); `retag` sets it from the generation's stored date, `convert`/mastering carry it across, and `reconcile` reads it back into the inspector. v2.3 `TYER` is read for old files and replaced, not duplicated.
- Reload settings on a Songwriter render keeps its Songwriter link: the next take is queued with the song's title and genre, as an import is. Reloading a render from the Create tab clears any earlier import, so it no longer reuses another song's link. Before, a reloaded Songwriter take was saved as "Untitled" with no genre tag.
- The Steps setting now reaches YuE2. It was never passed to the YuE2 engine, so every YuE2 song ran 32 steps whatever the slider said. It is now sent through the engine's request file, and the stored step count matches what ran.
- Instrumental no longer edits your lyrics or caption. On MiniMax it replaced the lyrics with `[instrumental]` and turning it off did not bring them back; on YuE2 it only added ", instrumental, no vocals" to the caption, so any lyrics in the box were still sung. Now the toggle is a flag: the lyrics stay in the editor, and a queued take sends the engine's instrumental tag instead of them. Songwriter songs marked instrumental are queued the same way.
- YuE2 no longer shows a Duration control. The engine never received it, and songs ran 104–360 s whatever it said; YuE2 now ends each song itself, at up to about 6 minutes, and the queue shows "auto". Time estimates for YuE2 use how long recent YuE2 songs took. Jobs still record 360 s as the requested length, because the Songwriter report requires one.
- A launch, model change or Apply Defaults now starts from the model's own Default preset (YuE2: 32 steps, CFG 1.0). A launch on YuE2 kept MiniMax's 30 steps and CFG 1.7, so the YuE2 Steps slider showed 30, a value YuE2 does not take, and 53 of 80 YuE2 songs were generated at CFG 1.7. Reloading a song snaps Steps to a value the model accepts. Settings no longer has Steps, Guidance or planning defaults, which applied MiniMax's values to every model, and Settings › Defaults hides Duration when the default model is YuE2.
- The Guidance setting now reaches MiniMax. The MiniMax modules keep the copy of the guidance value they read when they load, and MusicStudio only changed the original, so every MiniMax song rendered at the model's 1.7 whatever the slider said (one song asked for 1.4). The setting now goes to the code that uses it. MusicStudio's attempt to set the token stage's guidance to 1.0 never took effect either and is removed, so that stage stays at the model's 1.5, which every MiniMax song has used.
- `rename-outputs` works on volumes without hard links, and schema v14 records rename commits so recovery can roll forward or back after a crash.
- Concurrent `schema --migrate` runs are serialized with a file lock; the app migrates once at launch instead of on the first score edit.
- Fresh `init` copies the bundled seed database (including the preset catalog) instead of an out-of-date inline schema.
- Schema v14 backfills `generations.title`, so history titles come from one stored value.
- Refresh the selected history item by generation ID when history reloads, keeping its values current without restarting playback.
- Use TokyoNight backgrounds and foregrounds for the player table and score input instead of system-gray row striping and controls. The Eval column (formerly Bench) shows completed scores as plain numbers such as `6.6`.
- The header model menu always lists the selected model, even when it is hidden in Settings > Models, and highlights it in green.
- Display stored song titles in the history and player bar instead of date-suffixed filenames. Resolve titles from queued Songwriter metadata, saved title tags or the linked preset; show Untitled when no title was saved.
- Use the canonical song title for new audio title tags as well as filenames; snapshot preset titles into queued jobs.
- Include committed SQLite WAL data in database backups.
- Replace the application icon and documentation thumbnail with the supplied glowing waveform ribbon artwork: margins trimmed, ribbon enlarged to 86% of the tile width, on an opaque Tokyo Night `#1a1b26` background, in all standard and Retina sizes.
- History Duration now shows the measured length of each audio file in `m:ss`, matching the player, instead of the requested generation length. Schema v13 stores and backfills it; sorting, the inspector, `reconcile` and Songwriter's `duration_actual_sec` use it. Hover a duration to see the requested length.
- Keep Python bytecode caches in `~/.MusicStudio/pycache` instead of the app bundle, so running the engine no longer invalidates the app's code signature.
- Songwriter now loads every page of songs instead of only the first 100.
- The Songwriter window shows each take's local status (New, Updated, Queued, Generated) and opens on the takes that still need rendering, with filter chips and counts. Songs with several takes appear as one group with a single Queue all button. Every queue button queues exactly the takes shown, skips takes already queued and asks before queueing more than 25. The list stays responsive with 7,000 takes.
- Replace the library's two search modes (AI Search and Text Match) with one search. Presets containing every word you type come first, ranked title, then style, then description, with title phrase matches highest. Related presets found by meaning follow under a "Related" heading. Filters and keyword chips now apply to related presets too, and slow results from an earlier query are never shown for a newer one. Results sort by best match while searching; column sorting still works.
- Casting no longer goes silent after the receiver sits idle. Every play and resume now checks that the receiver is pulling the stream and, if it isn't, restarts the session (reconnecting the receiver if needed), so you no longer have to switch to This Mac and back. Reconnection monitoring also restarts after a pause.
- Audio tags no longer name the app. Artist is the model and seed (`YuE2-3B (BF16 MLX) · Seed 410631437`), Album Artist the model, Album the song title and Track the take number, so a library groups takes by song and engine. `GEN_*` tags now also carry the YuE2 CoT mode, exact style string, ABC score, batch and Songwriter song/revision, enough to re-render the track. New `studio.py retag` fixes files tagged by older builds. Minor keys (`Em`) now survive re-tagging and conversion.
- Genre is now written to audio tags. Jobs never carried a preset link, so every file had an empty Genre. Queued jobs now record the preset's or Songwriter song's genre and subgenre, and Genre holds up to three values, broadest first: the closest name from the ID3v1 genre list, the genre, then the subgenre (left out when it names a use or scene such as "Deep Sleep & Night Rest"). Influence notes such as "with Trap influences" are dropped from Genre. The full request is kept in `TARGET_GENRE`/`TARGET_SUBGENRE`. `retag` fills Genre from the job, then Songwriter, then the genre named in the stored prompt. New generations also store guidance in the database.

### Changed
- The app's Python environment uses Python 3.14.7 (was 3.12). On first launch after updating, an environment built for another Python is rebuilt once: only `~/.MusicStudio/venv` is replaced, and the database, models, output and plugins are kept. Plugins without their own `python` setting also default to 3.14.7.

## [0.1.3] - 2026-11-12

### Added
- Full support for Songwriter API Contract-Version 6: seamlessly imports rich `engine_prompts.yue2` (including key, BPM, and multi-word genre) and `engine_prompts.minimax` (complete 3-tier Structured Caption), along with structured `moods` and `instruments` arrays.
- Decodes both v6 flat generation payloads (`song_id`, `brief`, top-level `lyrics`, `abc_score`) and legacy v3–v5 envelopes with automatic fallback.
- Queries `status=all` on import so all crafted songs and takes are accessible regardless of status flag.

## [0.1.2] - 2026-11-11

### Changed
- Songwriter and MusicStudio now share one vocabulary: a **song** is a creative work, a **take** is one generated version of it. Takes of a song are grouped by a server-assigned `take_group`; the window labels rows "Title (Take N of M)" and no longer mislabels every take as "Take 1".
- Songwriter persists `take_group`/`take_number` when a take is saved (and "+ New Take" stays within the song's group); the `/v1/songs` API exposes `take_group`, `take_number`, and `take_count`.

### Added
- "Queue all N takes" queues every take of one song in one click; a header "Queue all N" queues every listed song.

### Fixed
- Songwriter window no longer truncates columns or clips the row action buttons.
- Retired the revision-based `all_revisions` listing path in favour of take grouping (the query flag is now ignored).

## [0.1.1] - 2026-11-11

### Fixed
- Songwriter import window no longer closes when interacting with it. It is now a sheet that stays open until closed with its dedicated close button (or Escape); importing or queueing no longer dismisses it.
- Casting now recovers when the renderer has gone to sleep: playing a new track reactivates the stream pipeline (reconnects the receiver) instead of failing.
- In-app version now shows the git revision (`0.1.0 · <sha>`) as the build identity, so a build pulled from GitHub is identifiable; the local build counter is secondary.

### Changed
- The Songwriter window is a flat list with one row per take, titled "<title> (Take N)", each showing that take's own metadata. "Queue all N" queues every take of a song in one click; per-take "Queue" and "Load" act on a single take.
- Build stamps a distinct, advancing `CFBundleVersion` and a `SCMRevision` (git short SHA, `-dirty` when built from uncommitted changes).

## [0.1.0] - 2026-10-06

### Added
- Native SwiftUI macOS app for Apple Silicon with Create and Studio tabs.
- MiniMax Music 3 (4bit, 6bit, mxfp8, 8bit, bf16) and YuE2-3B (8bit, bf16) generation through MLX.
- First-run setup: hardware profiling, an isolated Python 3.12 environment via the bundled `uv`, and a seeded preset catalog.
- Model Manager with RAM-aware recommendations and Hugging Face downloads.
- Style library of ~5,700 presets with semantic AI Search (default) and FTS5 keyword search, filters and keyword chips.
- Lyrics editor with structure tags and a token budget. ABC score editor for YuE2 CoT planning.
- Persistent render queue with batches, seed locking, pause/resume and calibrated ETAs.
- Loudness normalisation (−14 LUFS / −1 dBTP), WAV/MP3/M4A/FLAC export, and rich ID3/MP4/Vorbis tags.
- Studio tab: spectrogram, DSP analysis, realtime Audio Unit and offline VST3 effects.
- Mastering chain (EQ, air lift, artifact reduction) via the `studio.py master` command.
- SongBench quality evaluation (academic use only).
- Songwriter API integration: import songs and report generations.
- App icon.
- `build.command --release` packaging with optional Developer ID signing and notarization.

### Changed
- AI Search is the default search mode in the style library.
- The ABC score editor is shown only when the selected model and CoT mode use a score (YuE2 with Full or Melody). With CoT Off, the score is no longer sent to the engine.
- Create tab layout fills the full window height.
- Songs imported from Songwriter are saved as `[Title]_[Timestamp]` instead of `song_[Timestamp]`.
- First-run setup now installs the YuE2 engine (`mlx-yue`, pinned commit) from `Resources/engine-requirements.txt`. Previously it had to be installed by hand.
- Local database backups are no longer copied into the app bundle.

[0.1.3]: https://github.com/rayone/MusicStudio/releases/tag/v0.1.3
[0.1.2]: https://github.com/rayone/MusicStudio/releases/tag/v0.1.2
[0.1.1]: https://github.com/rayone/MusicStudio/releases/tag/v0.1.1
[0.1.0]: https://github.com/rayone/MusicStudio/releases/tag/v0.1.0
