# Review fixes: engine launch, migrations, init, titles, rename safety

## Context
A code review of the uncommitted work found several problems: `output_naming.py` is untracked but imported, migrations can race, fresh `init` is broken, engine `Process` setup is copy-pasted nine times, title resolution exists twice, and `rename-outputs` breaks without hard links and can't recover after a crash. The goal is to fix these, with modularization, consistency and reuse as the main objective, then performance. The app is local only and must not modify the system outside its data directory. Do not commit. The songmakeR rename (`local://songmaker-rename-plan.md`) stays a draft and is out of scope. Do not edit registered migrations 1–13: the live DB is already at v13.

## Approach

### 1. Track the new engine module
- Run `git add Resources/output_naming.py tests/test_output_naming.py` (stage only, no commit). `Resources/studio.py:42` imports the module at load time.

### 2. One Swift engine launcher (replaces 9 copy-pasted `Process` blocks)
- Create `Sources/EngineProcess.swift`:
  - `enum EngineProcess`
  - `static func environment(home: String, db: String, outputDir: String, modelsDir: String, extra: [String: String] = [:]) -> [String: String]`: returns `ProcessInfo.processInfo.environment` plus `PYTHONUNBUFFERED=1`, `MUSICSTUDIO_HOME`, `MUSICSTUDIO_DB`, `MUSICSTUDIO_OUTPUT_DIR` and `MUSICSTUDIO_MODELS_DIR`, then `extra` merged last.
  - `static func run(python: String, arguments: [String], environment: [String: String]) -> (status: Int32, output: String)`: merged stdout/stderr, synchronous. Same body as `SetupManager.run`; replace that private function with a call to this one.
- Add `var engineEnvironment: [String: String]` (computed) on `StudioViewModel`. It uses `homeDirectory.path`, `dbPath`, `UserDefaults "outputDirectory" ?? SetupManager.defaultOutputDirectory.path` and `ModelCatalog.modelsDirectory.path`.
- Migrate every engine launch site to `engineEnvironment`. Find them with `grep -n 'MUSICSTUDIO_' Sources/*.swift`:
  - `StudioViewModel`: search (~1383), worker (~1612), songbench (~1936), spectrogram (~2245), effect list-params (~2304), effect render (~2416), convert (~2642).
  - `NetAudioController.start` (~113): pass the environment in through its initializer. Replace `homePath:` with `environment:` and update the single call site in `StudioViewModel.init`.
  - Call sites that need extras pass them through `extra:`:
    - Worker only: `SONGWRITER_API_URL` and `SONGWRITER_API_TOKEN`. No other process gets the token.
    - Search: `HF_HUB_DISABLE_PROGRESS_BARS=1`, `TQDM_DISABLE=1`, `TRANSFORMERS_VERBOSITY=error`.
  - Long-running streamed processes (worker, songbench, netaudio) keep their own `Process` and pipes. Short synchronous calls (search, spectrogram, effect, convert, migrate) use `EngineProcess.run`.

### 3. Single user-score range
- In `Models.swift`, add `public enum UserScore { public static let range: ClosedRange<Double> = 0.1...9.9; public static func isValid(_ v: Double) -> Bool { v.isFinite && range.contains(v) } }`.
- Use it in `DB.setUserScore`, `StudioViewModel.setUserScore` and `UserScoreField.enteredScore`. Keep the SQL CHECK as is (it lives in migration v11).

### 4. Serialize migrations across processes
- In `apply_migrations` (`Resources/studio.py`), when `db_path` is set, wrap the body in `fcntl.flock(LOCK_EX)` on an open file `<db_path>.migrate.lock`, created with `open(..., "a")`. Re-read `get_schema_version(con)` after acquiring the lock. Release the lock in `finally`.
- Do not use `BEGIN IMMEDIATE` as the lock: `executescript` in migrations v7–v9 and in `build_fts_index` commits implicitly. When `db_path` is `None` (in-memory preview), skip the lock.

### 5. Migrate once at app launch, not on the first score edit
- In `StudioViewModel.init`, replace the synchronous `loadHistory()`, `requeueRunningJobs`, `refreshQueueDepth` and `startWorkerIfNeeded` sequence:
  - Dispatch `EngineProcess.run(python:, arguments: [studioScript, "--db", dbPath, "schema", "--migrate"], environment: engineEnvironment)` on a new `private let engineQueue = DispatchQueue(label: "studio.engine.serial")`.
  - Then, on main: if status ≠ 0, `appendLog(component: .db, level: .error, message: "Database migration failed", detail: tail of output)`. In both cases, run `loadHistory()`, `DB.shared.requeueRunningJobs()`, `refreshQueueDepth()`, `updatePreClickEta()`, and the existing pending/`startWorkerIfNeeded` block, in that order.
- Delete `DB.supportsUserScores`, `userScoreQueue` and the migrate branch inside `setUserScore`. `setUserScore` then calls `DB.shared.setUserScore` on `engineQueue` and reloads history on main. Keep the error logging.

### 6. Fresh `init` builds from the seed DB; delete `SCHEMA_SQL`
- In `cmd_init`, if `SELECT count(*) FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'` is 0: close the connection, `shutil.copyfile(STUDIO_DIR / "seed_studio.db", db_path)`, then reopen with `connect`. If any user table exists, never copy.
- Then run `seed_models` and `apply_migrations` as today. A fresh CLI `init` therefore includes the 5678-row preset catalog.
- Delete `SCHEMA_SQL`; `cmd_init` was its only user. `SetupManager`'s existing seed copy stays; `init` becomes a no-op copy after it. No `PRAGMA journal_mode` runs inside a transaction (`DB.swift` already sets WAL on open).
- Missing seed file: raise `FileNotFoundError` and exit 1 with `print(f"Seed database not found: {path}", file=sys.stderr)`.

