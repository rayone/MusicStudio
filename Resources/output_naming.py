"""Output naming and library rename management for MusicStudio.

Provides:
- safe_filename_stem: Sanitize song titles into filesystem-safe stems.
- allocate_output_path: Concurrency-safe output WAV path allocation.
- rename_library_outputs: Idempotent dry-run and two-stage safe library renaming.
"""

from __future__ import annotations

import collections
import contextlib
import errno
import json
import os
from pathlib import Path
import re
import sqlite3
import time
import unicodedata
import uuid

__all__ = [
    "safe_filename_stem",
    "allocate_output_path",
    "rename_library_outputs",
    "recover_rename_journals",
    "resolve_generation_title",
    "GENERATION_ROWS_SQL",
]

AUDIO_EXTENSIONS: tuple[str, ...] = (".wav", ".mp3", ".m4a", ".flac")


def safe_filename_stem(title: str, max_len: int = 80) -> str:
    """Make a title safe as a macOS/ffmpeg filename stem; empty if nothing usable remains."""
    if not title:
        return ""
    stem = re.sub(r'[\x00-\x1f\x7f/\\:*?"<>|]+', " ", str(title))
    stem = re.sub(r"\s+", " ", stem).strip(" .")
    return stem[:max_len].rstrip(" .")


def _normalize_title_stem(title: str | None) -> str:
    stem = safe_filename_stem(title or "")
    return stem if stem else "Untitled"


def _title_key(safe_title: str) -> str:
    return unicodedata.normalize("NFC", safe_title).casefold()


@contextlib.contextmanager
def _immediate_transaction(con: sqlite3.Connection):
    """Reserve takes in a transaction committed before model work begins."""
    if con.in_transaction:
        raise RuntimeError("Take allocation requires a connection with no active transaction")
    con.execute("BEGIN IMMEDIATE")
    try:
        yield
        con.commit()
    except BaseException:
        con.rollback()
        raise


def _companion_names(safe_title: str, n: int) -> list[str]:
    stem = f"{safe_title}.{n}"
    return [
        f"{stem}.wav",
        f"{stem}.mp3",
        f"{stem}.m4a",
        f"{stem}.flac",
        f"{stem}.abc",
        f"{stem}_raw.wav",
        f".{stem}.spectrogram.png",
    ]


def _has_companion_collision(
    out_dir: Path,
    safe_title: str,
    n: int,
    existing_normalized_names: set[str],
    current_casefold_paths: set[str] | None = None,
    reserved_destinations: set[str] | None = None,
) -> bool:
    for name in _companion_names(safe_title, n):
        target = out_dir / name
        target_norm = unicodedata.normalize("NFC", str(target)).casefold()
        if reserved_destinations and target_norm in reserved_destinations:
            return True
        name_key = unicodedata.normalize("NFC", name).casefold()
        if name_key in existing_normalized_names or target.exists():
            if current_casefold_paths and target_norm in current_casefold_paths:
                # Existing file on disk belongs to this generation; not an overwrite collision.
                continue
            return True
    return False


def allocate_output_path(
    con: sqlite3.Connection,
    output_dir: Path | str,
    title: str,
    target_format: str,
) -> tuple[Path, int]:
    """Reserve the next unused take number for title and return (<title>.<n>.wav, n).

    Uses an atomic SQLite transaction to prevent race conditions across concurrent callers.
    Checks all audio extensions, sidecars, raw audio, and spectrogram caches.
    """
    out_dir = Path(output_dir).expanduser().absolute()
    out_dir.mkdir(parents=True, exist_ok=True)

    safe_title = _normalize_title_stem(title)
    key = _title_key(safe_title)

    with _immediate_transaction(con):

        row = con.execute(
            "SELECT last_take FROM output_take_counters WHERE title_key = ?",
            (key,),
        ).fetchone()
        last_take = row[0] if row else 0

        # Honor existing canonical generation take numbers if present
        max_gen_take = 0
        for g_title, g_take in con.execute(
            "SELECT title, take_number FROM generations WHERE take_number IS NOT NULL"
        ):
            if g_take > max_gen_take and _title_key(_normalize_title_stem(g_title)) == key:
                max_gen_take = int(g_take)

        # Scan existing files in output directory for case-insensitive collisions
        existing_names: set[str] = set()
        if out_dir.is_dir():
            for p in out_dir.iterdir():
                existing_names.add(unicodedata.normalize("NFC", p.name).casefold())

        n = max(last_take, max_gen_take) + 1
        while _has_companion_collision(out_dir, safe_title, n, existing_names):
            n += 1

        con.execute(
            "INSERT INTO output_take_counters (title_key, last_take) VALUES (?, ?) "
            "ON CONFLICT(title_key) DO UPDATE SET last_take = MAX(excluded.last_take, output_take_counters.last_take)",
            (key, n),
        )

    wav_path = out_dir / f"{safe_title}.{n}.wav"
    return wav_path, n


