"""Builds the cover prompt from config.toml and the song's visual/narrative metadata.

Music genres, subgenres, instrumentation, and audio production notes are NEVER placed into
the image prompt—otherwise diffusion models draw keyboards, guitars, and studio gear. Musical
tags (`genre`, `style`) are used strictly inside Python to weight visual art traditions, while
only pure visual story, imagery, lyrics, title, and emotional mood enter the prompt text.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
import re
import tomllib

from plugin_rpc import BAD_INPUT, JOB_FAILED, PluginError

BUNDLED_CONFIG = Path(__file__).resolve().parent.parent / "config.toml"
# `genre` and `style` remain recognized placeholder names solely so legacy custom templates
# do not fail validation; `values()` leaves them empty so any line referencing them is omitted.
FIELDS = (
    "art_style", "composition", "lighting",
    "title", "album", "genre", "style", "mood",
    "scene", "comments", "lyrics",
)
_PLACEHOLDER = re.compile(r"\[([a-z_]+)\]")

# In structured MiniMax captions, ONLY `Application Scenarios & Imagery` can hold visual scenes;
# `Global Emotional Progression`, `Basic Attributes`, `Sonics`, `Vocal` and `Arrangement` are musical.
_PICTURE_SECTIONS = ("Application Scenarios & Imagery",)
_SECTION = re.compile(r"^\s*([A-Z][A-Za-z &/]+?):\s*(.*)$")

# Sound and authoring facts that describe no picture or risk triggering rendered text/numbers.
_SOUND_FACTS = [
    re.compile(r"\bbpm is \d+(\.\d+)?\.?", re.I),
    re.compile(r"\bkey is [A-G][#b]?(?: (?:major|minor))?,?(?: and scale is \w+)?\.?", re.I),
    re.compile(r"\b\d+(\.\d+)?\s*BPM\b", re.I),
    re.compile(r"\b\d+(?:\.\d+)?\s*[–-]\s*\d+(?:\.\d+)?\s*(?:Hz|kHz|ms|s|sec|seconds|minutes)\b", re.I),
    re.compile(r"\b(?:above|below|around|at)\s+\d+(?:\.\d+)?\s*(?:Hz|kHz|dB|LUFS)\b", re.I),
]

# Leading framing phrases in Songwriter briefs and MiniMax imagery sections.
_META_CLAUSES = [
    (re.compile(r"\bSong\s+\d+\s+of\s+\d+\s+in\s+a\s+(?:connected\s+)?", re.I), "A "),
    (re.compile(r"\bOriginal storytelling and original words[^.]*\.?", re.I), ""),
    (re.compile(r"\bDo not quote[^.]*\.?", re.I), ""),
    (re.compile(r"\bTarget\s+\d+\s*[–-]\s*\d+\s*seconds[^.]*\.?", re.I), ""),
    (re.compile(r"\bPrimarily instrumental[^.]*\.?", re.I), ""),
    (re.compile(r"\bIt also fits\s+[^.]*\.?", re.I), ""),
    (re.compile(r"\bAlso fits\s+[^.]*\.?", re.I), ""),
    (re.compile(r"\b(?:Suited|Suits)\s+(?:to\s+)?a?\s*(?:film-score\s+|film\s+or\s+game\s+|science-fiction\s+film\s+|sci-fi\s+film\s+)?(?:scene|sequence)\s+(?:of|in which)\s+", re.I), "A scene where "),
    (re.compile(r"\bScore an original\s+([^.]+?)\s+scene\s+in\s+which\s+", re.I), r"In a \1 scene, "),
    (re.compile(r"\bShape the music for an original\s+([^:]+?):\s*", re.I), r"In a \1, "),
    (re.compile(r"\bImagery(?:\s+includes)?:\s*", re.I), "Showing "),
]

# Musical, instrument, vocal and audio-production vocabulary that must never reach the image model.
_MUSIC_VOCAB = re.compile(
    r"\b(synths?|synthesizers?|synthwave|darksynth|supersaws?|saws?|cs-?80|sub-?bass|bass|"
    r"kicks?|snares?|hi-?hats?|drums?|percussion|claps?|guitars?|pianos?|celesta|keys|"
    r"keyboards?|organs?|strings?|violins?|cellos?|brass|horns?|trumpets?|saxophones?|flutes?|"
    r"harps?|bells?|chimes?|plucks?|plucked|pads?|leads?|arpeggios?|chords?|riffs?|beats?|"
    r"loops?|samples?|808s?|drones?|ostinato|portamento|vibrato|melod\w*|motif|harmon\w*|"
    r"reverb|delay|distortion|saturation|compression|bit-?crush\w*|vocals?|voices?|singers?|"
    r"tenor|soprano|baritone|alto|choir|choral|whisper\w*|narrat\w*|spoken\s+word|lyrics?|"
    r"delivery|mic|mix\w*|master\w*|stereo|mono|headroom|four-on-the-floor|bpm|tempo|"
    r"instrumental|outro|intro|verse|chorus|bridge|soundtrack|film-?score|end-?credit\w*|"
    r"listen\w*|music|musical|song|track|album|slowcore|trance|techno|house|edm|dubstep|"
    r"hip-?hop|rap|trap|jazz|bebop|rock|metal|punk|grunge|shoegaze|funk|disco|reggae)\b"
    r"|(?<![\w-])[A-G][#b]?\s+(?:major|minor)\b",
    re.I,
)

_LYRIC_HEADER = re.compile(r"^\s*\[[^\]]*\]\s*$")
_PAREN_ADLIB = re.compile(r"\([^)]*\)\s*$")
_VOCABLE_ONLY = re.compile(
    r"^[\s,.;:!?'-]*(?:o+h+|a+h+|u+h+|m+h*|la+|na+|da+|yeah|hey|woah|oo+)+[\s,.;:!?'-]*$",
    re.I,
)


def config_path(data: Path | None) -> Path:
    """data/config.toml when the user made one, else the copy shipped with the plugin."""
    if data is not None and (data / "config.toml").is_file():
        return data / "config.toml"
    return BUNDLED_CONFIG


def _templates_from(config: dict, name: str) -> list[str]:
    raw_list = config.get("templates")
    raw_single = config.get("template")
    if isinstance(raw_list, list) and raw_list:
        if not all(isinstance(t, str) and t.strip() for t in raw_list):
            raise PluginError(JOB_FAILED, f"Every entry in templates in {name} must be a non-empty string")
        templates = [t.strip() for t in raw_list]
    elif isinstance(raw_single, str) and raw_single.strip():
        templates = [raw_single.strip()]
    else:
        raise PluginError(JOB_FAILED, f"{name} has no template")
    for tpl in templates:
        unknown = sorted(set(_PLACEHOLDER.findall(tpl)) - set(FIELDS))
        if unknown:
            raise PluginError(JOB_FAILED, f"Unknown placeholder [{unknown[0]}] in {name}")
    return templates


def load_config(data: Path | None = None) -> dict:
    path = config_path(data)
    try:
        config = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise PluginError(JOB_FAILED, f"Could not read {path.name}: {error}") from error
    _templates_from(config, path.name)
    families = config.get("families")
    if not isinstance(families, dict) or not families:
        raise PluginError(JOB_FAILED, f"{path.name} has no style families")
    for name, family in families.items():
        styles = family.get("styles") if isinstance(family, dict) else None
        if not isinstance(styles, list) or not styles or not all(isinstance(s, str) and s.strip() for s in styles):
            raise PluginError(JOB_FAILED, f"Style family '{name}' in {path.name} needs a list of styles")
    compositions = config.get("compositions")
    if compositions is not None:
        if not isinstance(compositions, list) or not all(isinstance(c, str) and c.strip() for c in compositions):
            raise PluginError(JOB_FAILED, f"compositions in {path.name} must be a list of non-empty strings")
    lightings = config.get("lightings")
    if lightings is not None:
        valid = isinstance(lightings, list) and all(
            (isinstance(item, str) and item.strip())
            or (isinstance(item, dict) and isinstance(item.get("text"), str) and item["text"].strip())
            for item in lightings
        )
        if not valid:
            raise PluginError(JOB_FAILED, f"lightings in {path.name} must be strings or tables with 'text'")
    return config


def _sanitize_prose(text: str) -> str:
    """Remove quote marks and label-like colons that nudge diffusion models into drawing text."""
    text = text.replace('"', "").replace("\u201c", "").replace("\u201d", "")
    text = re.sub(r":\s+", " — ", text)
    text = re.sub(r"(\s*,\s*)+", ", ", text)
    text = re.sub(r"\s+", " ", text).strip(" ,.;—-")
    return text


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit]
    end = max(cut.rfind(". "), cut.rfind("; "))
    if end > limit // 2:
        return cut[:end + 1].rstrip(" ,;")
    return cut.rsplit(" ", 1)[0].rstrip(" ,.;—-")


def _clean_title(text: str) -> str:
    text = re.sub(r"\s+v?\d+(\.\d+)*$", "", text.strip())  # "Snowbear 4.1" -> "Snowbear"
    text = _sanitize_prose(text)
    return "" if text.lower() in ("untitled", "untitled song") else text


def _clean_mood(text: str) -> str:
    """Keep pure emotional adjectives; strip any musical/instrument words."""
    if not text or not text.strip():
        return ""
    tokens = [t.strip() for t in re.split(r"[,;/]+", text) if t.strip()]
    kept = [t for t in tokens if not _MUSIC_VOCAB.search(t)]
    return _sanitize_prose(", ".join(kept))


def _strip_music_sentences(text: str) -> str:
    """Drop sentences that describe instruments, synths, vocals, audio mix, or music."""
    kept: list[str] = []
    for raw in re.split(r"(?<=[.!?])\s+", text.strip()):
        sentence = raw.strip()
        if not sentence:
            continue
        if _MUSIC_VOCAB.search(sentence):
            continue
        kept.append(sentence)
    return " ".join(kept)


def _clean_narrative(text: str, limit: int) -> str:
    if not text or not text.strip():
        return ""
    cleaned = text.strip()
    for pattern, repl in _META_CLAUSES:
        cleaned = pattern.sub(repl, cleaned)
    for pattern in _SOUND_FACTS:
        cleaned = pattern.sub("", cleaned)
    cleaned = _strip_music_sentences(cleaned)
    cleaned = _sanitize_prose(cleaned)
    return _truncate(cleaned, limit)


def _is_music_tagline(text: str) -> bool:
    """True when `COMM` is a comma-separated music style tagline ('English, 60 BPM, CS-80...')."""
    if text.count(",") < 3 or ". " in text:
        return False
    parts = [p.strip() for p in text.split(",") if p.strip()]
    if not parts:
        return False
    avg_len = sum(len(p) for p in parts) / len(parts)
    return avg_len < 45 or sum(1 for p in parts if _MUSIC_VOCAB.search(p)) >= 2


def _clean_comment(text: str, limit: int) -> str:
    if not text or not text.strip():
        return ""
    sections: dict[str, str] = {}
    for line in text.splitlines():
        if match := _SECTION.match(line):
            sections[match.group(1).strip()] = match.group(2).strip()
    if sections:
        picture = [sections[name] for name in _PICTURE_SECTIONS if sections.get(name)]
        if not picture:
            return ""
        text = " ".join(picture)
    elif _is_music_tagline(text):
        # Comma-separated music style taglines describe sound & instruments, never a picture.
        return ""
    return _clean_narrative(text, limit)


def _clean_lyrics(text: str, limit: int = 240) -> str:
    """Distil concrete imagery from lyrics while stripping section headers and vocal ad-libs."""
    if not text or not text.strip():
        return ""
    seen: set[str] = set()
    lines: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or _LYRIC_HEADER.match(line):
            continue
        line = _PAREN_ADLIB.sub("", line).strip()
        line = re.sub(r"^\s*Line\s+\d+\s*:\s*", "", line, flags=re.I)
        if not line or _VOCABLE_ONLY.match(line) or _MUSIC_VOCAB.search(line):
            continue
        key = line.lower()
        if key in seen:
            continue
        seen.add(key)
        lines.append(_sanitize_prose(line))
        if sum(len(x) for x in lines) >= limit:
            break
    if not lines:
        return ""
    return _truncate(", ".join(lines), limit)


def _compose_scene(cover_prompt: str, imagery: str, story: str, comments: str, lyrics: str, limit: int) -> str:
    """Combine available visual cues without repeating identical sentences."""
    parts: list[str] = []
    seen: set[str] = set()

    def add(block: str) -> None:
        for sentence in re.split(r"(?<=[.!?])\s+", block.strip()):
            clean = sentence.strip(" ,.;")
            if not clean:
                continue
            norm = re.sub(r"\W+", " ", clean.lower()).strip()
            if not norm or any(norm in prev or prev in norm for prev in seen):
                continue
            seen.add(norm)
            parts.append(clean if clean.endswith((".", "!", "?")) else f"{clean}.")

    if cover_prompt:
        add(cover_prompt)
    else:
        # Songwriter's 3-Act Narrative Storyline (`story` / `#gw-storyline-text`) leads;
        # `imagery` adds supplemental visual staging when room remains; `comments` is fallback.
        if story:
            add(story)
        if imagery:
            add(imagery)
        if comments and not (story or imagery):
            add(comments)
    joined = " ".join(parts).strip()
    if len(joined) < 120 and lyrics and not cover_prompt:
        motif = f"Visual motifs echo {lyrics}."
        joined = f"{joined} {motif}".strip() if joined else motif
    return _truncate(joined, limit)


def values(tags: dict, config: dict) -> dict:
    """Template values derived from the file's tags (and any Songwriter enrichment).

    `_music_genre` and `_music_style` are retained strictly for internal style-family scoring;
    `genre` and `style` placeholders are intentionally empty so music genres never enter prompts.
    """
    limit = int(config.get("max_comment_chars", 650))
    genres = tags.get("genre") or []
    genre_list = [str(g).strip() for g in (genres if isinstance(genres, list) else [genres]) if str(g).strip()]
    music_genre = _sanitize_prose(", ".join(genre_list))
    raw_style = _sanitize_prose(str(tags.get("style") or ""))
    music_style = "" if raw_style.lower() in music_genre.lower() else raw_style

    title = _clean_title(str(tags.get("title") or ""))
    album = _clean_title(str(tags.get("album") or ""))
    mood = _clean_mood(str(tags.get("mood") or ""))

    cover_prompt = _clean_narrative(str(tags.get("cover_prompt") or ""), limit)
    imagery = _clean_narrative(str(tags.get("imagery") or ""), limit)
    story = _clean_narrative(str(tags.get("story") or ""), limit)
    comments = _clean_comment(str(tags.get("comment") or ""), limit)
    lyrics = _clean_lyrics(str(tags.get("lyrics") or ""), min(240, limit // 2))
    scene = _compose_scene(cover_prompt, imagery, story, comments, lyrics, limit)

    return {
        "title": title,
        "album": "" if album.lower() == title.lower() else album,
        "genre": "",
        "style": "",
        "_music_genre": music_genre,
        "_music_style": music_style,
        "mood": mood,
        "scene": scene,
        "comments": scene or comments,
        "lyrics": lyrics,
    }


def _matches(keywords: list, text: str) -> int:
    if not text or not keywords:
        return 0
    return sum(
        1 for word in keywords
        if re.search(rf"(?<![\w-]){re.escape(str(word).lower())}(?![\w-])", text)
    )


def _hash(*parts: object) -> int:
    return int.from_bytes(hashlib.sha256("|".join(map(str, parts)).encode("utf-8")).digest()[:8], "big")


def _weighted_index(weights: list[float], *key_parts: object) -> int:
    scaled = [max(0, int(round(w * 1000))) for w in weights]
    total = sum(scaled)
    if total <= 0:
        return _hash(*key_parts) % len(weights)
    point = _hash(*key_parts) % total
    for idx, weight in enumerate(scaled):
        if point < weight:
            return idx
        point -= weight
    return len(weights) - 1


def _song_key(fields: dict, seed: int) -> tuple[object, ...]:
    return (
        fields["title"],
        fields["album"],
        fields.get("_music_genre", ""),
        fields["scene"][:120],
        seed,
    )


def pick_style(config: dict, fields: dict, seed: int) -> tuple[str, str]:
    """Choose `(family, style)` with sublinear keyword affinity plus an exploration floor."""
    families = config["families"]
    genre_text = " ".join([fields.get("_music_genre", ""), fields.get("_music_style", "")]).lower()
    mood_text = fields["mood"].lower()
    narrative_text = " ".join([fields["title"], fields["scene"], fields["lyrics"]]).lower()

    exploration = max(0.0, float(config.get("exploration_weight", 1.5)))
    power = max(0.25, min(2.0, float(config.get("affinity_power", 0.75))))

    names = list(families)
    raw_scores: list[float] = []
    for name in names:
        family = families[name]
        scene_words = list(dict.fromkeys([*family.get("match", []), *family.get("scene", [])]))
        score = (
            2.0 * _matches(family.get("match", []), genre_text)
            + 1.5 * _matches(family.get("mood", []), mood_text)
            + 1.0 * _matches(scene_words, narrative_text)
        )
        raw_scores.append(score)

    if exploration <= 0.0:
        weights = raw_scores if any(raw_scores) else [1.0] * len(names)
    else:
        weights = [exploration + (s ** power if s > 0 else 0.0) for s in raw_scores]

    key = _song_key(fields, seed)
    chosen_family = names[_weighted_index(weights, "family", *key)]
    styles = families[chosen_family]["styles"]
    chosen_style = styles[_hash("style", *key) % len(styles)]
    return chosen_family, chosen_style


def pick_composition(config: dict, fields: dict, seed: int) -> str:
    compositions = config.get("compositions") or []
    if not compositions:
        return ""
    key = _song_key(fields, seed)
    return compositions[_hash("composition", *key) % len(compositions)]


def pick_lighting(config: dict, fields: dict, seed: int) -> str:
    lightings = config.get("lightings") or []
    if not lightings:
        return ""
    mood_text = " ".join([
        fields["mood"],
        fields.get("_music_genre", ""),
        fields.get("_music_style", ""),
    ]).lower()
    texts: list[str] = []
    weights: list[float] = []
    for item in lightings:
        if isinstance(item, str):
            texts.append(item)
            weights.append(1.5)
        else:
            texts.append(item["text"])
            hits = _matches(item.get("mood", []), mood_text)
            weights.append(1.2 + 1.5 * hits)
    key = _song_key(fields, seed)
    return texts[_weighted_index(weights, "lighting", *key)]


def build(tags: dict, seed: int, config: dict) -> dict:
    """Build `{"prompt", "art_style", "style_family", "composition", "lighting"}` for one song.
    Raises BAD_INPUT (-32002) when the tags describe nothing visual to draw."""
    fields = values(tags, config)
    meaningful = (fields["title"], fields["album"], fields["mood"], fields["scene"], fields["lyrics"])
    if not any(meaningful):
        raise PluginError(BAD_INPUT, "Nothing to draw: the file has no title, mood, story, lyrics or visual description")

    family, fields["art_style"] = pick_style(config, fields, seed)
    fields["composition"] = pick_composition(config, fields, seed)
    fields["lighting"] = pick_lighting(config, fields, seed)

    templates = _templates_from(config, "config.toml")
    key = _song_key(fields, seed)
    template = templates[_hash("template", *key) % len(templates)]

    lines = []
    for line in template.splitlines():
        names = _PLACEHOLDER.findall(line)
        if names and not all(fields.get(name) for name in names):
            continue  # omit lines whose placeholder has no value in this file
        lines.append(_PLACEHOLDER.sub(lambda m: fields[m.group(1)], line).rstrip())
    prompt = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return {
        "prompt": prompt,
        "art_style": fields["art_style"],
        "style_family": family,
        "composition": fields["composition"],
        "lighting": fields["lighting"],
    }
