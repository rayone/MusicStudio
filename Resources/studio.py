#!/usr/bin/env python3
"""
MusicStudio worker. Each music engine is a plugin under engines/<id>/
(see docs/ENGINE_PLUGINS.md): this script seeds models from those manifests,
runs jobs, and handles the audio after an engine writes the WAV.

CLI:
    python3 studio.py init                     initialize/verify database & models
    python3 studio.py models                   list models and availability
    python3 studio.py generate                 generate a track with a bundled engine
    python3 studio.py worker                   drain SQLite job queue
    python3 studio.py convert IN FMT           convert audio between formats
    python3 studio.py stats                    show database stats
    python3 studio.py search QUERY             semantic vector search
"""

from __future__ import annotations

import argparse
import contextlib
from collections.abc import Callable
import itertools
from typing import Any
import json
import math
import os
import re
import secrets
import fcntl
import shutil
import sqlite3
import subprocess
import sys
import time
import uuid
import wave
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

# Imports below would otherwise write __pycache__ into the signed app bundle's
# Contents/Resources and invalidate its code signature. An explicit
# PYTHONPYCACHEPREFIX still wins.
if sys.pycache_prefix is None:
    sys.pycache_prefix = str(
        Path(os.environ.get("MUSICSTUDIO_HOME", Path.home() / ".MusicStudio")).expanduser() / "pycache"
    )

from output_naming import (
    GENERATION_ROWS_SQL,
    allocate_output_path,
    recover_rename_journals,
    rename_library_outputs,
    resolve_generation_title,
)
from genre_tags import catalog_spellings, genre_from_caption, id3_genres
from engine_runner import EngineSession, bundled_engines, engine_problem, run_engine, run_engine_plan
from plugin_client import (
    default_plugins_dir,
    discover_plugins,
    has_embedded_cover,
    resolve_plugin_selection,
    run_plugin_batch,
)
from user_rating import validate_score, write_rating
from template_catalog import migrate_prompts_v19, migrate_prompts_v21, save_generation_template
import music_loras

# Paths & Directories
STUDIO_DIR = Path(__file__).parent.resolve()
DEFAULT_HOME = Path(os.environ.get("MUSICSTUDIO_HOME", Path.home() / ".MusicStudio")).resolve()
DB_PATH = Path(os.environ.get("MUSICSTUDIO_DB", DEFAULT_HOME / "studio.db")).resolve()
OUTPUT_DIR = Path(os.environ.get("MUSICSTUDIO_OUTPUT_DIR", DEFAULT_HOME / "output")).resolve()
MODELS_DIR = Path(os.environ.get("MUSICSTUDIO_MODELS_DIR", DEFAULT_HOME / "models")).resolve()
ENGINES_DIR = Path(os.environ.get("MUSICSTUDIO_ENGINES_DIR", DEFAULT_HOME / "engines")).resolve()
# Music engines ship as source here and are installed by setup into ENGINES_DIR/<id>/<version>.
ENGINE_BUNDLE_DIR = STUDIO_DIR / "engines"
PLUGINS_DIR = default_plugins_dir(DEFAULT_HOME)
PLUGIN_BUNDLE_DIR = STUDIO_DIR / "plugins"

EMBEDDINGS_FILE = DEFAULT_HOME / "embeddings.npy"
if not EMBEDDINGS_FILE.exists():
    EMBEDDINGS_FILE = STUDIO_DIR / "embeddings.npy"
EMBEDDINGS_IDS_FILE = DEFAULT_HOME / "embedding_ids.npy"
if not EMBEDDINGS_IDS_FILE.exists():
    EMBEDDINGS_IDS_FILE = STUDIO_DIR / "embedding_ids.npy"

EMBEDDING_MODEL_ID = "mlx-community/Qwen3-Embedding-0.6B-4bit-DWQ"


# ===========================================================================
# Schema Migration Framework (FR-003)
#
# POLICY RULES:
# 1. Never silently reinterpret an existing field. Changing the meaning of a
#    column requires a migration and a version bump, not a code change that
#    assumes new semantics.
# 2. Additive changes are still migrations. Adding a column bumps the version,
#    so a database can always report what shape it is.
# 3. Every removal or rename gets a migration entry that transforms the old
#    shape into the new one.
# 4. Migrations run inside a transaction. A failure rolls back rather than
#    leaving a half-migrated database.
# ===========================================================================

CURRENT_SCHEMA_VERSION = 21
BACKUPS_DIR = DEFAULT_HOME / "backups"

MIGRATIONS: dict[int, Callable[[sqlite3.Connection], None]] = {}

def register_migration(from_version: int):
    """Register a migration that upgrades from_version -> from_version + 1."""
    def decorator(fn: Callable[[sqlite3.Connection], None]) -> Callable[[sqlite3.Connection], None]:
        MIGRATIONS[from_version] = fn
        return fn
    return decorator


FTS_SYNC_TRIGGERS_SQL = """
DROP TRIGGER IF EXISTS prompts_ai;
DROP TRIGGER IF EXISTS prompts_ad;
DROP TRIGGER IF EXISTS prompts_au;
DROP TRIGGER IF EXISTS prompt_keywords_ai;
DROP TRIGGER IF EXISTS prompt_keywords_ad;

-- Rebuild one prompt's FTS row from prompts + its linked keywords.
CREATE TRIGGER prompts_ai AFTER INSERT ON prompts BEGIN
    INSERT INTO prompts_fts(rowid, title, body, tags)
    SELECT new.id, new.title,
           trim(new.genre || ' ' || new.subgenre || ' ' || new.source || ' ' ||
                new.vocal || ' ' || new.pro_tip || ' ' ||
                COALESCE((SELECT group_concat(k.term, ' ') FROM prompt_keywords pk
                          JOIN keywords k ON k.id = pk.keyword_id
                          WHERE pk.prompt_id = new.id), '')),
           COALESCE((SELECT group_concat(k.term, ' ') FROM prompt_keywords pk
                     JOIN keywords k ON k.id = pk.keyword_id
                     WHERE pk.prompt_id = new.id), '');
END;

CREATE TRIGGER prompts_ad AFTER DELETE ON prompts BEGIN
    DELETE FROM prompts_fts WHERE rowid = old.id;
END;

CREATE TRIGGER prompts_au AFTER UPDATE ON prompts BEGIN
    DELETE FROM prompts_fts WHERE rowid = old.id;
    INSERT INTO prompts_fts(rowid, title, body, tags)
    SELECT new.id, new.title,
           trim(new.genre || ' ' || new.subgenre || ' ' || new.source || ' ' ||
                new.vocal || ' ' || new.pro_tip || ' ' ||
                COALESCE((SELECT group_concat(k.term, ' ') FROM prompt_keywords pk
                          JOIN keywords k ON k.id = pk.keyword_id
                          WHERE pk.prompt_id = new.id), '')),
           COALESCE((SELECT group_concat(k.term, ' ') FROM prompt_keywords pk
                     JOIN keywords k ON k.id = pk.keyword_id
                     WHERE pk.prompt_id = new.id), '');
END;

-- Keyword link changes re-sync the affected prompt's FTS row.
CREATE TRIGGER prompt_keywords_ai AFTER INSERT ON prompt_keywords BEGIN
    DELETE FROM prompts_fts WHERE rowid = new.prompt_id;
    INSERT INTO prompts_fts(rowid, title, body, tags)
    SELECT p.id, p.title,
           trim(p.genre || ' ' || p.subgenre || ' ' || p.source || ' ' ||
                p.vocal || ' ' || p.pro_tip || ' ' ||
                COALESCE((SELECT group_concat(k.term, ' ') FROM prompt_keywords pk
                          JOIN keywords k ON k.id = pk.keyword_id
                          WHERE pk.prompt_id = p.id), '')),
           COALESCE((SELECT group_concat(k.term, ' ') FROM prompt_keywords pk
                     JOIN keywords k ON k.id = pk.keyword_id
                     WHERE pk.prompt_id = p.id), '')
    FROM prompts p WHERE p.id = new.prompt_id;
END;

CREATE TRIGGER prompt_keywords_ad AFTER DELETE ON prompt_keywords BEGIN
    DELETE FROM prompts_fts WHERE rowid = old.prompt_id;
    INSERT INTO prompts_fts(rowid, title, body, tags)
    SELECT p.id, p.title,
           trim(p.genre || ' ' || p.subgenre || ' ' || p.source || ' ' ||
                p.vocal || ' ' || p.pro_tip || ' ' ||
                COALESCE((SELECT group_concat(k.term, ' ') FROM prompt_keywords pk
                          JOIN keywords k ON k.id = pk.keyword_id
                          WHERE pk.prompt_id = p.id), '')),
           COALESCE((SELECT group_concat(k.term, ' ') FROM prompt_keywords pk
                     JOIN keywords k ON k.id = pk.keyword_id
                     WHERE pk.prompt_id = p.id), '')
    FROM prompts p WHERE p.id = old.prompt_id;
END;
"""

def build_fts_index(con: sqlite3.Connection) -> None:
    """(Re)create the prompts_fts keyword index, sync triggers, and repopulate.

    prompts_fts is a standalone FTS5 table (not external-content) so title/body/tags
    are stored and retrievable; rowid mirrors prompts.id. body concatenates
    genre/subgenre/source/vocal/pro_tip plus keyword terms; tags is the keyword terms.
    """
    con.execute("DROP TABLE IF EXISTS prompts_fts")
    con.execute(
        "CREATE VIRTUAL TABLE prompts_fts USING fts5("
        "title, body, tags, tokenize='unicode61')"
    )
    con.execute("""
        INSERT INTO prompts_fts(rowid, title, body, tags)
        SELECT p.id, p.title,
               trim(p.genre || ' ' || p.subgenre || ' ' || p.source || ' ' ||
                    p.vocal || ' ' || p.pro_tip || ' ' ||
                    COALESCE(kw.terms, '')),
               COALESCE(kw.terms, '')
        FROM prompts p
        LEFT JOIN (
            SELECT pk.prompt_id AS pid, group_concat(k.term, ' ') AS terms
            FROM prompt_keywords pk
            JOIN keywords k ON k.id = pk.keyword_id
            GROUP BY pk.prompt_id
        ) kw ON kw.pid = p.id
    """)
    con.executescript(FTS_SYNC_TRIGGERS_SQL)

@register_migration(20)
def migration_v20_to_v21(con: sqlite3.Connection) -> None:
    """Add reusable lyric segment blueprints (`lyric_structure`) to templates and rename
    auto-saved Generated templates from song titles to descriptive music styles / genres."""
    migrate_prompts_v21(con)
    build_fts_index(con)


@register_migration(19)
def migration_v19_to_v20(con: sqlite3.Connection) -> None:
    """Mark built-in Curated starter templates with created_at=0 so real generated
    and user-saved templates always appear newest first without fake relative dates."""
    con.execute("UPDATE prompts SET created_at = 0, updated_at = 0 WHERE source = 'Curated' AND COALESCE(is_user, 0) = 0")


@register_migration(18)
def migration_v18_to_v19(con: sqlite3.Connection) -> None:
    """Upgrade the Style & Preset Library to v19: model-aware templates, curated starter
    catalog (replacing mass-generated boilerplate), and backfilled generated-song templates."""
    migrate_prompts_v19(con)
    build_fts_index(con)


@register_migration(17)
def migration_v17_to_v18(con: sqlite3.Connection) -> None:
    con.execute("ALTER TABLE generations ADD COLUMN particle TEXT")


@register_migration(16)
def migration_v16_to_v17(con: sqlite3.Connection) -> None:
    con.execute("ALTER TABLE generations ADD COLUMN lora TEXT")


@register_migration(15)
def migration_v15_to_v16(con: sqlite3.Connection) -> None:
    """The listener's rating takes 0.1 steps (0.0-10.0): `user_rating` becomes REAL. Values
    already stored keep their value."""
    con.execute(
        "ALTER TABLE generations ADD COLUMN user_rating_v16 REAL "
        "CHECK(user_rating_v16 IS NULL OR user_rating_v16 BETWEEN 0 AND 10)"
    )
    con.execute("UPDATE generations SET user_rating_v16 = round(user_rating, 1)")
    con.execute("ALTER TABLE generations DROP COLUMN user_rating")
    con.execute("ALTER TABLE generations RENAME COLUMN user_rating_v16 TO user_rating")

@register_migration(14)
def migration_v14_to_v15(con: sqlite3.Connection) -> None:
    """The decimal user score becomes the listener's 0-10 rating, written into MP3s as an
    ID3 POPM frame (user_rating.py). Scores keep their one decimal; the old column goes."""
    con.execute(
        "ALTER TABLE generations ADD COLUMN user_rating REAL "
        "CHECK(user_rating IS NULL OR user_rating BETWEEN 0 AND 10)"
    )
    con.execute(
        "UPDATE generations SET user_rating = round(user_score, 1) "
        "WHERE user_score IS NOT NULL"
    )
    con.execute("ALTER TABLE generations DROP COLUMN user_score")

@register_migration(13)
def migration_v13_to_v14(con: sqlite3.Connection) -> None:
    """Add the rename commit marker table and backfill every generation title."""
    con.execute(
        "CREATE TABLE output_rename_commits ("
        "journal_id TEXT PRIMARY KEY, committed_at REAL NOT NULL)"
    )
    cur = con.execute(GENERATION_ROWS_SQL)
    names = [d[0] for d in cur.description]
    for values in cur.fetchall():
        row = dict(zip(names, values))
        title = row.get("title")
        if isinstance(title, str) and title.strip():
            continue
        con.execute(
            "UPDATE generations SET title=? WHERE id=?",
            (resolve_generation_title(row), row["id"]),
        )

@register_migration(12)
def migration_v12_to_v13(con: sqlite3.Connection) -> None:
    """Store each recording's measured audio length separately from its requested duration."""
    con.execute(
        "ALTER TABLE generations ADD COLUMN audio_duration REAL "
        "CHECK(audio_duration IS NULL OR audio_duration > 0)"
    )
    rows = con.execute("SELECT id, output_file, analysis FROM generations").fetchall()
    for generation_id, output_file, analysis in rows:
        con.execute(
            "UPDATE generations SET audio_duration=? WHERE id=?",
            (measure_audio_seconds(output_file, analysis), generation_id),
        )

@register_migration(11)
def migration_v11_to_v12(con: sqlite3.Connection) -> None:
    """Persist song titles and reserve numbered audio takes without filename timestamps."""
    con.execute("ALTER TABLE generations ADD COLUMN title TEXT")
    con.execute(
        "ALTER TABLE generations ADD COLUMN take_number INTEGER "
        "CHECK(take_number IS NULL OR take_number > 0)"
    )
    con.execute(
        "CREATE TABLE output_take_counters ("
        "title_key TEXT PRIMARY KEY, "
        "last_take INTEGER NOT NULL CHECK(last_take >= 0))"
    )

@register_migration(10)
def migration_v10_to_v11(con: sqlite3.Connection) -> None:
    """Persist optional decimal user scores independently of SongBench and legacy ratings."""
    con.execute(
        "ALTER TABLE generations ADD COLUMN user_score REAL "
        "CHECK(user_score IS NULL OR user_score BETWEEN 0.1 AND 9.9)"
    )

@register_migration(9)
def migration_v9_to_v10(con: sqlite3.Connection) -> None:
    """Persist full-track analysis JSON + reconciliation timestamp on generations."""
    con.executescript("""
        ALTER TABLE generations ADD COLUMN analysis TEXT;
        ALTER TABLE generations ADD COLUMN analyzed_at REAL;
    """)

@register_migration(8)
def migration_v8_to_v9(con: sqlite3.Connection) -> None:
    """Track Songwriter source identity and metadata-only completion delivery."""
    con.executescript("""
        ALTER TABLE generations ADD COLUMN songwriter_id TEXT;
        ALTER TABLE generations ADD COLUMN songwriter_revision INTEGER;
        ALTER TABLE generations ADD COLUMN songwriter_generation_uuid TEXT;
        ALTER TABLE generations ADD COLUMN songwriter_remote_generation_id TEXT;
        ALTER TABLE generations ADD COLUMN songwriter_report_status TEXT
            CHECK(songwriter_report_status IN ('pending','completed','failed'));
        ALTER TABLE generations ADD COLUMN songwriter_report_error TEXT;
        CREATE INDEX idx_generations_songwriter_report
            ON generations(songwriter_report_status, created_at);
    """)

@register_migration(7)
def migration_v7_to_v8(con: sqlite3.Connection) -> None:
    """Persist retryable SongBench evaluation state for completed generations."""
    con.executescript("""
        CREATE TABLE songbench_evaluations (
            generation_id INTEGER PRIMARY KEY REFERENCES generations(id) ON DELETE CASCADE,
            status TEXT NOT NULL CHECK(status IN ('installing','evaluating','completed','failed')),
            melody REAL,
            arrangement REAL,
            musicality REAL,
            vocal REAL,
            instrumental REAL,
            mixing REAL,
            structure REAL,
            overall REAL,
            device TEXT,
            evaluator_version TEXT NOT NULL DEFAULT 'songbench-mlx-bf16-v1',
            elapsed_sec REAL NOT NULL DEFAULT 0.0,
            error TEXT,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        );
        CREATE INDEX idx_songbench_status ON songbench_evaluations(status);
    """)

@register_migration(6)
def migration_v6_to_v7(con: sqlite3.Connection) -> None:
    """
    Rebuild prompts_fts as a populated standalone FTS5 keyword index (the prior
    content='' table stored no columns and could not return titles), add sync
    triggers so user edits stay searchable, and add the ETA calibration index.
    """
    build_fts_index(con)
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_gen_model_created "
        "ON generations(model_id, created_at DESC)"
    )
@register_migration(5)
def migration_v5_to_v6(con: sqlite3.Connection) -> None:
    """
    Sanitize prompt titles:
    Eliminate boilerplate '— XX BPM' and truncated sentence titles across 4,471 prompts,
    transforming them into clean, platinum music production titles with unique numbering.
    """
    def make_platinum_title(pid, old_title, genre, subgenre, flat, prim):
        clean = re.sub(r"\s*[—–-]\s*\d+\s*BPM.*$", "", old_title, flags=re.IGNORECASE).strip()
        clean = re.sub(r"\s*\(\d+\s*BPM\).*$", "", clean, flags=re.IGNORECASE).strip()
        clean = re.sub(r"\s*,\s*tempo\s+\d+\s*BPM.*$", "", clean, flags=re.IGNORECASE).strip()

        if not any(c in old_title for c in ["—", "–"]) and "BPM" not in old_title and not old_title.lower().startswith(("raw ", "dusty ", "confident ", "soulful ", "gritty ", "bold ", "hard-hitting ", "authentic ", "nostalgic ", "ambient ", "peaceful ", "serene ", "energetic ", "uplifting ", "driving ")):
            return clean

        dangling_markers = [
            "centers on", "built around", "featuring", "this beat", "loop with", "beat with",
            "instrumental featuring", "track featuring", "layer in", "anchors the"
        ]
        is_desc = any(m in clean.lower() for m in dangling_markers) or len(clean.split()) > 7 or any(clean.lower().endswith(" " + w) for w in ["a", "an", "the", "on", "in", "with", "around", "of"])

        if is_desc:
            inst_match = re.search(r"\b(rhodes|piano|acoustic guitar|electric guitar|guitar|bassline|808|synth|synthesizer|flute|horn|saxophone|strings|string swell|vinyl|drum break|koto|guzheng|pad|snare|hi-hat|percussion|electric piano|cello|violin|bells|organ|chime|harp)\b", (clean + " " + (flat or "") + " " + (prim or "")).lower())
            instrument = inst_match.group(1).title() if inst_match else ""

            mood_match = re.search(r"\b(gritty|soulful|dusty|confident|nostalgic|hard-hitting|authentic|raw|bold|warm|mellow|deep|chill|hypnotic|heavy|dark|ethereal|peaceful|soothing|relaxing|serene|tranquil|ambient|minimal|cinematic|punchy|upbeat|dreamy|floating|mystical|lush|golden|vintage|smooth|crisp|uplifting|energetic|driving)\b", (clean + " " + (flat or "")).lower())
            mood = mood_match.group(1).title() if mood_match else ""

            subg = (subgenre or genre or "Beat").strip().title()

            if mood and instrument:
                return f"{mood} {instrument} {subg}"
            elif instrument:
                return f"{subg} / {instrument} Groove"
            elif mood:
                return f"{mood} {subg} Session"
            else:
                return f"{subg} Preset"
        else:
            return clean.title()

    rows = con.execute("""
        SELECT p.id, p.title, p.genre, p.subgenre, 
               (SELECT content FROM prompt_segments WHERE prompt_id = p.id AND section = 'raw' AND field = 'flat') as flat,
               (SELECT content FROM prompt_segments WHERE prompt_id = p.id AND section = 'arrangement' AND field = 'primary_layer') as prim
        FROM prompts p
    """).fetchall()

    new_titles = {}
    seen_counts = {}

    for r in rows:
        pid, old_t, g, sg, flat, prim = r
        clean_t = make_platinum_title(pid, old_t, g, sg, flat, prim)
        seen_counts[clean_t] = seen_counts.get(clean_t, 0) + 1
        new_titles[pid] = (clean_t, seen_counts[clean_t])

    for pid, (t, count) in new_titles.items():
        final_t = f"{t} #{count}" if seen_counts[t] > 1 else t
        con.execute("UPDATE prompts SET title = ? WHERE id = ?", (final_t, pid))

@register_migration(4)
def migration_v4_to_v5(con: sqlite3.Connection) -> None:
    """
    FR-012: Preset library curation & defect elimination:
    1. Fix grammar bug in secondary layer segments (2,843 segments):
       "X layer in to fill out..." -> "X layers in to fill out..." (or "X layers in to flesh out...")
    2. Fix embellishments duplication of flat (4,979 segments):
       Transform embellishments from repeating flat prompt into specific spatial/textural production directions.
    3. Fix 2-row instrument_lifecycle misattribution.
    """
    # 1. Grammar bug: singular vs plural
    # If single item (no commas), use "layers in to fill out the harmonic and textural space."
    # If plural items (has commas), keep "layer in to fill out the harmonic and textural space."
    con.execute("""
        UPDATE prompt_segments
        SET content = replace(content, ' layer in to fill out the harmonic and textural space.', ' layers in to fill out the harmonic and textural space.')
        WHERE field = 'secondary_layer'
          AND content LIKE '% layer in to fill out the harmonic and textural space.%'
          AND content NOT LIKE '%,% layer in to fill out%'
    """)

    # Remaining that had commas or were missed: make natural
    con.execute("""
        UPDATE prompt_segments
        SET content = replace(content, ' layer in to fill out the harmonic and textural space.', ' blend in to support the harmonic and textural space.')
        WHERE field = 'secondary_layer'
          AND content LIKE '% layer in to fill out the harmonic and textural space.%'
    """)

    # 2. Fix embellishments duplicating flat prompt
    # In 4,979 adapted prompts, embellishments was populated with flat text verbatim.
    # Replace with concise production/spatial direction extracted from genre and sonic profile.
    con.execute("""
        UPDATE prompt_segments
        SET content = 'Subtle textural layers, spatial delays, and harmonic saturation tailored for depth and dynamic headroom.'
        WHERE field = 'embellishments'
          AND EXISTS (
              SELECT 1 FROM prompt_segments s2
              WHERE s2.prompt_id = prompt_segments.prompt_id
                AND s2.field = 'flat'
                AND s2.content = prompt_segments.content
          )
    """)

