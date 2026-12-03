"""Reads the tags a cover is drawn from straight out of the audio file (MP3, WAV, M4A, FLAC).

Standard fields: title, album, genre, comment, lyrics (ID3 TIT2, TALB, TCON, COMM, USLT and
their MP4 and Vorbis equivalents). Optional free-form fields, first one present wins:
  style:        STYLE, SUBGENRE, TARGET_SUBGENRE
  mood:         MOOD, TARGET_MOODS, DSP_MOOD_DESCRIPTOR
  story:        STORY, TARGET_STORY
  imagery:      IMAGERY, TARGET_IMAGERY
  cover_prompt: COVER_PROMPT, TARGET_COVER_PROMPT
  songwriter:   GEN_SONGWRITER_ID, GEN_SONGWRITER_REVISION
"""
from __future__ import annotations

from pathlib import Path

from plugin_rpc import BAD_INPUT, PluginError

STYLE_KEYS = ("STYLE", "SUBGENRE", "TARGET_SUBGENRE")
MOOD_KEYS = ("MOOD", "TARGET_MOODS", "DSP_MOOD_DESCRIPTOR")
STORY_KEYS = ("STORY", "TARGET_STORY")
IMAGERY_KEYS = ("IMAGERY", "TARGET_IMAGERY")
COVER_PROMPT_KEYS = ("COVER_PROMPT", "TARGET_COVER_PROMPT")


def read(path: Path) -> dict:
    """Tag snapshot for one audio file; missing or empty keys are left out."""
    if not path.is_file():
        raise PluginError(BAD_INPUT, f"Audio file not found: {path.name}")
    ext = path.suffix.lower().lstrip(".")
    try:
        if ext in ("mp3", "wav"):
            meta = _id3(path, ext)
        elif ext in ("m4a", "mp4", "aac"):
            meta = _mp4(path)
        elif ext == "flac":
            meta = _flac(path)
        else:
            raise PluginError(BAD_INPUT, f"Unsupported audio format: .{ext}")
    except PluginError:
        raise
    except Exception as error:  # noqa: BLE001 - unreadable file
        raise PluginError(BAD_INPUT, f"Could not read tags from {path.name}") from error
    return {k: v for k, v in meta.items() if v not in (None, "", [])}


def _first(custom: dict, keys: tuple[str, ...]) -> str:
    for key in keys:
        if val := str(custom.get(key) or "").strip():
            return val
    return ""


def _merge_genres(container_genres: list[str], target_genre: str) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in ([target_genre] if target_genre else []) + list(container_genres):
        text = str(raw or "").strip()
        if text and text.lower() not in seen:
            seen.add(text.lower())
            out.append(text)
    return out


def _custom_fields(custom: dict) -> dict:
    return {
        "style": _first(custom, STYLE_KEYS),
        "mood": _first(custom, MOOD_KEYS),
        "story": _first(custom, STORY_KEYS),
        "imagery": _first(custom, IMAGERY_KEYS),
        "cover_prompt": _first(custom, COVER_PROMPT_KEYS),
        "songwriter_id": str(custom.get("GEN_SONGWRITER_ID") or "").strip(),
        "songwriter_revision": str(custom.get("GEN_SONGWRITER_REVISION") or "").strip(),
    }


def _id3(path: Path, ext: str) -> dict:
    if ext == "wav":
        from mutagen.wave import WAVE
        tags = WAVE(str(path)).tags
    else:
        from mutagen.id3 import ID3, ID3NoHeaderError
        try:
            tags = ID3(str(path))
        except ID3NoHeaderError:
            tags = None
    if tags is None:
        return {}

    def text(frame_id: str) -> str:
        return str(tags[frame_id].text[0]) if frame_id in tags and tags[frame_id].text else ""

    comments = [f for f in tags.getall("COMM") if not f.desc] or tags.getall("COMM")
    uslt = tags.getall("USLT")
    custom = {f.desc.upper(): str(f.text[0]) for f in tags.getall("TXXX") if f.text}
    tcon = [str(g) for g in tags["TCON"].text] if "TCON" in tags else []
    return {
        "title": text("TIT2"),
        "album": text("TALB"),
        "genre": _merge_genres(tcon, custom.get("TARGET_GENRE", "")),
        "comment": str(comments[0].text[0]) if comments and comments[0].text else "",
        "lyrics": str(uslt[0].text) if uslt and getattr(uslt[0], "text", "") else "",
        **_custom_fields(custom),
    }


def _mp4(path: Path) -> dict:
    from mutagen.mp4 import MP4
    audio = MP4(str(path))

    def first(atom: str) -> str:
        return str(audio[atom][0]) if atom in audio and audio[atom] else ""

    prefix = "----:com.apple.iTunes:"
    custom = {atom[len(prefix):].upper(): bytes(values[0]).decode("utf-8", "ignore")
              for atom, values in audio.items() if atom.startswith(prefix) and values}
    genres = [str(g) for g in audio.get("\xa9gen", [])]
    return {
        "title": first("\xa9nam"),
        "album": first("\xa9alb"),
        "genre": _merge_genres(genres, custom.get("TARGET_GENRE", "")),
        "comment": first("\xa9cmt"),
        "lyrics": first("\xa9lyr"),
        **_custom_fields(custom),
    }


def _flac(path: Path) -> dict:
    from mutagen.flac import FLAC
    audio = FLAC(str(path))
    custom = {key.upper(): values[0] for key, values in audio.items() if values}
    genres = list(audio.get("genre", []))
    return {
        "title": custom.get("TITLE", ""),
        "album": custom.get("ALBUM", ""),
        "genre": _merge_genres(genres, custom.get("TARGET_GENRE", "")),
        "comment": custom.get("COMMENT", ""),
        "lyrics": custom.get("LYRICS", ""),
        **_custom_fields(custom),
    }
