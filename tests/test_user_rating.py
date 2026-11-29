"""The listener's 0-10 rating in an MP3's ID3 POPM frame (Resources/user_rating.py).

Every check reopens the file after saving. Fixtures are built in a temp folder: a few
MPEG-1 Layer III frames (no encoder needed) with ID3 tags added by mutagen or by hand.
"""

import os
from pathlib import Path
import sys
import tempfile
import unittest

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / "Resources"))

from mutagen.id3 import APIC, ID3, POPM, TIT2, TXXX  # noqa: E402
import user_rating  # noqa: E402

OTHER_APP = "Windows Media Player 9 Series"
COVER = b"\xff\xd8\xff\xe0" + bytes(range(256)) * 4 + b"\xff\xd9"


def _audio() -> bytes:
    """40 frames of MPEG-1 Layer III, 128 kbps, 44.1 kHz stereo (417-byte frames)."""
    payload = bytes((i * 7) % 251 for i in range(413))
    return (b"\xff\xfb\x90\x00" + payload) * 40


def _syncsafe(n: int) -> bytes:
    return bytes([(n >> 21) & 0x7F, (n >> 14) & 0x7F, (n >> 7) & 0x7F, n & 0x7F])


def _audio_payload(path: Path) -> bytes:
    """The file without its ID3v2 tag at the front and ID3v1 tag at the end."""
    data = path.read_bytes()
    if data[:3] == b"ID3":
        size = 0
        for b in data[6:10]:
            size = (size << 7) | b
        data = data[10 + size + (10 if data[5] & 0x10 else 0):]
    if len(data) >= 128 and data[-128:-125] == b"TAG":
        data = data[:-128]
    return data


class UserRatingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def mp3(self, name="song.mp3", version=None, frames=()) -> Path:
        path = self.dir / name
        path.write_bytes(_audio())
        if version is not None:
            tags = ID3()
            for frame in frames:
                tags.add(frame)
            tags.save(str(path), v2_version=version)
        return path

    def full_fixture(self, version=4) -> Path:
        """Another app's rating, the app's own rating with a play counter, a cover and a
        SongBench score."""
        return self.mp3(version=version, frames=[
            TIT2(encoding=3, text="Snow Bear"),
            POPM(email=OTHER_APP, rating=196, count=7),
            POPM(email=user_rating.POPM_EMAIL, rating=128, count=42),
            APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover", data=COVER),
            TXXX(encoding=3, desc="SB_SCORE_OVERALL", text="6.593"),
        ])

    def test_all_101_ratings_round_trip_with_distinct_bytes(self):
        path = self.mp3()
        seen = set()
        for tenths in range(101):
            score = tenths / 10
            self.assertTrue(user_rating.write_rating(path, score))
            self.assertEqual(user_rating.read_rating(path), score)
            rating_byte = ID3(str(path))[f"POPM:{user_rating.POPM_EMAIL}"].rating
            self.assertEqual(rating_byte, round(1 + score * 254 / 10))
            seen.add(rating_byte)
        self.assertEqual(len(seen), 101)

    def test_5_4_is_stored_as_byte_138(self):
        path = self.mp3()
        user_rating.write_rating(path, 5.4)
        self.assertEqual(ID3(str(path))[f"POPM:{user_rating.POPM_EMAIL}"].rating, 138)
        self.assertEqual(user_rating.read_rating(path), 5.4)

    def test_unrated_zero_ten_unrated(self):
        path = self.mp3(version=4, frames=[TIT2(encoding=3, text="Snow Bear")])
        self.assertIsNone(user_rating.read_rating(path))
        user_rating.write_rating(path, 0)
        self.assertEqual(user_rating.read_rating(path), 0)  # 0/10, not Unrated
        self.assertEqual(ID3(str(path))[f"POPM:{user_rating.POPM_EMAIL}"].rating, 1)
        user_rating.write_rating(path, 10)
        self.assertEqual(user_rating.read_rating(path), 10)
        self.assertTrue(user_rating.write_rating(path, None))
        self.assertIsNone(user_rating.read_rating(path))
        self.assertEqual(ID3(str(path)).getall("POPM"), [])
        self.assertEqual(str(ID3(str(path))["TIT2"]), "Snow Bear")

    def test_edit_keeps_other_frames_counter_cover_scores_and_audio(self):
        path = self.full_fixture()
        audio = _audio_payload(path)
        user_rating.write_rating(path, 3)

        tags = ID3(str(path))
        ours = tags[f"POPM:{user_rating.POPM_EMAIL}"]
        self.assertEqual((ours.rating, ours.count), (77, 42))
        other = tags[f"POPM:{OTHER_APP}"]
        self.assertEqual((other.rating, other.count), (196, 7))
        self.assertEqual(tags.getall("APIC")[0].data, COVER)
        self.assertEqual(str(tags["TXXX:SB_SCORE_OVERALL"]), "6.593")
        self.assertEqual(str(tags["TIT2"]), "Snow Bear")
        self.assertEqual(_audio_payload(path), audio)

    def test_clear_removes_only_the_apps_frame(self):
        path = self.full_fixture()
        self.assertTrue(user_rating.write_rating(path, None))
        tags = ID3(str(path))
        self.assertEqual([f.email for f in tags.getall("POPM")], [OTHER_APP])
        self.assertEqual(tags.getall("APIC")[0].data, COVER)

    def test_no_write_when_value_unchanged(self):
        path = self.mp3(version=4, frames=[TIT2(encoding=3, text="x")])
        before = (path.read_bytes(), os.stat(path).st_mtime_ns)
        self.assertFalse(user_rating.write_rating(path, None))  # already unrated
        self.assertEqual((path.read_bytes(), os.stat(path).st_mtime_ns), before)
        user_rating.write_rating(path, 6)
        before = (path.read_bytes(), os.stat(path).st_mtime_ns)
        self.assertFalse(user_rating.write_rating(path, 6))
        self.assertEqual((path.read_bytes(), os.stat(path).st_mtime_ns), before)

    def test_tag_version_is_kept(self):
        for version in (3, 4):
            path = self.full_fixture(version=version)
            user_rating.write_rating(path, 9)
            self.assertEqual(ID3(str(path)).version[:2], (2, version))
            self.assertEqual(user_rating.read_rating(path), 9)

    def test_untagged_file_gets_v23(self):
        path = self.mp3()
        audio = _audio_payload(path)
        user_rating.write_rating(path, 5)
        self.assertEqual(ID3(str(path)).version[:2], (2, 3))
        self.assertEqual(_audio_payload(path), audio)

    def test_v22_file_is_saved_as_v23_with_its_title(self):
        path = self.dir / "old.mp3"
        text = b"\x00Old Title"
        frame = b"TT2" + len(text).to_bytes(3, "big") + text
        path.write_bytes(b"ID3\x02\x00\x00" + _syncsafe(len(frame)) + frame + _audio())
        user_rating.write_rating(path, 7)
        tags = ID3(str(path))
        self.assertEqual(tags.version[:2], (2, 3))
        self.assertEqual(str(tags["TIT2"]), "Old Title")
        self.assertEqual(user_rating.read_rating(path), 7)
        self.assertEqual(_audio_payload(path), _audio())

    def test_v1_only_file_gets_v23_and_keeps_v1(self):
        path = self.dir / "v1.mp3"
        v1 = b"TAG" + b"V1 Title".ljust(30, b"\x00") + bytes(30 + 30 + 4 + 30) + b"\xff"
        path.write_bytes(_audio() + v1)
        user_rating.write_rating(path, 2)
        self.assertEqual(ID3(str(path)).version[:2], (2, 3))
        self.assertEqual(path.read_bytes()[-128:], v1)
        self.assertEqual(user_rating.read_rating(path), 2)
        self.assertEqual(_audio_payload(path), _audio())

    def test_read_maps_unknown_and_other_bytes(self):
        path = self.mp3(version=4, frames=[POPM(email=user_rating.POPM_EMAIL, rating=0, count=0)])
        self.assertIsNone(user_rating.read_rating(path))  # byte 0 is "unknown"
        for rating_byte, score in ((1, 0.0), (138, 5.4), (196, 7.7), (64, 2.5), (255, 10.0)):
            tags = ID3(str(path))
            tags[f"POPM:{user_rating.POPM_EMAIL}"].rating = rating_byte
            tags.save(str(path), v2_version=4)
            self.assertEqual(user_rating.read_rating(path), score)

    def test_another_apps_rating_is_not_read_as_ours(self):
        path = self.mp3(version=4, frames=[POPM(email=OTHER_APP, rating=255, count=3)])
        self.assertIsNone(user_rating.read_rating(path))

    def test_invalid_scores_are_rejected_and_file_unchanged(self):
        path = self.full_fixture()
        before = path.read_bytes()
        for bad in (10.1, -0.1, 5.55, float("nan"), True, "7"):
            with self.assertRaises(ValueError):
                user_rating.write_rating(path, bad)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(list(self.dir.glob(".*rating-tmp*")), [])

    def test_only_mp3_files(self):
        wav = self.dir / "song.wav"
        wav.write_bytes(b"RIFF")
        with self.assertRaises(ValueError):
            user_rating.write_rating(wav, 5)


if __name__ == "__main__":
    unittest.main()