@register_migration(3)
def migration_v3_to_v4(con: sqlite3.Connection) -> None:
    """
    FR-006: Lyrics Library table and prompt_lyrics join table.
    Populates initial curated lyric sets and scaffolds for vocal templates.
    """
    con.execute("""
        CREATE TABLE IF NOT EXISTS lyrics (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            title          TEXT NOT NULL,
            structure      TEXT NOT NULL DEFAULT '',
            body           TEXT NOT NULL DEFAULT '',
            language       TEXT NOT NULL DEFAULT 'english',
            genre_affinity TEXT NOT NULL DEFAULT '',
            is_user        INTEGER NOT NULL DEFAULT 0,
            created_at     REAL NOT NULL,
            updated_at     REAL NOT NULL
        )
    """)

    con.execute("""
        CREATE TABLE IF NOT EXISTS prompt_lyrics (
            prompt_id INTEGER NOT NULL REFERENCES prompts(id) ON DELETE CASCADE,
            lyric_id  INTEGER NOT NULL REFERENCES lyrics(id)  ON DELETE CASCADE,
            PRIMARY KEY (prompt_id, lyric_id)
        )
    """)

    # Curated lyric sets with TitleCase tags (FR-006)
    now = time.time()
    curated_lyrics = [
        (
            "Midnight Run",
            "[Verse 1] -> [Chorus] -> [Verse 2] -> [Chorus] -> [Outro]",
            "[Verse 1]\nWhite coat glowing under Perth streetlights\nSliding through Northbridge late in the night\nDouble coat thick, ice in the veins\nCrowd goes wild when I drop the reins\n\n[Chorus]\nSnowBear in the trap, king of the west\nFluff so pure, 808s in my chest\nSnowBear shining, you cannot take the crown\n\n[Verse 2]\nGold chains clinking on the diamond fur\nSubwoofer bumping till the headlights blur\nStacking up treats like paper in a vault\nIf the beat too cold, that's nobody's fault\n\n[Chorus]\nSnowBear in the trap, king of the west\nFluff so pure, 808s in my chest\nSnowBear shining, you cannot take the crown\n\n[Outro]\n[Fade Out]\nSnowBear running the town",
            "english",
            "hip-hop, trap"
        ),
        (
            "Ember and Ash",
            "[Verse 1] -> [Pre-Chorus] -> [Chorus] -> [Verse 2] -> [Chorus] -> [Bridge] -> [Chorus] -> [Outro]",
            "[Verse 1]\nShadows stretch across the floor\nFootsteps fading out the door\nA single candle burns so slow\nGuarding secrets we both know\n\n[Pre-Chorus]\nThe clock is ticking off the wall\nWaiting for the rain to fall\n\n[Chorus]\nFrom the ember to the ash\nIn the flicker of a flash\nWe built a kingdom out of stone\nAnd found our way back home alone\n\n[Verse 2]\nMorning whispers in the pines\nTracing out the older lines\nWhat was broken learns to mend\nEvery beginning has an end\n\n[Bridge]\nHigh above the stormy tide\nNowhere left for fear to hide\n\n[Chorus]\nFrom the ember to the ash\nIn the flicker of a flash\nWe built a kingdom out of stone\nAnd found our way back home alone\n\n[Outro]\nJust ember and ash\nFading to grey",
            "english",
            "pop, indie folk, acoustic"
        ),
        (
            "Neon Skyline",
            "[Intro] -> [Verse 1] -> [Build] -> [Chorus] -> [Verse 2] -> [Chorus] -> [Outro]",
            "[Intro]\n[Synths rise]\n\n[Verse 1]\nDigital rain on the glass today\nWatching the city fade away\nPulses of light in the midnight air\nLooking for something that isn't there\n\n[Chorus]\nUnder the neon skyline glow\nMoving with currents down below\nElectric heart that never sleeps\nPromises that the city keeps\n\n[Verse 2]\nFiber optic veins through the boulevard\nSearching for answers when times get hard\nEchoes repeating across the grid\nRemembering what the darkness hid\n\n[Chorus]\nUnder the neon skyline glow\nMoving with currents down below\nElectric heart that never sleeps\nPromises that the city keeps\n\n[Outro]\n[Fade Out]\nLost in the neon skyline",
            "english",
            "electronic, edm, synthwave"
        ),
        (
            "Standard Verse-Chorus Pop Scaffold",
            "[Verse 1] (4 lines, sets scene) -> [Pre-Chorus] (2 lines, builds tension) -> [Chorus] (4 lines, melodic hook) -> [Verse 2] (4 lines, progresses narrative) -> [Chorus] -> [Bridge] (4 lines, emotional shift) -> [Chorus] -> [Outro] (2-4 lines, fading resolution)",
            "",
            "english",
            "pop, rock, indie"
        ),
        (
            "Standard 16-Bar Hip-Hop Scaffold",
            "[Intro] (4 bars) -> [Verse 1] (16 bars, fast cadence) -> [Hook] (8 bars, heavy bass) -> [Verse 2] (16 bars, punchlines) -> [Hook] -> [Outro] (8 bars, spoken tag)",
            "",
            "english",
            "hip-hop, trap, rap"
        ),
        (
            "Acoustic Storytelling Scaffold",
            "[Verse 1] -> [Verse 2] -> [Chorus] -> [Verse 3] -> [Chorus] -> [Bridge] -> [Outro]",
            "",
            "english",
            "folk, singer-songwriter, country"
        )
    ]

    for title, struct_desc, body, lang, affinity in curated_lyrics:
        cur = con.execute("""
            INSERT INTO lyrics (title, structure, body, language, genre_affinity, is_user, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, 0, ?, ?)
        """, (title, struct_desc, body, lang, affinity, now, now))
        lid = cur.lastrowid

        # Link to matching prompts by genre
        genre_kw = affinity.split(",")[0].strip()
        matching_prompts = con.execute("SELECT id FROM prompts WHERE vocal != 'instrumental' AND (lower(genre) LIKE ? OR lower(subgenre) LIKE ?) LIMIT 5", (f"%{genre_kw}%", f"%{genre_kw}%")).fetchall()
        for p in matching_prompts:
            con.execute("INSERT OR IGNORE INTO prompt_lyrics (prompt_id, lyric_id) VALUES (?, ?)", (p["id"], lid))

@register_migration(2)
def migration_v2_to_v3(con: sqlite3.Connection) -> None:
    """
    FR-005: Two-tier keyword vocabulary + scenario tags.
    1. Reclassify modifier terms (ballad, emotional, epic, modern, dark, cinematic, etc.)
    2. Extract scenario tags from global_metadata/application_scenarios into keywords and prompt_keywords.
    """
    # 1. Reclassify specific modifiers
    modifiers = [
        "ballad", "emotional", "epic", "modern", "dark", "cinematic",
        "atmospheric", "chill", "upbeat", "energetic", "mellow", "intense",
        "somber", "euphoric", "dramatic", "hypnotic", "vintage", "futuristic"
    ]
    for mod in modifiers:
        con.execute("UPDATE keywords SET kind = 'modifier' WHERE lower(term) = ?", (mod.lower(),))

    # 2. Controlled vocabulary of scenarios
    scenarios = [
        "study", "sleep", "focus", "workout", "driving", "party", "romance",
        "mourning", "documentary", "gaming", "meditation", "cafe", "rainy day",
        "night city", "relaxation", "club", "running", "chase", "travel", "nature",
        "nostalgia", "celebration", "cinema", "sci-fi", "horror", "fantasy"
    ]

    # Scan application_scenarios
    rows = con.execute("SELECT prompt_id, content FROM prompt_segments WHERE section = 'global_metadata' AND field = 'application_scenarios'").fetchall()

    scenario_prompt_links: list[tuple[int, str]] = []
    scenario_counts: dict[str, int] = {s: 0 for s in scenarios}

    for pid, content in rows:
        low = content.lower()
        for s in scenarios:
            if re.search(r"\b" + re.escape(s) + r"\b", low):
                scenario_prompt_links.append((pid, s))
                scenario_counts[s] += 1

    # Insert new scenario keywords and links
    for s, cnt in scenario_counts.items():
        if cnt > 0:
            con.execute("""
                INSERT INTO keywords (term, kind, uses)
                VALUES (?, 'scenario', ?)
                ON CONFLICT(term) DO UPDATE SET kind = 'scenario', uses = uses + ?
            """, (s, cnt, cnt))

    # Fetch keyword IDs for scenario terms
    kw_map = {row[0]: row[1] for row in con.execute("SELECT term, id FROM keywords WHERE kind = 'scenario'").fetchall()}

    for pid, s in scenario_prompt_links:
        if s in kw_map:
            kid = kw_map[s]
            con.execute("INSERT OR IGNORE INTO prompt_keywords (prompt_id, keyword_id) VALUES (?, ?)", (pid, kid))

@register_migration(1)
def migration_v1_to_v2(con: sqlite3.Connection) -> None:
    """
    FR-004: Add musical metadata columns to prompts table:
    - time_signature TEXT DEFAULT '4/4'
    - vocal_register TEXT DEFAULT NULL
    - mood_arc TEXT DEFAULT NULL
    - core_palette TEXT DEFAULT NULL
    - language TEXT DEFAULT 'english'
    Extracts values from segment prose.
    """
    # 1. Add columns
    existing_cols = {row[1] for row in con.execute("PRAGMA table_info(prompts)").fetchall()}
    if "time_signature" not in existing_cols:
        con.execute("ALTER TABLE prompts ADD COLUMN time_signature TEXT DEFAULT '4/4'")
    if "vocal_register" not in existing_cols:
        con.execute("ALTER TABLE prompts ADD COLUMN vocal_register TEXT DEFAULT NULL")
    if "mood_arc" not in existing_cols:
        con.execute("ALTER TABLE prompts ADD COLUMN mood_arc TEXT DEFAULT NULL")
    if "core_palette" not in existing_cols:
        con.execute("ALTER TABLE prompts ADD COLUMN core_palette TEXT DEFAULT NULL")
    if "language" not in existing_cols:
        con.execute("ALTER TABLE prompts ADD COLUMN language TEXT DEFAULT 'english'")

    # 2. Extract time_signature
    # Find 3/4, 6/8, 12/8, 5/4, 7/8, waltz
    time_sig_regex = re.compile(r"\b(3/4|6/8|12/8|5/4|7/8)\b|(\bwaltz\b)", re.IGNORECASE)
    segments = con.execute("SELECT prompt_id, content FROM prompt_segments WHERE content LIKE '%3/4%' OR content LIKE '%6/8%' OR content LIKE '%12/8%' OR content LIKE '%5/4%' OR content LIKE '%7/8%' OR content LIKE '%waltz%'").fetchall()
    for pid, content in segments:
        m = time_sig_regex.search(content)
        if m:
            sig = m.group(1) or ("3/4" if m.group(2) else None)
            if sig:
                con.execute("UPDATE prompts SET time_signature = ? WHERE id = ?", (sig, pid))

    # 3. Extract vocal_register from vocal_details/vocal_gender_timbre
    register_order = [
        ("mezzo-soprano", re.compile(r"\bmezzo-soprano\b", re.I)),
        ("soprano", re.compile(r"\bsoprano\b", re.I)),
        ("alto", re.compile(r"\balto\b", re.I)),
        ("tenor", re.compile(r"\btenor\b", re.I)),
        ("baritone", re.compile(r"\bbaritone\b", re.I)),
        ("bass", re.compile(r"\bbass\b", re.I)),
        ("choir", re.compile(r"\bchoir\b", re.I)),
    ]
    vocal_segs = con.execute("SELECT prompt_id, content FROM prompt_segments WHERE section = 'vocal_details' AND field = 'vocal_gender_timbre'").fetchall()
    for pid, content in vocal_segs:
        matched_reg = None
        for reg_name, reg_re in register_order:
            if reg_re.search(content):
                matched_reg = reg_name
                break
        if matched_reg:
            con.execute("UPDATE prompts SET vocal_register = ? WHERE id = ?", (matched_reg, pid))

    # Update instrumental tracks to have vocal_register = 'none' and language = 'instrumental'
    con.execute("UPDATE prompts SET vocal_register = 'none', language = 'instrumental' WHERE vocal = 'instrumental' OR lower(genre) = 'instrumental'")

    # 4. Extract language for East-Asian genres
    asian_prompts = con.execute("""
        SELECT id, genre, subgenre FROM prompts
        WHERE lower(genre) IN ('mandopop', 'c-pop', 'cantopop', 'chinese traditional')
           OR lower(subgenre) LIKE '%chinese%'
           OR lower(subgenre) LIKE '%mandarin%'
           OR lower(subgenre) LIKE '%cantonese%'
    """).fetchall()
    for r in asian_prompts:
        genre_str = (r["genre"] + " " + r["subgenre"]).lower()
        lang = "cantonese" if "canton" in genre_str else "mandarin"
        con.execute("UPDATE prompts SET language = ? WHERE id = ? AND language != 'instrumental'", (lang, r["id"]))

    # 5. Extract core_palette from arrangement/primary_layer
    palettes = con.execute("SELECT prompt_id, content FROM prompt_segments WHERE section = 'arrangement' AND field = 'primary_layer'").fetchall()
    for pid, content in palettes:
        first_sent = content.strip().split(".")[0].strip()
        if first_sent and len(first_sent) < 120:
            con.execute("UPDATE prompts SET core_palette = ? WHERE id = ?", (first_sent, pid))

    # 6. Extract mood_arc from global_metadata/emotional_progression (excluding boilerplate)
    arcs = con.execute("SELECT prompt_id, content FROM prompt_segments WHERE section = 'global_metadata' AND field = 'emotional_progression'").fetchall()
    for pid, content in arcs:
        if "sustains a" not in content.lower() and "sustains an" not in content.lower():
            first_clause = content.strip().split(".")[0].strip()
            if first_clause and len(first_clause) < 140:
                con.execute("UPDATE prompts SET mood_arc = ? WHERE id = ?", (first_clause, pid))

def backup_database(db_path: Path, version: int) -> Path:
    """Create a timestamped backup before any migration. Keep most recent 5."""
    backups_dir = db_path.parent / "backups"
    backups_dir.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    backup_file = backups_dir / f"studio-v{version}-{ts}.db"
    with contextlib.closing(sqlite3.connect(str(db_path), timeout=10.0)) as source:
        with contextlib.closing(sqlite3.connect(str(backup_file), timeout=10.0)) as destination:
            source.backup(destination)
    size_mb = backup_file.stat().st_size / (1024 * 1024)
    emit("log", component="db", level="info", message="Database backed up before migration", detail=f"path={backup_file.name} size_mb={size_mb:.2f}")

    # Prune old backups to keep most recent 5
    existing = sorted(backups_dir.glob("studio-v*.db"), key=lambda p: p.stat().st_mtime)
    if len(existing) > 5:
        for old in existing[:-5]:
            try:
                old.unlink()
                emit("log", component="db", level="debug", message=f"Pruned old database backup: {old.name}")
            except Exception:
                pass

    return backup_file

def get_schema_version(con: sqlite3.Connection) -> int:
    """Read PRAGMA user_version."""
    row = con.execute("PRAGMA user_version").fetchone()
    return int(row[0]) if row else 0

def apply_migrations(con: sqlite3.Connection, db_path: Path | None = None, target_version: int = CURRENT_SCHEMA_VERSION) -> int:
    """Apply all pending migrations sequentially from user_version to target_version.

    With a db_path, an exclusive file lock serializes migrations across processes.
    """
    if db_path is None:
        return _apply_migrations_unlocked(con, None, target_version)
    with open(f"{db_path}.migrate.lock", "a") as lock_file:
        locked = False
        try:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            locked = True
        except OSError as err:
            emit("log", component="db", level="warning", message="Migration lock unavailable; continuing without it", detail=str(err))
        try:
            return _apply_migrations_unlocked(con, db_path, target_version)
        finally:
            if locked:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

def _apply_migrations_unlocked(con: sqlite3.Connection, db_path: Path | None, target_version: int) -> int:
    cur_ver = get_schema_version(con)
    emit("log", component="db", level="info", message="Checking schema version", detail=f"current={cur_ver} target={target_version}")

    if cur_ver >= target_version:
        return cur_ver

    # Backup before any migration if db_path is provided and exists
    if db_path and Path(db_path).exists() and Path(db_path).stat().st_size > 0:
        backup_database(Path(db_path), cur_ver)

    steps = 0
    while cur_ver < target_version:
        steps += 1
        if steps > 50:
            raise RuntimeError(f"Excessive migration steps (>50) — possible circular dependency at version {cur_ver}")

        if cur_ver not in MIGRATIONS:
            raise RuntimeError(f"No migration registered from version {cur_ver} to {cur_ver + 1}")

        migration_fn = MIGRATIONS[cur_ver]
        next_ver = cur_ver + 1
        emit("log", component="db", level="info", message=f"Applying migration v{cur_ver} -> v{next_ver}")

        try:
            con.execute("BEGIN TRANSACTION")
            migration_fn(con)
            con.execute(f"PRAGMA user_version = {next_ver}")
            con.commit()
            emit("log", component="db", level="info", message=f"Completed migration step to v{next_ver}")
            cur_ver = next_ver
        except Exception as err:
            con.rollback()
            emit("error", component="db", level="error", message=f"Migration v{cur_ver} -> v{next_ver} failed: {err}")
            raise

    emit("log", component="db", level="info", message=f"Schema successfully upgraded to version {cur_ver}")
    return cur_ver

# ===========================================================================
# Prompt Token Safety & Tokenizer (FR-007)
# ===========================================================================

MINIMAX_MAX_PROMPT_TOKENS = 5000   # Hard reject ceiling
DEFAULT_PROMPT_TOKEN_BUDGET = 4500 # Working safety budget
CHARS_PER_TOKEN = 3.5              # Calibrated constant
FIXED_OVERHEAD_TOKENS = 24         # Prompt framing tags

_CACHED_TOKENIZER = None
_CACHED_TOKENIZER_PATH = None

def get_minimax_tokenizer(model_path: Path | str | None = None):
    global _CACHED_TOKENIZER, _CACHED_TOKENIZER_PATH
    if _CACHED_TOKENIZER is not None:
        return _CACHED_TOKENIZER

    cand_paths = []
    if model_path:
        mp = Path(model_path)
        cand_paths.append(mp / "tokenizer" / "tokenizer.json")
        cand_paths.append(mp / "tokenizer.json")

    # Search in default models dir and fallback locations
    for root in [MODELS_DIR]:
        for sub in ["MiniMax-Music3-mxfp8", "MiniMax-Music3-8bit", "MiniMax-Music3-4bit", "MiniMax-Music3-bf16"]:
            cand_paths.append(root / sub / "tokenizer" / "tokenizer.json")
            cand_paths.append(root / "mlx-community" / sub / "tokenizer" / "tokenizer.json")

    for cp in cand_paths:
        if cp.exists():
            try:
                from tokenizers import Tokenizer
                _CACHED_TOKENIZER = Tokenizer.from_file(str(cp))
                _CACHED_TOKENIZER_PATH = str(cp)
                return _CACHED_TOKENIZER
            except Exception:
                pass

    return None

def count_prompt_tokens(caption: str, lyrics: str, model_path: Path | str | None = None) -> tuple[int, str]:
    """Return (token_count, method_name: 'exact' or 'estimate')."""
    tok = get_minimax_tokenizer(model_path)
    if tok is not None:
        try:
            clean_cap = caption.strip()
            norm_lyr = lyrics.strip()
            assembled = f"<|im_start|><|caption_start|>{clean_cap}<|caption_end|><|lyrics_start|>{norm_lyr}<|lyrics_end|><|im_end|><|audio_start|>"
            enc = tok.encode(assembled)
            return len(enc.ids), "exact"
        except Exception:
            pass

    # Fallback estimate
    est = math.ceil(len(caption + lyrics) / CHARS_PER_TOKEN) + FIXED_OVERHEAD_TOKENS
    return est, "estimate"

def trim_prompt_for_budget(caption: str, lyrics: str, budget: int = DEFAULT_PROMPT_TOKEN_BUDGET, model_path: Path | str | None = None) -> tuple[str, str, int, int, str]:
    """Trim prompt to fit budget. Returns (caption, trimmed_lyrics, final_tokens, dropped_lines_count, method)."""
    initial_tokens, method = count_prompt_tokens(caption, lyrics, model_path)
    if initial_tokens <= budget:
        return caption, lyrics, initial_tokens, 0, method

    lines = lyrics.splitlines()
    dropped = 0

    while lines and count_prompt_tokens(caption, "\n".join(lines), model_path)[0] > budget:
        lines.pop()
        dropped += 1
        while lines and (not lines[-1].strip() or (lines[-1].strip().startswith("[") and lines[-1].strip().endswith("]"))):
            lines.pop()
            dropped += 1

    trimmed_lyrics = "\n".join(lines)
    final_tokens, method = count_prompt_tokens(caption, trimmed_lyrics, model_path)
    return caption, trimmed_lyrics, final_tokens, dropped, method

# ===========================================================================
# Engine manifests
# A model is one entry in some manifest's engine.variants. Its family is that
# manifest's engine.family. Nothing here branches on a family name.
# ===========================================================================

def engine_manifests() -> dict[str, dict]:
    """Bundled engine manifests, keyed by the model family each one serves."""
    return bundled_engines(ENGINE_BUNDLE_DIR)


def engine_for(model_id: str) -> tuple[str, dict, dict] | None:
    """(family, manifest, variant) for a model id.

    Matches a variant id exactly. Otherwise the part before ':' is the family
    when a bundled manifest serves it, and the variant is empty.
    """
    ref = model_id or ""
    manifests = engine_manifests()
    for family, manifest in manifests.items():
        engine = manifest.get("engine") if isinstance(manifest.get("engine"), dict) else {}
        for variant in engine.get("variants") or []:
            if isinstance(variant, dict) and variant.get("id") == ref:
                return family, manifest, variant
    family = ref.split(":", 1)[0]
    manifest = manifests.get(family)
    if manifest is None:
        return None
    return family, manifest, {}


def _engine_block(manifest: dict) -> dict:
    engine = manifest.get("engine")
    return engine if isinstance(engine, dict) else {}


def engine_controls(manifest: dict) -> dict[str, dict]:
    """Controls the manifest declares, keyed by name."""
    found: dict[str, dict] = {}
    for control in _engine_block(manifest).get("controls") or []:
        if isinstance(control, dict) and control.get("name"):
            found[str(control["name"])] = control
    return found


def control_default(manifest: dict, name: str):
    """The `default` preset's value for a control, else the control's own default."""
    preset = (_engine_block(manifest).get("presets") or {}).get("default") or {}
    if isinstance(preset, dict) and name in preset:
        return preset[name]
    return (engine_controls(manifest).get(name) or {}).get("default")


def chosen_control(manifest: dict, name: str, given):
    """The caller's value, or the manifest default when the caller left it unset."""
    if given is not None:
        return given
    return control_default(manifest, name)


def default_model_id() -> str:
    """First recommended variant of the lowest-order bundled engine."""
    ranked: list[tuple[int, str, dict]] = []
    for manifest in engine_manifests().values():
        engine = _engine_block(manifest)
        if engine.get("family"):
            ranked.append((int(engine.get("order") or 0), str(engine["family"]), engine))
    for _, _, engine in sorted(ranked, key=lambda item: (item[0], item[1])):
        variants = [v for v in (engine.get("variants") or []) if isinstance(v, dict) and v.get("id")]
        picked = next((v for v in variants if v.get("recommended")), None)
        if picked is None and variants:
            picked = variants[0]
        if picked:
            return str(picked["id"])
    raise RuntimeError("This build ships no music engine")


def model_capabilities(manifest: dict) -> dict:
    """Prompt style, length limit and declared supports, stored on each model row."""
    engine = _engine_block(manifest)
    supports = engine.get("supports") if isinstance(engine.get("supports"), dict) else {}
    return {
        "prompt_format": engine.get("prompt_format") or "structured",
        "max_duration_sec": engine.get("max_duration_sec"),
        "supports": supports,
    }


def estimate_seconds(model_id: str, duration: float) -> float:
    """Seconds the manifest estimates for a song of this length.

    An engine that sets its own length (`supports.duration` false) uses
    `estimate.typical_audio_sec`, else `max_duration_sec`.
    """
    found = engine_for(model_id)
    if found is None:
        raise ValueError(f"This build has no music engine for '{model_id}'")
    engine = _engine_block(found[1])
    estimate = engine.get("estimate") if isinstance(engine.get("estimate"), dict) else {}
    rate = float(estimate.get("seconds_per_audio_second") or 0)
    supports = engine.get("supports") if isinstance(engine.get("supports"), dict) else {}
    if supports.get("duration") is False:
        length = estimate.get("typical_audio_sec", engine.get("max_duration_sec"))
        if length is None:
            length = duration
    else:
        length = duration
    return round(rate * float(length), 1)
# ===========================================================================
# Segment Vocabulary & Field Mapping
# ===========================================================================

SECTIONS = ("global_metadata", "vocal_details", "arrangement", "lyrics", "raw")

FIELDS: dict[str, tuple[str, ...]] = {
    "global_metadata": (
        "basic_attributes", "emotional_progression",
        "application_scenarios", "sonics_production",
    ),
    "vocal_details": (
        "vocal_gender_timbre", "vocal_style",
        "harmony_backing", "vocal_fx",
    ),
    "arrangement": (
        "instrument_lifecycle", "primary_layer",
        "secondary_layer", "groove_foundation", "embellishments",
    ),
    "lyrics": ("body",),
    "raw": ("flat", "key_elements", "variations"),
}

SECTION_HEADERS: dict[str, str] = {
    "global metadata": "global_metadata",
    "vocal details": "vocal_details",
    "arrangement": "arrangement",
    "lyrics": "lyrics",
}

