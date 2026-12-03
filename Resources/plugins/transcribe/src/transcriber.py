"""Sample-to-cover transcription: SheetSage2 + MERT2 ABC score and Whisper structured lyrics."""
from __future__ import annotations

import gc
import math
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time

from plugin_rpc import BAD_INPUT, INVALID_PARAMS, JOB_FAILED, Job, PluginError
import artifact

VALID_TASKS = ("melody-full", "melody-vocal", "full")
VALID_LANGUAGES = (
    "auto", "en", "zh", "ja", "ko", "es", "fr", "de", "it", "pt", "ru", "nl", "sv", "pl", "tr", "ar", "hi"
)

# SheetSage2 structure label -> YuE2 lyric section tag (None = silence / skip)
_SECTION_TAGS: dict[str, str | None] = {
    "silence": None,
    "preshot": None,
    "intro": "[Intro]",
    "intro and verse": "[Verse]",
    "verse": "[Verse]",
    "verse and pre-chorus": "[Verse]",
    "rap": "[Verse]",
    "irregular": "[Verse]",
    "theme": "[Verse]",
    "development": "[Verse]",
    "variation": "[Verse]",
    "pre-chorus": "[Pre-Chorus]",
    "pre-chorus and chorus": "[Chorus]",
    "chorus": "[Chorus]",
    "loop": "[Chorus]",
    "post-chorus": "[Post-Chorus]",
    "bridge": "[Bridge]",
    "interlude": "[Instrumental]",
    "instrumental": "[Instrumental]",
    "solo": "[Solo]",
    "pre-outro": "[Outro]",
    "outro": "[Outro]",
    "fade-out": "[Outro]",
}

_HALLUCINATIONS = frozenset({
    "thank you", "thank you.", "thanks for watching", "thanks for watching!",
    "thanks for listening", "subtitles by", "amara.org", "you",
})
_BRACKET_NOISE = re.compile(r"^[\[\(].*[\]\)]$")


def parse_lab_intervals(lab_text: str) -> list[tuple[float, float, str]]:
    """Parse `start\\tend\\tlabel` lines from SheetSage2 `.lab` text."""
    intervals: list[tuple[float, float, str]] = []
    for raw in (lab_text or "").splitlines():
        parts = raw.strip().split("\t")
        if len(parts) < 3:
            continue
        try:
            start, end = float(parts[0]), float(parts[1])
        except ValueError:
            continue
        label = parts[2].strip()
        if end > start and label:
            intervals.append((start, end, label))
    return intervals


def parse_bpm_from_beats(beat_lab: str) -> float | None:
    """Estimate BPM from median inter-beat interval in `beat.lab`."""
    times: list[float] = []
    for raw in (beat_lab or "").splitlines():
        parts = raw.strip().split("\t")
        if not parts:
            continue
        try:
            t = float(parts[0])
        except ValueError:
            continue
        if math.isfinite(t):
            times.append(t)
    if len(times) < 2:
        return None
    diffs = [b - a for a, b in zip(times, times[1:]) if b > a + 1e-3]
    if not diffs:
        return None
    diffs.sort()
    mid = len(diffs) // 2
    period = diffs[mid] if len(diffs) % 2 else 0.5 * (diffs[mid - 1] + diffs[mid])
    if period <= 0:
        return None
    bpm = 60.0 / period
    return round(bpm, 1) if 25.0 <= bpm <= 300.0 else None


def parse_dominant_key(key_lab: str) -> tuple[str, str]:
    """Return `(tonic, scale)` (e.g. `('A', 'minor')`) for the longest key span in `key.lab`."""
    totals: dict[str, float] = {}
    for start, end, label in parse_lab_intervals(key_lab):
        if label != "N":
            totals[label] = totals.get(label, 0.0) + (end - start)
    if not totals:
        return "", ""
    best = max(totals.items(), key=lambda kv: kv[1])[0]
    if ":" in best:
        tonic, qual = best.split(":", 1)
        scale = "minor" if qual.lower().startswith("min") else "major"
        return tonic.strip(), scale
    return best.strip(), ""