### 7. Migration v14: one source of truth for titles; rename commit marker
- Add `@register_migration(13) def migration_v13_to_v14` and set `CURRENT_SCHEMA_VERSION = 14`. It does two things:
  - `CREATE TABLE output_rename_commits (journal_id TEXT PRIMARY KEY, committed_at REAL NOT NULL)`.
  - For rows where `title IS NULL OR trim(title)=''`, set `title` to `output_naming._resolve_generation_title(row)`, reusing the same SELECT columns that `_rename_library_outputs` builds. Expose `resolve_generation_title` publicly in `__all__` (rename the private one; update the 3 internal callers).
- `generate_one` already writes `song_title`, so after v14 `generations.title` is always set. In `DB._fetchGenerations`, read only `g.title`: delete the `LEFT JOIN jobs`/`prompts` columns 31–32, the `queuedTitle` JSON parsing and the `nonempty` fallback chain. Renumber `audio_duration` to the next column index. Keep the `_hasGenerationColumn("title")` guard returning `NULL` for pre-v12 DBs.

### 8. `rename-outputs` without hard links, plus crash recovery
- In `_move_no_replace`, keep `os.link` as the primary path. Only on `errno` in `{ENOTSUP, EOPNOTSUPP, EPERM}`:
  - `os.open(dst, O_CREAT|O_EXCL|O_WRONLY)` (closed immediately) as the placeholder, then `os.replace(src, dst)`.
  - `EEXIST` still raises.
- In the apply transaction, `INSERT INTO output_rename_commits VALUES (journal_id, time.time())` before `con.commit()`.
- Add `def recover_rename_journals(con, journal_dir: Path) -> list[dict]` to `output_naming`:
  - For each `.rename_journal_*.json` whose status is not `completed`/`rolled_back` (the existing live journal is `completed` and is skipped): roll forward if `journal_id` is in `output_rename_commits` (tmp→dst, src→dst), otherwise roll back (dst→tmp→src).
  - Per record, before any move:
    - If dst and src/tmp share an inode (`os.path.samefile`), unlink the extra name.
    - If dst exists with size 0 and src/tmp still exists with size > 0, unlink dst and treat that stage as not done.
    - Then move with `_move_no_replace`.
  - Rewrite the journal status to `completed` or `rolled_back`. On unresolvable records, leave status `recovery_required` and return them.
- `rename_library_outputs(apply=True)` calls `recover_rename_journals` first and raises if any record remains unresolved. Add the CLI flag `rename-outputs --recover`, which runs recovery only and prints the JSON list.

## Critical files & anchors
- `Resources/studio.py`: `apply_migrations` (~650), `cmd_init` (~2756), `SCHEMA_SQL` (~943), migrations block (~190).
- `Resources/output_naming.py`: `_move_no_replace` (239), `_resolve_generation_title` (184), apply transaction (~674–725).
- `Sources/StudioViewModel.swift`: `init` (~455–512), `setUserScore` (~1893).
- `Sources/DB.swift`: `_fetchGenerations` (~471–610).
- `Sources/NetAudioController.swift`: `init`/`start` (~95–125).

## Verification (cwd `/Users/r/Dev/MusicStudio`, `PY=~/.MusicStudio/venv/bin/python3`, `PYTHONDONTWRITEBYTECODE=1`)
- Typecheck: `swiftc -parse-as-library -typecheck $(git ls-files 'Sources/*.swift') Sources/EngineProcess.swift` → no errors.
- Unit tests: `$PY -m unittest discover -s tests` → all pass. Add these tests to `tests/test_output_naming.py`, patching `output_naming.os.link` to raise `OSError(errno.ENOTSUP)`:
  - Apply renames successfully and leaves no placeholder files.
  - Simulated crash after the placeholder is created, before `os.replace`: recovery keeps the src bytes and removes the 0-byte dst.
  - Committed journal with tmp files left: recovery rolls forward to dst, and the DB paths match.
  - Uncommitted journal: recovery rolls back to src.
  - A `completed` journal is ignored.
- Fresh init: `T=$(mktemp -d); MUSICSTUDIO_HOME=$T $PY Resources/studio.py --db $T/s.db init` → exit 0. Then `sqlite3 $T/s.db 'PRAGMA user_version; SELECT count(*) FROM prompts'` → `14` and `5678`.
- Migration race: copy the seed to `$T/r.db`, then run two `schema --migrate` processes concurrently in the background → both exit 0, `user_version` = 14, and `pragma_table_info('generations')` lists `user_score` exactly once.
- App: `./build.command && open MusicStudio.app` (quit the running instance first) → the console shows the migration check before history loads. Editing a score saves and persists after a relaunch. History titles are unchanged.

## Assumptions & contingencies
- Low-priority review items that stay unchanged: duplicate `commit()`, comma decimal parsing, the 200-row sort window, case-sensitive title sort, and double backups during `rename-outputs`.
- If `fcntl.flock` on the lock file fails with `OSError` (unusual volume), log a warning and proceed without the lock instead of failing the migration.
- If the live DB is not at v13 when execution starts, run v14 normally. The migration chain handles any version ≥ 9.