CAPTION_LABEL_MAP: dict[str, tuple[str, str]] = {
    "basic attributes": ("global_metadata", "basic_attributes"),
    "global emotional progression": ("global_metadata", "emotional_progression"),
    "application scenarios & imagery": ("global_metadata", "application_scenarios"),
    "sonics & production profile": ("global_metadata", "sonics_production"),
    "vocal gender & timbre": ("vocal_details", "vocal_gender_timbre"),
    "vocal style": ("vocal_details", "vocal_style"),
    "harmony/backing vocals": ("vocal_details", "harmony_backing"),
    "vocal fx": ("vocal_details", "vocal_fx"),
    "instrument lifecycle description (primary/secondary layering)": (
        "arrangement", "instrument_lifecycle"
    ),
    "primary": ("arrangement", "primary_layer"),
    "secondary": ("arrangement", "secondary_layer"),
    "groove & foundation progression": ("arrangement", "groove_foundation"),
    "embellishments, textures & spatial fx": ("arrangement", "embellishments"),
}

FIELD_CAPTION_LABEL: dict[tuple[str, str], str] = {
    ("global_metadata", "basic_attributes"): "Basic Attributes",
    ("global_metadata", "emotional_progression"): "Global Emotional Progression",
    ("global_metadata", "application_scenarios"): "Application Scenarios & Imagery",
    ("global_metadata", "sonics_production"): "Sonics & Production Profile",
    ("vocal_details", "vocal_gender_timbre"): "Vocal Gender & Timbre",
    ("vocal_details", "vocal_style"): "Vocal Style",
    ("vocal_details", "harmony_backing"): "Harmony/Backing Vocals",
    ("vocal_details", "vocal_fx"): "Vocal FX",
    ("arrangement", "instrument_lifecycle"): "Instrument Lifecycle Description (Primary/Secondary Layering)",
    ("arrangement", "primary_layer"): "Primary",
    ("arrangement", "secondary_layer"): "Secondary",
    ("arrangement", "groove_foundation"): "Groove & Foundation Progression",
    ("arrangement", "embellishments"): "Embellishments, Textures & Spatial FX",
}

# ===========================================================================
# Database Connection & Schema
# ===========================================================================

def connect(path: Path | str | None = None) -> sqlite3.Connection:
    target = Path(path) if path else DB_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(target), timeout=10.0)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con

def emit(event: str, component: str = "app", level: str = "info", **kw) -> None:
    """Emit one JSON event on stdout for SwiftUI app with component and level."""
    payload = {"event": event, "component": component, "level": level}
    payload.update(kw)
    print(json.dumps(payload), flush=True)

# ===========================================================================
# Model Catalog & Seeding
# ===========================================================================

FALLBACK_MODELS_ROOTS = [
    MODELS_DIR,
    Path.home() / "Library/Application Support/YuE2Mac/Models",
]


def find_weights_path(weights_rel: str) -> Path | None:
    """Search for weights path in standard ~/.MusicStudio/models or fallback locations."""
    clean_rel = weights_rel.removeprefix("models/").lstrip("/")
    targets = [Path(clean_rel), Path(weights_rel)]
    for target_rel in targets:
        p1 = MODELS_DIR / target_rel
        if (p1 / "config.json").exists() or (p1 / "model.safetensors").exists() or (p1 / "conversion.json").exists():
            return p1

        for root in FALLBACK_MODELS_ROOTS:
            cand = root / target_rel
            if (cand / "config.json").exists() or (cand / "model.safetensors").exists() or (cand / "conversion.json").exists():
                return cand
            cand2 = root / target_rel.name
            if (cand2 / "config.json").exists() or (cand2 / "model.safetensors").exists() or (cand2 / "conversion.json").exists():
                return cand2
            cand3 = root / "mlx-community" / target_rel.name
            if (cand3 / "config.json").exists() or (cand3 / "model.safetensors").exists() or (cand3 / "conversion.json").exists():
                return cand3
    return None


def seed_models(con: sqlite3.Connection) -> None:
    """Refresh the model table from every bundled engine's `engine.variants`."""
    now = time.time()
    for manifest in engine_manifests().values():
        engine = _engine_block(manifest)
        family = engine.get("family")
        if not family:
            continue
        license_name = (manifest.get("license") or {}).get("name") or ""
        caps = json.dumps(model_capabilities(manifest))
        order = int(engine.get("order") or 0)
        for index, variant in enumerate(engine.get("variants") or []):
            if not isinstance(variant, dict) or not variant.get("id"):
                continue
            mid = variant["id"]
            rel_path = variant.get("weights_path") or ""
            found_path = find_weights_path(rel_path) if rel_path else None
            available = False
            reason = None
            missing_engine = engine_problem(ENGINES_DIR, ENGINE_BUNDLE_DIR, family)
            required = variant.get("required_file")

            if not found_path:
                reason = f"Weights not found (checked ~/.MusicStudio/models/{rel_path})"
            elif missing_engine:
                reason = missing_engine
            elif required and not (found_path / str(required)).is_file():
                reason = f"{variant.get('name') or mid} weights are not installed ({required})"
            else:
                available = True

            actual_path_str = str(found_path.resolve()) if found_path else rel_path
            con.execute(
                """INSERT INTO models (id, name, family, backend, weights_path,
                                       available, unavailable_reason, license,
                                       capabilities, sort_order, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET
                       name=excluded.name,
                       family=excluded.family,
                       backend=excluded.backend,
                       weights_path=excluded.weights_path,
                       available=excluded.available,
                       unavailable_reason=excluded.unavailable_reason,
                       license=excluded.license,
                       capabilities=excluded.capabilities,
                       sort_order=excluded.sort_order;
                """,
                (mid, variant.get("name") or mid, family, manifest.get("id") or family,
                 actual_path_str, int(available), reason, license_name, caps,
                 order * 100 + index, now)
            )
    con.commit()

# ===========================================================================
# Prompt Formatting & Parsing
# ===========================================================================

def assemble_caption(segments) -> str:
    """Rebuild a structured caption from enabled segments."""
    by_section: dict[str, list[tuple[int, str, str]]] = {}
    for s in segments:
        if not s["enabled"]:
            continue
        sec = s["section"]
        by_section.setdefault(sec, []).append((s["ordinal"], s["field"], s["content"]))

    lines: list[str] = []
    section_order = ("global_metadata", "vocal_details", "arrangement", "lyrics", "raw")
    section_headers = {
        "global_metadata": "Global Metadata",
        "vocal_details": "Vocal Details",
        "arrangement": "Arrangement",
        "lyrics": "Lyrics",
    }

    for sec in section_order:
        entries = by_section.get(sec)
        if not entries:
            continue
        entries.sort(key=lambda x: x[0])
        header = section_headers.get(sec)
        if header:
            if lines:
                lines.append("")
            lines.append(f"{header}:")
        for _, field, content in entries:
            if sec == "raw":
                lines.append(content)
            else:
                lbl = FIELD_CAPTION_LABEL.get((sec, field), field)
                if content:
                    lines.append(f"{lbl}: {content}")
                else:
                    lines.append(f"{lbl}:")

    return "\n".join(lines).strip()

def caption_to_style(caption: str) -> str:
    """Extract a concise style tagline from a structured caption."""
    lines = [ln.strip() for ln in caption.splitlines() if ln.strip()]
    style_bits = []
    for ln in lines:
        lower = ln.lower()
        if lower.endswith(":") and ("metadata" in lower or "vocal" in lower or "arrangement" in lower):
            continue
        if ":" in ln:
            _, _, val = ln.partition(":")
            val = val.strip()
            if val and len(val) < 80:
                style_bits.append(val)
        else:
            if len(ln) < 80 and not ln.startswith("["):
                style_bits.append(ln)
    if style_bits:
        return ", ".join(style_bits[:6])
    return lines[0] if lines else "indie pop, acoustic guitar, warm vocal"

def render_for_model(con: sqlite3.Connection, prompt_id: int, model_id: str) -> str:
    found = engine_for(model_id)
    fmt = _engine_block(found[1]).get("prompt_format") if found else None
    if not fmt:
        row = con.execute("SELECT capabilities FROM models WHERE id = ?", (model_id,)).fetchone()
        try:
            fmt = json.loads(row["capabilities"]).get("prompt_format") if row else None
        except (TypeError, ValueError):
            fmt = None

    if fmt == "tagline":
        # Style line order: language, genre, vocal character, instruments, groove/mood, BPM.
        p = con.execute(
            """SELECT title, genre, subgenre, bpm, music_key, scale, vocal,
                      time_signature, vocal_register, language, core_palette
               FROM prompts WHERE id = ?""",
            (prompt_id,),
        ).fetchone()

        bits: list[str] = []
        if p:
            # 1. Language
            lang = (p["language"] or "").strip().lower()
            if lang and lang != "instrumental" and lang != "english":
                bits.append(lang.capitalize())
            elif lang == "english":
                bits.append("English")

            # 2. Genre / subgenre
            genres = []
            if p["genre"]:
                genres.append(p["genre"].lower())
            if p["subgenre"] and p["subgenre"].lower() != (p["genre"] or "").lower():
                genres.append(p["subgenre"].lower())
            if genres:
                bits.append(" / ".join(genres))

            # 3. Vocal character (register + vocal type)
            if p["vocal"] == "instrumental":
                bits.append("instrumental, no vocals")
            else:
                voc_parts = []
                if p["vocal_register"] and p["vocal_register"] != "none":
                    voc_parts.append(p["vocal_register"].lower())
                if p["vocal"] and p["vocal"] != "unknown":
                    voc_parts.append(p["vocal"].lower())
                if voc_parts:
                    bits.append(" ".join(voc_parts))

            # 4. Instruments (from core_palette and prompt_keywords)
            if p["core_palette"]:
                bits.append(p["core_palette"].lower())

            inst_rows = con.execute("""
                SELECT k.term FROM prompt_keywords pk
                JOIN keywords k ON k.id = pk.keyword_id
                WHERE pk.prompt_id = ? AND k.kind = 'instrument'
                ORDER BY k.uses DESC LIMIT 4
            """, (prompt_id,)).fetchall()
            insts = [r["term"].lower() for r in inst_rows if r["term"].lower() not in " ".join(bits)]
            if insts:
                bits.append(", ".join(insts))

            # 5. Groove & Mood (from prompt_keywords)
            mood_rows = con.execute("""
                SELECT k.term FROM prompt_keywords pk
                JOIN keywords k ON k.id = pk.keyword_id
                WHERE pk.prompt_id = ? AND k.kind = 'mood'
                ORDER BY k.uses DESC LIMIT 3
            """, (prompt_id,)).fetchall()
            moods = [r["term"].lower() for r in mood_rows if r["term"].lower() not in " ".join(bits)]
            if moods:
                bits.append(", ".join(moods))

            # 6. BPM & Time Signature
            if p["bpm"]:
                bits.append(f"{p['bpm']} BPM")
            if p["time_signature"] and p["time_signature"] != "4/4":
                bits.append(f"{p['time_signature']} time")

        style_line = ", ".join(b for b in bits if b)
        emit("log", component="template", level="info", message="Rendered style tagline", detail=f"words={len(style_line.split())} chars={len(style_line)}")
        return style_line

    segs = con.execute(
        """SELECT section, field, ordinal, content, enabled
           FROM prompt_segments WHERE prompt_id = ? AND enabled = 1
           ORDER BY section, field, ordinal""",
        (prompt_id,),
    ).fetchall()
    caption = assemble_caption(segs)
    emit("log", component="template", level="info", message="Rendered MiniMax structured caption", detail=f"chars={len(caption)} segments={len(segs)}")
    return caption


# ===========================================================================
# Loudness Normalisation (FR-009)
# Target: -14.0 LUFS integrated · -1.0 dBTP true peak
# Uses mlx_audio.dsp (ITU-R BS.1770 chain) with non-destructive backup
# ===========================================================================

def _read_wav_float64(wav_file: Path) -> tuple[Any, int, int]:
    """Read an 8/16/24/32-bit PCM WAV into float64 in [-1, 1], returning (audio, rate, channels)."""
    import wave
    import numpy as np

    with wave.open(str(wav_file), "rb") as w:
        rate = w.getframerate()
        ch = w.getnchannels()
        sampwidth = w.getsampwidth()
        nframes = w.getnframes()
        frames = w.readframes(nframes)

    if sampwidth == 1:
        audio = (np.frombuffer(frames, dtype=np.uint8).astype(np.float64) - 128.0) / 128.0
    elif sampwidth == 2:
        audio = np.frombuffer(frames, dtype="<i2").astype(np.float64) / 32768.0
    elif sampwidth == 3:
        raw = np.frombuffer(frames, dtype=np.uint8).reshape(-1, 3)
        int32_arr = (raw[:, 0].astype(np.int32) |
                     (raw[:, 1].astype(np.int32) << 8) |
                     (raw[:, 2].astype(np.int32) << 16))
        int32_arr = (int32_arr ^ 0x800000) - 0x800000
        audio = int32_arr.astype(np.float64) / 8388608.0
    elif sampwidth == 4:
        audio = np.frombuffer(frames, dtype="<i4").astype(np.float64) / 2147483648.0
    else:
        raise ValueError(f"Unsupported WAV sample width: {sampwidth}")

    if ch > 1:
        audio = audio.reshape(-1, ch)
    return audio, rate, ch


def _write_pcm24_wav(wav_file: Path, audio: Any, rate: int, ch: int) -> None:
    """Write float audio in [-1, 1] as 24-bit little-endian PCM WAV."""
    import wave
    import numpy as np

    clipped = np.clip(np.asarray(audio, dtype=np.float64), -1.0, 1.0)
    scaled = np.round(clipped * 8_388_607.0).astype("<i4")
    packed = np.ascontiguousarray(scaled.reshape(-1).view(np.uint8).reshape(-1, 4)[:, :3]).tobytes()
    with wave.open(str(wav_file), "wb") as w:
        w.setnchannels(ch)
        w.setsampwidth(3)
        w.setframerate(rate)
        w.writeframes(packed)


def normalize_audio_lufs(
    wav_path: Path,
    target_lufs: float = -14.0,
    target_peak_db: float = -1.0
) -> tuple[Path, float, float, float, float, Path]:
    """
    Non-destructive loudness normalisation using mlx_audio.dsp.
    Returns (norm_wav_path, measured_lufs, gain_db, pre_peak_db, post_peak_db, raw_wav_path).
    """
    import numpy as np
    from mlx_audio.dsp import integrated_loudness, normalize_loudness

    wav_file = Path(wav_path).resolve()
    if not wav_file.exists():
        raise FileNotFoundError(f"Audio file not found: {wav_file}")

    audio, rate, ch = _read_wav_float64(wav_file)

    # 1. Measure input integrated loudness (ITU-R BS.1770)
    measured_lufs = float(integrated_loudness(audio, rate))
    pre_peak = float(np.max(np.abs(audio)))
    pre_peak_db = float(20.0 * math.log10(max(pre_peak, 1e-9)))

    # 2. Compute gain
    gain_db = target_lufs - measured_lufs
    gain_sign = "+" if gain_db >= 0 else ""

    emit("log", component="loudness", level="info",
         message=f"Measured {measured_lufs:.2f} LUFS (gain {gain_sign}{gain_db:.2f}dB -> {target_lufs:.0f})",
         detail=f"lufs={measured_lufs:.2f} target={target_lufs} gain_db={gain_db:.2f}")

    # 3. Apply loudness normalisation
    norm_audio = normalize_loudness(audio, measured_lufs, target_lufs)

    # 4. Apply transparent peak limiter if peak exceeds target_peak_db
    target_peak_linear = 10.0 ** (target_peak_db / 20.0) # ~0.89125
    post_peak_before = float(np.max(np.abs(norm_audio)))

    limiter_applied = False
    if post_peak_before > target_peak_linear:
        limiter_applied = True
        thresh = target_peak_linear * 0.90
        excess = np.maximum(0.0, np.abs(norm_audio) - thresh)
        mask = excess > 0
        knee_range = target_peak_linear - thresh
        compressed_excess = knee_range * np.tanh(excess[mask] / knee_range)
        norm_audio[mask] = np.sign(norm_audio[mask]) * (thresh + compressed_excess)

    post_peak = float(np.max(np.abs(norm_audio)))
    post_peak_db = float(20.0 * math.log10(max(post_peak, 1e-9)))

    limiter_note = "limiter applied" if limiter_applied else "within headroom"
    emit("log", component="loudness", level="info",
         message=f"Peak {pre_peak_db:.2f} -> {post_peak_db:.2f} dBTP ({limiter_note})",
         detail=f"pre_peak_db={pre_peak_db:.2f} post_peak_db={post_peak_db:.2f} limiter={limiter_applied}")

    # 5. Retain original unprocessed file non-destructively
    raw_wav_path = wav_file.with_name(f"{wav_file.stem}_raw.wav")
    if not raw_wav_path.exists():
        shutil.copy2(wav_file, raw_wav_path)
        emit("log", component="loudness", level="debug",
             message=f"Retained unprocessed audio: {raw_wav_path.name}")

    # 6. Write normalised audio back to wav_file as 24-bit PCM so lossless WAV/FLAC keep full headroom
    _write_pcm24_wav(wav_file, norm_audio, rate, ch)

    return wav_file, measured_lufs, gain_db, pre_peak_db, post_peak_db, raw_wav_path

# ===========================================================================
# Full-Track Analysis + Metadata Tagging
# ===========================================================================

# Krumhansl-Schmuckler major/minor key profiles for template-matching key detection.
_KS_MAJOR = [6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88]
_KS_MINOR = [6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17]
_PITCH_CLASSES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
_CAMELOT = {
    ("C", "major"): "8B", ("C#", "major"): "3B", ("D", "major"): "10B", ("D#", "major"): "5B",
    ("E", "major"): "12B", ("F", "major"): "7B", ("F#", "major"): "2B", ("G", "major"): "9B",
    ("G#", "major"): "4B", ("A", "major"): "11B", ("A#", "major"): "6B", ("B", "major"): "1B",
    ("C", "minor"): "5A", ("C#", "minor"): "12A", ("D", "minor"): "7A", ("D#", "minor"): "2A",
    ("E", "minor"): "9A", ("F", "minor"): "4A", ("F#", "minor"): "11A", ("G", "minor"): "6A",
    ("G#", "minor"): "1A", ("A", "minor"): "8A", ("A#", "minor"): "3A", ("B", "minor"): "10A",
}


def _detect_key(chroma_mean) -> tuple[str, str, str]:
    """Correlate the mean chromagram against KS profiles. Returns (tonic, mode, camelot)."""
    import numpy as np

    def _corr(a, b):
        a = a - a.mean()
        b = b - b.mean()
        denom = (np.linalg.norm(a) * np.linalg.norm(b)) or 1e-9
        return float(np.dot(a, b) / denom)

    maj = np.asarray(_KS_MAJOR)
    minr = np.asarray(_KS_MINOR)
    best = (-2.0, "C", "major")
    for i in range(12):
        rolled = np.roll(chroma_mean, -i)  # align candidate tonic to index 0
        cm = _corr(rolled, maj)
        if cm > best[0]:
            best = (cm, _PITCH_CLASSES[i], "major")
        cmin = _corr(rolled, minr)
        if cmin > best[0]:
            best = (cmin, _PITCH_CLASSES[i], "minor")
    tonic, mode = best[1], best[2]
    return tonic, mode, _CAMELOT.get((tonic, mode), "")


def analyze_audio(audio_path: str | Path, lufs_info: dict | None = None) -> dict:
    """Extract measured musical + loudness metrics from a rendered track.

    Tempo, beat count, onset rate, key/scale, and spectral mood descriptors come from
    librosa; loudness/true-peak are reused from the LUFS normaliser (lufs_info) when
    available rather than recomputed. Best-effort: returns {} on failure so tagging
    still proceeds with DB/generation metadata.
    """
    import numpy as np

    path = Path(audio_path)
    if not path.exists():
        return {}
    try:
        import librosa
    except ImportError:
        emit("log", component="analysis", level="warn", message="librosa unavailable; skipping audio analysis")
        return {}

    try:
        y, sr = librosa.load(str(path), sr=22050, mono=True)
    except Exception as e:
        emit("log", component="analysis", level="warn", message=f"Could not load audio for analysis: {e}")
        return {}

    if y.size == 0:
        return {}

    result: dict[str, object] = {}
    try:
        tempo, beats = librosa.beat.beat_track(y=y, sr=sr)
        bpm = float(np.atleast_1d(tempo)[0])
        if math.isfinite(bpm) and bpm > 0:
            result["bpm"] = round(bpm, 1)
            result["beat_count"] = int(len(beats))
    except Exception as e:
        emit("log", component="analysis", level="debug", message=f"Tempo estimation failed: {e}")

    try:
        dur = float(librosa.get_duration(y=y, sr=sr))
        if dur > 0:
            result["duration_ms"] = int(round(dur * 1000))
        onset_times = librosa.onset.onset_detect(y=y, sr=sr, units="time")
        result["onset_rate_hz"] = round(len(onset_times) / (dur or 1e-9), 3)
    except Exception as e:
        emit("log", component="analysis", level="debug", message=f"Onset detection failed: {e}")

    # EBU R128 Loudness Range (LRA): spread of short-term loudness (P95 - P10).
    try:
        from mlx_audio.dsp import integrated_loudness
        mono = y if y.ndim == 1 else y.mean(axis=0)
        win = int(sr * 3.0)   # 3s short-term window
        hop = int(sr * 1.0)   # 1s hop
        st_loudness = []
        for start in range(0, max(len(mono) - win, 0) + 1, hop):
            block = mono[start:start + win]
            if len(block) < win:
                break
            lv = float(integrated_loudness(block, sr))
            if math.isfinite(lv) and lv > -70.0:   # EBU absolute gate
                st_loudness.append(lv)
        if len(st_loudness) >= 2:
            arr = np.sort(np.asarray(st_loudness))
            p10 = float(np.percentile(arr, 10))
            p95 = float(np.percentile(arr, 95))
            result["lra_lu"] = round(p95 - p10, 2)
    except Exception as e:
        emit("log", component="analysis", level="debug", message=f"LRA computation failed: {e}")

    try:
        chroma = librosa.feature.chroma_cqt(y=y, sr=sr)
        chroma_mean = chroma.mean(axis=1)
        tonic, mode, camelot = _detect_key(chroma_mean)
        result["key"] = tonic
        result["scale"] = mode
        if camelot:
            result["camelot"] = camelot
    except Exception as e:
        emit("log", component="analysis", level="debug", message=f"Key detection failed: {e}")

    try:
        centroid = float(np.mean(librosa.feature.spectral_centroid(y=y, sr=sr)))
        rolloff = float(np.mean(librosa.feature.spectral_rolloff(y=y, sr=sr)))
        zcr = float(np.mean(librosa.feature.zero_crossing_rate(y)))
        rms = float(np.mean(librosa.feature.rms(y=y)))
        result["spectral_centroid_hz"] = round(centroid, 1)
        result["spectral_rolloff_hz"] = round(rolloff, 1)
        result["zero_crossing_rate"] = round(zcr, 4)
        result["rms_energy"] = round(rms, 4)
        # Coarse brightness/energy mood descriptor from centroid + rms.
        bright = "bright" if centroid > 2600 else ("warm" if centroid > 1500 else "dark")
        energetic = "energetic" if rms > 0.12 else ("moderate" if rms > 0.05 else "mellow")
        result["mood_descriptor"] = f"{energetic}, {bright}"
    except Exception as e:
        emit("log", component="analysis", level="debug", message=f"Spectral analysis failed: {e}")

    if lufs_info:
        for k in ("lufs", "gain_db", "pre_peak_db", "post_peak_db"):
            if k in lufs_info:
                result[k] = lufs_info[k]

    emit("log", component="analysis", level="info",
         message=f"Analysed track: {result.get('bpm', '?')} BPM, "
                 f"{result.get('key', '?')} {result.get('scale', '')}, "
                 f"{result.get('mood_descriptor', 'n/a')}",
         detail=json.dumps(result))
    return result


def _tag_text(value) -> str:
    return "" if value is None else str(value).strip()


_NOTE_TO_TKEY = {
    "C": "C", "C#": "C#", "DB": "C#", "D": "D", "D#": "D#", "EB": "D#",
    "E": "E", "F": "F", "F#": "F#", "GB": "F#", "G": "G", "G#": "G#",
    "AB": "G#", "A": "A", "A#": "A#", "BB": "A#", "B": "B",
}


def _tkey_grammar(key: str, scale: str) -> str:
    """Format key+scale into the ID3v2 TKEY grammar (e.g. 'A', 'Am', 'F#m').

    Returns "" if the key cannot be mapped to the restricted TKEY alphabet so strict
    players (Mixxx/Serato/rekordbox) don't choke on free text.
    """
    k = (key or "").strip()
    if not k:
        return ""
    root = _NOTE_TO_TKEY.get(k.upper())
    minor = (scale or "").strip().lower().startswith("min")
    if root is None and k[-1:] == "m":
        # Already in TKEY form (e.g. 'F#m' read back from a file).
        root, minor = _NOTE_TO_TKEY.get(k[:-1].upper()), True
    if root is None:
        return ""
    return root + ("m" if minor else "")


