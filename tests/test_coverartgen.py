from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
SDK_DIR = ROOT / "Resources" / "plugins" / "sdk"
CAG_SRC = ROOT / "Resources" / "plugins" / "coverartgen" / "src"
for p in (str(SDK_DIR), str(CAG_SRC)):
    if p not in sys.path:
        sys.path.insert(0, p)

from plugin_rpc import BAD_INPUT, PluginError  # noqa: E402
import prompt as prompts  # noqa: E402
import songwriter  # noqa: E402
import tags as tag_reader  # noqa: E402


class TestCoverArtGenPrompts(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = prompts.load_config()

    def test_bundled_config_spans_varied_non_anime_traditions(self) -> None:
        families = self.config["families"]
        self.assertGreaterEqual(len(families), 15)
        for expected in (
            "heroic_fantasy", "epic_fantasy", "gta_pop_crime", "comic_pulp",
            "retro_scifi", "dark_surreal", "cinema_photo", "album_iconic",
            "fine_painting", "anime_manga",
        ):
            self.assertIn(expected, families)

        # Anime is one equal peer family, not smeared across every other family.
        non_anime_styles = [
            s
            for name, fam in families.items()
            if name != "anime_manga"
            for s in fam["styles"]
        ]
        self.assertGreaterEqual(len(non_anime_styles), 150)
        for style in non_anime_styles:
            self.assertNotRegex(style, r"\b(anime|manga)\b")

    def test_single_genre_album_achieves_broad_style_and_framing_variety(self) -> None:
        # Simulate a 30-song sci-fi cycle sharing identical genre/subgenre/mood tags.
        chosen_families: set[str] = set()
        chosen_styles: set[str] = set()
        chosen_compositions: set[str] = set()
        chosen_lightings: set[str] = set()
        anime_count = 0

        for i in range(1, 31):
            song_tags = {
                "title": f"Cycle Track {i}",
                "album": "Mentat Chronicles",
                "genre": ["Dark ambient industrial synth", "Ambient"],
                "style": "Slowcore",
                "mood": "bleak, awe-inspiring, melancholic",
                "story": f"Chapter {i} where an adviser weighs an impossible sacrifice inside a stone vault.",
            }
            built = prompts.build(song_tags, seed=i, config=self.config)
            chosen_families.add(built["style_family"])
            chosen_styles.add(built["art_style"])
            chosen_compositions.add(built["composition"])
            chosen_lightings.add(built["lighting"])
            if built["style_family"] == "anime_manga":
                anime_count += 1

        self.assertGreaterEqual(len(chosen_families), 6)
        self.assertGreaterEqual(len(chosen_styles), 18)
        self.assertGreaterEqual(len(chosen_compositions), 8)
        self.assertGreaterEqual(len(chosen_lightings), 6)
        self.assertLessEqual(anime_count, 5)

    def test_determinism_and_seed_variation(self) -> None:
        song_tags = {
            "title": "Iron Valkyrie",
            "genre": ["Heavy Metal"],
            "mood": "energetic, epic",
            "lyrics": "[Verse 1]\nThunder splits the bronze horizon (yeah)\nWings of fire above the mountain throne",
        }
        first = prompts.build(song_tags, seed=42, config=self.config)
        second = prompts.build(song_tags, seed=42, config=self.config)
        self.assertEqual(first, second)

        across_seeds = {prompts.build(song_tags, seed=s * 7919, config=self.config)["art_style"] for s in range(12)}
        self.assertGreaterEqual(len(across_seeds), 6)

    def test_genre_affinity_boosts_matching_traditions_without_locking(self) -> None:
        west_coast = {
            "title": "Sunset Heist",
            "genre": ["Hip-Hop", "West Coast", "G-Funk"],
            "mood": "confident, energetic, warm",
            "story": "Cruising the palm boulevard in a convertible getaway at sunset.",
        }
        gta_hits = sum(
            1 for s in range(60)
            if prompts.build(west_coast, seed=s, config=self.config)["style_family"] in ("gta_pop_crime", "street_urban")
        )
        self.assertGreaterEqual(gta_hits, 8)
        self.assertLess(gta_hits, 55)  # never 100% locked

        metal = {
            "title": "Sword of the Titan",
            "genre": ["Heavy Metal", "Power Metal"],
            "mood": "epic, awe-inspiring, energetic",
            "story": "A warrior champion faces a dragon beast atop storm-lit peaks.",
        }
        fantasy_hits = sum(
            1 for s in range(60)
            if prompts.build(metal, seed=s, config=self.config)["style_family"] in ("heroic_fantasy", "epic_fantasy")
        )
        self.assertGreaterEqual(fantasy_hits, 10)
        self.assertLess(fantasy_hits, 55)

    def test_prompt_strips_sound_jargon_meta_clauses_quotes_and_colons(self) -> None:
        sample_song = {
            "song_id": "song_32328f56",
            "revision": 1,
            "title": '"The Mercy Calculation" v2.1',
            "brief": (
                "Song 16 of 30 in a connected science-fiction cycle about Muschu, an anthropomorphic "
                "blue-eyed ragdoll cat. Original storytelling and original words; do not quote source "
                "books. Primarily instrumental; occasional dark synthwave vocals. Target 180–360 seconds."
            ),
            "story": "Asked to pick the most efficient sacrifice, Muschu seeks a third path.",
            "genre": "Dark ambient industrial synth",
            "subgenre": "Slowcore",
            "moods": ["bleak", "awe-inspiring"],
            "engine_prompts": {
                "minimax": (
                    "Global Metadata\n"
                    "Basic Attributes: bpm is 69. key is C, and scale is minor.\n"
                    "Application Scenarios & Imagery: Suited to a science-fiction film scene in which an "
                    "adviser faces an impossible command: a dim war-room lit by data glow, a small blue-eyed "
                    "cat figure before towering concrete walls. Also fits game cutscenes about moral choice, "
                    "dystopian trailers, and late-night focus listening. Imagery includes slow-turning "
                    "holographic ledgers and a faint light opening at the end.\n"
                    "Sonics & Production Profile: Distorted sub-bass sits at 35-60 Hz."
                ),
                "yue2": "English, 69 BPM, Dark ambient industrial synth, CS-80 synth lead, C minor",
            },
            "lyrics": "[Intro]\nThe cat counts the room again (uh)\n[Chorus]\nSays there is a door we do not know",
        }
        # Simulate a YuE2-rendered file whose tags only held the YuE2 tagline + GEN_SONGWRITER_ID.
        raw_tags = {
            "title": '"The Mercy Calculation" v2.1',
            "genre": ["Ambient"],
            "comment": sample_song["engine_prompts"]["yue2"],
            "lyrics": sample_song["lyrics"],
            "songwriter_id": "song_32328f56",
            "songwriter_revision": "1",
        }
        with patch.object(songwriter, "fetch_song", return_value=sample_song):
            enriched = songwriter.enrich(raw_tags, url="http://10.0.5.211:8000", token="musicstudio")

        self.assertIn("Dark ambient industrial synth", enriched["genre"])
        self.assertEqual(enriched["story"], sample_song["story"])
        self.assertIn("blue-eyed cat figure", enriched["imagery"])

        built = prompts.build(enriched, seed=7, config=self.config)
        text = built["prompt"]
        self.assertIn("The Mercy Calculation", text)
        # `#gw-storyline-text` (`story`) appears first in the scene before supplemental imagery.
        self.assertLess(text.index("Muschu seeks a third path"), text.index("blue-eyed cat figure"))
        self.assertNotIn("v2.1", text)
        self.assertNotIn('"', text)
        self.assertNotIn("Song 16 of 30", text)
        self.assertNotIn("Target 180", text)
        self.assertNotIn("69 BPM", text)
        self.assertNotIn("35-60 Hz", text)
        # Music genres, subgenres, synths, and instruments NEVER enter the prompt text.
        self.assertNotRegex(text, r"\b(synth\w*|slowcore|industrial|ambient|cs-?80|piano|brass|strings|music)\b")
        self.assertIn("blue-eyed cat figure", text)

    def test_music_style_never_enters_prompt_even_for_yue2_tagline_or_legacy_template(self) -> None:
        yue2_tags = {
            "title": "Oracle of Broken Antennas",
            "genre": ["Industrial", "Dark ambient industrial synth", "Slowcore"],
            "style": "Acoustic Piano",
            "mood": "energetic, warm, synthwave",
            "comment": (
                "English, 60 BPM, Dark ambient industrial synth, Slowcore, CS-80 style synth lead, "
                "distorted sub bass, foghorn low brass, dark strings, sparse high piano, C minor"
            ),
        }
        for seed in range(25):
            built = prompts.build(yue2_tags, seed=seed, config=self.config)
            self.assertNotRegex(
                built["prompt"],
                r"(?i)\b(synth\w*|slowcore|cs-?80|piano|keyboard|guitar|brass|strings|bass|drum|vocal\w*|music|bpm|minor)\b",
            )

        legacy_toml = """
template = \"\"\"
A square painting in [art_style].
Inspired by [title].
Its colour feels like [genre] music.
It leans towards [style].
\"\"\"
[families.classic]
match = ["synth"]
styles = ["Oil landscape painting with warm light"]
"""
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            (data / "config.toml").write_text(legacy_toml, encoding="utf-8")
            cfg = prompts.load_config(data)
            built = prompts.build(yue2_tags, seed=1, config=cfg)
            self.assertNotIn("synth", built["prompt"].lower())
            self.assertNotIn("piano", built["prompt"].lower())
            self.assertNotIn("music", built["prompt"].lower())

    def test_explicit_songwriter_cover_prompt_takes_priority(self) -> None:
        payload = {
            "song_id": "song_99",
            "title": "Neon Getaway",
            "genre": "Synthwave",
            "engine_prompts": {
                "cover": "A battered gullwing coupe parked on wet coastal cliffs beneath twin moons.",
            },
        }
        with patch.object(songwriter, "fetch_song", return_value=payload):
            enriched = songwriter.enrich(
                {"title": "Neon Getaway", "songwriter_id": "song_99"},
                url="http://10.0.5.211:8000",
            )
        built = prompts.build(enriched, seed=3, config=self.config)
        self.assertIn("gullwing coupe parked on wet coastal cliffs", built["prompt"])

    def test_lyrics_alone_can_drive_visual_scene_when_comment_is_pure_sound_tags(self) -> None:
        tags = {
            "title": "Harbour Lanterns",
            "genre": ["Indie Folk"],
            "comment": "acoustic guitar, warm bass, brushed snare, female vocal, 96 BPM, G major",
            "lyrics": "[Verse 1]\nPaper lanterns drifting past the rusted iron pier (ooh)\n[Chorus]\nSalt wind folding silver waves",
        }
        built = prompts.build(tags, seed=11, config=self.config)
        self.assertIn("Paper lanterns drifting past the rusted iron pier", built["prompt"])
        self.assertNotIn("acoustic guitar", built["prompt"])
        self.assertNotIn("[Verse 1]", built["prompt"])

    def test_empty_metadata_raises_bad_input(self) -> None:
        with self.assertRaises(PluginError) as ctx:
            prompts.build({"title": "Untitled", "comment": "120 BPM, C minor, punchy kick, synth bass, female vocal"}, 0, self.config)
        self.assertEqual(ctx.exception.code, BAD_INPUT)

    def test_backward_compatible_with_legacy_single_template_config(self) -> None:
        legacy_toml = """
template = \"\"\"
A square painting in [art_style].
Inspired by [title] and [comments].
\"\"\"
[families.classic]
match = ["rock"]
styles = ["Oil landscape painting with warm light"]
"""
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            (data / "config.toml").write_text(legacy_toml, encoding="utf-8")
            cfg = prompts.load_config(data)
            built = prompts.build({"title": "Desert Highway", "comment": "Golden canyon dusk"}, seed=1, config=cfg)
            self.assertEqual(built["style_family"], "classic")
            self.assertIn("Desert Highway", built["prompt"])
            self.assertIn("Golden canyon dusk", built["prompt"])

    def test_merge_genres_preserves_target_genre_ahead_of_id3_bucket(self) -> None:
        merged = tag_reader._merge_genres(["Ambient", "Industrial"], "Dark ambient industrial synth")
        self.assertEqual(merged, ["Dark ambient industrial synth", "Ambient", "Industrial"])


if __name__ == "__main__":
    unittest.main()