def clean_lyric_line(text: str, no_speech_prob: float = 0.0) -> str:
    """Strip music symbols and known silence hallucinations from one Whisper segment."""
    cleaned = text.replace("♪", "").replace("♫", "").strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    if not cleaned or _BRACKET_NOISE.match(cleaned):
        return ""
    if no_speech_prob > 0.80:
        return ""
    if no_speech_prob > 0.50 and cleaned.lower().rstrip(".!?") in _HALLUCINATIONS:
        return ""
    return cleaned


def format_structured_lyrics(
    segments: list[dict],
    structure_intervals: list[tuple[float, float, str]],
) -> tuple[str, bool]:
    """Align timestamped Whisper segments onto SheetSage2 structure sections.

    Returns `(formatted_lyrics, is_instrumental)`.
    """
    lines: list[tuple[float, float, str]] = []
    for seg in segments:
        line = clean_lyric_line(
            str(seg.get("text") or ""),
            float(seg.get("no_speech_prob") or 0.0),
        )
        if not line:
            continue
        start = float(seg.get("start") or 0.0)
        end = max(start, float(seg.get("end") or start))
        # Collapse immediate identical line loops sometimes emitted across window edges.
        if lines and lines[-1][2].casefold() == line.casefold() and start - lines[-1][1] < 1.0:
            continue
        lines.append((start, end, line))

    if not lines:
        return "[Instrumental]", True

    # Map SheetSage2 structure spans to canonical tags.
    spans: list[tuple[float, float, str]] = []
    for start, end, raw_label in structure_intervals:
        tag = _SECTION_TAGS.get(raw_label.strip().lower())
        if tag is None:
            continue
        if spans and spans[-1][2] == tag and abs(start - spans[-1][1]) < 0.5:
            spans[-1] = (spans[-1][0], end, tag)
        else:
            spans.append((start, end, tag))

    if not spans:
        # Fallback when structure has no usable labels: split into [Verse] stanzas on >= 4.5s gaps.
        blocks: list[list[str]] = [[]]
        prev_end = lines[0][0]
        for start, end, text in lines:
            if blocks[-1] and start - prev_end >= 4.5:
                blocks.append([])
            blocks[-1].append(text)
            prev_end = end
        out = "\n\n".join("[Verse]\n" + "\n".join(b) for b in blocks if b)
        return out, False

    def tag_at(midpoint: float) -> tuple[int, str]:
        for idx, (s, e, tag) in enumerate(spans):
            if s - 0.25 <= midpoint <= e + 0.25:
                return idx, tag
        # Nearest span if outside edges
        nearest = min(range(len(spans)), key=lambda i: min(abs(midpoint - spans[i][0]), abs(midpoint - spans[i][1])))
        return nearest, spans[nearest][2]

    bucketed: dict[int, list[str]] = {}
    for start, end, text in lines:
        idx, _ = tag_at(0.5 * (start + end))
        bucketed.setdefault(idx, []).append(text)

    first_vocal = min(bucketed)
    last_vocal = max(bucketed)
    rendered: list[str] = []
    last_header: str | None = None

    for idx, (s, e, tag) in enumerate(spans):
        seg_lines = bucketed.get(idx)
        if seg_lines:
            # If Whisper heard singing inside a span SheetSage2 called Instrumental, promote to [Verse].
            effective_tag = "[Verse]" if tag in ("[Instrumental]", "[Intro]") and len(seg_lines) >= 2 else tag
            if effective_tag == last_header and rendered:
                rendered[-1] = rendered[-1] + "\n" + "\n".join(seg_lines)
            else:
                rendered.append(effective_tag + "\n" + "\n".join(seg_lines))
                last_header = effective_tag
        elif first_vocal < idx < last_vocal and tag in ("[Instrumental]", "[Solo]") and (e - s) >= 6.0:
            if last_header != tag:
                rendered.append(tag)
                last_header = tag

    return "\n\n".join(rendered), False


def _read_source_hints(audio_path: Path) -> dict[str, str]:
    """Read optional title and genre tags from the source recording via mutagen."""
    hints = {"title": "", "genre": ""}
    try:
        import mutagen
        easy = mutagen.File(str(audio_path), easy=True)
        if easy and easy.tags:
            titles = easy.tags.get("title") or []
            genres = easy.tags.get("genre") or []
            if titles and str(titles[0]).strip():
                hints["title"] = str(titles[0]).strip()
            if genres:
                cleaned = [str(g).strip() for g in genres if str(g).strip()]
                if cleaned:
                    hints["genre"] = ", ".join(dict.fromkeys(cleaned))
    except Exception:
        pass
    return hints


