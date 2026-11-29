"""Map MusicStudio genre/subgenre text to ID3v2.4 genre (TCON) values.

ID3v2.4 lets TCON hold several strings (id3v2.4.0-frames, section 4.2.3). We write,
broadest first:
  1. the closest name from the ID3v1 genre list (id3v2.4.0-frames, Appendix A, 0-79),
     spelled out rather than as a numeric code;
  2. the app's genre;
  3. the subgenre, unless it names a use or scene ("Deep Sleep & Night Rest") rather
     than a style.

Matching is on whole words. The right-most keyword wins, because English genre
compounds put the head genre last ("Pop Rock" is rock, "Folk Pop" is pop); at the same
position the longer keyword wins ("Hard Rock" over "Rock").
"""
from __future__ import annotations

import re

# (keyword, ID3v1 genre name). Keywords are lowercase words separated by single spaces;
# text is split into words on anything that is not a letter or digit.
BROAD: list[tuple[str, str]] = [
    # Hip-hop
    ("hip hop", "Hip-Hop"), ("trap", "Hip-Hop"), ("drill", "Hip-Hop"),
    ("boom bap", "Hip-Hop"), ("chillhop", "Hip-Hop"), ("jazzhop", "Hip-Hop"),
    ("old school", "Hip-Hop"), ("rap", "Rap"), ("g funk", "Gangsta"),
    # Rock and metal
    ("rock", "Rock"), ("hard rock", "Hard Rock"), ("southern rock", "Southern Rock"),
    ("alternative rock", "Alternative"), ("alternative", "Alternative"),
    ("rock and roll", "Rock & Roll"), ("rockabilly", "Rock & Roll"),
    ("grunge", "Grunge"), ("slowcore", "Alternative"), ("punk", "Punk"),
    ("hardcore", "Punk"), ("gothic", "Gothic"), ("psychedelic", "Psychedelic"),
    ("metal", "Metal"), ("metalcore", "Metal"), ("electronicore", "Metal"),
    ("death metal", "Death Metal"), ("deathcore", "Death Metal"),
    ("industrial", "Industrial"),
    # Pop
    ("pop", "Pop"), ("hyperpop", "Pop"), ("electropop", "Pop"), ("synthpop", "Pop"),
    ("adult contemporary", "Pop"), ("folk pop", "Pop-Folk"), ("dream pop", "Dream"),
    ("new wave", "New Wave"), ("darkwave", "Darkwave"), ("dark wave", "Darkwave"),
    ("ethereal wave", "Darkwave"),
    # Country, blues, jazz, soul
    ("country", "Country"), ("americana", "Country"), ("bluegrass", "Country"),
    ("blues", "Blues"), ("boogie woogie", "Blues"),
    ("jazz", "Jazz"), ("swing", "Jazz"), ("big band", "Jazz"), ("bossa nova", "Jazz"),
    ("lounge", "Jazz"), ("acid jazz", "Acid Jazz"), ("cabaret", "Cabaret"),
    ("soul", "Soul"), ("r b", "R&B"), ("funk", "Funk"), ("disco", "Disco"),
    ("doo wop", "Oldies"), ("gospel", "Gospel"), ("christian", "Gospel"),
    ("ccm", "Gospel"), ("worship", "Gospel"), ("reggae", "Reggae"),
    # Electronic
    ("edm", "Electronic"), ("electronic", "Electronic"), ("synthwave", "Electronic"),
    ("retrowave", "Electronic"), ("chillwave", "Electronic"), ("downtempo", "Electronic"),
    ("dubstep", "Electronic"), ("future bass", "Electronic"), ("hardstyle", "Electronic"),
    ("happy hardcore", "Electronic"), ("dance", "Dance"), ("hard dance", "Dance"),
    ("electronic dance music", "Electronic"),
    ("eurodance", "Eurodance"), ("euro dance", "Eurodance"), ("house", "House"),
    ("techno", "Techno"), ("industrial techno", "Techno-Industrial"), ("trance", "Trance"),
    ("lo fi", "Lo-Fi"),
    # Ambient, classical, screen
    ("ambient", "Ambient"), ("new age", "New Age"), ("meditation", "Meditative"),
    ("classical", "Classical"), ("orchestral", "Classical"), ("choral", "Classical"),
    ("cinematic", "Soundtrack"), ("cinematic orchestral", "Soundtrack"),
    ("soundtrack", "Soundtrack"), ("trailer", "Trailer"), ("a cappella", "Vocal"),
    ("musical theatre", "Musical"), ("show tune", "Showtunes"),
    ("world", "Ethnic"), ("celtic", "Ethnic"),
]

# Subgenres that name a use, setting or mood rather than a style. Any subgenre containing
# " & " is treated the same way ("Coffee Shop & Morning Lo-Fi").
SCENES = {"festival anthems", "healing frequencies", "emotional", "epic", "fantasy",
          "sci fi", "documentary"}

# Genre words with no ID3v1 equivalent: the text still names a genre, it just gets no
# broad ID3v1 name.
UNMAPPED = {"folk", "singer songwriter", "spoken word"}

_RULES = [(kw.split(), name) for kw, name in BROAD]


def _words(text: str | None) -> list[str]:
    return re.findall("[a-z0-9]+", (text or "").lower())


def is_scene(subgenre: str | None) -> bool:
    text = (subgenre or "").strip()
    return " & " in text or " ".join(_words(text)) in SCENES


