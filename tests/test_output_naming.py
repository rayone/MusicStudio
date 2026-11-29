"""Unit and regression tests for output naming, allocation, and library migration.

Tests safe filename sanitization, take counter allocation, multi-format and companion
collision detection, and transactional, idempotent library renaming.
Matches stdlib-only unittest conventions (python3 -m unittest discover -s tests).
"""

import errno
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

_ROOT = Path(__file__).resolve().parent.parent
_RESOURCES = _ROOT / "Resources"
if str(_RESOURCES) not in sys.path:
    sys.path.insert(0, str(_RESOURCES))

from output_naming import (
    allocate_output_path,
    recover_rename_journals,
    rename_library_outputs,
    safe_filename_stem,
)


SCHEMA_V12_SQL = """
CREATE TABLE IF NOT EXISTS prompts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT
);

CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    params TEXT NOT NULL DEFAULT '{}',
    output_file TEXT
);

CREATE TABLE IF NOT EXISTS generations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER REFERENCES jobs(id),
    prompt_id INTEGER REFERENCES prompts(id),
    output_file TEXT NOT NULL,
    sidecar_file TEXT,
    format TEXT DEFAULT 'mp3',
    analysis TEXT,
    timings TEXT,
    created_at REAL NOT NULL,
    title TEXT,
    take_number INTEGER CHECK(take_number IS NULL OR take_number > 0)
);

CREATE TABLE IF NOT EXISTS output_take_counters (
    title_key TEXT PRIMARY KEY,
    last_take INTEGER NOT NULL CHECK(last_take >= 0)
);

CREATE TABLE IF NOT EXISTS output_rename_commits (
    journal_id TEXT PRIMARY KEY,
    committed_at REAL NOT NULL
);
"""


class TestSafeFilenameStem(unittest.TestCase):
    """Tests for safe_filename_stem sanitization and edge cases."""

    def test_basic_safe_title(self):
        self.assertEqual(safe_filename_stem("My Song"), "My Song")

    def test_preserves_spaces_and_dots(self):
        self.assertEqual(safe_filename_stem("Snowbear 3.0"), "Snowbear 3.0")
        self.assertEqual(safe_filename_stem("Track 1.2.3 Final"), "Track 1.2.3 Final")

    def test_replaces_illegal_characters_with_spaces(self):
        # / \ : * ? " < > | must become spaces and collapse
        raw = 'Song: "A/B\\C" *Special* <Take> | Live?'
        stem = safe_filename_stem(raw)
        self.assertEqual(stem, "Song A B C Special Take Live")

    def test_replaces_control_characters(self):
        raw = "Line1\nLine2\tTabbed\x00Null\x1fUnit"
        self.assertEqual(safe_filename_stem(raw), "Line1 Line2 Tabbed Null Unit")

    def test_collapses_whitespace_and_strips_trailing_dots_and_spaces(self):
        self.assertEqual(safe_filename_stem("   Multiple    Spaces   ...  "), "Multiple Spaces")
        self.assertEqual(safe_filename_stem("Ending with dots..."), "Ending with dots")
        self.assertEqual(safe_filename_stem("Ending with dots and space. . . "), "Ending with dots and space")

    def test_unicode_preservation(self):
        self.assertEqual(safe_filename_stem("Café au Lait 1.0"), "Café au Lait 1.0")
        self.assertEqual(safe_filename_stem("夜に駆ける 2.0"), "夜に駆ける 2.0")
        self.assertEqual(safe_filename_stem("Mötorhead Rock"), "Mötorhead Rock")

    def test_max_length_truncation(self):
        long_title = "A" * 100
        stem = safe_filename_stem(long_title, max_len=80)
        self.assertEqual(len(stem), 80)
        self.assertEqual(stem, "A" * 80)

        # Truncation must not leave trailing spaces or dots
        title_with_boundary = "A" * 79 + ". Extra"
        stem = safe_filename_stem(title_with_boundary, max_len=80)
        self.assertFalse(stem.endswith("."))
        self.assertFalse(stem.endswith(" "))
        self.assertLessEqual(len(stem), 80)

    def test_empty_and_unsafe_returns_empty_stem(self):
        self.assertEqual(safe_filename_stem(""), "")
        self.assertEqual(safe_filename_stem("   "), "")
        self.assertEqual(safe_filename_stem("???"), "")
        self.assertEqual(safe_filename_stem("/\\:*?\"<>|"), "")
        self.assertEqual(safe_filename_stem("..."), "")
        self.assertEqual(safe_filename_stem(None), "")


