"""The listener's 0-10 rating, stored in an MP3 as an ID3 POPM (Popularimeter) frame.

A file can hold several POPM frames, one per application, told apart by their email field.
This module only reads, writes and removes the frame with `POPM_EMAIL`; every other POPM
frame and all other tags are left as they are. Updating an existing frame changes only its
rating byte, so its play counter survives.

Ratings run from 0.0 to 10.0 in steps of 0.1. Byte 0 means "unknown" in ID3 and stands for
Unrated, so a rating is stored as round(1 + score * 254 / 10): 0.0 is byte 1, 5.4 is byte
138, 10.0 is byte 255. All 101 ratings get distinct bytes and read back exactly.
A file keeps its ID3v2.3 or v2.4 tag; a v2.2, v1-only or untagged file gets ID3v2.3 when it
is first rated. The SongBench score (SB_* tags) is separate and never touched here.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil

# Stable across releases: changing it would orphan every rating already written.
POPM_EMAIL = "MusicStudio"


def byte_from_score(score: float) -> int:
    """POPM rating byte for a 0.0-10.0 rating."""
    return round(1 + score * 254 / 10)


def score_from_byte(rating_byte: int) -> float | None:
    """None for byte 0 (unknown); otherwise the rating to one decimal, so bytes written by
    other apps read as the nearest 0.1 step."""
    if rating_byte == 0:
        return None
    return round((rating_byte - 1) * 10 / 254, 1)


def validate_score(score) -> float:
    """The rating rounded to one decimal; ValueError unless it is 0-10 in steps of 0.1."""
    if isinstance(score, bool) or not isinstance(score, (int, float)):
        raise ValueError(f"rating must be a number from 0 to 10 in steps of 0.1, got {score!r}")
    value = round(float(score), 1)
    if not 0 <= value <= 10 or abs(float(score) - value) > 1e-9:
        raise ValueError(f"rating must be a number from 0 to 10 in steps of 0.1, got {score!r}")
    return value


def _frame_key() -> str:
    return f"POPM:{POPM_EMAIL}"


def _load(path: Path):
    """(tags, version to save with). The version is the file's own 2.3 or 2.4; anything
    else (2.2, v1 only, no tag) is saved as 2.3."""
    from mutagen.id3 import ID3, ID3NoHeaderError
    try:
        major = ID3(str(path)).version[1]
    except ID3NoHeaderError:
        return ID3(), 3
    target = major if major in (3, 4) else 3
    return ID3(str(path), v2_version=target), target


def read_rating(path: str | Path) -> float | None:
    """The app's rating in the file, or None when the file has none."""
    from mutagen.id3 import ID3, ID3NoHeaderError
    try:
        frame = ID3(str(path)).get(_frame_key())
    except ID3NoHeaderError:
        return None
    return None if frame is None else score_from_byte(frame.rating)


def _audio_signature(path: Path) -> tuple:
    from mutagen.mp3 import MP3
    info = MP3(str(path)).info
    return round(float(info.length), 3), info.sample_rate, info.channels, info.bitrate


def write_rating(path: str | Path, score: float | None) -> bool:
    """Sets the app's rating (0-10 in steps of 0.1), or removes it with None. Returns True
    when the file was changed and False when it already held that value (nothing is
    written then).

    Works on a copy and swaps it in only after the audio reads back unchanged and the
    rating reads back, so a failure never damages the original."""
    from mutagen.id3 import POPM
    p = Path(path)
    if p.suffix.lower() != ".mp3":
        raise ValueError(f"ratings are written to MP3 files only, not {p.suffix or 'no extension'}")
    if score is not None:
        score = validate_score(score)
    if read_rating(p) == score:
        return False

    work = p.with_name(f".{p.stem}.rating-tmp{p.suffix}")
    try:
        before = _audio_signature(p)
        shutil.copy2(p, work)
        tags, version = _load(work)
        key = _frame_key()
        if score is None:
            tags.delall(key)
        elif key in tags:
            tags[key].rating = byte_from_score(score)
        else:
            tags.add(POPM(email=POPM_EMAIL, rating=byte_from_score(score), count=0))
        tags.save(str(work), v2_version=version)
        if _audio_signature(work) != before:
            raise RuntimeError("audio changed while writing the rating; original kept")
        if read_rating(work) != score:
            raise RuntimeError("rating did not read back; original kept")
        os.replace(work, p)
        return True
    finally:
        work.unlink(missing_ok=True)


def main(argv: list[str]) -> int:
    """`user_rating.py read PATH`, `set PATH 0-10` or `clear PATH`. Prints one JSON object:
    {"rating": N or null, "changed": bool}, or {"error": "..."} with exit status 1."""
    import json
    try:
        command, path, *rest = argv
        if command == "read" and not rest:
            result = {"rating": read_rating(path), "changed": False}
        elif command == "set" and len(rest) == 1:
            score = validate_score(float(rest[0]))
            result = {"rating": score, "changed": write_rating(path, score)}
        elif command == "clear" and not rest:
            result = {"rating": None, "changed": write_rating(path, None)}
        else:
            raise ValueError("usage: user_rating.py read PATH | set PATH 0-10 | clear PATH")
    except Exception as error:  # noqa: BLE001 - reported to the app as one line
        print(json.dumps({"error": f"{type(error).__name__}: {error}"}))
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main(sys.argv[1:]))
