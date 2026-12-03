"""Optional Songwriter API enrichment for tracks carrying GEN_SONGWRITER_ID.

When an audio file was rendered from a Songwriter song, fetching `/v1/songs/{id}` supplies any
creative direction not already stored in the file's tags: an explicit cover prompt (if the
Songwriter server generated one), 'Application Scenarios & Imagery' from the MiniMax prompt
(even when the audio itself was rendered on YuE2), the 3-act storyline, brief, moods, and
authoritative genre/subgenre. Network failures are ignored so offline drawing still works.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request


def _extract_imagery(text: str) -> str:
    for raw in (text or "").splitlines():
        line = raw.strip()
        if line.lower().startswith("application scenarios & imagery:"):
            return line.split(":", 1)[1].strip()
    return ""


def _pick(*candidates: object) -> str:
    for value in candidates:
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def fetch_song(song_id: str, revision: str | int | None, base_url: str, token: str,
               timeout: float = 3.0) -> dict:
    """GET /v1/songs/{song_id}; returns {} on any network, HTTP or JSON error."""
    root = (base_url or "").strip().rstrip("/")
    if not root or not song_id:
        return {}
    query = ""
    if revision not in (None, ""):
        try:
            query = f"?revision={int(revision)}"
        except (TypeError, ValueError):
            query = ""
    url = f"{root}/v1/songs/{urllib.parse.quote(song_id)}{query}"
    headers = {"Accept": "application/json"}
    clean_token = (token or "").strip()
    if clean_token:
        headers["Authorization"] = f"Bearer {clean_token}"
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8", "replace"))
            return payload if isinstance(payload, dict) else {}
    except (OSError, urllib.error.URLError, ValueError):
        return {}


def parse_song_visuals(song: dict) -> dict:
    """Extracts cover-relevant fields from a Songwriter /v1/songs/{id} payload."""
    if not isinstance(song, dict) or not song:
        return {}
    creative = song.get("creative") if isinstance(song.get("creative"), dict) else {}
    prompts = song.get("engine_prompts") if isinstance(song.get("engine_prompts"), dict) else {}
    inputs = song.get("model_inputs") if isinstance(song.get("model_inputs"), dict) else {}
    minimax_input = inputs.get("minimax") if isinstance(inputs.get("minimax"), dict) else {}

    raw_moods = song.get("moods") if isinstance(song.get("moods"), list) else creative.get("moods")
    moods = ", ".join(m.strip() for m in (raw_moods or []) if isinstance(m, str) and m.strip())
    minimax_text = _pick(prompts.get("minimax"), minimax_input.get("caption"), creative.get("caption"))

    # `song["story"]` backs Songwriter's `#gw-storyline-text` (3-Act Narrative Storyline);
    # fall back to `brief`/`summary` only when no storyline treatment was authored.
    story = _pick(song.get("story"), creative.get("story"),
                  song.get("brief"), song.get("summary"), creative.get("summary"))

    out = {
        "title": _pick(song.get("title")),
        "genre": _pick(song.get("genre"), creative.get("genre")),
        "style": _pick(song.get("subgenre"), creative.get("subgenre")),
        "mood": moods,
        "story": story,
        "imagery": _extract_imagery(minimax_text),
        "cover_prompt": _pick(
            song.get("cover_prompt"),
            song.get("cover_art_prompt"),
            prompts.get("cover"),
            prompts.get("coverart"),
            prompts.get("cover_art"),
            creative.get("cover_prompt"),
        ),
        "lyrics": _pick(song.get("lyrics"), creative.get("lyrics")),
    }
    return {k: v for k, v in out.items() if v}


def enrich(file_tags: dict, url: str | None = None, token: str | None = None,
           config: dict | None = None, timeout: float = 3.0) -> dict:
    """Returns a copy of `file_tags` enriched from Songwriter when `songwriter_id` is set."""
    merged = dict(file_tags)
    song_id = str(merged.get("songwriter_id") or "").strip()
    if not song_id:
        return merged
    cfg = config or {}
    resolved_url = _pick(url, os.environ.get("SONGWRITER_API_URL"), cfg.get("songwriter_url"))
    if not resolved_url:
        return merged
    resolved_token = _pick(token, os.environ.get("SONGWRITER_API_TOKEN"), cfg.get("songwriter_token"), "musicstudio")
    song = fetch_song(song_id, merged.get("songwriter_revision"), resolved_url, resolved_token, timeout=timeout)
    remote = parse_song_visuals(song)
    if not remote:
        return merged

    if remote.get("genre"):
        existing = merged.get("genre") or []
        genres = list(existing) if isinstance(existing, list) else [str(existing)]
        if remote["genre"].lower() not in {g.lower() for g in genres if g}:
            merged["genre"] = [remote["genre"], *[g for g in genres if g]]

    for key in ("cover_prompt", "imagery", "story", "style", "mood", "lyrics", "title"):
        if not merged.get(key) and remote.get(key):
            merged[key] = remote[key]
    return merged
