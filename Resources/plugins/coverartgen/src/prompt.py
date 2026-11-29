"""Builds the cover prompt from config.toml and the song's tags.

The template, the style families and their keywords live in config.toml; this module
cleans the tag values, picks a style and fills the [placeholders]. Pure and
deterministic: the same tags and seed always give the same prompt."""
from __future__ import annotations

import hashlib
from pathlib import Path
import re
import tomllib

from plugin_rpc import BAD_INPUT, JOB_FAILED, PluginError

BUNDLED_CONFIG = Path(__file__).resolve().parent.parent / "config.toml"
FIELDS = ("art_style", "title", "album", "genre", "style", "mood", "comments")
_PLACEHOLDER = re.compile(r"\[([a-z_]+)\]")

# Comments written as labelled sections ("Basic Attributes: ..."): only these describe a picture.
_PICTURE_SECTIONS = ("Global Emotional Progression", "Application Scenarios & Imagery")
_SECTION = re.compile(r"^\s*([A-Z][A-Za-z &/]+?):\s*(.*)$")
# Sound facts that describe no picture and that the model would letter onto the image.
_SOUND_FACTS = [
    re.compile(r"\bbpm is \d+(\.\d+)?\.?", re.I),
    re.compile(r"\bkey is [A-G][#b]?(?: (?:major|minor))?,?(?: and scale is \w+)?\.?", re.I),
    re.compile(r"\b\d+(\.\d+)?\s*BPM\b", re.I),
]
# Flat comments are comma-separated style tags ("pluck synth lead, punchy kick, female vocal").
# A tag that names an instrument, a voice or a production term describes no picture, and the
# model draws the instrument. Tags about atmosphere and feeling are kept.
_SOUND_TAG = re.compile(
    r"\b(synths?|supersaws?|saws?|bass|kicks?|snares?|hi-?hats?|drums?|percussion|claps?|"
    r"guitars?|pianos?|keys|keyboards?|organs?|strings?|violins?|cellos?|brass|horns?|flutes?|"
    r"bells?|plucks?|plucked|pads?|leads?|arpeggios?|chords?|riffs?|beats?|loops?|samples?|808s?|"
    r"reverb|delay|distortion|vocals?|voices?|singers?|tenor|soprano|baritone|alto|choir|"
    r"harmon\w+|delivery|mic|mix\w*|master\w*|four-on-the-floor|bpm|tempo|instrumental|"
    r"acoustic|electric|analog|digital|english|chinese|japanese|korean|spanish)\b"
    r"|^[A-G][#b]?\s+(major|minor)$", re.I)


def config_path(data: Path | None) -> Path:
    """data/config.toml when the user made one, else the copy shipped with the plugin."""
    if data is not None and (data / "config.toml").is_file():
        return data / "config.toml"
    return BUNDLED_CONFIG


def load_config(data: Path | None = None) -> dict:
    path = config_path(data)
    try:
        config = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise PluginError(JOB_FAILED, f"Could not read {path.name}: {error}") from error
    template, families = config.get("template"), config.get("families")
    if not isinstance(template, str) or not template.strip():
        raise PluginError(JOB_FAILED, f"{path.name} has no template")
    if not isinstance(families, dict) or not families:
        raise PluginError(JOB_FAILED, f"{path.name} has no style families")
    for name, family in families.items():
        styles = family.get("styles") if isinstance(family, dict) else None
        if not isinstance(styles, list) or not styles or not all(isinstance(s, str) and s.strip() for s in styles):
            raise PluginError(JOB_FAILED, f"Style family '{name}' in {path.name} needs a list of styles")
    unknown = sorted(set(_PLACEHOLDER.findall(template)) - set(FIELDS))
    if unknown:
        raise PluginError(JOB_FAILED, f"Unknown placeholder [{unknown[0]}] in {path.name}")
    return config


def _clean_title(text: str) -> str:
    text = re.sub(r"\s+v?\d+(\.\d+)*$", "", text.strip())  # "Snowbear 4.1" -> "Snowbear"
    return "" if text.lower() == "untitled" else text


