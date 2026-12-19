"""Tests for template_catalog: v19 migration, curated templates, and auto-saving
generated songs as templates."""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "Resources"))

import studio  # noqa: E402
import template_catalog  # noqa: E402


def _make_v18_db(path: Path) -> sqlite3.Connection:
    """Create a realistic v18 database with junk presets, user presets, and generations."""
    con = sqlite3.connect(str(path))
    con.row_factory = sqlite3.Row
    con.executescript(
        """
        CREATE TABLE prompts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            slug TEXT UNIQUE NOT NULL,
            title TEXT NOT NULL,
            genre TEXT NOT NULL DEFAULT '',
            subgenre TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL DEFAULT '',
            format TEXT NOT NULL DEFAULT 'structured',
            bpm INTEGER,
            music_key TEXT,
            scale TEXT,
            vocal TEXT NOT NULL DEFAULT 'unknown',
            pro_tip TEXT NOT NULL DEFAULT '',
            is_user INTEGER NOT NULL DEFAULT 0,
            is_favorite INTEGER NOT NULL DEFAULT 0,
            parent_id INTEGER,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            time_signature TEXT DEFAULT '4/4',
            vocal_register TEXT DEFAULT NULL,
            mood_arc TEXT DEFAULT NULL,
            core_palette TEXT DEFAULT NULL,
            language TEXT DEFAULT 'english'
        );
        CREATE TABLE prompt_segments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            prompt_id INTEGER NOT NULL REFERENCES prompts(id) ON DELETE CASCADE,
            section TEXT NOT NULL,
            field TEXT NOT NULL,
            ordinal INTEGER NOT NULL DEFAULT 0,
            content TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE keywords (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            term TEXT UNIQUE NOT NULL,
            kind TEXT NOT NULL DEFAULT 'tag',
            uses INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE prompt_keywords (
            prompt_id INTEGER NOT NULL REFERENCES prompts(id) ON DELETE CASCADE,
            keyword_id INTEGER NOT NULL REFERENCES keywords(id) ON DELETE CASCADE,
            PRIMARY KEY (prompt_id, keyword_id)
        );
        CREATE TABLE jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_id TEXT NOT NULL,
            prompt_id INTEGER,
            model_id TEXT NOT NULL,
            caption TEXT NOT NULL,
            lyrics TEXT NOT NULL DEFAULT '',
            params TEXT NOT NULL DEFAULT '{}',
            seed INTEGER,
            status TEXT NOT NULL DEFAULT 'done',
            position INTEGER NOT NULL DEFAULT 0,
            progress REAL NOT NULL DEFAULT 1.0,
            stage TEXT NOT NULL DEFAULT '',
            error TEXT,
            output_file TEXT,
            created_at REAL NOT NULL,
            started_at REAL,
            finished_at REAL
        );
        CREATE TABLE generations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id INTEGER REFERENCES jobs(id) ON DELETE SET NULL,
            prompt_id INTEGER REFERENCES prompts(id) ON DELETE SET NULL,
            model_id TEXT NOT NULL DEFAULT '',
            caption TEXT NOT NULL DEFAULT '',
            lyrics TEXT NOT NULL DEFAULT '',
            seed INTEGER,
            duration REAL,
            steps INTEGER,
            guidance REAL,
            format TEXT NOT NULL DEFAULT 'mp3',
            output_file TEXT NOT NULL DEFAULT '',
            sidecar_file TEXT,
            size_mb REAL,
            elapsed_sec REAL,
            timings TEXT NOT NULL DEFAULT '{}',
            rating INTEGER,
            created_at REAL NOT NULL,
            title TEXT,
            analysis TEXT,
            audio_duration REAL
        );
        PRAGMA user_version = 18;
        """
    )

    # Insert junk factory presets
    for i in range(1, 6):
        con.execute(
            "INSERT INTO prompts (slug, title, genre, source, format, is_user, is_favorite, created_at, updated_at) "
            "VALUES (?, ?, 'EDM', 'edm', 'adapted', 0, 0, 1000, 1000)",
            (f"junk_{i}", f"Junk EDM Preset #{i}"),
        )

    # Insert one user-created preset and one favorited factory preset (both must survive!)
    con.execute(
        "INSERT INTO prompts (slug, title, genre, source, format, is_user, is_favorite, created_at, updated_at) "
        "VALUES ('my_custom', 'My Custom Synth', 'Electronic', 'User', 'adapted', 1, 0, 2000, 2000)"
    )
    con.execute(
        "INSERT INTO prompts (slug, title, genre, source, format, is_user, is_favorite, created_at, updated_at) "
        "VALUES ('fav_old', 'My Favorite Old Preset', 'Jazz', 'MiniMax Templates', 'structured', 0, 1, 1500, 1500)"
    )

    # Insert an orphaned junk keyword
    con.execute("INSERT INTO keywords (term, kind, uses) VALUES ('junk_orphan_kw', 'tag', 5)")

    # Insert a historical generation + job to test backfill
    job_params = json.dumps({
        "duration": 240.0,
        "steps": 15,
        "guidance": 1.0,
        "cot": "full",
        "title": "Glass Prophecy",
        "genre": "Electronic",
        "subgenre": "Trance",
        "options": {"sampler": "ab3", "loop_depth": "3", "bpm": 134, "keyscale": "D minor", "timesignature": "4"},
    })
    con.execute(
        "INSERT INTO jobs (batch_id, model_id, caption, lyrics, params, seed, created_at) "
        "VALUES ('b1', 'acemusic:ACE-Music-V1-Flash-bf16', "
        "'Ethereal desert trance with female soprano and rolling sub bass, 134 BPM, D minor.', "
        "?, ?, 42, 3000)",
        ("[Verse]\nWalk across the sand", job_params),
    )
    con.execute(
        "INSERT INTO generations (job_id, model_id, caption, lyrics, seed, duration, steps, guidance, "
        "output_file, created_at, title, analysis, audio_duration) "
        "VALUES (1, 'acemusic:ACE-Music-V1-Flash-bf16', "
        "'Ethereal desert trance with female soprano and rolling sub bass, 134 BPM, D minor.', "
        "?, 42, 240.0, 15, 1.0, '/tmp/glass.mp3', 3100.0, "
        "'Glass Prophecy', ?, 238.4)",
        ("[Verse]\nWalk across the sand", json.dumps({"bpm": 134.0, "key": "D", "scale": "minor"})),
    )
    con.commit()
    return con


