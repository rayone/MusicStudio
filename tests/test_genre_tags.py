"""Tests for Resources/genre_tags.py: app genre/subgenre -> ID3v2.4 TCON values.

Stdlib-only (``python3 -m unittest discover tests``).
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "Resources"))

from genre_tags import genre_from_caption, id3_genres  # noqa: E402


class Id3GenresTests(unittest.TestCase):
    def test_broad_id3v1_name_comes_first(self):
        self.assertEqual(id3_genres("Hip-Hop & Trap", "Trap"), ["Hip-Hop", "Hip-Hop & Trap", "Trap"])

    def test_head_genre_is_the_last_word(self):
        self.assertEqual(id3_genres("Pop Rock", "")[0], "Rock")
        self.assertEqual(id3_genres("Folk Pop", "")[0], "Pop-Folk")

    def test_scene_subgenre_is_not_a_genre(self):
        self.assertEqual(id3_genres("Meditation", "Deep Sleep & Night Rest"), ["Meditative", "Meditation"])
        self.assertEqual(id3_genres("EDM", "Festival Anthems"), ["Electronic", "EDM"])

    def test_spelling_variants_are_not_repeated(self):
        self.assertEqual(id3_genres("Dark Wave", "Ambient Pop"), ["Darkwave", "Ambient Pop"])

    def test_genre_without_id3v1_equivalent_keeps_its_name(self):
        self.assertEqual(id3_genres("Indie Folk", ""), ["Indie Folk"])

    def test_empty_input_writes_no_genre(self):
        self.assertEqual(id3_genres("", ""), [])

    def test_influence_note_is_left_out_of_genre(self):
        self.assertEqual(id3_genres("Electropop", "Dark Pop with Trap influences"),
                         ["Pop", "Electropop", "Dark Pop"])
        self.assertEqual(id3_genres("Hip-Hop", "Trap with R&B melodic influences"), ["Hip-Hop", "Trap"])

    def test_combined_songwriter_genre_is_split(self):
        self.assertEqual(id3_genres("Electropop / Dark Pop with Trap influences", "Dark Pop with Trap influences"),
                         ["Pop", "Electropop", "Dark Pop"])
        self.assertEqual(id3_genres("Hip-Hop / Rap", ""), ["Hip-Hop", "Rap"])


class GenreFromCaptionTests(unittest.TestCase):
    KNOWN = {"r&b": "R&B", "soul": "Soul", "synth-pop": "Synth-Pop"}

    def test_template_tagline(self):
        self.assertEqual(genre_from_caption("English, 122 BPM, Synth-pop, Darkwave, 80s darkwave"),
                         ("Synth-pop", "Darkwave"))

    def test_preset_tagline_restores_catalog_spelling(self):
        self.assertEqual(genre_from_caption("English, r&b / soul, female vocals, 101 BPM", self.KNOWN),
                         ("R&B", "Soul"))

    def test_minimax_basic_attributes(self):
        caption = "Global Metadata\nBasic Attributes: bpm is 103. key is F#, and scale is major. Synth-Pop / Indie Electronic."
        self.assertEqual(genre_from_caption(caption), ("Synth-Pop", "Indie Electronic"))

    def test_vocal_field_is_not_taken_as_genre(self):
        self.assertEqual(genre_from_caption("English, female vocals, 108 BPM"), ("", ""))


if __name__ == "__main__":
    unittest.main()