def build_suggested_style(genre: str, key: str, scale: str, bpm: float | None, instrumental: bool) -> str:
    bits: list[str] = []
    if genre:
        bits.append(genre)
    if key:
        bits.append(f"{key} {scale}".strip())
    if bpm:
        bits.append(f"{bpm:g} BPM")
    if instrumental and "instrumental" not in genre.lower():
        bits.append("instrumental")
    return ", ".join(bits)


def _decode_mono_float32(audio_path: Path, sample_rate: int, max_seconds: float | None, job: Job | None) -> "object":
    """Decode any macOS-supported audio container to mono float32 at `sample_rate` without requiring ffmpeg."""
    import numpy as np
    import soundfile as sf

    if job is not None:
        job.check()
    tmp_dir = Path(tempfile.mkdtemp(prefix="transcribe-decode-"))
    tmp_wav = tmp_dir / "decoded.wav"
    waveform = None
    try:
        proc = subprocess.run(
            ["/usr/bin/afconvert", "-f", "WAVE", "-d", f"LEF32@{sample_rate}", "-c", "1",
             str(audio_path), str(tmp_wav)],
            capture_output=True,
            text=True,
        )
        if proc.returncode == 0 and tmp_wav.is_file():
            waveform, _ = sf.read(str(tmp_wav), dtype="float32", always_2d=False)
    except OSError:
        waveform = None
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    if waveform is None:
        try:
            data, sr = sf.read(str(audio_path), dtype="float32", always_2d=True)
            mono = data.mean(axis=1)
            if int(sr) != sample_rate:
                from scipy.signal import resample_poly
                g = math.gcd(int(sr), sample_rate)
                mono = resample_poly(mono, sample_rate // g, int(sr) // g).astype(np.float32)
            waveform = mono
        except Exception as error:
            raise PluginError(BAD_INPUT, "Audio file could not be decoded") from error

    arr = np.asarray(waveform, dtype=np.float32).reshape(-1)
    if max_seconds is not None and max_seconds > 0:
        arr = arr[: round(max_seconds * sample_rate)]
    if arr.size < 1025 or not np.isfinite(arr).all():
        raise PluginError(BAD_INPUT, "Audio is too short or contains invalid samples")
    return arr


class Transcriber:
    def __init__(self, data: Path) -> None:
        self.data = data
        self._sheetsage = None

    def load(self, job: Job | None = None) -> None:
        if self._sheetsage is not None:
            return
        from lyra.transcription.model import SheetSage2

        def cancelled() -> bool:
            if job is not None:
                job.check()
            return False

        self._sheetsage = SheetSage2.from_pretrained(
            str(artifact.sheetsage_path(self.data)),
            str(artifact.mert_path(self.data)),
            offline=True,
            cancelled=cancelled,
        )

    def unload(self) -> None:
        self._sheetsage = None
        gc.collect()
        try:
            import mlx.core as mx
            mx.clear_cache()
        except Exception:
            pass

    def transcribe(
        self,
        audio_path: Path,
        job: Job | None,
        *,
        task: str = "melody-full",
        language: str = "auto",
        skip_lyrics: bool = False,
        max_seconds: float | None = None,
    ) -> dict:
        if not audio_path.is_file():
            raise PluginError(BAD_INPUT, "Source audio file does not exist")
        if task not in VALID_TASKS:
            raise PluginError(INVALID_PARAMS, f"task must be one of {', '.join(VALID_TASKS)}")
        lang = (language or "auto").strip().lower()
        if lang not in VALID_LANGUAGES:
            raise PluginError(INVALID_PARAMS, f"Unsupported language '{language}'")
        if max_seconds is not None and (isinstance(max_seconds, bool) or not isinstance(max_seconds, (int, float)) or max_seconds <= 0):
            raise PluginError(INVALID_PARAMS, "max_seconds must be a positive number")

        started = time.monotonic()
        if job is not None:
            job.progress("decode", 0.05, "Decoding source audio")
        waveform_24k = _decode_mono_float32(audio_path, 24_000, max_seconds, job)
        duration_sec = round(float(len(waveform_24k)) / 24_000.0, 3)

        if job is not None:
            job.progress("load", 0.12, "Loading SheetSage2 + MERT2")
        self.load(job)

        import lyra.transcription.pipeline as lpipe
        import mlx.core as mx

        def cancelled() -> bool:
            if job is not None:
                job.check()
            return False

        def on_score_progress(info: dict) -> None:
            if job is None:
                return
            if info.get("stage") == "encoding":
                win = int(info.get("window", 1))
                total = max(1, int(info.get("windows", 1)))
                frac = 0.15 + 0.50 * ((win - 1) / total)
                job.progress("score", round(frac, 3), f"Transcribing melody window {win}/{total}")
            elif info.get("stage") == "decoding":
                toks = int(info.get("tokens", 0))
                job.progress("score", None, f"Decoding score ({toks} tokens)")

        workdir = Path(tempfile.mkdtemp(prefix="songtranscribe-"))
        orig_decode = lpipe.decode_audio
        try:
            lpipe.decode_audio = lambda _cmd, _cancelled=None, timeout=600: waveform_24k
            score_res = lpipe.transcribe(
                audio_path,
                workdir / "out",
                model=self._sheetsage,
                offline=True,
                task=task,
                max_seconds=max_seconds,
                cancelled=cancelled,
                progress=on_score_progress,
            )
        except PluginError:
            raise
        except Exception as error:
            raise PluginError(JOB_FAILED, f"Melody transcription failed: {str(error).splitlines()[0]}"[:200]) from error
        finally:
            lpipe.decode_audio = orig_decode
            shutil.rmtree(workdir, ignore_errors=True)

        abc_score = (score_res.get("abc") or "").strip()
        if not abc_score or score_res.get("status") != "complete":
            detail = score_res.get("abc_error") or "no melody detected"
            raise PluginError(BAD_INPUT, f"Could not extract a usable ABC score ({detail})")

        labs = score_res.get("labs") or {}
        bpm = parse_bpm_from_beats(labs.get("beat", ""))
        key_tonic, key_scale = parse_dominant_key(labs.get("key", ""))
        structure = parse_lab_intervals(labs.get("structure", ""))
        mx.clear_cache()

        lyrics = "[Instrumental]"
        instrumental = True
        detected_language = None
        if not skip_lyrics:
            if job is not None:
                job.check()
                job.progress("lyrics", 0.72, "Transcribing lyrics with Whisper")
            try:
                from scipy.signal import resample_poly
                import mlx_whisper

                waveform_16k = resample_poly(waveform_24k, 2, 3).astype("float32")
                whisper_kwargs: dict = {
                    "path_or_hf_repo": str(artifact.whisper_path(self.data)),
                    "condition_on_previous_text": False,
                    "word_timestamps": False,
                    "verbose": None,
                }
                if lang != "auto":
                    whisper_kwargs["language"] = lang
                asr = mlx_whisper.transcribe(waveform_16k, **whisper_kwargs)
                detected_language = asr.get("language")
                lyrics, instrumental = format_structured_lyrics(asr.get("segments") or [], structure)
            except PluginError:
                raise
            except Exception as error:
                # Melody is the essential cover input; report lyric fallback cleanly without losing the score.
                print(f"Whisper lyric transcription warning: {error}", flush=True)
                lyrics, instrumental = "", False
            finally:
                gc.collect()
                mx.clear_cache()

        hints = _read_source_hints(audio_path)
        cot = "full" if task == "full" else "melody"
        suggested_style = build_suggested_style(hints["genre"], key_tonic, key_scale, bpm, instrumental)
        elapsed = round(time.monotonic() - started, 2)
        if job is not None:
            job.progress("done", 1.0, "Transcription complete")

        return {
            "schema": "music.transcribe/1",
            "audio_path": str(audio_path),
            "duration_sec": duration_sec,
            "abc": abc_score,
            "lyrics": lyrics,
            "instrumental": instrumental,
            "cot": cot,
            "task": task,
            "language": detected_language or (None if lang == "auto" else lang),
            "bpm": bpm,
            "key": key_tonic,
            "scale": key_scale,
            "source_title": hints["title"] or audio_path.stem,
            "source_genre": hints["genre"],
            "suggested_style": suggested_style,
            "truncated": bool(score_res.get("truncated")),
            "elapsed_sec": elapsed,
        }