class TemplateCatalogTests(unittest.TestCase):
    def test_migration_v18_to_v19_cleans_junk_preserves_user_and_backfills_generations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "test.db"
            con = _make_v18_db(db_path)
            try:
                summary = template_catalog.migrate_prompts_v19(con)
                v21 = template_catalog.migrate_prompts_v21(con)
                studio.build_fts_index(con)
                con.commit()

                self.assertEqual(summary["removed"], 5)
                self.assertEqual(summary["seeded"], len(template_catalog.CURATED_TEMPLATES))
                self.assertEqual(summary["backfilled"], 1)
                self.assertGreater(v21["curated_updated"], 10)

                titles = {r["title"] for r in con.execute("SELECT title FROM prompts").fetchall()}
                # Junk gone
                self.assertNotIn("Junk EDM Preset #1", titles)
                # User & favorite preserved
                self.assertIn("My Custom Synth", titles)
                self.assertIn("My Favorite Old Preset", titles)
                # Curated present with lyric segments
                self.assertIn("Cold Nocturnal Wave & Dub Techno", titles)
                curated_row = con.execute(
                    "SELECT lyric_structure FROM prompts WHERE slug = 'curated_ace_cold_nocturnal_wave'"
                ).fetchone()
                self.assertIn("[Chorus", curated_row["lyric_structure"])

                # Generation backfilled with style/genre name (NOT song title!) and lyric segments
                gen_row = con.execute(
                    "SELECT * FROM prompts WHERE source = 'Generated' AND generation_id = 1"
                ).fetchone()
                self.assertIsNotNone(gen_row)
                self.assertNotEqual(gen_row["title"], "Glass Prophecy")
                self.assertIn("Trance", gen_row["title"])
                self.assertIn("Glass Prophecy", gen_row["pro_tip"])
                self.assertEqual(gen_row["lyric_structure"], "[Verse]")
                self.assertEqual(gen_row["model_family"], "acemusic")
                self.assertEqual(gen_row["model_id"], "acemusic:ACE-Music-V1-Flash-bf16")
                self.assertEqual(gen_row["bpm"], 134)
                self.assertEqual(gen_row["music_key"], "D")
                self.assertEqual(gen_row["scale"], "minor")
                self.assertEqual(gen_row["time_signature"], "4/4")
                self.assertEqual(gen_row["created_at"], 3100.0)
                self.assertEqual(gen_row["generation_id"], 1)
                self.assertAlmostEqual(gen_row["duration"], 238.4, places=1)
                params = json.loads(gen_row["model_params"])
                self.assertEqual(params["sampler"], "ab3")
                self.assertEqual(params["loop_depth"], "3")

                # Orphaned junk keyword was removed
                orphan = con.execute("SELECT 1 FROM keywords WHERE term = 'junk_orphan_kw'").fetchone()
                self.assertIsNone(orphan)
            finally:
                con.close()

    def test_save_generation_template_extracts_metadata_and_deduplicates_batches(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "test.db"
            con = _make_v18_db(db_path)
            try:
                template_catalog.migrate_prompts_v19(con)
                template_catalog.migrate_prompts_v21(con)
                studio.build_fts_index(con)
                con.commit()

                cap = "Dark hypnotic synthwave, 118 BPM, F# minor, 3/4, purely instrumental, analog synth, 808 sub bass."
                lyrics = "[Intro - Analog pulse]\n\n[Instrumental Break - Arpeggio lift]\n\n[Outro]"
                pid1 = template_catalog.save_generation_template(
                    con,
                    generation_id=None,
                    title="Midnight Pulse",
                    caption=cap,
                    lyrics=lyrics,
                    model_id="yue2:YuE2-3B-bf16",
                    duration=195.0,
                    model_params={"steps": 32, "cot": "full"},
                    created_at=5000.0,
                )
                self.assertIsNotNone(pid1)

                # Same caption + lyric segments + model family updates in place even with a new song title
                pid2 = template_catalog.save_generation_template(
                    con,
                    generation_id=None,
                    title="Another Song Same Vibe",
                    caption=cap,
                    lyrics=lyrics,
                    model_id="yue2:YuE2-3B-bf16",
                    bpm=120,
                    duration=201.0,
                    model_params={"steps": 32, "cot": "full"},
                    created_at=5050.0,
                )
                self.assertEqual(pid1, pid2)

                row = con.execute("SELECT * FROM prompts WHERE id = ?", (pid1,)).fetchone()
                self.assertNotEqual(row["title"], "Midnight Pulse")
                self.assertIn("Synthwave", row["title"])
                self.assertEqual(row["lyric_structure"], "[Intro - Analog pulse]\n\n[Instrumental Break - Arpeggio lift]\n\n[Outro]")
                self.assertEqual(row["model_family"], "yue2")
                self.assertEqual(row["bpm"], 120)
                self.assertEqual(row["music_key"], "F#")
                self.assertEqual(row["scale"], "minor")
                self.assertEqual(row["time_signature"], "3/4")
                self.assertEqual(row["vocal"], "instrumental")
                self.assertEqual(row["instrumental"], 1)
                self.assertEqual(row["created_at"], 5050.0)

                # Different model family creates a separate model-specific template
                pid3 = template_catalog.save_generation_template(
                    con,
                    generation_id=None,
                    title="Midnight Pulse",
                    caption=cap,
                    lyrics=lyrics,
                    model_id="acemusic:ACE-Music-V1-Flash-bf16",
                    duration=195.0,
                    created_at=5100.0,
                )
                self.assertNotEqual(pid1, pid3)
            finally:
                con.close()

    def test_extract_lyric_segments_strips_sung_words(self) -> None:
        raw = (
            "[Intro - Sparse mechanical pulse]\n"
            "\n"
            "[Verse 1]\n"
            "Walking through the neon rain\n"
            "Listening to the distant hum\n"
            "\n"
            "[Chorus]\n"
            "Hold the light until the dawn\n"
            "\n"
            "[Outro]\n"
        )
        extracted = template_catalog.extract_lyric_segments(raw)
        self.assertEqual(
            extracted,
            "[Intro - Sparse mechanical pulse]\n\n[Verse 1]\n\n[Chorus]\n\n[Outro]",
        )

    def test_seed_database_is_v19_and_clean(self) -> None:
        seed = ROOT / "Resources" / "seed_studio.db"
        con = sqlite3.connect(str(seed))
        con.row_factory = sqlite3.Row
        try:
            ver = con.execute("PRAGMA user_version").fetchone()[0]
            self.assertEqual(ver, 21)
            total = con.execute("SELECT count(*) FROM prompts").fetchone()[0]
            self.assertEqual(total, len(template_catalog.CURATED_TEMPLATES))
            non_zero_curated = con.execute(
                "SELECT count(*) FROM prompts WHERE source = 'Curated' AND created_at != 0"
            ).fetchone()[0]
            self.assertEqual(non_zero_curated, 0)
            with_sections = con.execute(
                "SELECT count(*) FROM prompts WHERE trim(COALESCE(lyric_structure, '')) != ''"
            ).fetchone()[0]
            self.assertGreaterEqual(with_sections, 20)
            families = {r[0] for r in con.execute("SELECT DISTINCT model_family FROM prompts").fetchall()}
            self.assertIn(None, families)
            self.assertIn("acemusic", families)
            self.assertIn("minimax_music3", families)
            self.assertIn("yue2", families)
        finally:
            con.close()


if __name__ == "__main__":
    unittest.main()
