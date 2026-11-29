"""Reads the tags a cover is drawn from straight out of the audio file (MP3, WAV, M4A, FLAC).

Standard fields: title, album, genre, comment (ID3 TIT2, TALB, TCON, COMM and their MP4 and
Vorbis equivalents). Optional free-form fields, first one present wins:
  style: STYLE, SUBGENRE, TARGET_SUBGENRE
  mood:  MOOD, DSP_MOOD_DESCRIPTOR
"""
from __future__ import annotations

from pathlib import Path

from plugin_rpc import BAD_INPUT, PluginError

STYLE_KEYS = ("STYLE", "SUBGENRE", "TARGET_SUBGENRE")
MOOD_KEYS = ("MOOD", "DSP_MOOD_DESCRIPTOR")


def read(path: Path) -> dict:
    """{"title", "album", "genre", "comment", "style", "mood"}; missing keys left out."""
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


def _first(custom: dict, keys: tuple) -> str:
    for key in keys:
        if custom.get(key):
            return custom[key]
    return ""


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
    custom = {f.desc.upper(): str(f.text[0]) for f in tags.getall("TXXX") if f.text}
    return {"title": text("TIT2"), "album": text("TALB"),
            "genre": [str(g) for g in tags["TCON"].text] if "TCON" in tags else [],
            "comment": str(comments[0].text[0]) if comments and comments[0].text else "",
            "style": _first(custom, STYLE_KEYS), "mood": _first(custom, MOOD_KEYS)}


def _mp4(path: Path) -> dict:
    from mutagen.mp4 import MP4
    audio = MP4(str(path))

    def first(atom: str) -> str:
        return str(audio[atom][0]) if atom in audio and audio[atom] else ""

    prefix = "----:com.apple.iTunes:"
    custom = {atom[len(prefix):].upper(): bytes(values[0]).decode("utf-8", "ignore")
              for atom, values in audio.items() if atom.startswith(prefix) and values}
    return {"title": first("\xa9nam"), "album": first("\xa9alb"),
            "genre": [str(g) for g in audio.get("\xa9gen", [])], "comment": first("\xa9cmt"),
            "style": _first(custom, STYLE_KEYS), "mood": _first(custom, MOOD_KEYS)}


def _flac(path: Path) -> dict:
    from mutagen.flac import FLAC
    audio = FLAC(str(path))
    custom = {key.upper(): values[0] for key, values in audio.items() if values}
    return {"title": custom.get("TITLE", ""), "album": custom.get("ALBUM", ""),
            "genre": list(audio.get("genre", [])), "comment": custom.get("COMMENT", ""),
            "style": _first(custom, STYLE_KEYS), "mood": _first(custom, MOOD_KEYS)}