def _clean_comment(text: str, limit: int) -> str:
    sections = {}
    for line in text.splitlines():
        if match := _SECTION.match(line):
            sections[match.group(1).strip()] = match.group(2).strip()
    if sections:
        picture = [sections[name] for name in _PICTURE_SECTIONS if sections.get(name)]
        if not picture:
            return ""  # labelled notes about sound and production only
        text = " ".join(picture)
    elif text.count(",") >= 3:
        text = ", ".join(tag for tag in (t.strip() for t in text.split(",")) if not _SOUND_TAG.search(tag))
    for pattern in _SOUND_FACTS:
        text = pattern.sub("", text)
    text = re.sub(r"(\s*,\s*)+", ", ", text)
    text = re.sub(r"\s+", " ", text).strip(" ,.;")
    if len(text) > limit:
        cut = text[:limit]
        end = cut.rfind(". ")
        text = cut[:end + 1] if end > limit // 2 else cut.rsplit(" ", 1)[0].rstrip(" ,.;")
    return text


def values(tags: dict, config: dict) -> dict:
    """Template values from the file's tags, before the style is picked."""
    genres = tags.get("genre") or []
    genre = (", ".join(genres) if isinstance(genres, list) else str(genres)).strip()
    title = _clean_title(str(tags.get("title") or ""))
    album = _clean_title(str(tags.get("album") or ""))
    style = str(tags.get("style") or "").strip()
    return {
        "title": title,
        "album": "" if album.lower() == title.lower() else album,
        "genre": genre,
        "style": "" if style.lower() in genre.lower() else style,
        "mood": str(tags.get("mood") or "").strip(),
        "comments": _clean_comment(str(tags.get("comment") or ""), int(config.get("max_comment_chars", 600))),
    }


def _matches(keywords: list, text: str) -> int:
    return sum(1 for word in keywords
               if re.search(rf"(?<![\w-]){re.escape(str(word).lower())}(?![\w-])", text))


def _hash(*parts: object) -> int:
    return int.from_bytes(hashlib.sha256("|".join(map(str, parts)).encode("utf-8")).digest()[:8], "big")


def pick_style(config: dict, fields: dict, seed: int) -> tuple[str, str]:
    """(family, style). A family scores 2 per `match` keyword in the genre or style, 1 per
    `mood` word in the mood and 1 per `match` or `scene` word in the cleaned comment. A
    family is chosen with probability proportional to its score (every family equally
    when nothing matches), then a style within it; both choices come from a hash of the
    song and the seed, so they are repeatable."""
    families = config["families"]
    genre_text = " ".join([fields["genre"], fields["style"]]).lower()
    mood_text = fields["mood"].lower()
    comment_text = fields["comments"].lower()
    names = list(families)
    scores = []
    for name in names:
        family = families[name]
        comment_words = list(dict.fromkeys([*family.get("match", []), *family.get("scene", [])]))
        scores.append(2 * _matches(family.get("match", []), genre_text)
                      + _matches(family.get("mood", []), mood_text)
                      + _matches(comment_words, comment_text))
    weights = scores if any(scores) else [1] * len(names)
    song = (fields["title"], fields["album"], fields["genre"], seed)
    point = _hash("family", *song) % sum(weights)
    for name, weight in zip(names, weights):
        if point < weight:
            break
        point -= weight
    styles = families[name]["styles"]
    return name, styles[_hash("style", *song) % len(styles)]


def build(tags: dict, seed: int, config: dict) -> dict:
    """{"prompt", "art_style", "style_family"} for one song. Raises -32002 when the tags
    describe nothing to draw."""
    fields = values(tags, config)
    if not any(fields.values()):
        raise PluginError(BAD_INPUT, "Nothing to draw: the file has no title, genre, mood or comment")
    family, fields["art_style"] = pick_style(config, fields, seed)
    lines = []
    for line in config["template"].strip().splitlines():
        names = _PLACEHOLDER.findall(line)
        if names and not all(fields[name] for name in names):
            continue  # a placeholder on this line has no value in this file
        lines.append(_PLACEHOLDER.sub(lambda m: fields[m.group(1)], line).rstrip())
    prompt = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return {"prompt": prompt, "art_style": fields["art_style"], "style_family": family}