class TestAllocateOutputPath(unittest.TestCase):
    """Tests for allocate_output_path take reservations, collisions, and atomic counters."""

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.output_dir = Path(self.tmp_dir.name) / "outputs"
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = Path(self.tmp_dir.name) / "studio.db"
        self.con = sqlite3.connect(self.db_path)
        self.con.row_factory = sqlite3.Row
        self.con.executescript(SCHEMA_V12_SQL)

    def tearDown(self):
        self.con.close()
        self.tmp_dir.cleanup()

    def test_sequential_takes_same_title(self):
        path1, take1 = allocate_output_path(self.con, self.output_dir, "Snowbear 3.0", "wav")
        self.assertEqual(take1, 1)
        self.assertEqual(path1, self.output_dir / "Snowbear 3.0.1.wav")

        path2, take2 = allocate_output_path(self.con, self.output_dir, "Snowbear 3.0", "wav")
        self.assertEqual(take2, 2)
        self.assertEqual(path2, self.output_dir / "Snowbear 3.0.2.wav")

    def test_independent_numbering_different_titles(self):
        p1, t1 = allocate_output_path(self.con, self.output_dir, "Song Alpha", "mp3")
        self.assertEqual(t1, 1)
        self.assertEqual(p1, self.output_dir / "Song Alpha.1.wav")

        p2, t2 = allocate_output_path(self.con, self.output_dir, "Song Beta", "mp3")
        self.assertEqual(t2, 1)
        self.assertEqual(p2, self.output_dir / "Song Beta.1.wav")

        p3, t3 = allocate_output_path(self.con, self.output_dir, "Song Alpha", "mp3")
        self.assertEqual(t3, 2)
        self.assertEqual(p3, self.output_dir / "Song Alpha.2.wav")

    def test_repeated_allocation_reserved_despite_no_completed_file(self):
        # Calling allocation multiple times without creating any files on disk must
        # still advance take numbers because counters are persisted in SQLite.
        p1, t1 = allocate_output_path(self.con, self.output_dir, "Ghost Song", "wav")
        p2, t2 = allocate_output_path(self.con, self.output_dir, "Ghost Song", "wav")
        p3, t3 = allocate_output_path(self.con, self.output_dir, "Ghost Song", "wav")
        self.assertEqual((t1, t2, t3), (1, 2, 3))
        self.assertFalse(p1.exists())
        self.assertFalse(p2.exists())
        self.assertFalse(p3.exists())

        row = self.con.execute(
            "SELECT last_take FROM output_take_counters WHERE title_key = ?",
            ("ghost song",),
        ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["last_take"], 3)

    def test_format_only_collision_when_wav_absent_but_mp3_exists(self):
        # Take 1 exists as .mp3 on disk even though .wav does not exist.
        (self.output_dir / "Snowbear 3.0.1.mp3").write_bytes(b"dummy mp3")

        p, take = allocate_output_path(self.con, self.output_dir, "Snowbear 3.0", "mp3")
        self.assertEqual(take, 2)
        self.assertEqual(p, self.output_dir / "Snowbear 3.0.2.wav")

    def test_companion_raw_and_abc_collision(self):
        # Collisions from sidecars, raw files, or spectrograms must advance take.
        (self.output_dir / "Snowbear 3.0.1.abc").write_text("X:1\nK:C", encoding="utf-8")
        (self.output_dir / "Snowbear 3.0.2_raw.wav").write_bytes(b"raw audio")
        (self.output_dir / ".Snowbear 3.0.3.spectrogram.png").write_bytes(b"png data")

        p, take = allocate_output_path(self.con, self.output_dir, "Snowbear 3.0", "wav")
        self.assertEqual(take, 4)
        self.assertEqual(p, self.output_dir / "Snowbear 3.0.4.wav")

    def test_nfc_and_casefold_collision(self):
        # Case variation on macOS/NFC normalized titles must share the same counter.
        _, t1 = allocate_output_path(self.con, self.output_dir, "Snowbear 3.0", "wav")
        self.assertEqual(t1, 1)

        _, t2 = allocate_output_path(self.con, self.output_dir, "snowbear 3.0", "wav")
        self.assertEqual(t2, 2)

    def test_empty_or_unsafe_title_allocates_untitled(self):
        p1, t1 = allocate_output_path(self.con, self.output_dir, "", "wav")
        self.assertEqual(t1, 1)
        self.assertEqual(p1, self.output_dir / "Untitled.1.wav")

        p2, t2 = allocate_output_path(self.con, self.output_dir, "   ???   ", "wav")
        self.assertEqual(t2, 2)
        self.assertEqual(p2, self.output_dir / "Untitled.2.wav")

    def test_deterministic_concurrency_reservation_isolated_connections(self):
        # Isolated connections to the same on-disk SQLite DB calling allocate concurrently
        # with deterministic thread barrier. Both must receive distinct, sequential take numbers.
        barrier = threading.Barrier(2)
        results = [None, None]
        errors = [None, None]

        def worker(idx):
            try:
                con_worker = sqlite3.connect(self.db_path, timeout=15.0)
                con_worker.row_factory = sqlite3.Row
                barrier.wait(timeout=5.0)
                path, take = allocate_output_path(
                    con_worker, self.output_dir, "Concurrent Song", "wav"
                )
                results[idx] = (path, take)
                con_worker.close()
            except Exception as e:
                errors[idx] = e

        t1 = threading.Thread(target=worker, args=(0,))
        t2 = threading.Thread(target=worker, args=(1,))
        t1.start()
        t2.start()
        t1.join(timeout=10.0)
        t2.join(timeout=10.0)

        self.assertIsNone(errors[0])
        self.assertIsNone(errors[1])
        self.assertIsNotNone(results[0])
        self.assertIsNotNone(results[1])
        takes = {results[0][1], results[1][1]}
        self.assertEqual(takes, {1, 2})


