"""Writes a JPEG into an audio file as its front cover, the tag every player reads:
MP3 and WAV an ID3v2.4 APIC frame (type 3, front cover), M4A a `covr` atom, FLAC a
type-3 PICTURE block.

Works on a copy and swaps it in only after the audio reads back unchanged and the new
cover reads back byte for byte, so a failure never damages the original."""
from __future__ import annotations

import io
import os
from pathlib import Path
import shutil

from plugin_rpc import BAD_INPUT, JOB_FAILED, PluginError

SUPPORTED = ("mp3", "wav", "m4a", "mp4", "aac", "flac")


def jpeg_bytes(image, quality: int = 90) -> bytes:
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, format="JPEG", quality=quality, optimize=True)
    return buffer.getvalue()


def _signature(path: Path) -> tuple | None:
    """What must not change when only the cover changes: length, rate, channels."""
    from mutagen import File as MutagenFile
    info = getattr(MutagenFile(str(path)), "info", None)
    if info is None:
        return None
    return (round(float(getattr(info, "length", 0) or 0), 3),
            getattr(info, "sample_rate", None), getattr(info, "channels", None))


def read_front_cover(path: Path) -> bytes | None:
    ext = path.suffix.lower().lstrip(".")
    if ext in ("mp3", "wav"):
        if ext == "wav":
            from mutagen.wave import WAVE
            tags = WAVE(str(path)).tags
        else:
            from mutagen.id3 import ID3, ID3NoHeaderError
            try:
                tags = ID3(str(path))
            except ID3NoHeaderError:
                return None
        frames = [f for f in (tags.getall("APIC") if tags else []) if f.type == 3]
        return bytes(frames[0].data) if frames else None
    if ext in ("m4a", "mp4", "aac"):
        from mutagen.mp4 import MP4
        covers = MP4(str(path)).get("covr") or []
        return bytes(covers[0]) if covers else None
    if ext == "flac":
        from mutagen.flac import FLAC
        pictures = [p for p in FLAC(str(path)).pictures if p.type == 3]
        return bytes(pictures[0].data) if pictures else None
    return None


def _write(work: Path, ext: str, data: bytes) -> None:
    if ext in ("mp3", "wav"):
        from mutagen.id3 import APIC, ID3, ID3NoHeaderError
        if ext == "wav":
            from mutagen.wave import WAVE
            audio = WAVE(str(work))
            if audio.tags is None:
                audio.add_tags()
            tags = audio.tags
        else:
            try:
                tags = ID3(str(work))
            except ID3NoHeaderError:
                tags = ID3()
        for frame in [f for f in tags.getall("APIC") if f.type == 3]:
            tags.delall(frame.HashKey)
        tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover", data=data))
        if ext == "wav":
            audio.save()
        else:
            tags.save(str(work), v2_version=4)
    elif ext in ("m4a", "mp4", "aac"):
        from mutagen.mp4 import MP4, MP4Cover
        audio = MP4(str(work))
        audio["covr"] = [MP4Cover(data, imageformat=MP4Cover.FORMAT_JPEG)]
        audio.save()
    else:
        from mutagen.flac import FLAC, Picture
        from PIL import Image
        audio = FLAC(str(work))
        kept = [p for p in audio.pictures if p.type != 3]
        audio.clear_pictures()
        for picture in kept:
            audio.add_picture(picture)
        cover = Picture()
        cover.type, cover.mime, cover.desc, cover.data = 3, "image/jpeg", "Cover", data
        with Image.open(io.BytesIO(data)) as image:
            cover.width, cover.height = image.size
        cover.depth = 24
        audio.add_picture(cover)
        audio.save()


TAG_NAMES = {"mp3": "ID3v2.4 APIC (front cover)", "wav": "ID3v2.4 APIC (front cover)",
             "m4a": "MP4 covr", "mp4": "MP4 covr", "aac": "MP4 covr", "flac": "FLAC PICTURE (front cover)"}


def write_front_cover(audio_path: Path, data: bytes) -> str:
    """Writes the cover and returns the name of the tag it went into."""
    ext = audio_path.suffix.lower().lstrip(".")
    if ext not in SUPPORTED:
        raise PluginError(BAD_INPUT, f"Covers are not supported for .{ext} files")
    if not data.startswith(b"\xff\xd8"):
        raise PluginError(BAD_INPUT, "Cover image is not a JPEG")
    if not audio_path.is_file():
        raise PluginError(BAD_INPUT, f"Audio file not found: {audio_path.name}")
    work = audio_path.with_name(f".{audio_path.stem}.cover-tmp{audio_path.suffix}")
    try:
        before = _signature(audio_path)
        if before is None:
            raise PluginError(BAD_INPUT, f"{audio_path.name} is not readable audio")
        shutil.copy2(audio_path, work)
        _write(work, ext, data)
        if _signature(work) != before:
            raise PluginError(JOB_FAILED, "Audio changed while writing the cover; original kept")
        if read_front_cover(work) != data:
            raise PluginError(JOB_FAILED, "Cover did not read back; original kept")
        os.replace(work, audio_path)
        return TAG_NAMES[ext]
    except PluginError:
        raise
    except Exception as error:  # noqa: BLE001 - OSError, MutagenError and others
        raise PluginError(JOB_FAILED, f"Could not write the cover into {audio_path.name}: "
                                      f"{rpc_reason(error)}") from error
    finally:
        try:
            work.unlink(missing_ok=True)
        except OSError:
            pass


def rpc_reason(error: BaseException) -> str:
    """A short, path-free reason for a UI message."""
    if isinstance(error, PermissionError):
        return "permission denied"
    if isinstance(error, OSError) and error.strerror:
        return error.strerror.lower()
    return type(error).__name__