def tag_audio_file(path: str | Path, meta: dict) -> bool:
    """Write metadata into an audio file's native tag container.

    Supports mp3 (ID3v2.4), m4a/aac (MP4 atoms), flac (Vorbis), and wav (RIFF via ID3).

    Recognised standard keys: title, artist, album, album_artist, track, genre (one string
    or a list, written as separate values), composer, bpm (measured), key + scale (-> TKEY
    grammar), duration_ms (-> TLEN), year (-> TDRC / ©day / DATE), comment, lyrics.

    Namespaced custom groups (each an optional dict in `meta`) are written as prefixed
    TXXX frames / freeform MP4 atoms / Vorbis comments and read back by read_audio_tags:
      gen    -> GEN_*     diffusion provenance (model, seed, steps, guidance, vocal, ...)
      target -> TARGET_*  prompt's intended ground-truth (target_bpm, target_key)
      dsp    -> DSP_*     acoustic analysis (spectral_centroid, onset_rate, camelot, ...)
      norm   -> NORM_*    loudness/dynamics (lufs, lra_lu, gain_db, pre_peak_db, ...)
      sb     -> SB_*      SongBench scores (score_overall, melody, ...)
    A GEN_GENERATION_PARAMS JSON blob is emitted when `gen` is present.

    Returns True on success. Best-effort: logs and returns False on failure.
    """
    p = Path(path)
    if not p.exists():
        return False
    ext = p.suffix.lower().lstrip(".")

    title = _tag_text(meta.get("title"))
    artist = _tag_text(meta.get("artist"))
    album_artist = _tag_text(meta.get("album_artist"))
    album = _tag_text(meta.get("album"))
    raw_genre = meta.get("genre")
    genres = [g for g in map(_tag_text, raw_genre if isinstance(raw_genre, (list, tuple))
                             else [raw_genre]) if g]
    composer = _tag_text(meta.get("composer"))
    comment = _tag_text(meta.get("comment"))
    lyrics = _tag_text(meta.get("lyrics"))
    bpm = meta.get("bpm")
    tkey = _tkey_grammar(_tag_text(meta.get("key")), _tag_text(meta.get("scale")))
    duration_ms = meta.get("duration_ms")
    track = _tag_text(meta.get("track"))
    year = _tag_text(meta.get("year"))

    # Namespaced custom groups: {prefix: {key: value}}.
    groups: dict[str, dict] = {}
    for prefix in ("gen", "target", "dsp", "norm", "sb"):
        g = meta.get(prefix)
        if isinstance(g, dict):
            clean = {k: (json.dumps(v, separators=(",", ":"), sort_keys=True) if isinstance(v, (dict, list)) else _tag_text(v))
                     for k, v in g.items() if v not in (None, "")}
            if clean:
                groups[prefix.upper()] = clean
    # Provenance safety net: full generation params as one JSON string.
    if "gen" in meta and isinstance(meta["gen"], dict) and meta["gen"]:
        groups.setdefault("GEN", {})["generation_params"] = json.dumps(
            {k: v for k, v in meta["gen"].items() if v not in (None, "")},
            separators=(",", ":"), sort_keys=True,
        )

    def _flat_customs():
        for prefix, g in groups.items():
            for k, v in g.items():
                yield f"{prefix}_{k.upper()}", v   # e.g. GEN_SEED, DSP_CAMELOT

    try:
        if ext == "mp3" or ext == "wav":
            from mutagen.id3 import (
                ID3, ID3NoHeaderError, TIT2, TPE1, TPE2, TALB, TRCK, TCON, TBPM, TKEY,
                TLEN, TCOM, COMM, USLT, TXXX, TDRC,
            )
            if ext == "wav":
                from mutagen.wave import WAVE
                audio = WAVE(str(p))
                if audio.tags is None:
                    audio.add_tags()
                tags = audio.tags
            else:
                try:
                    tags = ID3(str(p))
                except ID3NoHeaderError:
                    tags = ID3()
            if title:
                tags.add(TIT2(encoding=3, text=title))
            if artist:
                tags.add(TPE1(encoding=3, text=artist))
            if album_artist:
                tags.add(TPE2(encoding=3, text=album_artist))
            if album:
                tags.add(TALB(encoding=3, text=album))
            if track:
                tags.add(TRCK(encoding=3, text=track))
            if genres:
                tags.add(TCON(encoding=3, text=genres))
            if composer:
                tags.add(TCOM(encoding=3, text=composer))
            if bpm not in (None, ""):
                tags.add(TBPM(encoding=3, text=str(int(round(float(bpm))))))
            if tkey:
                tags.add(TKEY(encoding=3, text=tkey))
            if duration_ms not in (None, ""):
                tags.add(TLEN(encoding=3, text=str(int(duration_ms))))
            if year:
                tags.delall("TYER")   # TDRC supersedes the ID3v2.3 TYER frame
                tags.add(TDRC(encoding=3, text=year))
            if comment:
                tags.add(COMM(encoding=3, lang="eng", desc="", text=comment))
            if lyrics:
                tags.add(USLT(encoding=3, lang="eng", desc="", text=lyrics))
            for desc, v in _flat_customs():
                tags.add(TXXX(encoding=3, desc=desc, text=v))
            if ext == "wav":
                audio.save()
            else:
                tags.save(str(p), v2_version=4)

        elif ext in ("m4a", "mp4", "aac"):
            from mutagen.mp4 import MP4
            audio = MP4(str(p))
            if title:
                audio["\xa9nam"] = title
            if artist:
                audio["\xa9ART"] = artist
            if album_artist:
                audio["aART"] = album_artist
            if album:
                audio["\xa9alb"] = album
            n = track.split("/")[0]
            if n.isdigit():
                audio["trkn"] = [(int(n), 0)]
            if year:
                audio["\xa9day"] = year
            if genres:
                audio["\xa9gen"] = genres
            if composer:
                audio["\xa9wrt"] = composer
            if comment:
                audio["\xa9cmt"] = comment
            if lyrics:
                audio["\xa9lyr"] = lyrics
            if bpm not in (None, ""):
                audio["tmpo"] = [int(round(float(bpm)))]
            if tkey:
                audio["----:com.apple.iTunes:initialkey"] = tkey.encode("utf-8")
            for desc, v in _flat_customs():
                audio[f"----:com.apple.iTunes:{desc}"] = v.encode("utf-8")
            audio.save()

        elif ext == "flac":
            from mutagen.flac import FLAC
            audio = FLAC(str(p))
            if title:
                audio["title"] = title
            if artist:
                audio["artist"] = artist
            if album_artist:
                audio["albumartist"] = album_artist
            if album:
                audio["album"] = album
            if track:
                audio["tracknumber"] = track
            if year:
                audio["date"] = year
            if genres:
                audio["genre"] = genres
            if composer:
                audio["composer"] = composer
            if comment:
                audio["comment"] = comment
            if lyrics:
                audio["lyrics"] = lyrics
            if bpm not in (None, ""):
                audio["bpm"] = str(int(round(float(bpm))))
            if tkey:
                audio["initialkey"] = tkey
            for desc, v in _flat_customs():
                audio[desc.lower()] = v
            audio.save()
        else:
            emit("log", component="tag", level="warn", message=f"No tag writer for .{ext}; skipping")
            return False
    except Exception as e:
        emit("log", component="tag", level="warn", message=f"Tagging failed for {p.name}: {e}")
        return False

    emit("log", component="tag", level="info",
         message=f"Tagged {p.name} ({ext}): title='{title}' bpm={bpm} key='{tkey}' "
                 f"groups={sorted(groups)}")
    return True


def measure_audio_seconds(path: str | Path | None, analysis: dict | str | None = None) -> float | None:
    """Measured length of a delivered audio file, in seconds.

    Reads the container with mutagen. If the file is missing or unreadable, falls back to
    the analysed `duration_ms`. Never substitutes the requested generation duration.
    """
    if path:
        try:
            from mutagen import File as MutagenFile, MutagenError
        except ImportError:
            MutagenFile = None
        if MutagenFile is not None:
            try:
                audio = MutagenFile(str(path))
            except (MutagenError, OSError, ValueError):
                audio = None
            length = getattr(getattr(audio, "info", None), "length", None)
            if isinstance(length, (int, float)) and math.isfinite(length) and length > 0:
                return round(float(length), 3)
    if isinstance(analysis, str):
        try:
            analysis = json.loads(analysis)
        except ValueError:
            analysis = None
    if isinstance(analysis, dict):
        try:
            milliseconds = float(analysis.get("duration_ms"))
        except (TypeError, ValueError):
            return None
        if math.isfinite(milliseconds) and milliseconds > 0:
            return round(milliseconds / 1000, 3)
    return None


def read_audio_tags(path: str | Path) -> dict:
    """Read tags from an audio file into a tag_audio_file()-shaped dict.

    Standard keys (title/artist/album_artist/album/track/genre/composer/bpm/key/
    duration_ms/comment/lyrics) plus namespaced custom groups reconstructed into
    nested dicts: gen/target/dsp/norm/sb. Symmetric with tag_audio_file so conversions
    round-trip. Best-effort: returns {} on failure or unsupported container.
    """
    p = Path(path)
    if not p.exists():
        return {}
    ext = p.suffix.lower().lstrip(".")
    out: dict[str, object] = {}
    _PREFIXES = ("GEN", "TARGET", "DSP", "NORM", "SB")

    def _stash_custom(desc: str, value) -> None:
        """Route a prefixed custom key back into its group dict (e.g. GEN_SEED -> gen.seed)."""
        for pre in _PREFIXES:
            if desc.startswith(pre + "_"):
                grp = out.setdefault(pre.lower(), {})
                grp[desc[len(pre) + 1:].lower()] = value
                return

    try:
        if ext in ("mp3", "wav"):
            from mutagen.id3 import ID3, ID3NoHeaderError
            if ext == "wav":
                from mutagen.wave import WAVE
                tags = WAVE(str(p)).tags
                if tags is None:
                    return {}
            else:
                try:
                    tags = ID3(str(p))
                except ID3NoHeaderError:
                    return {}
            frame_map = {"TIT2": "title", "TPE1": "artist", "TPE2": "album_artist",
                         "TALB": "album", "TRCK": "track", "TCON": "genre",
                         "TCOM": "composer", "TBPM": "bpm", "TKEY": "key",
                         "TLEN": "duration_ms"}
            for fid, key in frame_map.items():
                if fid in tags:
                    out[key] = str(tags[fid].text[0])
            if "COMM::eng" in tags:
                out["comment"] = str(tags["COMM::eng"].text[0])
            if "USLT::eng" in tags:
                out["lyrics"] = str(tags["USLT::eng"].text)
            for frame in tags.getall("TXXX"):
                _stash_custom(frame.desc or "", str(frame.text[0]))
            if "TCON" in tags:
                out["genre"] = [str(g) for g in tags["TCON"].text]
            if "TDRC" in tags:
                out["year"] = str(tags["TDRC"].text[0])
            elif "TYER" in tags:   # ID3v2.3
                out["year"] = str(tags["TYER"].text[0])
        elif ext in ("m4a", "mp4", "aac"):
            from mutagen.mp4 import MP4
            audio = MP4(str(p))
            atom_map = {"\xa9nam": "title", "\xa9ART": "artist", "aART": "album_artist",
                        "\xa9alb": "album", "\xa9gen": "genre", "\xa9wrt": "composer",
                        "\xa9cmt": "comment", "\xa9lyr": "lyrics", "\xa9day": "year"}
            for atom, key in atom_map.items():
                if atom in audio:
                    out[key] = str(audio[atom][0])
            if "\xa9gen" in audio:
                out["genre"] = [str(g) for g in audio["\xa9gen"]]
            if "tmpo" in audio:
                out["bpm"] = int(audio["tmpo"][0])
            if "trkn" in audio:
                out["track"] = str(audio["trkn"][0][0])
            if getattr(audio, "info", None) and getattr(audio.info, "length", None):
                out["duration_ms"] = int(round(audio.info.length * 1000))
            for atom, vals in audio.items():
                if atom.startswith("----:com.apple.iTunes:"):
                    name = atom.split(":")[-1]
                    val = bytes(vals[0]).decode("utf-8", "ignore")
                    if name == "initialkey":
                        out["key"] = val
                    else:
                        _stash_custom(name, val)
        elif ext == "flac":
            from mutagen.flac import FLAC
            audio = FLAC(str(p))
            direct = {"title": "title", "artist": "artist", "albumartist": "album_artist",
                      "album": "album", "tracknumber": "track", "genre": "genre",
                      "composer": "composer", "comment": "comment", "lyrics": "lyrics",
                      "bpm": "bpm", "date": "year", "year": "year"}
            for vk, key in direct.items():
                if vk in audio:
                    out[key] = audio[vk][0]
            if "genre" in audio:
                out["genre"] = list(audio["genre"])
            if "initialkey" in audio:
                out["key"] = audio["initialkey"][0]
            if getattr(audio, "info", None) and getattr(audio.info, "length", None):
                out["duration_ms"] = int(round(audio.info.length * 1000))
            for k, v in audio.items():
                _stash_custom(k.upper(), v[0])
    except Exception as e:
        emit("log", component="tag", level="debug", message=f"Could not read tags from {p.name}: {e}")
        return {}
    return out


# ===========================================================================
# Production / DSP Tooling (FR-013)
# Opt-in mastering chain:
# 1. Artifact reduction (pedalboard NoiseGate, bounded)
# 2. High-frequency repair (pedalboard HighShelfFilter >10kHz)
# 3. 3-Band mastering EQ (pedalboard LowShelf/Peak/HighShelf)
# 4. Mastering glue (pedalboard Compressor + Limiter)
# 5. Loudness normalisation (-14 LUFS / -1 dBTP)
# ===========================================================================

def apply_mastering_chain(
    input_wav: Path,
    output_wav: Path,
    enable_hf_repair: bool = False,
    enable_artifact_reduction: bool = False,
    eq_low_db: float = 0.0,
    eq_mid_db: float = 0.0,
    eq_high_db: float = 0.0,
    target_lufs: float = -14.0
) -> dict[str, Any]:
    """
    Non-destructive master processing chain.
    Input audio is never overwritten; output is written to output_wav.
    """
    import numpy as np
    src = Path(input_wav).resolve()
    dst = Path(output_wav).resolve()
    if not src.exists():
        raise FileNotFoundError(f"Source file not found: {src}")

    audio, rate, ch = _read_wav_float64(src)

    # Studio-grade processing via Spotify's pedalboard (JUCE/C++ effects).
    from pedalboard import (
        Pedalboard, LowShelfFilter, PeakFilter, HighShelfFilter,
        NoiseGate, Compressor, Limiter,
    )

    # pedalboard expects float32 shaped (channels, samples).
    buf = audio.astype(np.float32)
    if buf.ndim == 1:
        buf = buf.reshape(1, -1)
    else:
        buf = buf.T  # (samples, 2) -> (2, samples)

    board = Pedalboard()

    # Step 1: Artifact reduction (opt-in) — a gentle noise gate tames low-level
    # spectral hash without ever gating musical content to silence.
    if enable_artifact_reduction:
        emit("log", component="sfx", level="info", message="Applying bounded noise gate (artifact reduction)")
        board.append(NoiseGate(threshold_db=-60.0, ratio=1.5, attack_ms=1.0, release_ms=120.0))

    # Step 2: 3-band mastering EQ (opt-in) — low shelf <250Hz, mid peak ~1kHz, high shelf >6kHz.
    if abs(eq_low_db) >= 0.1 or abs(eq_mid_db) >= 0.1 or abs(eq_high_db) >= 0.1:
        emit("log", component="eq", level="info", message="Applying 3-band mastering EQ",
             detail=f"low={eq_low_db:+.1f}dB mid={eq_mid_db:+.1f}dB high={eq_high_db:+.1f}dB")
        if abs(eq_low_db) >= 0.1:
            board.append(LowShelfFilter(cutoff_frequency_hz=250.0, gain_db=eq_low_db))
        if abs(eq_mid_db) >= 0.1:
            board.append(PeakFilter(cutoff_frequency_hz=1000.0, gain_db=eq_mid_db, q=0.7))
        if abs(eq_high_db) >= 0.1:
            board.append(HighShelfFilter(cutoff_frequency_hz=6000.0, gain_db=eq_high_db))

    # Step 3: HF air repair (opt-in) — +1.5dB shelf above 10kHz for weak MiniMax top-end.
    if enable_hf_repair:
        emit("log", component="eq", level="info", message="Applying +1.5dB high-frequency air lift (>10 kHz)")
        board.append(HighShelfFilter(cutoff_frequency_hz=10000.0, gain_db=1.5))

    # Step 4: Mastering glue — gentle bus compression + brickwall limiter the
    # hand-rolled chain lacked. Conservative so loudness normalisation stays in charge.
    board.append(Compressor(threshold_db=-18.0, ratio=2.0, attack_ms=15.0, release_ms=180.0))
    board.append(Limiter(threshold_db=-1.0, release_ms=100.0))

    if len(board) > 0:
        buf = board(buf, float(rate))

    processed = buf[0] if buf.shape[0] == 1 else buf.T  # back to (samples,) or (samples, 2)

    # Step 5: Write 24-bit PCM intermediate before loudness
    dst.parent.mkdir(parents=True, exist_ok=True)
    _write_pcm24_wav(dst, processed, rate, ch)

    # Step 5: Loudness normalisation.
    # `normalize_audio_lufs` returns the *input* measurement as its 2nd value; the audio is
    # normalised to `target_lufs` by construction (gain = target - measured, applied linearly).
    _, measured_lufs, gain, pre_pk, post_pk, raw_wav = normalize_audio_lufs(dst, target_lufs=target_lufs)
    emit("log", component="loudness", level="info",
         message=f"Mastered track normalised {measured_lufs:.2f} → {target_lufs:.1f} LUFS (peak: {post_pk:.2f} dBTP)")

    return {
        "input": str(src),
        "output": str(dst),
        "rate": rate,
        "lufs": round(target_lufs, 2),
        "input_lufs": round(measured_lufs, 2),
        "gain_db": round(gain, 2),
        "peak_db": round(post_pk, 2),
        "hf_repair": enable_hf_repair,
        "artifact_reduction": enable_artifact_reduction
    }
# ===========================================================================
# Audio Format Conversion
# ===========================================================================

def _wav_to_mp3(wav_path: str, mp3_path: str, bitrate_kbps: int = 320) -> str:
    try:
        import lameenc
    except ImportError as err:
        raise RuntimeError("lameenc is not installed in venv") from err

    with wave.open(wav_path, "rb") as wf:
        n_channels = wf.getnchannels()
        sample_rate = wf.getframerate()
        pcm = wf.readframes(wf.getnframes())

    enc = lameenc.Encoder()
    enc.set_bit_rate(bitrate_kbps)
    enc.set_in_sample_rate(sample_rate)
    enc.set_channels(n_channels)
    enc.set_quality(2)
    data = enc.encode(pcm) + enc.flush()
    with open(mp3_path, "wb") as f:
        f.write(data)
    return mp3_path

def _wav_via_afconvert(wav_path: str, out_path: str, fmt_flag: str, data_flag: str) -> str:
    res = subprocess.run(
        ["/usr/bin/afconvert", "-f", fmt_flag, "-d", data_flag, wav_path, out_path],
        capture_output=True, text=True,
    )
    if res.returncode != 0:
        raise RuntimeError(f"afconvert failed: {res.stderr}")
    return out_path

def convert_audio(input_file: str, target_format: str, output_file: str | None = None) -> dict:
    src = os.path.abspath(input_file)
    if not os.path.exists(src):
        return {"error": f"Input file not found: {src}"}

    fmt = target_format.lower().strip().lstrip(".")
    if fmt not in ("mp3", "m4a", "flac", "wav"):
        return {"error": f"Unsupported format: {fmt}"}

    if output_file:
        dst = os.path.abspath(output_file)
    else:
        dst = os.path.splitext(src)[0] + f".{fmt}"

    if src == dst:
        return {"status": "ok", "format": fmt, "path": dst, "size_bytes": os.path.getsize(dst)}

    t0 = time.time()
    try:
        is_src_flac = src.lower().endswith(".flac")
        if fmt == "mp3":
            # lameenc reads via the `wave` module, which only handles 16-bit PCM.
            # FLAC and float/24-bit WAVs (e.g. plugin renders) need a PCM16 intermediate.
            needs_pcm16 = is_src_flac
            if not needs_pcm16:
                try:
                    with wave.open(src, "rb") as wf:
                        needs_pcm16 = wf.getsampwidth() != 2
                except (wave.Error, EOFError):
                    needs_pcm16 = True
            if needs_pcm16:
                tmp_wav = dst + ".tmp.wav"
                _wav_via_afconvert(src, tmp_wav, "WAVE", "LEI16")
                try:
                    _wav_to_mp3(tmp_wav, dst, bitrate_kbps=320)
                finally:
                    try:
                        os.unlink(tmp_wav)
                    except Exception:
                        pass
            else:
                _wav_to_mp3(src, dst, bitrate_kbps=320)
        elif fmt == "m4a":
            _wav_via_afconvert(src, dst, "m4af", "aac ")
        elif fmt == "flac":
            if is_src_flac:
                shutil.copyfile(src, dst)
            else:
                _wav_via_afconvert(src, dst, "flac", "flac")
        elif fmt == "wav":
            if is_src_flac:
                _wav_via_afconvert(src, dst, "WAVE", "LEI24")
            else:
                shutil.copyfile(src, dst)
    except Exception as e:
        return {"error": str(e)}

    elapsed = round(time.time() - t0, 3)
    size = os.path.getsize(dst)
    return {"status": "ok", "format": fmt, "path": dst, "size_bytes": size, "elapsed_sec": elapsed}

# ===========================================================================
# Generation Orchestration
# ===========================================================================

def _model_name(con: sqlite3.Connection, model_id: str) -> str:
    row = con.execute("SELECT name FROM models WHERE id = ?", (model_id,)).fetchone() if model_id else None
    if row and row["name"]:
        return row["name"]
    return (model_id or "").split(":", 1)[-1] or "Unknown model"


def identity_tags(con: sqlite3.Connection, model_id: str, seed, title: str, take_number) -> dict:
    """Artist/album fields describing what made the track, never the app.

    Artist is the model plus seed, the two values needed to re-render it. Album Artist is
    the model, so a library groups tracks by engine. Album is the song title, so every
    take of a song sits together, with Track as the take number."""
    model = _model_name(con, model_id)
    return {
        "artist": f"{model} · Seed {seed}" if seed not in (None, "") else model,
        "album_artist": model,
        "album": title,
        "track": take_number,
    }


def job_provenance(con: sqlite3.Connection, job_id) -> dict:
    """Batch, CoT mode and Songwriter link recorded on the queued job ({} without one)."""
    row = con.execute("SELECT batch_id, params FROM jobs WHERE id = ?", (job_id,)).fetchone() if job_id else None
    if row is None:
        return {}
    try:
        params = json.loads(row["params"] or "{}")
    except ValueError:
        params = {}
    return {"batch_id": row["batch_id"], "cot": params.get("cot"),
            "songwriter_id": params.get("songwriter_id"),
            "songwriter_revision": params.get("songwriter_revision"),
            "genre": params.get("genre"), "subgenre": params.get("subgenre")}


def _extract_imagery_section(text: str) -> str:
    """Pull 'Application Scenarios & Imagery' out of a labelled MiniMax engine prompt."""
    for raw in (text or "").splitlines():
        line = raw.strip()
        if line.lower().startswith("application scenarios & imagery:"):
            return line.split(":", 1)[1].strip()
    return ""