def _extract_songwriter_title(params_raw: str | None) -> str | None:
    if not params_raw:
        return None
    try:
        data = json.loads(params_raw)
        if isinstance(data, dict):
            val = data.get("songwriter_title")
            if isinstance(val, str) and val.strip():
                return val.strip()
    except Exception:
        pass
    return None


def _extract_analysis_title(analysis_raw: str | None) -> str | None:
    if not analysis_raw:
        return None
    try:
        data = json.loads(analysis_raw)
        if isinstance(data, dict):
            val = data.get("title")
            if isinstance(val, str) and val.strip():
                return val.strip()
            std = data.get("standard")
            if isinstance(std, dict):
                std_val = std.get("title")
                if isinstance(std_val, str) and std_val.strip():
                    return std_val.strip()
    except Exception:
        pass
    return None


def resolve_generation_title(row: dict) -> str:
    # 1. generations.title
    t = row.get("title")
    if isinstance(t, str) and t.strip():
        return t.strip()
    # 2. jobs.params.songwriter_title
    st = _extract_songwriter_title(row.get("job_params"))
    if st:
        return st
    # 3. analysis.title
    at = _extract_analysis_title(row.get("analysis"))
    if at:
        return at
    # 4. prompts.title
    pt = row.get("prompt_title")
    if isinstance(pt, str) and pt.strip():
        return pt.strip()
    # 5. Untitled fallback
    return "Untitled"


def _update_json_paths(
    json_str: str | None,
    path_map: dict[str, str],
    raw_dest: str | None = None,
) -> str | None:
    if not json_str:
        return json_str
    try:
        data = json.loads(json_str)
    except Exception:
        return json_str

    norm_map = {os.path.normpath(k): v for k, v in path_map.items()}

    def walk(obj):
        if isinstance(obj, dict):
            return {k: walk(v) for k, v in obj.items()}
        elif isinstance(obj, list):
            return [walk(item) for item in obj]
        elif isinstance(obj, str):
            if obj in path_map:
                return path_map[obj]
            norm = os.path.normpath(obj)
            if norm in norm_map:
                return norm_map[norm]
            return obj
        return obj

    updated = walk(data)
    if isinstance(updated, dict) and "raw_file" in updated and raw_dest:
        updated["raw_file"] = raw_dest
    return json.dumps(updated)


_NO_HARDLINK_ERRNOS = {errno.ENOTSUP, errno.EOPNOTSUPP, errno.EPERM}