class TestRenameLibraryOutputs(unittest.TestCase):
    """Tests for rename_library_outputs dry-run, apply, rollback, and idempotency."""

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.output_dir = Path(self.tmp_dir.name) / "outputs"
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = Path(self.tmp_dir.name) / "studio.db"
        self.con = sqlite3.connect(self.db_path)
        self.con.row_factory = sqlite3.Row
        self.con.executescript(SCHEMA_V12_SQL)

    def tearDown(self):
        self.con.close()
        self.tmp_dir.cleanup()

    def _insert_generation(
        self,
        output_file: str,
        sidecar_file: str | None = None,
        created_at: float = 1000.0,
        title: str | None = None,
        job_params: str = "{}",
        analysis: str | None = None,
        timings: str | None = None,
        prompt_title: str | None = None,
        take_number: int | None = None,
    ) -> int:
        cur = self.con.cursor()
        prompt_id = None
        if prompt_title is not None:
            cur.execute("INSERT INTO prompts (title) VALUES (?)", (prompt_title,))
            prompt_id = cur.lastrowid

        cur.execute(
            "INSERT INTO jobs (params, output_file) VALUES (?, ?)",
            (job_params, output_file),
        )
        job_id = cur.lastrowid

        cur.execute(
            """INSERT INTO generations (
                job_id, prompt_id, output_file, sidecar_file, analysis,
                timings, created_at, title, take_number
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                job_id,
                prompt_id,
                output_file,
                sidecar_file,
                analysis,
                timings,
                created_at,
                title,
                take_number,
            ),
        )
        gen_id = cur.lastrowid
        self.con.commit()
        return gen_id

    def test_dry_run_leaves_db_and_files_untouched(self):
        old_file = self.output_dir / "song_20240101_100000.mp3"
        old_file.write_bytes(b"audio data 1")
        gen_id = self._insert_generation(
            output_file=str(old_file),
            prompt_title="Snowbear 3.0",
            created_at=100.0,
        )

        plan = rename_library_outputs(self.con, apply=False)

        plan = json.loads(json.dumps(plan))
        self.assertIn("status", plan)
        self.assertEqual(plan.get("renamed"), 1)
        self.assertEqual(plan.get("missing"), 0)
        self.assertTrue(isinstance(plan.get("moves"), list))

        # Filesystem untouched
        self.assertTrue(old_file.exists())
        self.assertFalse((self.output_dir / "Snowbear 3.0.1.mp3").exists())

        # Database untouched
        row = self.con.execute(
            "SELECT output_file, title, take_number FROM generations WHERE id = ?",
            (gen_id,),
        ).fetchone()
        self.assertEqual(row["output_file"], str(old_file))
        self.assertIsNone(row["title"])
        self.assertIsNone(row["take_number"])

        # Counters untouched
        counter = self.con.execute(
            "SELECT COUNT(*) as c FROM output_take_counters"
        ).fetchone()
        self.assertEqual(counter["c"], 0)

    def test_chronological_rename_same_title(self):
        f1 = self.output_dir / "song_20240101_100000.mp3"
        f2 = self.output_dir / "song_20240101_110000.mp3"
        f3 = self.output_dir / "song_20240101_120000.mp3"
        f1.write_bytes(b"take 1 content")
        f2.write_bytes(b"take 2 content")
        f3.write_bytes(b"take 3 content")

        # Insert out of chronological order to verify ordering by created_at
        g2 = self._insert_generation(str(f2), prompt_title="Snowbear 3.0", created_at=200.0)
        g1 = self._insert_generation(str(f1), prompt_title="Snowbear 3.0", created_at=100.0)
        g3 = self._insert_generation(str(f3), prompt_title="Snowbear 3.0", created_at=300.0)

        res = rename_library_outputs(self.con, apply=True)
        self.assertEqual(res.get("renamed"), 3)

        expected1 = self.output_dir / "Snowbear 3.0.1.mp3"
        expected2 = self.output_dir / "Snowbear 3.0.2.mp3"
        expected3 = self.output_dir / "Snowbear 3.0.3.mp3"

        self.assertTrue(expected1.exists())
        self.assertTrue(expected2.exists())
        self.assertTrue(expected3.exists())
        self.assertEqual(expected1.read_bytes(), b"take 1 content")
        self.assertEqual(expected2.read_bytes(), b"take 2 content")
        self.assertEqual(expected3.read_bytes(), b"take 3 content")

        row1 = self.con.execute("SELECT output_file, take_number FROM generations WHERE id = ?", (g1,)).fetchone()
        row2 = self.con.execute("SELECT output_file, take_number FROM generations WHERE id = ?", (g2,)).fetchone()
        row3 = self.con.execute("SELECT output_file, take_number FROM generations WHERE id = ?", (g3,)).fetchone()

        self.assertEqual(row1["output_file"], str(expected1))
        self.assertEqual(row1["take_number"], 1)
        self.assertEqual(row2["output_file"], str(expected2))
        self.assertEqual(row2["take_number"], 2)
        self.assertEqual(row3["output_file"], str(expected3))
        self.assertEqual(row3["take_number"], 3)

    def test_mixed_audio_formats_companions_and_metadata_updates(self):
        # Audio file, ABC sidecar, companion raw WAV, and hidden spectrogram
        audio_file = self.output_dir / "track_old.mp3"
        sidecar_file = self.output_dir / "track_old.abc"
        raw_file = self.output_dir / "track_old_raw.wav"
        spec_file = self.output_dir / ".track_old.spectrogram.png"

        audio_bytes = b"MP3_BYTES_HEADER_12345"
        sidecar_text = "X:1\nT:Snowbear\nK:G\nG A B c|"
        raw_bytes = b"RAW_WAV_BYTES_DATA"
        spec_bytes = b"PNG_IMAGE_BYTES"

        audio_file.write_bytes(audio_bytes)
        sidecar_file.write_text(sidecar_text, encoding="utf-8")
        raw_file.write_bytes(raw_bytes)
        spec_file.write_bytes(spec_bytes)

        # Set specific historical mtimes
        target_mtime = 1700001234.0
        for p in (audio_file, sidecar_file, raw_file, spec_file):
            os.utime(p, (target_mtime, target_mtime))

        timings_payload = {
            "lufs": -14.2,
            "gain_db": 0.8,
            "raw_file": str(raw_file),
            "custom_metric": 42,
        }
        analysis_payload = {
            "bpm": 128.0,
            "key": "Am",
            "path": str(audio_file),
            "raw_file": str(raw_file),
        }

        gen_id = self._insert_generation(
            output_file=str(audio_file),
            sidecar_file=str(sidecar_file),
            title="Snowbear 3.0",
            timings=json.dumps(timings_payload),
            analysis=json.dumps(analysis_payload),
            created_at=100.0,
        )

        res = rename_library_outputs(self.con, apply=True)
        self.assertEqual(res.get("renamed"), 1)

        new_audio = self.output_dir / "Snowbear 3.0.1.mp3"
        new_sidecar = self.output_dir / "Snowbear 3.0.1.abc"
        new_raw = self.output_dir / "Snowbear 3.0.1_raw.wav"
        new_spec = self.output_dir / ".Snowbear 3.0.1.spectrogram.png"

        # Content preservation
        self.assertTrue(new_audio.exists())
        self.assertEqual(new_audio.read_bytes(), audio_bytes)
        self.assertTrue(new_sidecar.exists())
        self.assertEqual(new_sidecar.read_text(encoding="utf-8"), sidecar_text)
        self.assertTrue(new_raw.exists())
        self.assertEqual(new_raw.read_bytes(), raw_bytes)
        self.assertTrue(new_spec.exists())
        self.assertEqual(new_spec.read_bytes(), spec_bytes)

        # Mtime preservation
        self.assertAlmostEqual(new_audio.stat().st_mtime, target_mtime, delta=0.05)
        self.assertAlmostEqual(new_sidecar.stat().st_mtime, target_mtime, delta=0.05)
        self.assertAlmostEqual(new_raw.stat().st_mtime, target_mtime, delta=0.05)
        self.assertAlmostEqual(new_spec.stat().st_mtime, target_mtime, delta=0.05)

        # Database updates
        row = self.con.execute(
            "SELECT output_file, sidecar_file, title, take_number, timings, analysis, job_id "
            "FROM generations WHERE id = ?",
            (gen_id,),
        ).fetchone()

        self.assertEqual(row["output_file"], str(new_audio))
        self.assertEqual(row["sidecar_file"], str(new_sidecar))
        self.assertEqual(row["title"], "Snowbear 3.0")
        self.assertEqual(row["take_number"], 1)

        # Jobs table updated
        jrow = self.con.execute(
            "SELECT output_file FROM jobs WHERE id = ?", (row["job_id"],)
        ).fetchone()
        self.assertEqual(jrow["output_file"], str(new_audio))

        # JSON path updates with metadata preserved
        new_timings = json.loads(row["timings"])
        self.assertEqual(new_timings["raw_file"], str(new_raw))
        self.assertEqual(new_timings["lufs"], -14.2)
        self.assertEqual(new_timings["gain_db"], 0.8)
        self.assertEqual(new_timings["custom_metric"], 42)

        new_analysis = json.loads(row["analysis"])
        self.assertEqual(new_analysis["path"], str(new_audio))
        self.assertEqual(new_analysis["raw_file"], str(new_raw))
        self.assertEqual(new_analysis["bpm"], 128.0)
        self.assertEqual(new_analysis["key"], "Am")

    def test_idempotent_apply(self):
        f = self.output_dir / "legacy_song.mp3"
        f.write_bytes(b"content")
        gen_id = self._insert_generation(str(f), prompt_title="Snowbear 3.0")

        # First apply
        res1 = rename_library_outputs(self.con, apply=True)
        self.assertEqual(res1.get("renamed"), 1)

        expected_file = self.output_dir / "Snowbear 3.0.1.mp3"
        self.assertTrue(expected_file.exists())

        # Second apply must do nothing, must not increment take number or fail
        res2 = rename_library_outputs(self.con, apply=True)
        self.assertEqual(res2.get("renamed", 0), 0)

        # File and DB should remain at take 1
        self.assertTrue(expected_file.exists())
        self.assertFalse((self.output_dir / "Snowbear 3.0.2.mp3").exists())
        row = self.con.execute(
            "SELECT output_file, take_number FROM generations WHERE id = ?", (gen_id,)
        ).fetchone()
        self.assertEqual(row["output_file"], str(expected_file))
        self.assertEqual(row["take_number"], 1)

    def test_destination_collision_does_not_overwrite_unrelated_file(self):
        # Pre-existing unrelated file at Snowbear 3.0.1.mp3
        unrelated = self.output_dir / "Snowbear 3.0.1.mp3"
        unrelated.write_bytes(b"unrelated file content DO NOT TOUCH")

        db_file = self.output_dir / "old_generation.mp3"
        db_file.write_bytes(b"generation audio content")
        gen_id = self._insert_generation(str(db_file), prompt_title="Snowbear 3.0")

        res = rename_library_outputs(self.con, apply=True)
        self.assertEqual(res.get("renamed"), 1)

        # Unrelated file must be preserved
        self.assertTrue(unrelated.exists())
        self.assertEqual(unrelated.read_bytes(), b"unrelated file content DO NOT TOUCH")

        # Generation moved to take 2
        dest2 = self.output_dir / "Snowbear 3.0.2.mp3"
        self.assertTrue(dest2.exists())
        self.assertEqual(dest2.read_bytes(), b"generation audio content")

        row = self.con.execute(
            "SELECT output_file, take_number FROM generations WHERE id = ?", (gen_id,)
        ).fetchone()
        self.assertEqual(row["output_file"], str(dest2))
        self.assertEqual(row["take_number"], 2)

    def test_missing_audio_records_do_not_make_other_rows_vanish(self):
        missing_file = self.output_dir / "nonexistent_legacy.mp3"
        existing_file = self.output_dir / "real_legacy.mp3"
        existing_file.write_bytes(b"real content")

        g_missing = self._insert_generation(str(missing_file), prompt_title="Missing Song")
        g_real = self._insert_generation(str(existing_file), prompt_title="Real Song")

        res = rename_library_outputs(self.con, apply=True)
        self.assertEqual(res.get("renamed"), 1)
        self.assertEqual(res.get("missing"), 1)

        # Missing row still exists in database
        row_missing = self.con.execute(
            "SELECT output_file, title FROM generations WHERE id = ?", (g_missing,)
        ).fetchone()
        self.assertIsNotNone(row_missing)
        self.assertEqual(row_missing["output_file"], str(missing_file))

        # Real row successfully renamed
        row_real = self.con.execute(
            "SELECT output_file, take_number FROM generations WHERE id = ?", (g_real,)
        ).fetchone()
        self.assertEqual(row_real["output_file"], str(self.output_dir / "Real Song.1.mp3"))
        self.assertEqual(row_real["take_number"], 1)

    def test_title_resolution_hierarchy(self):
        # 1. generations.title wins
        f1 = self.output_dir / "f1.mp3"
        f1.write_bytes(b"1")
        g1 = self._insert_generation(
            str(f1),
            title="Gen Title",
            job_params='{"songwriter_title": "Job Title"}',
            analysis='{"title": "Analysis Title"}',
            prompt_title="Prompt Title",
            created_at=10.0,
        )

        # 2. jobs.params.songwriter_title wins when g.title is empty
        f2 = self.output_dir / "f2.mp3"
        f2.write_bytes(b"2")
        g2 = self._insert_generation(
            str(f2),
            title="",
            job_params='{"songwriter_title": "Job Title"}',
            analysis='{"title": "Analysis Title"}',
            prompt_title="Prompt Title",
            created_at=20.0,
        )

        # 3. analysis.title wins when g.title and job_params are empty
        f3 = self.output_dir / "f3.mp3"
        f3.write_bytes(b"3")
        g3 = self._insert_generation(
            str(f3),
            title=None,
            job_params="{}",
            analysis='{"title": "Analysis Title"}',
            prompt_title="Prompt Title",
            created_at=30.0,
        )

        # 4. prompts.title wins when higher sources are empty
        f4 = self.output_dir / "f4.mp3"
        f4.write_bytes(b"4")
        g4 = self._insert_generation(
            str(f4),
            title=None,
            job_params="{}",
            analysis="{}",
            prompt_title="Prompt Title",
            created_at=40.0,
        )

        # 5. Fallback to Untitled
        f5 = self.output_dir / "f5.mp3"
        f5.write_bytes(b"5")
        g5 = self._insert_generation(
            str(f5),
            title=None,
            job_params="{}",
            analysis="{}",
            prompt_title="",
            created_at=50.0,
        )

        rename_library_outputs(self.con, apply=True)

        t1 = self.con.execute("SELECT title, output_file FROM generations WHERE id = ?", (g1,)).fetchone()
        t2 = self.con.execute("SELECT title, output_file FROM generations WHERE id = ?", (g2,)).fetchone()
        t3 = self.con.execute("SELECT title, output_file FROM generations WHERE id = ?", (g3,)).fetchone()
        t4 = self.con.execute("SELECT title, output_file FROM generations WHERE id = ?", (g4,)).fetchone()
        t5 = self.con.execute("SELECT title, output_file FROM generations WHERE id = ?", (g5,)).fetchone()

        self.assertEqual(t1["title"], "Gen Title")
        self.assertTrue(t1["output_file"].endswith("Gen Title.1.mp3"))

        self.assertEqual(t2["title"], "Job Title")
        self.assertTrue(t2["output_file"].endswith("Job Title.1.mp3"))

        self.assertEqual(t3["title"], "Analysis Title")
        self.assertTrue(t3["output_file"].endswith("Analysis Title.1.mp3"))

        self.assertEqual(t4["title"], "Prompt Title")
        self.assertTrue(t4["output_file"].endswith("Prompt Title.1.mp3"))

        self.assertEqual(t5["title"], "Untitled")
        self.assertTrue(t5["output_file"].endswith("Untitled.1.mp3"))

    def test_malformed_json_title_fallback(self):
        f = self.output_dir / "bad_json.mp3"
        f.write_bytes(b"audio")
        gen_id = self._insert_generation(
            str(f),
            title=None,
            job_params="{malformed json: true",
            analysis="not even json",
            prompt_title="Recovered Title",
        )

        # Should not raise JSONDecodeError; falls back to prompt_title
        res = rename_library_outputs(self.con, apply=True)
        self.assertEqual(res.get("renamed"), 1)

        row = self.con.execute(
            "SELECT title, output_file FROM generations WHERE id = ?", (gen_id,)
        ).fetchone()
        self.assertEqual(row["title"], "Recovered Title")
        self.assertTrue(row["output_file"].endswith("Recovered Title.1.mp3"))

    def test_induced_db_failure_restores_original_files_and_db(self):
        f = self.output_dir / "rollback_test.mp3"
        f.write_bytes(b"original rollback content")
        gen_id = self._insert_generation(str(f), prompt_title="Snowbear 3.0")

        # Induce a DB failure via an update trigger
        self.con.execute("""
            CREATE TRIGGER fail_on_update
            AFTER UPDATE OF output_file ON generations
            BEGIN
                SELECT RAISE(ABORT, 'Induced DB update failure for test');
            END;
        """)

        with self.assertRaises(Exception):
            rename_library_outputs(self.con, apply=True)

        # Original file must still exist with original content
        self.assertTrue(f.exists())
        self.assertEqual(f.read_bytes(), b"original rollback content")
        self.assertFalse((self.output_dir / "Snowbear 3.0.1.mp3").exists())

        # DB must still have original output_file and None for take_number
        row = self.con.execute(
            "SELECT output_file, take_number FROM generations WHERE id = ?", (gen_id,)
        ).fetchone()
        self.assertEqual(row["output_file"], str(f))
        self.assertIsNone(row["take_number"])

    def test_induced_mid_move_failure_restores_original_files_and_db(self):
        f1 = self.output_dir / "first_song.mp3"
        f2 = self.output_dir / "second_song.mp3"
        f1.write_bytes(b"first song data")
        f2.write_bytes(b"second song data")

        g1 = self._insert_generation(str(f1), prompt_title="Track One", created_at=10.0)
        g2 = self._insert_generation(str(f2), prompt_title="Track Two", created_at=20.0)

        # Induce failure during filesystem move of the second file via output_naming.os.link
        failed_once = False
        real_link = os.link

        def failing_link(src, dst, *args, **kwargs):
            nonlocal failed_once
            if not failed_once and "Track Two" in str(dst):
                failed_once = True
                raise OSError("Simulated filesystem I/O error linking Track Two")
            return real_link(src, dst, *args, **kwargs)

        with patch("output_naming.os.link", side_effect=failing_link):
            with self.assertRaises(Exception):
                rename_library_outputs(self.con, apply=True)
        self.assertTrue(failed_once, "The injected filesystem failure was not reached")

        # Both original files must be restored to original paths and contents
        self.assertTrue(f1.exists())
        self.assertEqual(f1.read_bytes(), b"first song data")
        self.assertTrue(f2.exists())
        self.assertEqual(f2.read_bytes(), b"second song data")

        # Destination paths must not exist
        self.assertFalse((self.output_dir / "Track One.1.mp3").exists())
        self.assertFalse((self.output_dir / "Track Two.1.mp3").exists())

        # DB records must remain uncommitted/restored
        row1 = self.con.execute("SELECT output_file, take_number FROM generations WHERE id = ?", (g1,)).fetchone()
        row2 = self.con.execute("SELECT output_file, take_number FROM generations WHERE id = ?", (g2,)).fetchone()
        self.assertEqual(row1["output_file"], str(f1))
        self.assertIsNone(row1["take_number"])
        self.assertEqual(row2["output_file"], str(f2))
        self.assertIsNone(row2["take_number"])

    def test_missing_record_keeps_its_reserved_take(self):
        old = self.output_dir / "old.mp3"
        old.write_bytes(b"existing recording")
        gen_id = self._insert_generation(str(old), title="Song", created_at=1)
        missing_id = self._insert_generation(
            str(self.output_dir / "missing.mp3"), title="Song", take_number=1, created_at=2
        )
        rename_library_outputs(self.con, apply=True)
        path = self.con.execute("SELECT output_file FROM generations WHERE id=?", (gen_id,)).fetchone()[0]
        self.assertEqual(Path(path).name, "Song.2.mp3")
        self.assertEqual(Path(path).read_bytes(), b"existing recording")
        self.assertEqual(self.con.execute(
            "SELECT take_number FROM generations WHERE id=?", (missing_id,)
        ).fetchone()[0], 1)

    def test_destination_appearing_after_planning_is_not_overwritten(self):
        old = self.output_dir / "old.mp3"
        old.write_bytes(b"original")
        gen_id = self._insert_generation(str(old), title="Song")
        destination = self.output_dir / "Song.1.mp3"
        real_link = os.link

        def late_collision(source, target, *args, **kwargs):
            if Path(target) == destination:
                destination.write_bytes(b"unrelated late arrival")
            return real_link(source, target, *args, **kwargs)

        with patch("output_naming.os.link", side_effect=late_collision):
            with self.assertRaises(RuntimeError):
                rename_library_outputs(self.con, apply=True)
        self.assertEqual(old.read_bytes(), b"original")
        self.assertEqual(destination.read_bytes(), b"unrelated late arrival")
        self.assertEqual(self.con.execute(
            "SELECT output_file FROM generations WHERE id=?", (gen_id,)
        ).fetchone()[0], str(old))

    def test_journal_failure_after_commit_keeps_new_paths(self):
        old = self.output_dir / "old.mp3"
        old.write_bytes(b"original")
        gen_id = self._insert_generation(str(old), title="Song")
        real_write = sys.modules["output_naming"]._write_journal

        def fail_finalization(path, data, **kwargs):
            if data["status"] == "completed":
                raise OSError("Journal volume unavailable after commit")
            return real_write(path, data, **kwargs)

        with patch("output_naming._write_journal", side_effect=fail_finalization):
            result = rename_library_outputs(self.con, apply=True)
        new = Path(self.con.execute(
            "SELECT output_file FROM generations WHERE id=?", (gen_id,)
        ).fetchone()[0])
        self.assertEqual(new.name, "Song.1.mp3")
        self.assertEqual(new.read_bytes(), b"original")
        self.assertFalse(old.exists())
        self.assertTrue(result["journal_warning"])


class TestNoHardLinkRenameAndRecovery(unittest.TestCase):
    """Volumes without hard links, and recovery from interrupted journals."""

    setUp = TestRenameLibraryOutputs.setUp
    tearDown = TestRenameLibraryOutputs.tearDown
    _insert_generation = TestRenameLibraryOutputs._insert_generation

    def _no_link(self):
        return patch("output_naming.os.link", side_effect=OSError(errno.ENOTSUP, "no links"))

    def _journal(self, status: str, src: Path, tmp: Path, dst: Path, committed: bool) -> Path:
        jid = f"1_{status}{int(committed)}"
        path = Path(self.tmp_dir.name) / f".rename_journal_{jid}.json"
        path.write_text(json.dumps({"journal_id": jid, "status": status, "moves": [
            {"generation_id": 1, "src": str(src), "tmp": str(tmp), "dst": str(dst), "kind": "audio"}
        ]}))
        if committed:
            self.con.execute("INSERT INTO output_rename_commits VALUES (?, 0)", (jid,))
            self.con.commit()
        return path

    def _paths(self):
        return (self.output_dir / "old.mp3", self.output_dir / ".tmp_rename_x_old.mp3",
                self.output_dir / "Song.1.mp3")

    def test_apply_without_hard_links_leaves_no_placeholders(self):
        old = self.output_dir / "old.mp3"
        old.write_bytes(b"audio")
        gen_id = self._insert_generation(str(old), title="Song")
        with self._no_link():
            rename_library_outputs(self.con, apply=True)
        new = Path(self.con.execute("SELECT output_file FROM generations WHERE id=?", (gen_id,)).fetchone()[0])
        self.assertEqual(new.read_bytes(), b"audio")
        self.assertEqual(sorted(p.name for p in self.output_dir.iterdir()), ["Song.1.mp3"])
        self.assertEqual(self.con.execute("SELECT count(*) FROM output_rename_commits").fetchone()[0], 1)

    def test_crash_after_placeholder_keeps_source_bytes(self):
        src, tmp, dst = self._paths()
        src.write_bytes(b"audio")
        tmp.write_bytes(b"")  # placeholder created, os.replace never ran
        journal = self._journal("planned", src, tmp, dst, committed=False)
        with self._no_link():
            self.assertEqual(recover_rename_journals(self.con, Path(self.tmp_dir.name)), [])
        self.assertEqual(src.read_bytes(), b"audio")
        self.assertFalse(tmp.exists())
        self.assertFalse(dst.exists())
        self.assertEqual(json.loads(journal.read_text())["status"], "rolled_back")

    def test_committed_journal_rolls_forward(self):
        src, tmp, dst = self._paths()
        tmp.write_bytes(b"audio")
        gen_id = self._insert_generation(str(dst), title="Song")
        journal = self._journal("stage1_complete", src, tmp, dst, committed=True)
        with self._no_link():
            self.assertEqual(recover_rename_journals(self.con, Path(self.tmp_dir.name)), [])
        self.assertEqual(dst.read_bytes(), b"audio")
        self.assertFalse(tmp.exists())
        db_path = self.con.execute("SELECT output_file FROM generations WHERE id=?", (gen_id,)).fetchone()[0]
        self.assertEqual(Path(db_path), dst)
        self.assertEqual(json.loads(journal.read_text())["status"], "completed")

    def test_uncommitted_journal_rolls_back(self):
        src, tmp, dst = self._paths()
        dst.write_bytes(b"audio")
        journal = self._journal("stage1_complete", src, tmp, dst, committed=False)
        self.assertEqual(recover_rename_journals(self.con, Path(self.tmp_dir.name)), [])
        self.assertEqual(src.read_bytes(), b"audio")
        self.assertFalse(dst.exists())
        self.assertFalse(tmp.exists())
        self.assertEqual(json.loads(journal.read_text())["status"], "rolled_back")

    def test_completed_journal_is_ignored(self):
        src, tmp, dst = self._paths()
        tmp.write_bytes(b"audio")
        self._journal("completed", src, tmp, dst, committed=False)
        self.assertEqual(recover_rename_journals(self.con, Path(self.tmp_dir.name)), [])
        self.assertTrue(tmp.exists())
        self.assertFalse(src.exists())


if __name__ == "__main__":
    unittest.main()