def songwriter_metadata(song_id, revision) -> dict | None:
    """Creative & visual metadata of a Songwriter song ({} if unknown, None if unreachable)."""
    if not song_id:
        return {"genre": "", "subgenre": "", "moods": "", "story": "", "imagery": "", "cover_prompt": ""}
    base = os.environ.get("SONGWRITER_API_URL", "http://127.0.0.1:8000").rstrip("/")
    token = os.environ.get("SONGWRITER_API_TOKEN", "musicstudio")
    query = f"?revision={int(revision)}" if revision else ""
    req = urllib.request.Request(f"{base}/v1/songs/{urllib.parse.quote(str(song_id))}{query}",
                                 headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            song = json.loads(resp.read())
    except urllib.error.HTTPError:
        return {"genre": "", "subgenre": "", "moods": "", "story": "", "imagery": "", "cover_prompt": ""}
    except (urllib.error.URLError, OSError):
        return None
    except ValueError:
        return {"genre": "", "subgenre": "", "moods": "", "story": "", "imagery": "", "cover_prompt": ""}
    if not isinstance(song, dict):
        return {"genre": "", "subgenre": "", "moods": "", "story": "", "imagery": "", "cover_prompt": ""}
    creative = song.get("creative") if isinstance(song.get("creative"), dict) else {}
    prompts = song.get("engine_prompts") if isinstance(song.get("engine_prompts"), dict) else {}
    inputs = song.get("model_inputs") if isinstance(song.get("model_inputs"), dict) else {}

    def pick(*candidates) -> str:
        for v in candidates:
            if isinstance(v, str) and v.strip():
                return v.strip()
        return ""

    raw_moods = song.get("moods") if isinstance(song.get("moods"), list) else creative.get("moods")
    moods = ", ".join(m.strip() for m in (raw_moods or []) if isinstance(m, str) and m.strip())
    minimax_text = pick(prompts.get("minimax"),
                        (inputs.get("minimax") or {}).get("caption") if isinstance(inputs.get("minimax"), dict) else "")
    return {
        "genre": pick(song.get("genre"), creative.get("genre")),
        "subgenre": pick(song.get("subgenre"), creative.get("subgenre")),
        "moods": moods,
        "story": pick(song.get("story"), song.get("brief"), song.get("summary"), creative.get("summary")),
        "imagery": _extract_imagery_section(minimax_text),
        "cover_prompt": pick(song.get("cover_prompt"), song.get("cover_art_prompt"),
                             prompts.get("cover"), prompts.get("coverart"), prompts.get("cover_art"),
                             creative.get("cover_prompt")),
    }


def songwriter_genres(song_id, revision) -> tuple[str, str] | None:
    """(genre, subgenre) of a Songwriter song: ("", "") if it has none or is unknown,
    None if the API could not be reached."""
    meta = songwriter_metadata(song_id, revision)
    return None if meta is None else (meta["genre"], meta["subgenre"])


def _read_text(path) -> str:
    try:
        return Path(path).read_text("utf-8").strip() if path else ""
    except OSError:
        return ""


def generate_one(con: sqlite3.Connection, *, lora: dict | None = None, **kwargs) -> dict:
    family = kwargs.get("family") or ((engine_for(kwargs.get("model_id", "")) or ("",))[0])
    found = engine_for(kwargs.get("model_id", "")) or (engine_for(family) if family else None)
    if lora is not None and not (found and _engine_block(found[1]).get("lora_stages")):
        raise ValueError("The selected model does not support LoRAs")
    with contextlib.ExitStack() as locks:
        descriptors = (
            {"lora": locks.enter_context(music_loras.resolve(DEFAULT_HOME, lora, family))}
            if lora is not None else {}
        )
        return _generate_one(con, adapter_descriptors=descriptors, **kwargs)


def _generate_one(
    con: sqlite3.Connection, *, model_path: str, caption: str, lyrics: str,
    adapter_descriptors: dict,
    duration: float, steps: int | None, guidance: float | None, seed: int,
    target_format: str, model_id: str = "", family: str = "",
    cot: str = "full", abc_file: str | None = None, extra_options: dict | None = None,
    prompt_id: int | None = None, job_id: int | None = None,
    index: int = 1, total: int = 1, title: str | None = None,
    genre: str | None = None, subgenre: str | None = None,
    engine_session: EngineSession | None = None,
) -> dict:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    prow = con.execute(
        "SELECT title, genre, subgenre, bpm, music_key, scale, vocal, pro_tip, "
        "time_signature FROM prompts WHERE id = ?", (prompt_id,)
    ).fetchone() if prompt_id else None
    song_title = (title or "").strip() or ((prow["title"] or "").strip() if prow else "") or "Untitled"
    wav_path, take_number = allocate_output_path(con, OUTPUT_DIR, song_title, target_format)

    label = f"[Song {index}/{total}]" if total > 1 else f"[Song {index}]"
    found = engine_for(model_id) or (engine_for(family) if family else None)
    manifest = found[1] if found else {}
    if not family and found:
        family = found[0]
    controls = engine_controls(manifest)
    if "steps" in controls:
        steps = chosen_control(manifest, "steps", steps)
        if steps is not None:
            steps = int(steps)
    if "guidance" in controls:
        guidance = chosen_control(manifest, "guidance", guidance)
        if guidance is not None:
            guidance = float(guidance)
    emit("start", model=model_id or model_path, caption=caption, duration=duration,
         steps=steps, seed=seed, target_format=target_format,
         family=family, index=index, total=total)

    t_start = time.time()
    sidecar_path: Path | None = None
    lyrics_in = lyrics or ""
    # The app sends the engine's instrumental tag as the lyrics of an instrumental take.
    instrumental = lyrics_in.strip().lower() in ("", "[instrumental]")
    variant_options = found[2].get("options") if found else None
    options: dict[str, Any] = dict(variant_options) if isinstance(variant_options, dict) else {}
    if "steps" in controls and steps is not None:
        options["steps"] = steps
    if "guidance" in controls and guidance is not None:
        options["guidance"] = guidance
    if "cot" in controls:
        options["cot"] = cot
    if "abc" in controls:
        abc_text = _read_text(abc_file) if abc_file and Path(abc_file).exists() else ""
        if abc_text:
            options["abc"] = abc_text
    # The engine's own controls with no dedicated job field (job params `options`).
    # Only controls the manifest declares are passed on.
    for name, value in (extra_options or {}).items():
        if name in controls and name not in ("steps", "guidance", "cot", "abc", "precision"):
            options[name] = value
    detail = f", cot={cot}" if "cot" in controls else f", duration={duration}s"
    emit("log", component="model", level="info",
         message=f"{label} Launching {family} engine: steps={steps}, guidance={guidance}, seed={seed}" + detail)
    # Each engine runs in its own Python environment (docs/ENGINE_PLUGINS.md).
    reply = run_engine(
        family=family, label=label, job_id=job_id, emit=emit,
        engines_dir=ENGINES_DIR, bundle_dir=ENGINE_BUNDLE_DIR,
        session=engine_session,
        params={"caption": caption, "lyrics": lyrics_in, "instrumental": instrumental,
                "seed": int(seed), "preset": "default", "options": options,
                "max_duration_sec": float(duration), "model_dir": str(model_path),
                "models_dir": str(MODELS_DIR), "output_path": str(wav_path),
                **adapter_descriptors},
    )
    adapters_used = {key: {k: v for k, v in descriptor.items() if k != "path"}
                     for key, descriptor in adapter_descriptors.items()}
    used = reply.get("used") or {}
    mismatch = next((key for key, expected in adapters_used.items() if used.get(key) != expected), None)
    if mismatch:
        wav_path.unlink(missing_ok=True)
        abc_path = wav_path.with_suffix(".abc")
        if str(abc_path) in (reply.get("sidecar_files") or []):
            abc_path.unlink(missing_ok=True)
        raise ValueError("Engine did not apply the requested LoRA")
    engine_style = (reply.get("used") or {}).get("style", "")  # style line the engine reports, for replication
    for sidecar in reply.get("sidecar_files") or []:
        if str(sidecar).endswith(".abc") and Path(sidecar).is_file():
            sidecar_path = Path(sidecar)

    elapsed = round(time.time() - t_start, 2)
    final_output = str(wav_path)

    # FR-009 Loudness Normalisation (-14 LUFS / -1 dBTP)
    lufs_info = {}
    if wav_path.exists():
        try:
            _, lufs_val, gain_val, pre_pk, post_pk, raw_wav = normalize_audio_lufs(wav_path)
            lufs_info = {
                "lufs": round(lufs_val, 2),
                "gain_db": round(gain_val, 2),
                "pre_peak_db": round(pre_pk, 2),
                "post_peak_db": round(post_pk, 2),
                "raw_file": str(raw_wav)
            }
        except Exception as e:
            emit("log", component="loudness", level="warn", message=f"Loudness normalisation skipped: {e}")

    # Full-track analysis on the normalised WAV (still present before conversion).
    analysis = {}
    if wav_path.exists():
        analysis = analyze_audio(wav_path, lufs_info)

    # Format Conversion
    if target_format.lower() != "wav" and wav_path.exists():
        emit("log", component="convert", level="info", message=f"[Convert] Converting WAV to {target_format.upper()}...")
        target = wav_path.with_suffix(f".{target_format.lower()}")
        conv = convert_audio(str(wav_path), target_format, str(target))
        if "error" not in conv and Path(conv["path"]).exists():
            final_output = conv["path"]
            emit("log", component="convert", level="info", message=f"[Convert] Successfully created {target_format.upper()} ({final_output})")
            try:
                wav_path.unlink()
            except Exception:
                pass
        else:
            emit("log", component="convert", level="warn", message=f"Conversion failed: {conv.get('error')}; keeping WAV")

    # Write native tags (ID3 / MP4 / Vorbis / RIFF) into the delivered file. Identity
    # fields describe what made the track (model + seed) and group takes by song.
    identity = identity_tags(con, model_id or model_path, seed, song_title, take_number)
    prov = job_provenance(con, job_id)

    target_bpm = (prow["bpm"] if prow else None)
    target_key = (prow["music_key"] if prow else "")
    target_scale = (prow["scale"] if prow else "")
    measured_bpm = analysis.get("bpm")

    # Defeat librosa half/double-tempo octave errors: if the measurement is ~2x or ~0.5x
    # the prompt's intended tempo, snap to the ground truth.
    final_bpm = measured_bpm
    if measured_bpm and target_bpm:
        tb = float(target_bpm)
        if abs(measured_bpm - 2 * tb) < 3 or abs(measured_bpm - 0.5 * tb) < 3:
            emit("log", component="analysis", level="info",
                 message=f"Snapped octave-error BPM {measured_bpm} -> intended {tb}")
            final_bpm = tb
    if not final_bpm:
        final_bpm = target_bpm

    gen_group = {
        "model": model_id or model_path, "seed": seed, "steps": steps,
        "guidance": guidance, "duration": duration,
        "cot": cot if "cot" in controls else "",
        "style": engine_style if _engine_block(manifest).get("prompt_format") in ("tagline", "prose") else "",
        "abc_score": _read_text(sidecar_path),
        "take_number": take_number,
        "vocal": (prow["vocal"] if prow else ""),
        "time_signature": (prow["time_signature"] if prow else ""),
        "batch_id": prov.get("batch_id"),
        "songwriter_id": prov.get("songwriter_id"),
        "songwriter_revision": prov.get("songwriter_revision"),
        **adapters_used,
    }
    # Requested genre (what the prompt asked for): the preset, else the job's Songwriter or
    # template genre. Written to TCON through the ID3v1 mapping and kept in TARGET_*.
    if prow and (prow["genre"] or prow["subgenre"]):
        req_genre, req_subgenre = prow["genre"] or "", prow["subgenre"] or ""
    else:
        req_genre, req_subgenre = genre or "", subgenre or ""
    sw_meta = songwriter_metadata(prov.get("songwriter_id"), prov.get("songwriter_revision")) or {} if prov.get("songwriter_id") else {}
    if not req_genre and sw_meta.get("genre"):
        req_genre, req_subgenre = sw_meta["genre"], sw_meta.get("subgenre", "")
    target_group = {"target_bpm": target_bpm,
                    "target_key": _tkey_grammar(target_key, target_scale) or target_key,
                    "genre": req_genre, "subgenre": req_subgenre,
                    "moods": sw_meta.get("moods", ""),
                    "story": sw_meta.get("story", ""),
                    "imagery": sw_meta.get("imagery", ""),
                    "cover_prompt": sw_meta.get("cover_prompt", "")}
    dsp_group = {k: analysis[k] for k in (
        "camelot", "beat_count", "onset_rate_hz", "mood_descriptor",
        "spectral_centroid_hz", "spectral_rolloff_hz", "zero_crossing_rate",
        "rms_energy", "key", "scale") if analysis.get(k) not in (None, "")}
    norm_group = {k: analysis[k] for k in (
        "lufs", "lra_lu", "gain_db", "pre_peak_db", "post_peak_db")
        if analysis.get(k) not in (None, "")}

    tag_meta = {
        "title": song_title,
        **identity,
        "genre": id3_genres(req_genre, req_subgenre),
        "composer": model_id or model_path,
        "comment": "\n\n".join(x for x in (caption, (prow["pro_tip"] if prow else "")) if x),
        "lyrics": lyrics,
        "bpm": final_bpm,
        "key": analysis.get("key") or target_key,
        "scale": analysis.get("scale") or target_scale,
        "duration_ms": analysis.get("duration_ms"),
        # Recording date: when this take was generated.
        "year": time.strftime("%Y", time.localtime(t_start)),
        "gen": gen_group, "target": target_group, "dsp": dsp_group, "norm": norm_group,
    }
    if os.path.exists(final_output):
        tag_audio_file(final_output, tag_meta)

    size_mb = round(os.path.getsize(final_output) / (1024 * 1024), 2) if os.path.exists(final_output) else 0.0
    audio_duration = measure_audio_seconds(final_output, analysis)

    # The final audio, generation row, and job completion form one irreversible boundary.
    cur = con.cursor()
    timings_json = json.dumps(lufs_info)
    analysis_json = json.dumps(analysis) if analysis else None
    cur.execute(
        """INSERT INTO generations (job_id, prompt_id, model_id, caption, lyrics,
                                   seed, duration, steps, guidance, format, output_file,
                                   sidecar_file, size_mb, elapsed_sec, timings,
                                   analysis, analyzed_at, created_at, title, take_number,
                                   audio_duration, lora)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (job_id, prompt_id, model_id or model_path, caption, lyrics,
         seed, duration, steps, guidance, target_format, final_output,
         str(sidecar_path) if sidecar_path else None, size_mb, elapsed, timings_json,
         analysis_json,
         (os.path.getmtime(final_output) if os.path.exists(final_output) else time.time()),
         time.time(), song_title, take_number, audio_duration,
         json.dumps(adapters_used["lora"], separators=(",", ":"), sort_keys=True)
         if "lora" in adapters_used else None),
    )
    gen_id = cur.lastrowid
    if job_id:
        con.execute(
            "UPDATE jobs SET status='done', progress=1.0, output_file=?, finished_at=? WHERE id=?",
            (final_output, time.time(), job_id),
        )

    # Auto-save every generated song's prompt and metadata as a reusable template.
    plan_meta = used.get("plan") if isinstance(used.get("plan"), dict) else {}
    saved_model_params: dict[str, Any] = {}
    if steps is not None:
        saved_model_params["steps"] = steps
    if guidance is not None:
        saved_model_params["guidance"] = guidance
    if cot and "cot" in controls:
        saved_model_params["cot"] = cot
    for opt_k, opt_v in options.items():
        if opt_k not in ("steps", "guidance", "cot", "abc", "precision") and opt_v not in (None, "", "auto"):
            saved_model_params[opt_k] = opt_v

    plan_keyscale = str(plan_meta.get("keyscale") or options.get("keyscale") or "")
    tpl_key = analysis.get("key") or target_key or None
    tpl_scale = analysis.get("scale") or target_scale or None
    if not tpl_key and plan_keyscale and plan_keyscale.lower() != "auto":
        ks_parts = plan_keyscale.split()
        if ks_parts:
            tpl_key = ks_parts[0]
        if len(ks_parts) > 1:
            tpl_scale = ks_parts[1]
    tpl_bpm = final_bpm or plan_meta.get("bpm") or (options.get("bpm") if options.get("bpm") else None)
    tpl_ts = plan_meta.get("timesignature") or options.get("timesignature") or (prow["time_signature"] if prow else None)
    sw_moods = [m.strip() for m in str(sw_meta.get("moods") or "").split(",") if m.strip()]
    saved_template_id = None
    try:
        saved_template_id = save_generation_template(
            con,
            generation_id=gen_id,
            title=song_title,
            caption=caption,
            lyrics=lyrics,
            model_id=model_id or model_path,
            model_family=family,
            genre=req_genre,
            subgenre=req_subgenre,
            bpm=tpl_bpm,
            music_key=tpl_key,
            scale=tpl_scale,
            time_signature=tpl_ts,
            vocal="instrumental" if instrumental else (prow["vocal"] if prow else None),
            language=plan_meta.get("vocal_language") or None,
            instrumental=instrumental,
            duration=audio_duration or duration,
            model_params=saved_model_params,
            moods=sw_moods,
            created_at=t_start,
        )
    except Exception as tpl_err:
        emit("log", component="template", level="warn",
             message=f"Could not auto-save generated song template: {tpl_err}")

    con.commit()
    emit("log", component="db", level="info", message=f"Generation #{gen_id} recorded in database", detail=f"id={gen_id} format={target_format} size_mb={size_mb:.2f} elapsed={elapsed:.1f}s")
    if saved_template_id:
        emit("log", component="template", level="info",
             message=f"Saved prompt template #{saved_template_id} from '{song_title}'",
             detail=f"template_id={saved_template_id} family={family}")
    item = {
        "id": str(gen_id),
        "title": song_title,
        "take_number": take_number,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "model": model_id or model_path,
        "caption": caption,
        "lyrics": lyrics,
        "duration": duration,
        "audio_duration": audio_duration,
        "steps": steps,
        "guidance": guidance,
        "seed": seed,
        "output_file": final_output,
        "sidecar_file": str(sidecar_path) if sidecar_path else None,
        "format": target_format,
        "size_mb": size_mb,
        "elapsed_sec": elapsed,
        **adapters_used,
    }
    emit("complete", component="worker", level="info", output_file=final_output, format=target_format,
         size_mb=size_mb, elapsed_sec=elapsed, seed=seed,
         sidecar_file=str(sidecar_path) if sidecar_path else None,
         index=index, total=total, item=item)
    return item

# ===========================================================================
# CLI Commands
# ===========================================================================

def resolve_model(con: sqlite3.Connection, model_ref: str) -> tuple[str, str, str]:
    """Resolve model reference to (weights_path, model_id, family)."""
    # Try exact match on ID
    row = con.execute("SELECT id, weights_path, family, available, unavailable_reason FROM models WHERE id = ?", (model_ref,)).fetchone()
    if not row:
        # Try weights_path match
        row = con.execute("SELECT id, weights_path, family, available, unavailable_reason FROM models WHERE weights_path LIKE ?", (f"%{model_ref}%",)).fetchone()
    if not row:
        # Try name match
        row = con.execute("SELECT id, weights_path, family, available, unavailable_reason FROM models WHERE name LIKE ?", (f"%{model_ref}%",)).fetchone()

    if row:
        wpath = row["weights_path"]
        # If relative, verify if found on disk
        if not os.path.isabs(wpath):
            found = find_weights_path(wpath)
            if found:
                wpath = str(found.resolve())
        return wpath, row["id"], row["family"]

    # A weights folder given by path: family only when a bundled engine serves that name.
    p = Path(model_ref)
    if p.exists():
        found = engine_for(model_ref)
        return str(p.resolve()), model_ref, (found[0] if found else "")

    raise ValueError(f"Model '{model_ref}' not found in database or disk")

def cmd_init(args: argparse.Namespace) -> int:
    db_path = Path(args.db).expanduser().resolve()
    con = connect(db_path)
    user_tables = con.execute(
        "SELECT count(*) FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    ).fetchone()[0]
    if user_tables == 0:
        seed = STUDIO_DIR / "seed_studio.db"
        con.close()
        try:
            if not seed.is_file():
                raise FileNotFoundError(seed)
            for suffix in ("-wal", "-shm"):
                Path(f"{db_path}{suffix}").unlink(missing_ok=True)
            shutil.copyfile(seed, db_path)
        except FileNotFoundError:
            print(f"Seed database not found: {seed}", file=sys.stderr)
            return 1
        con = connect(db_path)
    seed_models(con)
    apply_migrations(con, db_path, CURRENT_SCHEMA_VERSION)
    print(f"Database initialized at {db_path}")
    return 0

def cmd_schema(args: argparse.Namespace) -> int:
    con = connect(args.db)
    db_file = Path(args.db).resolve()
    cur_ver = get_schema_version(con)

    if args.backup:
        bak = backup_database(db_file, cur_ver)
        print(f"Backup created: {bak} ({bak.stat().st_size / (1024*1024):.2f} MB)")
        return 0

    if args.status:
        pending = [v for v in range(cur_ver, CURRENT_SCHEMA_VERSION) if v in MIGRATIONS]
        print(f"Database:           {db_file}")
        print(f"Current version:    {cur_ver}")
        print(f"Target version:     {CURRENT_SCHEMA_VERSION}")
        print(f"Pending migrations: {len(pending)}")
        for p in pending:
            fn = MIGRATIONS[p]
            print(f"  v{p} -> v{p+1}: {fn.__name__} - {fn.__doc__ or 'No description'}")
        return 0

    if args.migrate:
        print(f"Migrating schema from v{cur_ver} to v{CURRENT_SCHEMA_VERSION}...")
        final_ver = apply_migrations(con, db_file, CURRENT_SCHEMA_VERSION)
        print(f"Schema migrated to v{final_ver}")
        return 0

    args.status = True
    return cmd_schema(args)

def cmd_render(args: argparse.Namespace) -> int:
    con = connect(args.db)
    slug = args.prompt_slug
    row = con.execute("SELECT id, title FROM prompts WHERE slug = ?", (slug,)).fetchone()
    if not row:
        print(f"Error: Prompt '{slug}' not found in database", file=sys.stderr)
        return 1

    model_id = args.model or default_model_id()
    rendered = render_for_model(con, row["id"], model_id)
    print(f"Prompt: {row['title']} (slug: {slug})")
    print(f"Model:  {model_id}")
    print("-" * 60)
    print(rendered)
    print("-" * 60)
    print(f"Length: {len(rendered)} chars, {len(rendered.split())} words")
    return 0
def cmd_estimate(args: argparse.Namespace) -> int:
    total = estimate_seconds(args.model or default_model_id(), float(args.duration))
    print(json.dumps({"total": total}, indent=2))
    return 0

def cmd_models(args: argparse.Namespace) -> int:
    con = connect(args.db)
    seed_models(con)
    rows = con.execute("SELECT id, name, family, backend, available, unavailable_reason, weights_path FROM models ORDER BY sort_order ASC").fetchall()
    print(f"{'STATUS':<6} {'ID':<35} {'FAMILY':<15} {'PATH'}")
    print("-" * 80)
    for r in rows:
        st = "OK" if r["available"] else "MISS"
        reason = f" ({r['unavailable_reason']})" if not r["available"] and r["unavailable_reason"] else ""
        print(f"{st:<6} {r['id']:<35} {r['family']:<15} {r['weights_path']}{reason}")
    return 0

def cmd_stats(args: argparse.Namespace) -> int:
    con = connect(args.db)
    prompts_n = con.execute("SELECT count(*) FROM prompts").fetchone()[0]
    segments_n = con.execute("SELECT count(*) FROM prompt_segments").fetchone()[0]
    keywords_n = con.execute("SELECT count(*) FROM keywords").fetchone()[0]
    generations_n = con.execute("SELECT count(*) FROM generations").fetchone()[0]
    jobs_n = con.execute("SELECT count(*) FROM jobs").fetchone()[0]
    models_avail = con.execute("SELECT count(*) FROM models WHERE available = 1").fetchone()[0]
    models_tot = con.execute("SELECT count(*) FROM models").fetchone()[0]
    print(f"Prompts:     {prompts_n}")
    print(f"Segments:    {segments_n}")
    print(f"Keywords:    {keywords_n}")
    print(f"Models:      {models_avail}/{models_tot} available")
    print(f"Generations: {generations_n}")
    print(f"Jobs:        {jobs_n}")
    return 0

def cmd_tokens(args: argparse.Namespace) -> int:
    con = connect(args.db)
    caption = args.caption or ""
    lyrics = args.lyrics or ""

    if args.prompt_slug:
        row = con.execute("SELECT id, title, genre FROM prompts WHERE slug = ?", (args.prompt_slug,)).fetchone()
        if row:
            caption = render_for_model(con, row["id"], default_model_id())

    tokens, method = count_prompt_tokens(caption, lyrics)
    budget = DEFAULT_PROMPT_TOKEN_BUDGET
    limit = MINIMAX_MAX_PROMPT_TOKENS
    will_trim = tokens > budget

    res = {
        "tokens": tokens,
        "method": method,
        "budget": budget,
        "limit": limit,
        "remaining": max(0, budget - tokens),
        "will_trim": will_trim,
        "caption_chars": len(caption),
        "lyrics_chars": len(lyrics)
    }

    if will_trim:
        cap, trimmed_lyr, final_toks, dropped, meth = trim_prompt_for_budget(caption, lyrics, budget)
        res["trimmed_tokens"] = final_toks
        res["dropped_lines"] = dropped
        res["trimmed_lyrics"] = trimmed_lyr

    print(json.dumps(res, indent=2))
    return 0

def cmd_loudness(args: argparse.Namespace) -> int:
    p = Path(args.input).resolve()
    if not p.exists():
        print(f"Error: File not found: {p}", file=sys.stderr)
        return 1
    norm_path, meas_lufs, gain_db, pre_pk, post_pk, raw_path = normalize_audio_lufs(p, args.target_lufs, args.target_peak)
    print(f"Input:         {p.name}")
    print(f"Original LUFS: {meas_lufs:.2f} LUFS (peak: {pre_pk:.2f} dBTP)")
    print(f"Applied Gain:  {gain_db:+.2f} dB")
    print(f"Normalised:    {norm_path.name}")
    print(f"Target LUFS:   {args.target_lufs:.2f} LUFS")
    print(f"Output Peak:   {post_pk:.2f} dBTP")
    print(f"Backup raw:    {raw_path.name}")
    return 0

def _evaluation_payload(row: sqlite3.Row | dict) -> dict:
    return {
        "generationId": int(row["generation_id"]),
        "status": row["status"],
        "melody": row["melody"],
        "arrangement": row["arrangement"],
        "musicality": row["musicality"],
        "vocal": row["vocal"],
        "instrumental": row["instrumental"],
        "mixing": row["mixing"],
        "structure": row["structure"],
        "overall": row["overall"],
        "device": row["device"],
        "evaluatorVersion": row["evaluator_version"],
        "elapsedSec": row["elapsed_sec"],
        "error": row["error"],
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
    }


_SONGBENCH_SCORES = ("melody", "arrangement", "musicality", "vocal", "instrumental", "mixing", "structure")


def record_songbench_result(con: sqlite3.Connection, generation_id: int, audio_path: Path,
                            result: dict | None = None, error: str | None = None) -> bool:
    """Store one SongBench plugin result, or its failure, for a generation in
    songbench_evaluations. The plugin has already written its SB_* tags into the file.
    Emits eval_complete/eval_failed."""
    now = time.time()
    version = str((result or {}).get("evaluator_version") or "songbench-reference-cpu-v1")
    values: list[float] = []
    if error is None:
        try:
            scores = (result or {})["scores"]
            values = [float(scores[name]) for name in _SONGBENCH_SCORES]
            overall = float((result or {})["overall"])
            if any(not math.isfinite(v) or not 1.0 <= v <= 10.0 for v in [*values, overall]):
                raise ValueError
        except (KeyError, TypeError, ValueError):
            error = "SongBench returned invalid scores"
    if error is not None:
        message = (str(error).strip() or "SongBench evaluation failed")[:240]
        con.execute(
            """INSERT INTO songbench_evaluations
                   (generation_id, status, evaluator_version, error, created_at, updated_at)
               VALUES (?, 'failed', ?, ?, ?, ?)
               ON CONFLICT(generation_id) DO UPDATE SET
                   status='failed', evaluator_version=excluded.evaluator_version,
                   error=excluded.error, updated_at=excluded.updated_at""",
            (generation_id, version, message, now, now),
        )
        con.commit()
        emit("eval_failed", component="eval", level="warn", generation_id=generation_id,
             error=message, message=message)
        return False
    con.execute(
        """INSERT INTO songbench_evaluations
               (generation_id, status, melody, arrangement, musicality, vocal, instrumental,
                mixing, structure, overall, device, evaluator_version, elapsed_sec, error,
                created_at, updated_at)
           VALUES (?, 'completed', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)
           ON CONFLICT(generation_id) DO UPDATE SET
               status='completed', melody=excluded.melody, arrangement=excluded.arrangement,
               musicality=excluded.musicality, vocal=excluded.vocal,
               instrumental=excluded.instrumental, mixing=excluded.mixing,
               structure=excluded.structure, overall=excluded.overall, device=excluded.device,
               evaluator_version=excluded.evaluator_version,
               elapsed_sec=excluded.elapsed_sec, error=NULL, updated_at=excluded.updated_at""",
        (generation_id, *values, overall, str(result.get("device") or "cpu"), version,
         float(result.get("elapsed_sec") or 0.0), now, now),
    )
    con.commit()
    if result.get("tags_written") is False:
        emit("log", component="eval", level="warn",
             message=f"SongBench could not save its tags into the file: {result.get('tag_error') or 'unknown error'}")
    row = con.execute("SELECT * FROM songbench_evaluations WHERE generation_id=?", (generation_id,)).fetchone()
    emit("eval_complete", component="eval", level="info", generation_id=generation_id,
         evaluation=_evaluation_payload(row))
    return True


def cmd_rate(args: argparse.Namespace) -> int:
    """Set or clear the listener's 0-10 rating. An MP3 gets it as its ID3 POPM frame first;
    the database is updated only after the file is. Prints one JSON object."""
    score = None if args.clear else args.rating
    try:
        if score is not None:
            score = validate_score(score)
    except ValueError as error:
        print(json.dumps({"error": str(error)}))
        return 1
    con = connect(args.db)
    apply_migrations(con, Path(args.db).resolve(), CURRENT_SCHEMA_VERSION)
    row = con.execute("SELECT output_file FROM generations WHERE id=?", (args.generation_id,)).fetchone()
    if row is None:
        print(json.dumps({"error": "Generation not found"}))
        return 2
    out = row["output_file"]
    file_changed = False
    if out and Path(out).suffix.lower() == ".mp3":
        if not Path(out).is_file():
            print(json.dumps({"error": f"Audio file is missing: {out}"}))
            return 2
        try:
            file_changed = write_rating(out, score)
        except Exception as error:  # noqa: BLE001 - reported to the app
            print(json.dumps({"error": f"Could not write the rating into {Path(out).name}: {error}"}))
            return 1
    con.execute("UPDATE generations SET user_rating=? WHERE id=?", (score, args.generation_id))
    con.commit()
    print(json.dumps({"status": "ok", "rating": score, "file_changed": file_changed}))
    return 0


def cmd_record_evaluation(args: argparse.Namespace) -> int:
    """Record a SongBench plugin result the app obtained outside the queue. Reads one JSON
    object from stdin: {"result": {...}} or {"error": "..."}."""
    con = connect(args.db)
    apply_migrations(con, Path(args.db).resolve(), CURRENT_SCHEMA_VERSION)
    row = con.execute("SELECT id, output_file FROM generations WHERE id=?", (args.generation_id,)).fetchone()
    if row is None or not row["output_file"] or not Path(row["output_file"]).is_file():
        message = "Generation not found" if row is None else "Audio file is missing"
        emit("eval_failed", component="eval", level="warn", generation_id=args.generation_id,
             error=message, message=message)
        return 2
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        payload = {"error": "SongBench returned invalid output"}
    ok = record_songbench_result(con, int(row["id"]), Path(row["output_file"]),
                                 payload.get("result"), payload.get("error"))
    if ok:
        report_songwriter_generation(con, int(row["id"]))
    return 0 if ok else 1


_post_process_requests = itertools.count(1)


def post_process(con: sqlite3.Connection, item: dict) -> bool:
    """Hand a finished song to the app, which runs the installed plugins and replies on
    stdin with their results. Returns False once the app has gone (stdin closed)."""
    request = next(_post_process_requests)
    generation_id = int(item["id"])
    emit("post_process", component="worker", level="info", request=request,
         generation_id=generation_id, output_file=item["output_file"])
    while True:
        line = sys.stdin.readline()
        if not line:
            emit("log", component="worker", level="warn",
                 message="Plugin host closed; continuing without plugins")
            return False
        try:
            reply = json.loads(line)
        except ValueError:
            continue
        if isinstance(reply, dict) and reply.get("request") == request:
            break
    songbench = reply.get("songbench")
    if isinstance(songbench, dict):
        record_songbench_result(con, generation_id, Path(item["output_file"]),
                                songbench.get("result"), songbench.get("error"))
    return True


def report_songwriter_generation(con: sqlite3.Connection, generation_id: int) -> str:
    """POST one metadata-only completion. Returns "completed", "failed" (kept for retry at the
    next worker start) or "unreachable" (Songwriter did not answer)."""
    row = con.execute(
        """SELECT g.*, j.params, e.status AS eval_status, e.melody, e.arrangement,
                  e.musicality, e.vocal, e.instrumental, e.mixing, e.structure,
                  e.overall, e.device, e.evaluator_version, e.elapsed_sec AS eval_elapsed,
                  e.error AS eval_error
           FROM generations g
           LEFT JOIN jobs j ON j.id = g.job_id
           LEFT JOIN songbench_evaluations e ON e.generation_id = g.id
           WHERE g.id=?""",
        (generation_id,),
    ).fetchone()
    if row is None or not row["songwriter_id"] or row["songwriter_report_status"] == "completed":
        return "completed"  # nothing to report, or already accepted (no re-POST on re-evaluation)

    evaluation: dict[str, object] | None
    if row["eval_status"] == "completed":
        evaluation = {
            "status": "completed",
            "evaluator_version": row["evaluator_version"],
            "device": row["device"],
            "elapsed_sec": row["eval_elapsed"],
            "scores": {
                "melody": row["melody"], "arrangement": row["arrangement"],
                "musicality": row["musicality"], "vocal": row["vocal"],
                "instrumental": row["instrumental"], "mixing": row["mixing"],
                "structure": row["structure"],
            },
            "overall": row["overall"],
        }
    elif row["eval_status"] == "failed":
        evaluation = {
            "status": "failed",
            "evaluator_version": row["evaluator_version"] or "songbench-reference-cpu-v1",
            "elapsed_sec": row["eval_elapsed"] or 0.0,
            "error": (row["eval_error"] or "SongBench evaluation failed")[:240],
            "retryable": True,
        }
    else:
        evaluation = None  # SongBench is not installed or was not run

    params = json.loads(row["params"] or "{}")
    # Rows before build 33 have no stored guidance; the job's own settings always do.
    guidance = row["guidance"] if row["guidance"] is not None else params.get("guidance")
    found = engine_for(row["model_id"] or "")
    family_row = con.execute("SELECT family FROM models WHERE id = ?", (row["model_id"],)).fetchone()
    model_family = family_row["family"] if family_row else (found[0] if found else "")
    has_cot = "cot" in engine_controls(found[1] if found else {})
    payload = {
        "source": {"song_id": row["songwriter_id"], "song_revision": row["songwriter_revision"]},
        "client": {
            "generation_id": str(row["id"]),
            "generation_uuid": row["songwriter_generation_uuid"],
            "app_version": "2.0",
        },
        "status": "completed",
        "completed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(row["created_at"])),
        "generation": {
            "model_id": row["model_id"],
            "model_family": model_family,
            "seed": row["seed"],
            "duration_requested_sec": row["duration"],
            "duration_actual_sec": row["audio_duration"],
            "steps": row["steps"],
            **({"guidance": float(guidance)} if guidance is not None else {}),
            "cot_mode": params.get("cot") if has_cot else None,
            "output_format": row["format"],
            "elapsed_sec": row["elapsed_sec"],
        },
        "evaluation": evaluation,
    }
    base = os.environ.get("SONGWRITER_API_URL", "http://127.0.0.1:8000").rstrip("/")
    token = os.environ.get("SONGWRITER_API_TOKEN", "musicstudio")
    url = f"{base}/v1/songs/{row['songwriter_id']}/generations"
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, separators=(",", ":")).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Idempotency-Key": row["songwriter_generation_uuid"],
        },
    )
    def failed(message: str) -> None:
        con.execute(
            "UPDATE generations SET songwriter_report_status='failed', songwriter_report_error=? WHERE id=?",
            (message[:240], generation_id),
        )
        con.commit()
        emit("log", component="worker", level="warn", message="Songwriter report deferred", detail=message[:240])

    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            result = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        # Keep str(error) first ("HTTP Error 404: Not Found"); retry selection matches on it.
        body = error.read().decode("utf-8", "replace").strip()
        failed(f"{error}; {body}" if body else str(error))
        return "failed"
    except (urllib.error.URLError, OSError, ValueError) as error:
        failed(str(error).strip() or "Songwriter report failed")
        return "failed" if isinstance(error, ValueError) else "unreachable"
    con.execute(
        """UPDATE generations SET songwriter_report_status='completed',
                  songwriter_remote_generation_id=?, songwriter_report_error=NULL
           WHERE id=?""",
        (result.get("generation_id"), generation_id),
    )
    con.commit()
    emit("log", component="worker", level="info", message="Reported generation to Songwriter",
         detail=f"song={row['songwriter_id']} generation={generation_id}")
    return "completed"


def retry_songwriter_reports(con: sqlite3.Connection) -> None:
    """Resend up to 20 failed reports, oldest first. A song Songwriter no longer has (404)
    is not retried; if Songwriter does not answer, the rest wait for the next worker start
    instead of each waiting for its own timeout."""
    rows = con.execute(
        """SELECT id FROM generations
           WHERE songwriter_id IS NOT NULL AND songwriter_report_status='failed'
             AND coalesce(songwriter_report_error, '') NOT LIKE 'HTTP Error 404%'
           ORDER BY created_at LIMIT 20"""
    ).fetchall()
    for row in rows:
        if report_songwriter_generation(con, int(row["id"])) == "unreachable":
            break


def cmd_loras(args: argparse.Namespace) -> int:
    try:
        if args.lora_command == "list":
            result = music_loras.list_loras(DEFAULT_HOME)
        elif args.lora_command == "install":
            result = music_loras.install(DEFAULT_HOME, family=args.family, file=args.file,
                                         name=args.name, catalog_id=args.catalog)
        elif args.lora_command == "install-pack":
            result = music_loras.install_family_pack(DEFAULT_HOME, args.family)
        else:
            result = music_loras.remove(DEFAULT_HOME, args.id)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (OSError, ValueError) as error:
        print(str(error).splitlines()[0], file=sys.stderr)
        return 1


def _songwriter_env() -> tuple[str | None, str | None]:
    url = os.environ.get("SONGWRITER_API_URL", "").strip().rstrip("/")
    token = os.environ.get("SONGWRITER_API_TOKEN", "").strip()
    return (url or None), (token or None)


def cmd_plugins(args: argparse.Namespace) -> int:
    if args.plugins_command == "list":
        plugins = discover_plugins(PLUGINS_DIR, PLUGIN_BUNDLE_DIR)
        print(json.dumps(plugins, indent=2))
        return 0
    return 1


def cmd_post_process(args: argparse.Namespace) -> int:
    con = connect(args.db)
    apply_migrations(con, Path(args.db).resolve(), CURRENT_SCHEMA_VERSION)
    try:
        # Default to all installed post-processing plugins when user invokes `post-process` with no plugin flag.
        raw_spec = args.plugins
        if raw_spec is None and not args.songbench and not args.cover_art:
            raw_spec = "all"
        plugin_ids = resolve_plugin_selection(
            raw_spec,
            plugins_dir=PLUGINS_DIR,
            bundle_dir=PLUGIN_BUNDLE_DIR,
            songbench=bool(args.songbench),
            cover_art=bool(args.cover_art),
        )
        if not plugin_ids:
            emit("post_process_complete", component="plugin", level="info",
                 plugins=[], total_items=0, stages={}, message="No post-processing plugins selected or installed")
            return 0

        items: list[dict[str, Any]] = []
        seen_paths: set[str] = set()

        # 1. Explicit --generation-ids (supports comma-separated and/or repeatable)
        gen_ids: list[int] = []
        for raw_chunk in (args.generation_ids or []):
            for tok in str(raw_chunk).split(","):
                tok = tok.strip()
                if not tok:
                    continue
                try:
                    gen_ids.append(int(tok))
                except ValueError as err:
                    raise ValueError(f"Invalid generation id: {tok}") from err

        if gen_ids:
            placeholders = ",".join("?" for _ in gen_ids)
            rows = con.execute(
                f"SELECT id, output_file FROM generations WHERE id IN ({placeholders}) ORDER BY id ASC",
                gen_ids,
            ).fetchall()
            found_ids = {int(r["id"]) for r in rows}
            missing_ids = [gid for gid in gen_ids if gid not in found_ids]
            if missing_ids:
                emit("log", component="plugin", level="warn",
                     message=f"Generation id(s) not found: {', '.join(map(str, missing_ids))}")
            for row in rows:
                out_file = str(row["output_file"] or "")
                if out_file and Path(out_file).is_file() and out_file not in seen_paths:
                    seen_paths.add(out_file)
                    items.append({"id": int(row["id"]), "output_file": out_file})

        # 2. Explicit --audio file paths
        for raw_audio in (args.audio or []):
            audio_path = Path(raw_audio).expanduser().resolve()
            if not audio_path.is_file():
                raise ValueError(f"Audio file not found: {audio_path}")
            key = str(audio_path)
            if key in seen_paths:
                continue
            seen_paths.add(key)
            row = con.execute(
                "SELECT id FROM generations WHERE output_file = ? ORDER BY id DESC LIMIT 1",
                (key,),
            ).fetchone()
            items.append({"id": int(row["id"]) if row else None, "output_file": key})

        # 3. --missing: discover existing generations lacking scores or embedded cover art
        if args.missing:
            rows = con.execute(
                """SELECT g.id, g.output_file, e.status AS eval_status
                   FROM generations g
                   LEFT JOIN songbench_evaluations e ON e.generation_id = g.id
                   WHERE trim(COALESCE(g.output_file, '')) != ''
                   ORDER BY g.created_at DESC, g.id DESC"""
            ).fetchall()
            limit = int(args.limit or 0)
            for row in rows:
                out_file = str(row["output_file"])
                if out_file in seen_paths:
                    continue
                p = Path(out_file)
                if not p.is_file():
                    continue
                needs_sb = "songbench" in plugin_ids and row["eval_status"] != "completed"
                needs_cover = "coverartgen" in plugin_ids and not has_embedded_cover(p)
                if needs_sb or needs_cover:
                    seen_paths.add(out_file)
                    items.append({
                        "id": int(row["id"]),
                        "output_file": out_file,
                        "_eval_status": row["eval_status"],
                    })
                    if limit > 0 and len(items) >= limit:
                        break

        if not gen_ids and not (args.audio or []) and not args.missing:
            raise ValueError("Specify --generation-ids, --audio, or --missing")

        if not items:
            emit("post_process_complete", component="plugin", level="info",
                 plugins=plugin_ids, total_items=0, stages={}, message="No matching audio tracks to process")
            return 0

        sw_url, sw_token = _songwriter_env()
        # Run each plugin stage only on items that actually need it (unless --force is set).
        combined_stages: dict[str, Any] = {}
        for pid in plugin_ids:
            if args.force:
                stage_items = items
            elif pid == "songbench":
                stage_items = []
                for it in items:
                    gid = it.get("id")
                    if gid is None:
                        stage_items.append(it)
                        continue
                    erow = con.execute(
                        "SELECT status FROM songbench_evaluations WHERE generation_id = ?",
                        (int(gid),),
                    ).fetchone()
                    if not erow or erow["status"] != "completed":
                        stage_items.append(it)
            elif pid == "coverartgen":
                stage_items = [it for it in items if not has_embedded_cover(Path(it["output_file"]))]
            else:
                stage_items = items

            if not stage_items:
                combined_stages[pid] = {"ok": 0, "failed": 0, "skipped": len(items), "elapsed_sec": 0.0}
                continue
            stage_summary = run_plugin_batch(
                con,
                plugin_ids=[pid],
                items=stage_items,
                plugins_dir=PLUGINS_DIR,
                bundle_dir=PLUGIN_BUNDLE_DIR,
                emit=emit,
                record_songbench_fn=record_songbench_result,
                report_songwriter_fn=report_songwriter_generation,
                songwriter_url=sw_url,
                songwriter_token=sw_token,
                cover_size=args.cover_size,
            )
            combined_stages[pid] = stage_summary["stages"].get(pid, {})

        emit(
            "post_process_complete",
            component="plugin",
            level="info",
            plugins=plugin_ids,
            total_items=len(items),
            stages=combined_stages,
        )
        return 0
    finally:
        con.close()


def cmd_generate(args: argparse.Namespace) -> int:
    global OUTPUT_DIR
    if args.output_dir:
        OUTPUT_DIR = Path(args.output_dir).resolve()

    count = int(getattr(args, "count", 1) or 1)
    if count < 1:
        raise ValueError("--count must be at least 1")

    plugin_ids = resolve_plugin_selection(
        getattr(args, "plugins", "none"),
        plugins_dir=PLUGINS_DIR,
        bundle_dir=PLUGIN_BUNDLE_DIR,
        songbench=bool(getattr(args, "songbench", False)),
        cover_art=bool(getattr(args, "cover_art", False)),
    )

    con = connect(args.db)
    apply_migrations(con, args.db, target_version=CURRENT_SCHEMA_VERSION)
    seed_models(con)

    wpath, mid, fam = resolve_model(con, args.model or default_model_id())
    found = engine_for(mid) or (engine_for(fam) if fam else None)
    controls = engine_controls(found[1]) if found else {}

    extra_options: dict[str, Any] = {}
    for raw_opt in (getattr(args, "option", None) or []):
        if "=" not in raw_opt:
            raise ValueError(f"Invalid --option '{raw_opt}': expected KEY=VALUE")
        k, v = raw_opt.split("=", 1)
        k = k.strip()
        v = v.strip()
        ctrl = controls.get(k)
        if ctrl and ctrl.get("type") == "number":
            step = ctrl.get("step")
            extra_options[k] = int(round(float(v))) if (step == 1 or isinstance(ctrl.get("default"), int)) else float(v)
        else:
            extra_options[k] = v

    if getattr(args, "bpm", None) is not None:
        extra_options["bpm"] = int(args.bpm)
    if getattr(args, "keyscale", None):
        ks = str(args.keyscale).strip()
        # Normalize ASCII flats (e.g. "Eb minor" -> "E♭ minor") to match ACE Music manifest choices.
        if ks.lower() != "auto":
            parts = ks.split()
            if len(parts) >= 2:
                root = parts[0]
                if len(root) == 2 and root[1] == "b":
                    root = root[0].upper() + "\u266d"
                ks = f"{root} {parts[1].lower()}"
        extra_options["keyscale"] = ks
    if getattr(args, "timesignature", None):
        ts = str(args.timesignature).strip()
        ts_map = {"2/4": "2", "3/4": "3", "4/4": "4", "6/8": "6"}
        extra_options["timesignature"] = ts_map.get(ts, ts)

    strengths = {}
    for item in args.lora_strength:
        try:
            stage, value = item.split("=", 1)
            if stage in strengths:
                raise ValueError("Duplicate LoRA stage")
            strengths[stage] = float(value)
        except ValueError as error:
            raise ValueError(f"Invalid LoRA strength: {item}") from error
    if strengths and not args.lora:
        raise ValueError("--lora-strength requires --lora")
    guidance = args.guidance if args.guidance is not None else args.cfg_scale
    caption = args.caption or args.style or "Indie pop acoustic"
    lora_spec = {"id": args.lora, "strengths": strengths} if args.lora else None

    status_path = Path(f"{Path(args.db).expanduser().resolve()}.direct-generation.json")
    status = {"pid": os.getpid(), "title": args.title or "Untitled",
              "model": mid, "started_at": time.time()}
    temporary_status = status_path.with_name(f"{status_path.name}.{os.getpid()}.tmp")
    generated_items: list[dict[str, Any]] = []
    try:
        temporary_status.write_text(json.dumps(status), encoding="utf-8")
        temporary_status.replace(status_path)

        # Stage 1: Audio generation. When generating multiple takes (--count > 1),
        # keep one persistent EngineSession warm across all takes, then unload & shut down
        # the music model cleanly before any post-processing plugins load.
        with contextlib.ExitStack() as stack:
            engine_session = (
                stack.enter_context(EngineSession(engines_dir=ENGINES_DIR, bundle_dir=ENGINE_BUNDLE_DIR, emit=emit))
                if count > 1 else None
            )
            for idx in range(count):
                take_seed = (args.seed + idx) if args.seed is not None else secrets.randbelow(1_000_000_000)
                item = generate_one(
                    con,
                    model_path=wpath,
                    caption=caption,
                    lyrics=args.lyrics or "",
                    duration=args.duration,
                    steps=args.steps,
                    guidance=guidance,
                    seed=take_seed,
                    target_format=args.format,
                    model_id=mid,
                    family=fam,
                    cot=args.cot,
                    abc_file=args.abc_file,
                    extra_options=extra_options or None,
                    index=idx + 1,
                    total=count,
                    title=args.title,
                    lora=lora_spec,
                    engine_session=engine_session,
                )
                generated_items.append(item)

        # Stage 2+: Staged post-processing plugins (each plugin loads once for all takes, then unloads).
        if plugin_ids and generated_items:
            sw_url, sw_token = _songwriter_env()
            run_plugin_batch(
                con,
                plugin_ids=plugin_ids,
                items=generated_items,
                plugins_dir=PLUGINS_DIR,
                bundle_dir=PLUGIN_BUNDLE_DIR,
                emit=emit,
                record_songbench_fn=record_songbench_result,
                report_songwriter_fn=report_songwriter_generation,
                songwriter_url=sw_url,
                songwriter_token=sw_token,
                cover_size=int(getattr(args, "cover_size", 1024) or 1024),
            )
    finally:
        try:
            active = json.loads(status_path.read_text(encoding="utf-8"))
            if active.get("pid") == os.getpid():
                status_path.unlink()
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            pass
        temporary_status.unlink(missing_ok=True)
        con.close()
    return 0


def cmd_plan(args: argparse.Namespace) -> int:
    """Compose a symbolic ABC score plan (`music.plan`) without rendering audio."""
    con = connect(args.db)
    apply_migrations(con, args.db, target_version=CURRENT_SCHEMA_VERSION)
    seed_models(con)

    wpath, mid, fam = resolve_model(con, args.model or default_model_id())
    found = engine_for(mid) or (engine_for(fam) if fam else None)
    manifest = found[1] if found else {}
    if not fam and found:
        fam = found[0]
    controls = engine_controls(manifest)

    strengths = {}
    for item in args.lora_strength:
        try:
            stage, value = item.split("=", 1)
            if stage in strengths:
                raise ValueError("Duplicate LoRA stage")
            strengths[stage] = float(value)
        except ValueError as error:
            raise ValueError(f"Invalid LoRA strength: {item}") from error

    lora_sel = {"id": args.lora, "strengths": strengths} if args.lora else None
    seed = args.seed if args.seed is not None else secrets.randbelow(1_000_000_000)
    cot_values = (controls.get("cot") or {}).get("values") or ["full", "melody", "off"]
    cot = args.cot if args.cot != "off" else ("melody" if "melody" in cot_values else "full")
    guidance = args.guidance
    if "guidance" in controls:
        guidance = chosen_control(manifest, "guidance", guidance)
        if guidance is not None:
            guidance = float(guidance)

    variant_options = found[2].get("options") if found else None
    options: dict[str, Any] = dict(variant_options) if isinstance(variant_options, dict) else {}
    options["cot"] = cot
    if guidance is not None and "guidance" in controls:
        options["guidance"] = guidance
    if args.time_wish_sec and "time_wish_sec" in controls:
        options["time_wish_sec"] = float(args.time_wish_sec)

    lyrics_in = args.lyrics or ""
    instrumental = lyrics_in.strip().lower() in ("", "[instrumental]")
    caption = args.caption or "Indie pop acoustic"

    with contextlib.ExitStack() as locks:
        descriptors = (
            {"lora": locks.enter_context(music_loras.resolve(DEFAULT_HOME, lora_sel, fam))}
            if lora_sel is not None else {}
        )
        reply = run_engine_plan(
            family=fam, emit=emit, engines_dir=ENGINES_DIR, bundle_dir=ENGINE_BUNDLE_DIR,
            params={
                "caption": caption, "lyrics": lyrics_in, "instrumental": instrumental,
                "seed": int(seed), "preset": "default", "options": options,
                "model_dir": str(wpath), "models_dir": str(MODELS_DIR),
                **descriptors,
            },
        )
    emit(
        "plan_complete",
        abc=reply["abc"],
        cot=reply["cot"],
        seed=int(reply["seed"]),
        elapsed_sec=reply["elapsed_sec"],
        truncated=bool(reply.get("truncated")),
    )
    return 0


def cmd_worker(args: argparse.Namespace) -> int:
    global OUTPUT_DIR
    if args.output_dir:
        OUTPUT_DIR = Path(args.output_dir).resolve()

    cli_plugins = resolve_plugin_selection(
        getattr(args, "plugins", "none"),
        plugins_dir=PLUGINS_DIR,
        bundle_dir=PLUGIN_BUNDLE_DIR,
        songbench=bool(getattr(args, "songbench", False)),
        cover_art=bool(getattr(args, "cover_art", False)),
    )
    batch_plugins = bool(getattr(args, "batch_plugins", False))
    cover_size = int(getattr(args, "cover_size", 1024) or 1024)
    if args.post_process and cli_plugins:
        raise ValueError("Cannot combine --post-process (app host) with CLI --plugins/--songbench/--cover-art")

    con = connect(args.db)
    apply_migrations(con, Path(args.db).resolve(), CURRENT_SCHEMA_VERSION)
    seed_models(con)
    retry_songwriter_reports(con)
    # With --post-process the app runs the installed plugins (SongBench, CoverArtGen) after each
    # song and replies on stdin; with CLI --plugins/--songbench/--cover-art the worker runs them
    # directly (either per-song or staged at the end when --batch-plugins is enabled).
    plugin_host = bool(args.post_process)
    interrupted = con.execute(
        """UPDATE songbench_evaluations
           SET status='failed', error='Evaluation interrupted; retry available', updated_at=?
           WHERE status IN ('installing','evaluating')""",
        (time.time(),),
    ).rowcount
    # A freshly started worker means nothing is actually running. Any job left in
    # 'running' is orphaned by a worker that died mid-job; requeue it so it retries
    # instead of wedging the queue (the UI cannot clear a 'running' row).
    reclaimed = con.execute(
        "UPDATE jobs SET status='queued', started_at=NULL WHERE status='running'"
    ).rowcount
    con.commit()
    if reclaimed:
        emit("log", component="worker", level="info",
             message=f"Requeued {reclaimed} orphaned running job(s)")
    if interrupted:
        emit("log", component="eval", level="warn",
             message=f"Marked {interrupted} interrupted evaluation(s) retryable")
    idle_since = None
    done = 0
    pending_plugin_items: list[dict[str, Any]] = []
    # Reuse a warm EngineSession when running standalone CLI batch mode (no per-song external plugin host).
    use_warm_engine = not plugin_host and (batch_plugins or not cli_plugins)

    emit("log", component="worker", level="info", message="Starting job queue consumer")

    with contextlib.ExitStack() as stack:
        engine_session = (
            stack.enter_context(EngineSession(engines_dir=ENGINES_DIR, bundle_dir=ENGINE_BUNDLE_DIR, emit=emit))
            if use_warm_engine else None
        )
        while True:
            row = con.execute(
                "SELECT * FROM jobs WHERE status='queued' ORDER BY position ASC, id ASC LIMIT 1"
            ).fetchone()

            if not row:
                if idle_since is None:
                    idle_since = time.time()
                    emit("queue_idle", component="queue", level="debug", processed=done)
                elif time.time() - idle_since >= 1.0:
                    # Unload music engine cleanly before running staged post-processing plugins.
                    if engine_session is not None:
                        engine_session.close()
                    if cli_plugins and batch_plugins and pending_plugin_items:
                        sw_url, sw_token = _songwriter_env()
                        run_plugin_batch(
                            con,
                            plugin_ids=cli_plugins,
                            items=pending_plugin_items,
                            plugins_dir=PLUGINS_DIR,
                            bundle_dir=PLUGIN_BUNDLE_DIR,
                            emit=emit,
                            record_songbench_fn=record_songbench_result,
                            report_songwriter_fn=report_songwriter_generation,
                            songwriter_url=sw_url,
                            songwriter_token=sw_token,
                            cover_size=cover_size,
                        )
                        pending_plugin_items.clear()
                    emit("log", component="worker", level="info", message="Queue drained; worker exiting")
                    con.close()
                    return 0
                time.sleep(0.25)
                continue

            idle_since = None
            emit("log", component="worker", level="info", message=f"Claimed job #{row['id']}", detail=f"seed={row['seed']} model={row['model_id']}")
            con.execute("UPDATE jobs SET status='running', started_at=? WHERE id=?",
                        (time.time(), row["id"]))
            con.commit()

            params = json.loads(row["params"] or "{}")
            try:
                wpath, mid, fam = resolve_model(con, row["model_id"])
                found = engine_for(mid)
                manifest = found[1] if found else {}
                cot = params.get("cot")
                if cot is None and "cot" in engine_controls(manifest):
                    cot = control_default(manifest, "cot")
                item = generate_one(
                    con,
                    model_path=wpath,
                    caption=row["caption"],
                    lyrics=row["lyrics"] or "",
                    duration=float(params.get("duration", 60.0)),
                    steps=params.get("steps"),
                    guidance=params.get("guidance"),
                    seed=int(row["seed"] or 0),
                    target_format=str(params.get("format", "mp3")),
                    model_id=mid,
                    family=fam,
                    cot=str(cot or ""),
                    abc_file=params.get("abc_file"),
                    extra_options=params.get("options") if isinstance(params.get("options"), dict) else None,
                    lora=params.get("lora"),
                    prompt_id=row["prompt_id"],
                    job_id=row["id"],
                    index=done + 1,
                    total=1,
                    title=params.get("title") or params.get("songwriter_title"),
                    genre=params.get("genre"),
                    subgenre=params.get("subgenre"),
                    engine_session=engine_session,
                )
                songwriter_id = params.get("songwriter_id")
                if songwriter_id:
                    con.execute(
                        """UPDATE generations SET songwriter_id=?, songwriter_revision=?,
                                  songwriter_generation_uuid=?, songwriter_report_status='pending'
                           WHERE id=?""",
                        (songwriter_id, params.get("songwriter_revision"),
                         str(uuid.uuid4()), int(item["id"])),
                    )
                    con.commit()
                if plugin_host:
                    plugin_host = post_process(con, item)
                elif cli_plugins:
                    if batch_plugins:
                        pending_plugin_items.append(item)
                    else:
                        sw_url, sw_token = _songwriter_env()
                        run_plugin_batch(
                            con,
                            plugin_ids=cli_plugins,
                            items=[item],
                            plugins_dir=PLUGINS_DIR,
                            bundle_dir=PLUGIN_BUNDLE_DIR,
                            emit=emit,
                            record_songbench_fn=record_songbench_result,
                            report_songwriter_fn=report_songwriter_generation,
                            songwriter_url=sw_url,
                            songwriter_token=sw_token,
                            cover_size=cover_size,
                        )
                if not (cli_plugins and batch_plugins and "songbench" in cli_plugins):
                    report_songwriter_generation(con, int(item["id"]))
                done += 1
            except Exception as e:
                con.execute("UPDATE jobs SET status='error', error=?, finished_at=? WHERE id=?",
                            (str(e), time.time(), row["id"]))
                con.commit()
                emit("error", message=f"Job {row['id']} failed: {e}")

def cmd_convert(args: argparse.Namespace) -> int:
    # --tags-from lets an export (e.g. a plugin render in a temp WAV) inherit the
    # original track's metadata instead of the untagged intermediate's.
    src_tags = read_audio_tags(args.tags_from or args.input)
    res = convert_audio(args.input, args.format, args.output)
    if "error" not in res and src_tags and os.path.exists(res.get("path", "")):
        tag_audio_file(res["path"], src_tags)
    print(json.dumps(res))
    return 0 if "error" not in res else 1

def cmd_tags(args: argparse.Namespace) -> int:
    """Read tags as JSON, or write tags from a JSON blob (two-way DB<->file sync)."""
    path = Path(args.input).expanduser().resolve()
    if not path.exists():
        print(json.dumps({"error": f"File not found: {path}"}))
        return 1
    if args.write:
        try:
            meta = json.loads(args.write)
        except json.JSONDecodeError as e:
            print(json.dumps({"error": f"Invalid --write JSON: {e}"}))
            return 1
        ok = tag_audio_file(path, meta)
        print(json.dumps({"status": "ok" if ok else "failed", "path": str(path)}))
        return 0 if ok else 1
    tags = read_audio_tags(path)
    tags["path"] = str(path)
    tags["mtime"] = os.path.getmtime(path)
    print(json.dumps(tags, default=str))
    return 0


def cmd_reconcile(args: argparse.Namespace) -> int:
    """Reconcile DB <-> file: re-read tags+analysis for rows whose file is newer than
    analyzed_at (or never analyzed). File tags win on conflict. Backfills pre-existing
    files. Prints a JSON summary."""
    con = connect(args.db)
    apply_migrations(con, Path(args.db).resolve(), CURRENT_SCHEMA_VERSION)
    rows = con.execute(
        "SELECT id, output_file, analyzed_at FROM generations ORDER BY created_at DESC"
    ).fetchall()
    updated = 0
    missing = 0
    for row in rows:
        out = row["output_file"]
        if not out or not os.path.exists(out):
            missing += 1
            continue
        mtime = os.path.getmtime(out)
        analyzed_at = row["analyzed_at"]
        if analyzed_at is not None and mtime <= analyzed_at + 1e-6:
            continue   # DB already current with the file
        seconds = measure_audio_seconds(out)
        tags = read_audio_tags(out)
        if not tags:
            # No tags to merge; still mark reconciled so we don't re-scan each time.
            con.execute(
                "UPDATE generations SET analyzed_at=?, audio_duration=COALESCE(?, audio_duration) WHERE id=?",
                (mtime, seconds, row["id"]),
            )
            updated += 1
            continue
        # Flatten groups into one analysis dict (dsp/norm/sb/gen/target already nested).
        con.execute(
            "UPDATE generations SET analysis=?, analyzed_at=?, "
            "audio_duration=COALESCE(?, audio_duration) WHERE id=?",
            (json.dumps(tags, default=str), mtime, seconds, row["id"]),
        )
        updated += 1
    con.commit()
    print(json.dumps({"status": "ok", "scanned": len(rows), "updated": updated, "missing": missing}))
    return 0


def cmd_retag(args: argparse.Namespace) -> int:
    """Rewrite identity, provenance and genre tags on existing generations from the DB,
    fixing files that older builds tagged "MusicStudio" or left without a genre. Audio and
    all other tags are kept. Prints a JSON summary."""
    con = connect(args.db)
    apply_migrations(con, Path(args.db).resolve(), CURRENT_SCHEMA_VERSION)
    known = catalog_spellings(con)
    rows = con.execute(
        "SELECT id, job_id, model_id, seed, title, take_number, caption, sidecar_file, "
        "output_file, created_at, lora FROM generations ORDER BY created_at"
    ).fetchall()
    updated = failed = missing = no_genre = 0
    songwriter_down = False
    for row in rows:
        out = row["output_file"]
        if not out or not os.path.exists(out):
            missing += 1
            continue
        meta = read_audio_tags(out)
        title = row["title"] or meta.get("title") or "Untitled"
        meta["title"] = title
        meta.update(identity_tags(con, row["model_id"], row["seed"], title, row["take_number"]))
        if row["created_at"]:
            meta["year"] = time.strftime("%Y", time.localtime(row["created_at"]))
        prov = job_provenance(con, row["job_id"])
        found = engine_for(row["model_id"] or "")
        manifest = found[1] if found else {}
        tagline = _engine_block(manifest).get("prompt_format") in ("tagline", "prose")
        gen = {k: v for k, v in (meta.get("gen") or {}).items() if k != "generation_params"}
        gen.update({k: v for k, v in {
            "model": row["model_id"], "seed": row["seed"],
            "cot": prov.get("cot") if "cot" in engine_controls(manifest) else None,
            "style": caption_to_style(row["caption"] or "") if tagline else None,
            "abc_score": _read_text(row["sidecar_file"]),
            "batch_id": prov.get("batch_id"),
            "songwriter_id": prov.get("songwriter_id"),
            "songwriter_revision": prov.get("songwriter_revision"),
        }.items() if v not in (None, "")})
        if row["lora"]:
            gen["lora"] = json.loads(row["lora"])
        else:
            gen.pop("lora", None)
        gen.pop("particle", None)
        meta["gen"] = gen
        # Requested genre and visual direction: the job, else Songwriter, else the prompt.
        req = (prov.get("genre") or "", prov.get("subgenre") or "")
        sw_meta: dict = {}
        if prov.get("songwriter_id") and not songwriter_down:
            fetched = songwriter_metadata(prov.get("songwriter_id"), prov.get("songwriter_revision"))
            songwriter_down = fetched is None
            sw_meta = fetched or {}
            if not req[0] and sw_meta.get("genre"):
                req = (sw_meta["genre"], sw_meta.get("subgenre", ""))
        if not req[0]:
            req = genre_from_caption(row["caption"], known)
        meta["genre"] = id3_genres(*req)
        target_extra = {k: sw_meta[k] for k in ("moods", "story", "imagery", "cover_prompt") if sw_meta.get(k)}
        if req[0] or target_extra:
            base_target = {**(meta.get("target") or {}), **target_extra}
            if req[0]:
                base_target.update({"genre": req[0], "subgenre": req[1]})
            meta["target"] = base_target
        if not req[0]:
            no_genre += 1  # no job, Songwriter or prompt genre
        if tag_audio_file(out, meta):
            updated += 1
        else:
            failed += 1
    print(json.dumps({"status": "ok" if not failed else "partial", "scanned": len(rows),
                      "updated": updated, "failed": failed, "missing": missing,
                      "no_genre": no_genre}))
    return 0 if not failed else 1


def render_spectrogram(audio_path: Path, out_png: Path, *, width: int = 900, height: int = 320) -> Path:
    """Render a mel-spectrogram PNG (librosa -> matplotlib Agg). Headless, cached by caller."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import librosa
    import librosa.display
    import numpy as np

    y, sr = librosa.load(str(audio_path), sr=22050, mono=True)
    mel = librosa.feature.melspectrogram(y=y, sr=sr, n_mels=128, fmax=sr // 2)
    mel_db = librosa.power_to_db(mel, ref=np.max)

    dpi = 100
    fig, ax = plt.subplots(figsize=(width / dpi, height / dpi), dpi=dpi)
    librosa.display.specshow(mel_db, sr=sr, x_axis="time", y_axis="mel",
                             fmax=sr // 2, ax=ax, cmap="magma")
    ax.set_facecolor("#1a1b26")
    fig.patch.set_facecolor("#1a1b26")
    for spine in ax.spines.values():
        spine.set_color("#565f89")
    ax.tick_params(colors="#a9b1d6", labelsize=7)
    ax.xaxis.label.set_color("#a9b1d6")
    ax.yaxis.label.set_color("#a9b1d6")
    ax.xaxis.label.set_size(8)
    ax.yaxis.label.set_size(8)
    fig.tight_layout(pad=0.4)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(str(out_png), facecolor=fig.get_facecolor())
    plt.close(fig)
    return out_png


def cmd_spectrogram(args: argparse.Namespace) -> int:
    """Render (and cache) a mel-spectrogram PNG next to the audio; print its path as JSON."""
    path = Path(args.input).expanduser().resolve()
    if not path.exists():
        print(json.dumps({"error": f"File not found: {path}"}))
        return 1
    out_png = Path(args.output).expanduser().resolve() if args.output else \
        path.with_name(f".{path.stem}.spectrogram.png")
    # Cache: reuse unless the audio is newer than the PNG.
    if out_png.exists() and not args.force and \
            os.path.getmtime(out_png) >= os.path.getmtime(path):
        print(json.dumps({"status": "cached", "path": str(out_png)}))
        return 0
    try:
        render_spectrogram(path, out_png)
    except Exception as e:
        print(json.dumps({"error": f"Spectrogram render failed: {e}"}))
        return 1
    print(json.dumps({"status": "ok", "path": str(out_png)}))
    return 0

def cmd_search(args: argparse.Namespace) -> int:
    """Fast full-text search across curated, user, and auto-saved generated templates."""
    con = connect(args.db)
    tokens = [t for t in re.findall(r"[a-z0-9]+", (args.query or "").lower()) if t]
    if not tokens:
        print(json.dumps([]))
        return 0

    limit = max(1, int(args.limit or 50))
    fts_query = " OR ".join(f'"{t}"*' for t in tokens)
    rows = []
    try:
        rows = con.execute(
            """SELECT p.id, p.slug, p.title, p.genre, p.subgenre, p.bpm, p.music_key,
                      p.scale, p.vocal, p.source, p.created_at, bm25(prompts_fts) AS rank
               FROM prompts_fts
               JOIN prompts p ON p.id = prompts_fts.rowid
               WHERE prompts_fts MATCH ?
               ORDER BY rank ASC, p.created_at DESC
               LIMIT ?""",
            (fts_query, limit),
        ).fetchall()
    except sqlite3.OperationalError:
        rows = []

    results = [
        {
            "id": row["slug"],
            "db_id": row["id"],
            "title": row["title"],
            "genre": row["genre"],
            "subgenre": row["subgenre"],
            "bpm": row["bpm"],
            "key": row["music_key"],
            "scale": row["scale"],
            "vocal": row["vocal"],
            "source": row["source"],
            "created_at": row["created_at"],
            "score": round(abs(float(row["rank"])), 4),
        }
        for row in rows
    ]
    print(json.dumps(results))
    return 0


def _parse_param_value(raw: str):
    """Coerce a CLI --param value string into bool/int/float, else leave as string."""
    low = raw.lower()
    if low in ("true", "false"):
        return low == "true"
    try:
        return int(raw)
    except ValueError:
        pass
    try:
        return float(raw)
    except ValueError:
        pass
    return raw


# Placeholder/unused controls some plugins expose (e.g. Valhalla's Reserved1-4).
_HIDDEN_PARAM_RE = re.compile(r"^(reserved|unused|dummy|placeholder)\d*$", re.IGNORECASE)


def _format_step_value(v, units) -> str:
    """Render one step label: numbers rounded sensibly with units, strings as-is."""
    if isinstance(v, bool):
        return "On" if v else "Off"
    if isinstance(v, (int, float)):
        a = abs(float(v))
        text = f"{v:.0f}" if a >= 100 else (f"{v:.1f}" if a >= 10 else f"{v:.2f}")
        return f"{text} {units}".strip() if units else text
    return str(v).strip()


def _param_steps(param, units, choice: bool = False, max_steps: int = 201) -> list:
    """[[normalized_start, label], ...] sorted by start, from pedalboard's ranges table.

    Each label is the plugin's own display text at the start of that step ("150%",
    "300.0 ms", "Gemini"), read by moving the parameter there, so units are exactly what
    the plugin shows. Lets a live Audio Unit control (0..1) use the same labels as VST3.
    Choice tables are kept whole; continuous ones are thinned for display only.
    """
    ranges = getattr(param, "ranges", None) or {}
    spans = []
    for key, v in ranges.items():
        if isinstance(key, tuple):
            start, end = float(key[0]), float(key[1])
        else:
            start = end = float(key)
        spans.append((start, end, v))
    spans.sort(key=lambda s: s[0])
    if not choice and len(spans) > max_steps:
        stride = (len(spans) - 1) / (max_steps - 1)
        spans = [spans[round(i * stride)] for i in range(max_steps)]

    original = getattr(param, "raw_value", None)
    steps = []
    try:
        for start, _end, v in spans:
            label = None
            # Choices: the declared table value ("Off", "Gemini") is authoritative; some
            # plugins (e.g. Wider) report stale display text right after a raw change.
            if not choice and original is not None:
                try:
                    param.raw_value = min(max(start, 0.0), 1.0)
                    label = str(param.string_value).strip() or None
                except Exception:
                    label = None
            steps.append([round(start, 5), label or _format_step_value(v, units)])
    finally:
        if original is not None:
            try:
                param.raw_value = original
            except Exception:
                pass
    return steps


def _coerce_for_param(param, raw: str):
    """Coerce a UI/CLI value to the type the plugin parameter declares.

    Booleans accept On/Off/true/false/1/0; list (str) params keep the exact string so
    choices like "Off" or "120 Hz" aren't mangled; numbers strip unit suffixes ("150%").
    Falls back to generic parsing when the type is unknown.
    """
    ptype = getattr(param, "type", None) if param is not None else None
    text = raw.strip()
    if ptype is bool:
        return text.lower() in ("on", "true", "1", "yes")
    if ptype is str:
        return text
    if ptype in (int, float):
        m = re.match(r"^\s*[-+]?\d*\.?\d+", text)
        if m:
            num = float(m.group(0))
            return int(num) if ptype is int else num
    return _parse_param_value(text)


def cmd_effect(args: argparse.Namespace) -> int:
    """Load an external VST3/AU plugin via pedalboard and either list its parameters
    or render the input audio through it.

    Point at any plugin path:
        studio.py effect in.wav --plugin "/path/My Plugin.vst3" --list-params
        studio.py effect in.wav --plugin "/path/My Plugin.vst3" --param width=150 --output out.wav
    """
    try:
        from pedalboard import load_plugin
        from pedalboard.io import AudioFile
        from pedalboard import VST3Plugin, AudioUnitPlugin
    except ImportError as e:
        print(json.dumps({"error": f"pedalboard unavailable: {e}"}))
        return 1

    plugin_path = Path(args.plugin).expanduser()
    if not plugin_path.exists():
        print(json.dumps({"error": f"Plugin not found: {plugin_path}"}))
        return 1

    # Multi-plugin containers: a .vst3 may host several plugins; let the user pick one.
    try:
        if plugin_path.suffix.lower() == ".vst3":
            names = VST3Plugin.get_plugin_names_for_file(str(plugin_path))
        elif plugin_path.suffix.lower() == ".component":
            names = AudioUnitPlugin.get_plugin_names_for_file(str(plugin_path))
        else:
            names = []
    except Exception:
        names = []

    try:
        plugin = load_plugin(str(plugin_path), plugin_name=args.plugin_name) \
            if args.plugin_name else load_plugin(str(plugin_path))
    except Exception as e:
        print(json.dumps({"error": f"Could not load plugin: {e}", "available_plugins": names}))
        return 1

    # Introspection: dump the plugin's parameters and exit.
    if args.list_params:
        params = {}
        for pname, p in plugin.parameters.items():
            info = {"value": str(getattr(p, "string_value", getattr(p, "raw_value", "")))}
            for attr in ("min_value", "max_value", "label", "units"):
                if hasattr(p, attr):
                    info[attr] = getattr(p, attr)
            ptype = getattr(p, "type", None)
            info["type"] = getattr(ptype, "__name__", str(ptype)) if ptype else None
            # String-typed params are enums with a fixed list; the UI shows a menu.
            if ptype is str:
                info["options"] = [str(v) for v in (getattr(p, "valid_values", None) or [])]
            info["choice"] = ptype in (str, bool)
            info["hidden"] = bool(_HIDDEN_PARAM_RE.match(pname))
            # Normalized 0..1 position, shared by the plugin's VST3 and AU builds.
            info["raw"] = float(getattr(p, "raw_value", 0.0))
            # Normalized-value -> display-label table. The plugin's Audio Unit build uses the
            # same 0..1 values, so the app can label live AU controls with real units.
            info["steps"] = _param_steps(p, getattr(p, "units", None), choice=info["choice"])
            params[pname] = info
        print(json.dumps({
            "plugin": plugin.name,
            "manufacturer": getattr(plugin, "manufacturer_name", ""),
            "is_effect": getattr(plugin, "is_effect", None),
            "is_instrument": getattr(plugin, "is_instrument", None),
            "available_plugins": names,
            "parameters": params,
        }, default=str, separators=(",", ":")))
        return 0

    if getattr(plugin, "is_instrument", False):
        print(json.dumps({"error": f"'{plugin.name}' is an instrument, not an effect; cannot process audio through it."}))
        return 1

    # Apply requested parameters (name=value).
    applied = {}
    for item in (args.param or []):
        if "=" not in item:
            print(json.dumps({"error": f"Bad --param '{item}'; expected name=value"}))
            return 1
        name, _, value = item.partition("=")
        name, value = name.strip(), value.strip()
        try:
            setattr(plugin, name, _coerce_for_param(plugin.parameters.get(name), value))
            applied[name] = value
        except Exception as e:
            msg = str(e)
            if len(msg) > 200:
                msg = msg[:200].rsplit(" ", 1)[0] + "…"
            print(json.dumps({"error": f"Could not set '{name}' to '{value}': {msg}"}))
            return 1

    # Normalized 0..1 positions (name=0.42). Same scale as the plugin's Audio Unit build,
    # so the app can drive VST3 previews from the same controls it uses for live AUs.
    for item in (args.raw or []):
        name, sep, value = item.partition("=")
        name, value = name.strip(), value.strip()
        par = plugin.parameters.get(name)
        try:
            if not sep or par is None:
                raise ValueError("unknown parameter" if par is None else "expected name=value")
            par.raw_value = min(max(float(value), 0.0), 1.0)
            applied[name] = par.string_value
        except Exception as e:
            print(json.dumps({"error": f"Could not set '{name}' to raw '{value}': {str(e)[:200]}"}))
            return 1

    src = Path(args.input).expanduser().resolve()
    if not src.exists():
        print(json.dumps({"error": f"Input file not found: {src}"}))
        return 1
    dst = Path(args.output).expanduser().resolve() if args.output else \
        src.with_name(f"{src.stem}_fx{src.suffix}")

    import numpy as np
    emit("start", component="effect", level="info",
         message=f"Processing {src.name} through {plugin.name}")
    with AudioFile(str(src)) as f:
        audio = f.read(f.frames)
        sr = f.samplerate
    processed = plugin(audio, sr)
    peak = float(np.max(np.abs(processed))) if processed.size else 0.0
    if peak > 1.0:
        processed = processed / peak   # guard against plugin-induced clipping
    with AudioFile(str(dst), "w", sr, processed.shape[0]) as f:
        f.write(processed)

    emit("effect_done", component="effect", level="info", input=str(src), output=str(dst),
         plugin=plugin.name, params=applied)
    print(json.dumps({
        "status": "ok", "plugin": plugin.name, "input": str(src), "output": str(dst),
        "applied_params": applied,
        "size_bytes": os.path.getsize(dst) if dst.exists() else 0,
    }, default=str))
    return 0

def cmd_master(args: argparse.Namespace) -> int:
    src = Path(args.input).resolve()
    if not src.exists():
        emit("error", component="mastering", level="error", message=f"Input file not found: {src}")
        print(f"Error: Input file not found: {src}", file=sys.stderr)
        return 1

    src_ext = src.suffix.lower().lstrip(".")
    src_tags = read_audio_tags(src)
    emit("start", component="mastering", level="info", message=f"Mastering {src.name}")

    # The DSP chain reads/writes WAV. Decode non-WAV sources to a temp WAV first.
    work_wav = src
    tmp_decoded: Path | None = None
    if src_ext != "wav":
        tmp_decoded = src.with_name(f"{src.stem}.master_src.wav")
        try:
            if src_ext == "flac":
                _wav_via_afconvert(str(src), str(tmp_decoded), "WAVE", "LEI16")
            else:
                # mp3 / m4a / aac → PCM WAV via CoreAudio
                _wav_via_afconvert(str(src), str(tmp_decoded), "WAVE", "LEI16")
            work_wav = tmp_decoded
        except Exception as e:
            emit("error", component="mastering", level="error", message=f"Could not decode {src.name} to WAV: {e}")
            print(f"Error: decode failed: {e}", file=sys.stderr)
            return 1

    mastered_wav = src.with_name(f"{src.stem}_mastered.wav")
    try:
        res = apply_mastering_chain(
            input_wav=work_wav,
            output_wav=mastered_wav,
            enable_hf_repair=args.hf_repair,
            enable_artifact_reduction=args.artifact_reduction,
            eq_low_db=args.eq_low,
            eq_mid_db=args.eq_mid,
            eq_high_db=args.eq_high,
            target_lufs=args.target_lufs,
        )
    except Exception as e:
        emit("error", component="mastering", level="error", message=f"Mastering failed: {e}")
        print(f"Error: mastering failed: {e}", file=sys.stderr)
        return 1
    finally:
        if tmp_decoded is not None and tmp_decoded.exists():
            try:
                tmp_decoded.unlink()
            except Exception:
                pass

    # Re-encode the mastered WAV back to the source format so it drops into the same player.
    final_output = str(mastered_wav)
    if src_ext in ("mp3", "m4a", "flac"):
        mastered_encoded = src.with_name(f"{src.stem}_mastered.{src_ext}")
        conv = convert_audio(str(mastered_wav), src_ext, str(mastered_encoded))
        if conv.get("status") == "ok":
            final_output = conv["path"]
            try:
                mastered_wav.unlink()
            except Exception:
                pass
        else:
            emit("log", component="mastering", level="warn",
                 message=f"Re-encode to {src_ext} failed ({conv.get('error')}); keeping WAV")

    # Carry source tags onto the mastered file and refresh measured loudness/peak.
    if src_tags:
        merged = dict(src_tags)
        for k_res, k_tag in (("lufs", "lufs"), ("peak_db", "post_peak_db")):
            if res.get(k_res) is not None:
                merged[k_tag] = res[k_res]
        tag_audio_file(final_output, merged)

    size_mb = round(os.path.getsize(final_output) / (1024 * 1024), 2)
    res["output"] = final_output
    res["size_mb"] = size_mb
    emit("mastered", component="mastering", level="info",
         input=str(src), output=final_output, lufs=res.get("lufs"),
         peak_db=res.get("peak_db"), hf_repair=args.hf_repair,
         artifact_reduction=args.artifact_reduction, size_mb=size_mb)
    print(json.dumps(res, indent=2))
    return 0

def cmd_rename_outputs(args: argparse.Namespace) -> int:
    """Preview library renames by default; applying backs up the database first."""
    db_path = Path(args.db).expanduser().resolve()
    if not db_path.is_file():
        print(json.dumps({"status": "error", "error": f"Database not found: {db_path}"}))
        return 1
    con = None
    try:
        if args.recover:
            con = connect(db_path)
            with contextlib.redirect_stdout(sys.stderr):
                apply_migrations(con, db_path, target_version=CURRENT_SCHEMA_VERSION)
            print(json.dumps(recover_rename_journals(con, db_path.parent), indent=2))
            return 0
        if args.apply:
            con = connect(db_path)
            with contextlib.redirect_stdout(sys.stderr):
                apply_migrations(con, db_path, target_version=CURRENT_SCHEMA_VERSION)
                backup = backup_database(db_path, get_schema_version(con))
            result = rename_library_outputs(con, apply=True)
            result["backup"] = str(backup)
        else:
            con = sqlite3.connect(":memory:")
            con.row_factory = sqlite3.Row
            source = sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)
            try:
                source.backup(con)
            finally:
                source.close()
            with contextlib.redirect_stdout(sys.stderr):
                apply_migrations(con, None, target_version=CURRENT_SCHEMA_VERSION)
            result = rename_library_outputs(con, apply=False)
        print(json.dumps(result, indent=2))
        return 0
    except (OSError, sqlite3.Error, ValueError, RuntimeError) as error:
        print(json.dumps({"status": "error", "error": str(error)}))
        return 1
    finally:
        if con is not None:
            con.close()


# ===========================================================================
# Argument Parser
# ===========================================================================

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="MusicStudio Python Backend")
    p.add_argument("--db", type=Path, default=DB_PATH, help="Path to SQLite database")
    p.add_argument("--output-dir", type=Path, default=OUTPUT_DIR, help="Path to output rendered audio")

    sub = p.add_subparsers(dest="cmd", required=True)

    # init
    p_init = sub.add_parser("init")
    p_init.set_defaults(func=cmd_init)

    # models
    p_models = sub.add_parser("models")
    p_models.set_defaults(func=cmd_models)

    # stats
    p_stats = sub.add_parser("stats")
    p_stats.set_defaults(func=cmd_stats)

    # schema (FR-003)
    p_schema = sub.add_parser("schema", help="Database schema migration management")
    p_schema.add_argument("--status", action="store_true", help="Report current schema version and pending migrations")
    p_schema.add_argument("--migrate", action="store_true", help="Apply all pending schema migrations")
    p_schema.add_argument("--backup", action="store_true", help="Backup database without migrating")
    p_schema.set_defaults(func=cmd_schema)

    p_rename = sub.add_parser("rename-outputs", help="Preview title.take filenames for existing recordings")
    p_rename.add_argument("--apply", action="store_true", help="Back up the database and apply file/path renames")
    p_rename.add_argument("--recover", action="store_true", help="Only finish or undo interrupted renames; print unresolved records as JSON")
    p_rename.set_defaults(func=cmd_rename_outputs)
    p_loras = sub.add_parser("loras", help="Manage local music LoRAs")
    lora_sub = p_loras.add_subparsers(dest="lora_command", required=True)
    lora_sub.add_parser("list").set_defaults(func=cmd_loras)
    lora_install = lora_sub.add_parser("install")
    lora_install.add_argument("--family", choices=music_loras.FAMILIES)
    lora_install.add_argument("--file")
    lora_install.add_argument("--name")
    lora_install.add_argument("--catalog")
    lora_install.set_defaults(func=cmd_loras)
    lora_pack = lora_sub.add_parser("install-pack")
    lora_pack.add_argument("--family", choices=music_loras.FAMILIES, required=True)
    lora_pack.set_defaults(func=cmd_loras)
    lora_remove = lora_sub.add_parser("remove")
    lora_remove.add_argument("id")
    lora_remove.set_defaults(func=cmd_loras)


    # generate
    p_gen = sub.add_parser("generate")
    p_gen.add_argument("--model", default=None, help="Model id (default: recommended variant of the lowest-order engine)")
    p_gen.add_argument("--title", default=None, help="Song title used for filenames and audio tags")
    p_gen.add_argument("--caption", default="")
    p_gen.add_argument("--style", default="")
    p_gen.add_argument("--lyrics", default="")
    p_gen.add_argument("--duration", type=float, default=60.0)
    p_gen.add_argument("--steps", type=int, default=None)
    p_gen.add_argument("--guidance", type=float, default=None)
    p_gen.add_argument("--cfg-scale", type=float, default=None)
    p_gen.add_argument("--seed", type=int, default=None)
    p_gen.add_argument("--count", type=int, default=1, help="Number of takes to generate in one warm engine session")
    p_gen.add_argument("--format", default="mp3", choices=["wav", "mp3", "m4a", "flac"])
    p_gen.add_argument("--cot", default="full", choices=["full", "melody", "off"])
    p_gen.add_argument("--abc-file", default=None)
    p_gen.add_argument("--bpm", type=int, default=None, help="Explicit tempo in BPM (engines with a bpm control, e.g. ACE Music)")
    p_gen.add_argument("--keyscale", default=None, help="Explicit key & scale, e.g. 'F minor' or 'Eb major' (ACE Music)")
    p_gen.add_argument("--timesignature", default=None, help="Explicit meter, e.g. '4/4', '3/4', '6/8' (ACE Music)")
    p_gen.add_argument("--option", action="append", default=[], metavar="KEY=VALUE",
                       help="Engine-specific control option (repeatable, e.g. --option sampler=ab3 --option loop_depth=2)")
    p_gen.add_argument("--lora")
    p_gen.add_argument("--lora-strength", action="append", default=[], metavar="STAGE=VALUE")
    p_gen.add_argument("--plugins", default="none",
                       help="Post-processing plugins to run after audio finishes: none, all, or comma-separated ids (songbench,coverartgen)")
    p_gen.add_argument("--songbench", action="store_true", help="Shorthand to run SongBench scoring after generation")
    p_gen.add_argument("--cover-art", action="store_true", help="Shorthand to run CoverArtGen after generation")
    p_gen.add_argument("--cover-size", type=int, default=1024, help="Square cover art pixel size (256-2048, multiple of 16)")
    p_gen.set_defaults(func=cmd_generate)

    # plan (symbolic ABC score only, without audio rendering)
    p_plan = sub.add_parser("plan", help="Compose symbolic ABC score plan without rendering audio")
    p_plan.add_argument("--model", default=None)
    p_plan.add_argument("--caption", default="")
    p_plan.add_argument("--lyrics", default="")
    p_plan.add_argument("--guidance", type=float, default=None)
    p_plan.add_argument("--seed", type=int, default=None)
    p_plan.add_argument("--cot", default="melody", choices=["full", "melody", "off"])
    p_plan.add_argument("--time-wish-sec", type=float, default=0.0)
    p_plan.add_argument("--lora")
    p_plan.add_argument("--lora-strength", action="append", default=[], metavar="STAGE=VALUE")
    p_plan.set_defaults(func=cmd_plan)

    # plugins
    p_plug = sub.add_parser("plugins", help="Inspect installed post-processing plugins")
    plug_sub = p_plug.add_subparsers(dest="plugins_command", required=True)
    plug_sub.add_parser("list", help="List bundled and installed plugins as JSON").set_defaults(func=cmd_plugins)

    # post-process (staged batch runner over existing generations or audio files)
    p_pp = sub.add_parser("post-process", help="Run post-processing plugins in staged batches (one warm model at a time)")
    p_pp.add_argument("--plugins", default=None,
                      help="Plugins to run: all (default), none, or comma-separated ids (songbench,coverartgen)")
    p_pp.add_argument("--songbench", action="store_true", help="Run SongBench scoring")
    p_pp.add_argument("--cover-art", action="store_true", help="Run CoverArtGen artwork embedding")
    p_pp.add_argument("--cover-size", type=int, default=1024, help="Square cover art pixel size (256-2048, multiple of 16)")
    p_pp.add_argument("--generation-ids", action="append", default=[], metavar="ID[,ID...]",
                      help="Generation ID(s) to process (comma-separated or repeatable)")
    p_pp.add_argument("--audio", nargs="+", default=[], help="Audio file path(s) to process directly")
    p_pp.add_argument("--missing", action="store_true",
                      help="Select existing generations missing scores and/or embedded cover art")
    p_pp.add_argument("--limit", type=int, default=0, help="Max tracks to select with --missing (0 = all)")
    p_pp.add_argument("--force", action="store_true", help="Re-run plugins even when score or cover art already exists")
    p_pp.set_defaults(func=cmd_post_process)

    # worker
    p_worker = sub.add_parser("worker")
    p_worker.add_argument("--post-process", action="store_true",
                          help="After each song, emit post_process and wait for the app plugin host on stdin")
    p_worker.add_argument("--plugins", default="none",
                          help="Run CLI plugins directly: none, all, or comma-separated ids (songbench,coverartgen)")
    p_worker.add_argument("--songbench", action="store_true", help="Shorthand to run SongBench in CLI worker mode")
    p_worker.add_argument("--cover-art", action="store_true", help="Shorthand to run CoverArtGen in CLI worker mode")
    p_worker.add_argument("--cover-size", type=int, default=1024, help="Square cover art pixel size (256-2048, multiple of 16)")
    p_worker.add_argument("--batch-plugins", action="store_true",
                          help="Drain all queued audio jobs with a warm engine first, then run each plugin in one warm batch")
    p_worker.set_defaults(func=cmd_worker)

    # Record a SongBench plugin result obtained outside the queue (the app's Eval button)
    p_record = sub.add_parser("record-evaluation", help="Store a SongBench plugin result read from stdin")
    p_record.add_argument("--generation-id", type=int, required=True)
    p_record.set_defaults(func=cmd_record_evaluation)

    # The listener's 0-10 rating (MP3: ID3 POPM frame, then the database)
    p_rate = sub.add_parser("rate", help="Set or clear a generation's 0-10 user rating")
    p_rate.add_argument("--generation-id", type=int, required=True)
    rating = p_rate.add_mutually_exclusive_group(required=True)
    rating.add_argument("--rating", type=float, help="0.0 to 10.0 in steps of 0.1")
    rating.add_argument("--clear", action="store_true", help="Remove the rating (Unrated)")
    p_rate.set_defaults(func=cmd_rate)

    # convert
    p_conv = sub.add_parser("convert")
    p_conv.add_argument("input", help="Source audio file")
    p_conv.add_argument("format", choices=["wav", "mp3", "m4a", "flac"], help="Target format")
    p_conv.add_argument("--output", default=None, help="Destination file path")
    p_conv.add_argument("--tags-from", default=None, help="Copy tags from this file instead of the input")
    p_conv.set_defaults(func=cmd_convert)

    # tags (two-way DB<->file sync)
    p_tags = sub.add_parser("tags", help="Read audio tags as JSON, or write via --write JSON")
    p_tags.add_argument("input", help="Audio file")
    p_tags.add_argument("--write", default=None, help="JSON metadata blob to write into the file")
    p_tags.set_defaults(func=cmd_tags)

    # spectrogram (cached mel-spectrogram PNG)
    p_spec = sub.add_parser("spectrogram", help="Render/cache a mel-spectrogram PNG")
    p_spec.add_argument("input", help="Audio file")
    p_spec.add_argument("--output", default=None, help="PNG path (default: .<stem>.spectrogram.png)")
    p_spec.add_argument("--force", action="store_true", help="Re-render even if cached")
    p_spec.set_defaults(func=cmd_spectrogram)

    # reconcile (DB<->file mtime-gated sync)
    p_rec = sub.add_parser("reconcile", help="Re-read file tags into DB where the file is newer")
    p_rec.set_defaults(func=cmd_reconcile)

    # retag (rewrite identity/provenance tags on existing files)
    p_retag = sub.add_parser("retag", help="Rewrite artist/album/provenance tags on existing generations")
    p_retag.set_defaults(func=cmd_retag)

    # effect (load an external VST3/AU plugin via pedalboard)
    p_fx = sub.add_parser("effect", help="Load a VST3/AU plugin and process audio through it")
    p_fx.add_argument("input", help="Input audio file")
    p_fx.add_argument("--plugin", required=True, help="Path to a .vst3 or .component plugin")
    p_fx.add_argument("--plugin-name", default=None, help="Sub-plugin name for multi-plugin containers")
    p_fx.add_argument("--param", action="append", default=[], help="Plugin parameter name=value (repeatable)")
    p_fx.add_argument("--raw", action="append", default=[], help="Normalized 0..1 parameter name=value (repeatable)")
    p_fx.add_argument("--list-params", action="store_true", help="Print the plugin's parameters as JSON and exit")
    p_fx.add_argument("--output", default=None, help="Output path (default: <stem>_fx.<ext>)")
    p_fx.set_defaults(func=cmd_effect)

    # search
    p_search = sub.add_parser("search")
    p_search.add_argument("query", help="Semantic query string")
    p_search.add_argument("--limit", type=int, default=50)
    p_search.set_defaults(func=cmd_search)


    # tokens (FR-007)
    p_tok = sub.add_parser("tokens", help="Calculate prompt tokens against MiniMax budget")
    p_tok.add_argument("--prompt-slug", default="", help="Prompt slug to evaluate")
    p_tok.add_argument("--caption", default="", help="Music caption")
    p_tok.add_argument("--lyrics", default="", help="Song lyrics")
    p_tok.set_defaults(func=cmd_tokens)

    # master (FR-013)
    p_mast = sub.add_parser("master", help="Apply mastering DSP chain to audio file")
    p_mast.add_argument("input", help="Source WAV audio file")
    p_mast.add_argument("--output", default=None, help="Output WAV path (default: <input>_mastered.wav)")
    p_mast.add_argument("--hf-repair", action="store_true", help="Apply +1.5dB high frequency air lift (>10kHz)")
    p_mast.add_argument("--artifact-reduction", action="store_true", help="Apply bounded spectral artifact reduction")
    p_mast.add_argument("--eq-low", type=float, default=0.0, help="Low shelf EQ gain in dB (<250Hz)")
    p_mast.add_argument("--eq-mid", type=float, default=0.0, help="Mid peak EQ gain in dB (500Hz-4kHz)")
    p_mast.add_argument("--eq-high", type=float, default=0.0, help="High shelf EQ gain in dB (>6kHz)")
    p_mast.add_argument("--target-lufs", type=float, default=-14.0, help="Target loudness (-14.0 LUFS)")
    p_mast.set_defaults(func=cmd_master)

    # loudness (FR-009)
    p_loud = sub.add_parser("loudness", help="Measure and normalise audio loudness (-14 LUFS)")
    p_loud.add_argument("input", help="Input WAV file to measure and normalise")
    p_loud.add_argument("--target-lufs", type=float, default=-14.0, help="Target integrated loudness in LUFS")
    p_loud.add_argument("--target-peak", type=float, default=-1.0, help="Target peak limit in dBTP")
    p_loud.set_defaults(func=cmd_loudness)


    # render (FR-011)
    p_ren = sub.add_parser("render", help="Render prompt text for a specific model")
    p_ren.add_argument("--prompt-slug", required=True, help="Prompt slug to render")
    p_ren.add_argument("--model", default=None, help="Model id (default: recommended variant of the lowest-order engine)")
    p_ren.set_defaults(func=cmd_render)
    # estimate (FR-008)
    p_est = sub.add_parser("estimate", help="Compute phase-aware ETA prediction")
    p_est.add_argument("--model", default=None, help="Model id (default: recommended variant of the lowest-order engine)")
    p_est.add_argument("--duration", type=float, default=60.0, help="Target duration in seconds")
    p_est.add_argument("--steps", type=int, default=None, help="Generation steps")
    p_est.add_argument("--cot", default="full", choices=["full", "melody", "off"], help="Accepted for compatibility; the estimate does not use it")
    p_est.set_defaults(func=cmd_estimate)
    return p

def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    try:
        ret = args.func(args)
    except (ValueError, OSError) as error:
        if args.cmd not in ("generate", "post-process", "worker"):
            raise
        print(str(error).splitlines()[0], file=sys.stderr)
        ret = 1
    sys.exit(ret or 0)

if __name__ == "__main__":
    main()