def _move_no_replace(source: Path, destination: Path) -> None:
    """Move within a filesystem without a check/replace overwrite race."""
    try:
        os.link(source, destination)
    except OSError as error:
        if error.errno not in _NO_HARDLINK_ERRNOS:
            raise
        # No hard links on this volume: reserve the name exclusively, then replace it.
        os.close(os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        try:
            os.replace(source, destination)
        except BaseException:
            destination.unlink()
            raise
        return
    try:
        source.unlink()
    except BaseException:
        destination.unlink()
        raise


def _settle_stage(old: Path, new: Path) -> bool:
    """Clean up a half-done old->new move; True when the move is already complete."""
    old_exists, new_exists = old.exists(), new.exists()
    if old_exists and new_exists:
        if os.path.samefile(old, new):
            old.unlink()
            return True
        old_size, new_size = old.stat().st_size, new.stat().st_size
        if new_size == 0 and old_size > 0:
            new.unlink()
            return False
        if old_size == 0 and new_size > 0:
            old.unlink()
            return True
        raise FileExistsError(errno.EEXIST, f"Both {old} and {new} exist")
    return new_exists


def _recover_move(old: Path, new: Path) -> None:
    if not _settle_stage(old, new) and old.exists():
        _move_no_replace(old, new)


def _recover_record(rec: dict, forward: bool) -> None:
    src, tmp, dst = Path(rec["src"]), Path(rec["tmp"]), Path(rec["dst"])
    if forward:
        _recover_move(src, tmp)
        _recover_move(tmp, dst)
        final = dst
    else:
        _recover_move(dst, tmp)
        _recover_move(tmp, src)
        final = src
    if not final.exists():
        raise FileNotFoundError(errno.ENOENT, f"Recovered file missing: {final}")


def recover_rename_journals(con: sqlite3.Connection, journal_dir: Path) -> list[dict]:
    """Finish or undo interrupted renames; return records that could not be resolved."""
    try:
        committed = {r[0] for r in con.execute("SELECT journal_id FROM output_rename_commits")}
    except sqlite3.OperationalError:
        committed = set()
    unresolved: list[dict] = []
    for path in sorted(Path(journal_dir).glob(".rename_journal_*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if data.get("status") in ("completed", "rolled_back"):
            continue
        forward = data.get("journal_id") in committed
        records = data.get("moves", [])
        failures = []
        for rec in records if forward else reversed(records):
            try:
                _recover_record(rec, forward)
            except OSError as error:
                failures.append({**rec, "journal": str(path), "error": str(error)})
        if failures:
            data["status"] = "recovery_required"
            data["rollback_errors"] = [f["error"] for f in failures]
            unresolved.extend(failures)
        else:
            data["status"] = "completed" if forward else "rolled_back"
            data["recovered_at"] = time.time()
        _write_journal(path, data)
    return unresolved


def _journal_dir_for(con: sqlite3.Connection) -> Path | None:
    try:
        db_info = con.execute("PRAGMA database_list").fetchone()
    except sqlite3.Error:
        return None
    if db_info:
        db_path_val = db_info["file"] if isinstance(db_info, sqlite3.Row) else db_info[2]
        if db_path_val and Path(db_path_val).is_file():
            return Path(db_path_val).parent
    return None


def _sync_directories(directories) -> None:
    for directory in set(directories):
        fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _write_journal(path: Path, data: dict, *, create: bool = False) -> None:
    target = path if create else path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    with target.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    if not create:
        os.replace(target, path)
    _sync_directories([path.parent])


def rename_library_outputs(con: sqlite3.Connection, *, apply: bool = False) -> dict:
    """Preview without mutations; lock the database throughout an applied rename."""
    if not apply:
        return _rename_library_outputs(con, apply=False)
    if con.in_transaction:
        raise RuntimeError("Library renaming requires a connection with no active transaction")
    journal_dir = _journal_dir_for(con)
    if journal_dir is not None:
        unresolved = recover_rename_journals(con, journal_dir)
        if unresolved:
            raise RuntimeError(
                f"{len(unresolved)} interrupted rename record(s) need manual recovery; "
                "run rename-outputs --recover for details"
            )
    con.execute("BEGIN IMMEDIATE")
    try:
        return _rename_library_outputs(con, apply=True)
    except BaseException:
        con.rollback()
        raise


GENERATION_ROWS_SQL = """
    SELECT
        g.id AS id,
        g.created_at AS created_at,
        g.output_file AS output_file,
        g.sidecar_file AS sidecar_file,
        g.title AS title,
        g.take_number AS take_number,
        g.timings AS timings,
        g.analysis AS analysis,
        g.job_id AS job_id,
        j.output_file AS job_output_file,
        j.params AS job_params,
        p.title AS prompt_title
    FROM generations g
    LEFT JOIN jobs j ON j.id = g.job_id
    LEFT JOIN prompts p ON p.id = g.prompt_id
    ORDER BY COALESCE(g.created_at, 0) ASC, g.id ASC
"""


def _rename_library_outputs(con: sqlite3.Connection, *, apply: bool) -> dict:
    """Scan existing generations joined with jobs and presets to assign title.take naming.

    When apply=False (default), produces a dry-run plan without modifying the DB or files.
    When apply=True, persists a durable recovery journal, uses two-stage moves with rollback,
    and updates DB rows inside a transaction.
    """

    cur = con.execute(GENERATION_ROWS_SQL)
    col_names = [d[0] for d in cur.description]
    raw_rows = cur.fetchall()
    rows: list[dict] = []
    for r in raw_rows:
        if isinstance(r, sqlite3.Row):
            rows.append({col: r[col] for col in col_names})
        else:
            rows.append(dict(zip(col_names, r)))

    used_takes_by_title: dict[str, set[int]] = collections.defaultdict(set)
    preassigned_takes: dict[str, set[int]] = collections.defaultdict(set)
    for row in rows:
        take = row.get("take_number")
        if isinstance(take, int) and take > 0:
            preassigned_takes[_title_key(_normalize_title_stem(resolve_generation_title(row)))].add(take)
    reserved_destinations: set[str] = set()
    dir_existing_cache: dict[Path, set[str]] = {}

    def get_existing_in_dir(d: Path) -> set[str]:
        if d not in dir_existing_cache:
            names: set[str] = set()
            if d.is_dir():
                for entry in d.iterdir():
                    names.add(unicodedata.normalize("NFC", entry.name).casefold())
            dir_existing_cache[d] = names
        return dir_existing_cache[d]

    missing_count = 0
    missing_files: list[dict] = []
    planned_moves: list[dict] = []
    renamed_generation_ids: set[int] = set()
    generation_updates: list[dict] = []
    job_path_map: dict[str, str] = {}

    for row in rows:
        gen_id = row["id"]
        raw_title = resolve_generation_title(row)
        safe_title = _normalize_title_stem(raw_title)
        key = _title_key(safe_title)

        primary_out = row["output_file"]
        if not primary_out:
            missing_count += 1
            missing_files.append({"generation_id": gen_id, "path": "", "title": raw_title})
            if row.get("title") != raw_title:
                generation_updates.append({"type": "title_only", "gen_id": gen_id, "title": raw_title})
            continue

        primary_path = Path(primary_out).expanduser().absolute()
        if not primary_path.is_file():
            missing_count += 1
            missing_files.append({"generation_id": gen_id, "path": str(primary_path), "title": raw_title})
            if row.get("title") != raw_title:
                generation_updates.append({"type": "title_only", "gen_id": gen_id, "title": raw_title})
            continue

        primary_dir = primary_path.parent
        old_stem = primary_path.stem
        primary_ext = primary_path.suffix.lower()

        # Find existing companion files
        sidecar_path: Path | None = None
        if row.get("sidecar_file"):
            sp = Path(row["sidecar_file"]).expanduser().absolute()
            if sp.is_file():
                sidecar_path = sp
        if sidecar_path is None:
            cand_abc = primary_dir / f"{old_stem}.abc"
            if cand_abc.is_file():
                sidecar_path = cand_abc

        related_audio: list[Path] = []
        for ext in AUDIO_EXTENSIONS:
            if ext == primary_ext:
                continue
            cand_rel = primary_dir / f"{old_stem}{ext}"
            if cand_rel.is_file():
                related_audio.append(cand_rel)

        raw_wav_path: Path | None = None
        cand_raw = primary_dir / f"{old_stem}_raw.wav"
        if cand_raw.is_file():
            raw_wav_path = cand_raw
        elif row.get("timings"):
            try:
                t_dict = json.loads(row["timings"])
                if isinstance(t_dict, dict) and t_dict.get("raw_file"):
                    rf = Path(t_dict["raw_file"]).expanduser().absolute()
                    if rf.is_file():
                        raw_wav_path = rf
            except Exception:
                pass

        spec_path: Path | None = None
        cand_spec = primary_dir / f".{old_stem}.spectrogram.png"
        if cand_spec.is_file():
            spec_path = cand_spec

        current_files: list[Path] = [primary_path]
        if sidecar_path:
            current_files.append(sidecar_path)
        current_files.extend(related_audio)
        if raw_wav_path:
            current_files.append(raw_wav_path)
        if spec_path:
            current_files.append(spec_path)

        current_casefold_paths = {
            unicodedata.normalize("NFC", str(p)).casefold() for p in current_files
        }

        # Check cross-directory sidecar moves early
        if sidecar_path and sidecar_path.parent != primary_dir:
            try:
                if sidecar_path.stat().st_dev != primary_dir.stat().st_dev:
                    raise RuntimeError(
                        f"Cross-filesystem sidecar move unsupported for generation {gen_id}: "
                        f"{sidecar_path} -> {primary_dir}"
                    )
            except FileNotFoundError:
                pass

        existing_names = get_existing_in_dir(primary_dir)

        # Retain take_number if already valid and collision-free
        assigned_take: int | None = None
        candidate_take = row.get("take_number")
        if candidate_take is not None and isinstance(candidate_take, int) and candidate_take > 0:
            if candidate_take not in used_takes_by_title[key]:
                if not _has_companion_collision(
                    primary_dir,
                    safe_title,
                    candidate_take,
                    existing_names,
                    current_casefold_paths,
                    reserved_destinations,
                ):
                    assigned_take = candidate_take

        if assigned_take is None:
            # Check if current filename already ends with .<take_number>
            m = re.match(r"^(.+)\.(\d+)$", old_stem)
            if m and safe_filename_stem(m.group(1)) == safe_title:
                num = int(m.group(2))
                if num > 0 and num not in used_takes_by_title[key]:
                    if not _has_companion_collision(
                        primary_dir,
                        safe_title,
                        num,
                        existing_names,
                        current_casefold_paths,
                        reserved_destinations,
                    ):
                        assigned_take = num

        if assigned_take is None:
            # Allocate lowest available take number >= 1
            n = 1
            while True:
                if n in used_takes_by_title[key] or n in preassigned_takes[key]:
                    n += 1
                    continue
                if _has_companion_collision(
                    primary_dir,
                    safe_title,
                    n,
                    existing_names,
                    current_casefold_paths,
                    reserved_destinations,
                ):
                    n += 1
                    continue
                assigned_take = n
                break

        used_takes_by_title[key].add(assigned_take)

        new_stem = f"{safe_title}.{assigned_take}"
        new_primary_path = primary_dir / f"{new_stem}{primary_ext}"
        new_sidecar_path = primary_dir / f"{new_stem}{sidecar_path.suffix}" if sidecar_path else None
        new_raw_path = primary_dir / f"{new_stem}_raw.wav" if raw_wav_path else None
        new_spec_path = primary_dir / f".{new_stem}.spectrogram.png" if spec_path else None

        # Reserve destinations
        all_dests = [new_primary_path]
        if new_sidecar_path:
            all_dests.append(new_sidecar_path)
        if new_raw_path:
            all_dests.append(new_raw_path)
        if new_spec_path:
            all_dests.append(new_spec_path)
        for r in related_audio:
            all_dests.append(primary_dir / f"{new_stem}{r.suffix}")

        for d in all_dests:
            reserved_destinations.add(unicodedata.normalize("NFC", str(d)).casefold())

        # Collect moves for this generation
        gen_moves: list[dict] = []
        if primary_path != new_primary_path:
            gen_moves.append({
                "generation_id": gen_id,
                "src": primary_path,
                "dst": new_primary_path,
                "kind": "primary",
            })
        if sidecar_path and new_sidecar_path and sidecar_path != new_sidecar_path:
            gen_moves.append({
                "generation_id": gen_id,
                "src": sidecar_path,
                "dst": new_sidecar_path,
                "kind": "sidecar",
            })
        for r in related_audio:
            r_dst = primary_dir / f"{new_stem}{r.suffix}"
            if r != r_dst:
                gen_moves.append({
                    "generation_id": gen_id,
                    "src": r,
                    "dst": r_dst,
                    "kind": "related_audio",
                })
        if raw_wav_path and new_raw_path and raw_wav_path != new_raw_path:
            gen_moves.append({
                "generation_id": gen_id,
                "src": raw_wav_path,
                "dst": new_raw_path,
                "kind": "raw",
            })
        if spec_path and new_spec_path and spec_path != new_spec_path:
            gen_moves.append({
                "generation_id": gen_id,
                "src": spec_path,
                "dst": new_spec_path,
                "kind": "spectrogram",
            })

        if gen_moves:
            renamed_generation_ids.add(gen_id)
            planned_moves.extend(gen_moves)

        # Plan DB updates
        if row.get("output_file"):
            job_path_map[row["output_file"]] = str(new_primary_path)
        job_path_map[str(primary_path)] = str(new_primary_path)

        path_map = {str(primary_path): str(new_primary_path)}
        if row.get("output_file"):
            path_map[row["output_file"]] = str(new_primary_path)
        if raw_wav_path and new_raw_path:
            path_map[str(raw_wav_path)] = str(new_raw_path)
        if sidecar_path and new_sidecar_path:
            path_map[str(sidecar_path)] = str(new_sidecar_path)
        updated_timings = _update_json_paths(
            row.get("timings"),
            path_map,
            raw_dest=str(new_raw_path) if new_raw_path else None,
        )
        updated_analysis = _update_json_paths(
            row.get("analysis"),
            path_map,
            raw_dest=str(new_raw_path) if new_raw_path else None,
        )

        generation_updates.append({
            "type": "generation",
            "gen_id": gen_id,
            "job_id": row.get("job_id"),
            "output_file": str(new_primary_path),
            "sidecar_file": str(new_sidecar_path) if new_sidecar_path else (str(row["sidecar_file"]) if row.get("sidecar_file") else None),
            "title": raw_title,
            "take_number": assigned_take,
            "timings": updated_timings,
            "analysis": updated_analysis,
        })

    # Dry-run plan
    moves_for_report = [
        {
            "generation_id": m["generation_id"],
            "old_path": str(m["src"]),
            "new_path": str(m["dst"]),
            "kind": m["kind"],
        }
        for m in planned_moves
    ]

    if not apply:
        return {
            "status": "ok",
            "dry_run": True,
            "renamed": len(renamed_generation_ids),
            "missing": missing_count,
            "moves": moves_for_report,
            "missing_files": missing_files,
        }

    # Apply mode: write durable journal, perform staged moves, apply DB transaction
    db_dir = _journal_dir_for(con)

    if db_dir and db_dir.is_dir():
        journal_dir = db_dir
    elif planned_moves:
        journal_dir = planned_moves[0]["dst"].parent
    else:
        journal_dir = Path.cwd()

    journal_id = f"{int(time.time())}_{uuid.uuid4().hex[:8]}"
    journal_path = journal_dir / f".rename_journal_{journal_id}.json"

    staged_records = []
    for m in planned_moves:
        src = m["src"]
        dst = m["dst"]
        st = src.stat()
        tmp_name = f".tmp_rename_{uuid.uuid4().hex}_{src.name}"
        tmp = dst.parent / tmp_name
        staged_records.append({
            "generation_id": m["generation_id"],
            "src": str(src),
            "tmp": str(tmp),
            "dst": str(dst),
            "kind": m["kind"],
        })

    journal_data = {
        "journal_id": journal_id,
        "timestamp": time.time(),
        "status": "planned",
        "moves": staged_records,
    }

    _write_journal(journal_path, journal_data, create=True)

    stage1_done: list[dict] = []
    stage2_done: list[dict] = []

    try:
        # Stage 1: move src -> tmp
        for rec in staged_records:
            s = Path(rec["src"])
            t = Path(rec["tmp"])
            _move_no_replace(s, t)
            stage1_done.append(rec)

        _sync_directories(Path(rec["tmp"]).parent for rec in staged_records)
        journal_data["status"] = "stage1_complete"
        _write_journal(journal_path, journal_data)

        # Stage 2: move tmp -> dst
        for rec in staged_records:
            t = Path(rec["tmp"])
            d = Path(rec["dst"])
            _move_no_replace(t, d)
            stage2_done.append(rec)

        # Database updates inside immediate transaction
        if con.in_transaction:
            for upd in generation_updates:
                if upd["type"] == "title_only":
                    con.execute(
                        "UPDATE generations SET title = ? WHERE id = ?",
                        (upd["title"], upd["gen_id"]),
                    )
                elif upd["type"] == "generation":
                    con.execute(
                        """
                        UPDATE generations
                        SET output_file = ?,
                            sidecar_file = ?,
                            title = ?,
                            take_number = ?,
                            timings = ?,
                            analysis = ?
                        WHERE id = ?
                        """,
                        (
                            upd["output_file"],
                            upd["sidecar_file"],
                            upd["title"],
                            upd["take_number"],
                            upd["timings"],
                            upd["analysis"],
                            upd["gen_id"],
                        ),
                    )

            # Update all matching jobs.output_file paths across the library
            for old_job_path, new_job_path in job_path_map.items():
                if old_job_path and new_job_path and old_job_path != new_job_path:
                    con.execute(
                        "UPDATE jobs SET output_file = ? WHERE output_file = ?",
                        (new_job_path, old_job_path),
                    )
            # Update output_take_counters with the maximum assigned takes
            for title_key, takes in used_takes_by_title.items():
                if takes:
                    max_take = max(takes)
                    con.execute(
                        "INSERT INTO output_take_counters (title_key, last_take) VALUES (?, ?) "
                        "ON CONFLICT(title_key) DO UPDATE SET last_take = MAX(excluded.last_take, output_take_counters.last_take)",
                        (title_key, max_take),
                    )

        _sync_directories(
            Path(rec[key]).parent for rec in staged_records for key in ("src", "dst")
        )
        con.execute(
            "INSERT INTO output_rename_commits (journal_id, committed_at) VALUES (?, ?)",
            (journal_id, time.time()),
        )
        con.commit()

    except BaseException as exc:
        con.rollback()
        rollback_errors = []
        for records, source_key, destination_key in (
            (stage2_done, "dst", "tmp"), (stage1_done, "tmp", "src")
        ):
            for rec in reversed(records):
                source, destination = Path(rec[source_key]), Path(rec[destination_key])
                try:
                    _move_no_replace(source, destination)
                except OSError as error:
                    rollback_errors.append(f"{source} -> {destination}: {error}")
        journal_data["status"] = "recovery_required" if rollback_errors else "rolled_back"
        journal_data["error"] = str(exc)
        journal_data["rollback_errors"] = rollback_errors
        try:
            _write_journal(journal_path, journal_data)
        except OSError as error:
            rollback_errors.append(f"Could not update recovery journal: {error}")
        raise RuntimeError(
            f"Library rename failed: {exc}. Recovery manifest: {journal_path}"
            + (f". Recovery errors: {'; '.join(rollback_errors)}" if rollback_errors else "")
        ) from exc

    # The database commit is irreversible here: a journal-write failure must never
    # restore old filenames underneath committed new database paths.
    journal_warning = None
    journal_data["status"] = "completed"
    journal_data["completed_at"] = time.time()
    try:
        _write_journal(journal_path, journal_data)
    except OSError as error:
        journal_warning = f"Files and database committed; journal finalization failed: {error}"

    return {
        "status": "ok",
        "dry_run": False,
        "renamed": len(renamed_generation_ids),
        "missing": missing_count,
        "moves": moves_for_report,
        "missing_files": missing_files,
        "manifest": str(journal_path),
        "journal_warning": journal_warning,
    }