def broad_genre(*texts: str | None) -> str:
    """ID3v1 genre name for the first text that matches a keyword, else ""."""
    for text in texts:
        words = _words(text)
        best: tuple[int, int, str] | None = None  # (end position, keyword length, name)
        for kw, name in _RULES:
            n = len(kw)
            for i in range(len(words) - n + 1):
                if words[i:i + n] == kw and (best is None or (i + n, n) > best[:2]):
                    best = (i + n, n, name)
        if best:
            return best[2]
    return ""


def names_genre(text: str | None) -> bool:
    """True if the text names a genre: an ID3v1 keyword or a known unmapped genre word."""
    if broad_genre(text):
        return True
    joined = " " + " ".join(_words(text)) + " "
    return any(f" {w} " in joined for w in UNMAPPED)


def _style(text: str | None) -> str:
    """Drop a trailing influence note: 'Dark Pop with Trap influences' -> 'Dark Pop'.
    Players list every Genre value as its own genre, so the note stays in TARGET_*."""
    text = (text or "").strip()
    cut = text.lower().find(" with ")
    return text[:cut].strip() if cut > 0 else text


def id3_genres(genre: str | None, subgenre: str | None) -> list[str]:
    """TCON values, broadest first, without duplicates ("Darkwave" equals "Dark Wave")."""
    genre = (genre or "").strip()
    if " / " in genre:
        # Songwriter can send "Genre / Subgenre" in its genre field.
        genre, _, rest = genre.partition(" / ")
        subgenre = subgenre if (subgenre or "").strip() else rest
    genre = _style(genre)
    style = "" if is_scene(subgenre) else _style(subgenre)
    out: list[str] = []
    seen: set[str] = set()
    for value in (broad_genre(genre, style), genre, style):
        key = "".join(_words(value))
        if value and key not in seen:
            seen.add(key)
            out.append(value)
    return out


_UPPER = {"edm", "uk", "ccm"}
_SMALL = {"with", "and", "of", "the", "in", "to", "a"}


def _tidy(text: str, known: dict[str, str] | None) -> str:
    """Restore a prompt's lowercased genre phrase to its catalog spelling, else title-case
    it ("ambient pop" -> "Ambient Pop") keeping small words lowercase."""
    text = " ".join(text.split()).strip(" .")
    if known and text.lower() in known:
        return known[text.lower()]
    if text != text.lower():
        return text
    words = text.split(" ")
    return " ".join(w.upper() if w in _UPPER else w if (i and w in _SMALL) else w.title()
                    for i, w in enumerate(words))


def _split_phrase(phrase: str, known: dict[str, str] | None) -> tuple[str, str]:
    """'Synth-pop / Darkwave' or 'Synth-pop (Darkwave)' -> (genre, subgenre)."""
    phrase = phrase.strip().rstrip(".")
    if " / " in phrase:
        genre, _, rest = phrase.partition(" / ")
        return _tidy(genre, known), _tidy(rest.split(" / ")[0], known)
    if "(" in phrase and phrase.endswith(")"):
        genre, _, sub = phrase[:-1].partition("(")
        return _tidy(genre, known), _tidy(sub, known)
    return _tidy(phrase, known), ""


def genre_from_caption(caption: str | None,
                       known: dict[str, str] | None = None) -> tuple[str, str]:
    """(genre, subgenre) named in an engine prompt, or ("", "") if none is found.

    Used only for files whose job never recorded a genre. `known` maps lowercase catalog
    genre/subgenre names to their stored spelling. A candidate is accepted only if it is a
    catalog genre or contains a genre keyword, so vocal or instrument fields are skipped.

    YuE2:    "English, 120 BPM, Synth-pop, Darkwave, ..."
             "English, ambient pop / ethereal electronic, female vocal, ..."
    MiniMax: "Basic Attributes: bpm is 120. key is F#, and scale is minor. Synth-pop / Darkwave."
             "Basic Attributes: Hybrid Trap / Dubstep & Cinematic Bass. Tempo sits at ..."
    """
    text = (caption or "").strip()
    parts = [p.strip() for p in text.split(",")]
    if len(parts) >= 4 and parts[1].lower().endswith(" bpm") and parts[1].split()[0].isdigit():
        return _tidy(parts[2], known), _tidy(parts[3], known)
    candidates: list[str] = []
    if len(parts) >= 2 and parts[0].isalpha() and "\n" not in parts[0]:
        candidates += parts[1:3]
    for line in text.splitlines():
        low = line.lower()
        if "basic attributes" not in low and not ("bpm is" in low and "key is" in low):
            continue
        start = low.find("basic attributes:")
        body = line[start + len("basic attributes:"):] if start >= 0 else line
        for sentence in body.split(". "):
            if not sentence.strip().lower().startswith(("bpm", "key", "tempo")):
                candidates.append(sentence)
        break
    for candidate in candidates:
        genre, sub = _split_phrase(candidate, known)
        if names_genre(genre) or names_genre(sub) or (known and genre.lower() in known):
            return genre, sub
    return "", ""


def catalog_spellings(con) -> dict[str, str]:
    """Lowercase genre/subgenre name -> its spelling in the preset catalog."""
    known: dict[str, str] = {}
    for (value,) in con.execute(
            "SELECT genre FROM prompts UNION SELECT subgenre FROM prompts ORDER BY 1"):
        if value and value.strip():
            known.setdefault(value.strip().lower(), value.strip())
    return known
