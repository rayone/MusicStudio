"""Curated starter templates, schema v19 migration helpers, and automatic
template capture for generated songs.

Templates live in the ``prompts`` table (with text in ``prompt_segments`` and
tags/moods/instruments in ``keywords`` / ``prompt_keywords``). Starting in
schema v19, each template can be either:
  - Universal (``model_family`` is NULL/empty): holds rich structured musical
    metadata so the app generates model-specific prompts and controls when
    selected for any bundled engine.
  - Model-specific (``model_family`` is ``acemusic``, ``minimax_music3``,
    ``yue2``, ...): holds a prompt tailored to that engine plus its native
    ``model_params`` JSON (steps, guidance, cot, bpm, keyscale, etc.).
"""
from __future__ import annotations

import json
import re
import sqlite3
import time
from typing import Any

from genre_tags import broad_genre, catalog_spellings, genre_from_caption, names_genre

# ---------------------------------------------------------------------------
# Curated starter templates (diverse, distinct, zero boilerplate spam)
# ---------------------------------------------------------------------------

CURATED_TEMPLATES: list[dict[str, Any]] = [
    # === ACE Music V1 Flash Specific Templates ===
    {
        "slug": "curated_ace_cold_nocturnal_wave",
        "title": "Cold Nocturnal Wave & Dub Techno",
        "genre": "Electronic",
        "subgenre": "Dub Techno",
        "model_family": "acemusic",
        "format": "prose",
        "bpm": 126,
        "music_key": "F",
        "scale": "minor",
        "time_signature": "4/4",
        "vocal": "female",
        "vocal_register": "soprano",
        "language": "english",
        "instrumental": False,
        "duration": 240.0,
        "core_palette": "gliding 808 and Reese sub-bass, glassy synth lead, submerged dub chords",
        "mood_arc": "minimal dub-echo intro -> heavy drop -> stark freezing silence -> deeper final climax",
        "pro_tip": "ACE Flash sweet spot: AB3 15 steps, loop depth 2-3, guidance 1.0. Leave space in lyrics for long dub tails.",
        "moods": ["nocturnal", "hypnotic", "cold", "atmospheric", "deep"],
        "instruments": ["808 sub bass", "reese bass", "glassy synth lead", "dub chord stabs", "crisp minimal drums"],
        "tags": ["wave", "dub techno", "late night", "sub bass", "clean mix"],
        "model_params": {"steps": 15, "guidance": 1.0, "cot": "full", "sampler": "ab3", "loop_depth": "2", "bpm": 126, "keyscale": "F minor", "timesignature": "4"},
        "caption": (
            "Entirely electronic cold nocturnal Wave fused with cavernous Dub Techno, 126 BPM, F minor. "
            "One icy ethereal solo female soprano with intimate clear diction and long cold stereo dub delays in vast empty space. "
            "Very faint distant echoey cold synth pads drift far in the background with infinite dub delay tails. "
            "Huge deep centered gliding 808 and Reese sub-bass that presses physically against the room, crisp minimal nocturnal drums, "
            "evolving dark minor chords (Fm, Db, Eb, Cm), and a haunting high-frequency glassy synth lead melody. "
            "Quiet minimal dub-echo verses contrast with a heavy bass drop, a stark freezing breakdown with a breath of silence, "
            "and a deeper final climax with the synth melody an octave higher."
        ),
    },
    {
        "slug": "curated_ace_desert_trance",
        "title": "Cinematic Desert Atmospheric Trance",
        "genre": "Electronic",
        "subgenre": "Atmospheric Trance",
        "model_family": "acemusic",
        "format": "prose",
        "bpm": 134,
        "music_key": "D",
        "scale": "minor",
        "time_signature": "4/4",
        "vocal": "female",
        "vocal_register": "soprano",
        "language": "english",
        "instrumental": False,
        "duration": 270.0,
        "core_palette": "rolling sub-bass, shimmering arpeggio synth, wide luminous vocal reverb",
        "mood_arc": "sparse mechanical pulse -> slow sub swell -> soaring hypnotic trance release -> hushed horizon fade",
        "pro_tip": "Use short acoustic cues inside section tags (e.g. [Breakdown - drums pull away, bare voice in huge hall]).",
        "moods": ["ethereal", "cinematic", "euphoric", "vast", "melancholic"],
        "instruments": ["rolling trance bass", "analog arpeggiator", "shimmering synth pad", "tight kick", "electronic percussion"],
        "tags": ["trance", "sci-fi", "cinematic", "dreamy", "synthesis"],
        "model_params": {"steps": 15, "guidance": 1.0, "cot": "full", "sampler": "ab3", "loop_depth": "3", "bpm": 134, "keyscale": "D minor", "timesignature": "4"},
        "caption": (
            "Dreamy, melodic, deeply atmospheric cinematic trance made entirely from synthesis and one solo female voice, 134 BPM, D minor. "
            "Pure light female soprano head voice, intimate close clear onset with long wide luminous reverb tails. "
            "A deep clean rolling sub-bass foundation locked with a tight punchy kick, spacious offbeat hi-hats, and crystalline evolving synth arpeggios. "
            "Starts sparse in vast desert-like stereo space, builds patient tension through a breathless stripped-back vocal breakdown, "
            "and releases into a soaring unforgettable melodic hook."
        ),
    },
    {
        "slug": "curated_ace_hyper_future_bass",
        "title": "Hyper-Ambient Future Bass",
        "genre": "Electronic",
        "subgenre": "Future Bass",
        "model_family": "acemusic",
        "format": "prose",
        "bpm": 140,
        "music_key": "E",
        "scale": "minor",
        "time_signature": "4/4",
        "vocal": "female",
        "vocal_register": "soprano",
        "language": "english",
        "instrumental": False,
        "duration": 220.0,
        "core_palette": "wavetable sub-growl, pitched glassy vocal chops, stuttered hi-hats",
        "mood_arc": "crystalline ping-pong intro -> stuttered verse -> colossal wavetable drop -> silent pause -> final lift",
        "pro_tip": "Great for futuristic vocal hooks. Keep choruses punchy and rhythmic.",
        "moods": ["futuristic", "energetic", "crystalline", "dark", "emotional"],
        "instruments": ["wavetable bass", "pitched vocal chops", "stuttered hi-hats", "crystalline synth", "sub kick"],
        "tags": ["hyperpop", "future bass", "modern electronic", "wide stereo", "drop"],
        "model_params": {"steps": 15, "guidance": 1.0, "cot": "full", "sampler": "ab3", "loop_depth": "2", "bpm": 140, "keyscale": "E minor", "timesignature": "4"},
        "caption": (
            "Pure electronic synthesis blending modern hyperpop clarity with dark ambient future bass, 140 BPM, E minor. "
            "Spacious ethereal solo female soprano with crisp consonant attacks and long shimmer tails. "
            "Built around a pitched glassy high-octave vocal-chop lead hook darting across wide ping-pong delays, "
            "faint crystalline dark pads, colossal centered wavetable sub-growl bass across dark minor chords (Em, G, D, C), "
            "and crisp stuttered electronic drums. Collapses into a stark moment of silence before a deeper final bass drop."
        ),
    },
    {
        "slug": "curated_ace_uk_cyber_garage",
        "title": "Skippy UK 2-Step Cyber-Garage",
        "genre": "Electronic",
        "subgenre": "UK Garage",
        "model_family": "acemusic",
        "format": "prose",
        "bpm": 134,
        "music_key": "C#",
        "scale": "minor",
        "time_signature": "4/4",
        "vocal": "female",
        "vocal_register": "mezzo-soprano",
        "language": "english",
        "instrumental": False,
        "duration": 225.0,
        "core_palette": "shuffled 2-step percussion, rubbery sub-bass, icy FM bell plucks",
        "mood_arc": "crisp shuffled intro -> negative-space verse -> bouncy sub-heavy chorus -> filtered break -> crisp outro",
        "pro_tip": "Let the 2-step bounce breathe — avoid overly dense lyric lines.",
        "moods": ["kinetic", "sleek", "nocturnal", "groovy", "futuristic"],
        "instruments": ["2-step drums", "sub bass", "fm bell plucks", "rimshots", "filtered synth chords"],
        "tags": ["uk garage", "2-step", "club", "negative space", "london"],
        "model_params": {"steps": 15, "guidance": 1.0, "cot": "full", "sampler": "ab3", "loop_depth": "2", "bpm": 134, "keyscale": "C# minor", "timesignature": "4"},
        "caption": (
            "Sleek futuristic UK 2-step cyber-garage with surgical negative space, 134 BPM, C# minor. "
            "Cool intimate female mezzo-soprano vocal sitting close and dry in the verse, opening into wide stereo delays on the hook. "
            "Skippy swung 2-step rimshots and crisp ghost-note hats lock with a warm rubbery centered sub-bass and glassy FM bell plucks. "
            "Clean modern club dynamics with tight filtered drops and spotless low-end headroom."
        ),
    },
    {
        "slug": "curated_ace_minimal_scifi_cue",
        "title": "Minimalist Sci-Fi Analog Score",
        "genre": "Cinematic",
        "subgenre": "Sci-Fi Score",
        "model_family": "acemusic",
        "format": "prose",
        "bpm": 84,
        "music_key": "C",
        "scale": "minor",
        "time_signature": "4/4",
        "vocal": "instrumental",
        "vocal_register": "none",
        "language": "instrumental",
        "instrumental": True,
        "duration": 210.0,
        "core_palette": "analog brassy synth swells, bowed metallic resonance, tectonic sub pulse",
        "mood_arc": "distant cold horizon -> slow rising harmonic tension -> monumental sub climax -> fading glass echo",
        "pro_tip": "Set Instrumental ON. Works great with Score First enabled for cohesive thematic return.",
        "moods": ["vast", "tense", "awe-inspiring", "minimalist", "mysterious"],
        "instruments": ["analog poly synth", "sub drone", "bowed metal texture", "modular arpeggio", "deep electronic impacts"],
        "tags": ["soundtrack", "film score", "sci-fi", "instrumental", "analog"],
        "model_params": {"steps": 15, "guidance": 1.0, "cot": "full", "sampler": "ab3", "loop_depth": "3", "bpm": 84, "keyscale": "C minor", "timesignature": "4"},
        "caption": (
            "Purely instrumental minimalist sci-fi film score crafted from warm analog synthesis and tectonic sub-bass, 84 BPM, C minor. "
            "No vocals. A fragile high-register crystalline motif repeats across vast empty space while a slow, breathing low-frequency drone "
            "swells underneath. Patient harmonic evolution with subtle tape saturation, deep unhurried percussive impacts, "
            "a breathtaking hushed pause, and a monumental final brassy synth swell that dissolves cleanly into silence."
        ),
    },
    {
        "slug": "curated_ace_intimate_acoustic_session",
        "title": "Intimate Studio Acoustic Folk",
        "genre": "Folk",
        "subgenre": "Indie Folk",
        "model_family": "acemusic",
        "format": "prose",
        "bpm": 96,
        "music_key": "G",
        "scale": "major",
        "time_signature": "4/4",
        "vocal": "male",
        "vocal_register": "baritone",
        "language": "english",
        "instrumental": False,
        "duration": 210.0,
        "core_palette": "fingerpicked acoustic guitar, upright bass, brushed snare, warm room mic",
        "mood_arc": "solo fingerpicking -> warm vocal entry -> gentle cello & brushes bloom -> tender stripped ending",
        "pro_tip": "Natural storytelling lyrics shine here. Keep verses conversational.",
        "moods": ["warm", "intimate", "nostalgic", "honest", "gentle"],
        "instruments": ["fingerpicked acoustic guitar", "upright bass", "warm cello", "brushed drums", "vintage ribbon mic"],
        "tags": ["acoustic", "singer-songwriter", "organic", "woody", "live room"],
        "model_params": {"steps": 15, "guidance": 1.0, "cot": "full", "sampler": "ab3", "loop_depth": "2", "bpm": 96, "keyscale": "G major", "timesignature": "4"},
        "caption": (
            "Warm, intimate studio indie folk recorded in a wooden live room, 96 BPM, G major. "
            "Close, natural male baritone vocal with soft breath detail and honest unadorned phrasing. "
            "Delicate fingerpicked steel-string acoustic guitar carries the harmonic pulse, joined gradually by woody upright bass, "
            "soft brushed snare, and a restrained lyrical cello countermelody in the chorus. Organic tape warmth and unhurried dynamics."
        ),
    },

    # === MiniMax Music 3 Specific Templates ===
    {
        "slug": "curated_minimax_dark_pop_anthem",
        "title": "Cinematic Dark Pop Anthem",
        "genre": "Pop",
        "subgenre": "Dark Pop",
        "model_family": "minimax_music3",
        "format": "structured",
        "bpm": 116,
        "music_key": "A",
        "scale": "minor",
        "time_signature": "4/4",
        "vocal": "female",
        "vocal_register": "alto",
        "language": "english",
        "instrumental": False,
        "duration": 195.0,
        "core_palette": "pulsing analog bass, wide synth brass, crisp trap-inflected pop drums",
        "mood_arc": "shadowy brooding verse -> tension-building pre-chorus -> explosive widescreen chorus",
        "pro_tip": "MiniMax 30 steps / guidance 1.7 renders crisp modern pop dynamics.",
        "moods": ["dark", "dramatic", "confident", "cinematic", "hooky"],
        "instruments": ["analog bass synth", "wide synth pads", "punchy pop drums", "distorted guitar swells", "sub bass"],
        "tags": ["dark pop", "anthem", "radio ready", "modern", "dramatic"],
        "model_params": {"steps": 30, "guidance": 1.7},
        "caption": (
            "Global Metadata\n"
            "Basic Attributes: bpm is 116. key is A, and scale is minor. Pop / Dark Pop.\n"
            "Global Emotional Progression: Opens in shadowy, poised restraint before building electric tension through the pre-chorus and erupting into a massive, defiant widescreen chorus.\n"
            "Sonics & Production Profile: Polished modern dark pop mix with deep punchy low-end, crisp transient drums, wide stereo synth washes, and glossy vocal clarity.\n"
            "Vocal Details\n"
            "Vocal Gender & Timbre: Solo female alto with a smoky, commanding lower register that opens into powerful belted notes.\n"
            "Vocal Style: Intimate breathy delivery in verses shifting to soaring, anthemic phrasing in the chorus.\n"
            "Harmony/Backing Vocals: Stacked octave harmonies and dark airy whispers reinforcing key chorus hooks.\n"
            "Vocal FX: Tight slap delay in verses opening into lush plate reverb on sustained chorus endings.\n"
            "Arrangement\n"
            "Primary: Pulsing analog bassline, crisp modern electronic kick and snare, moody dark piano chords.\n"
            "Secondary: Wide detuned synth swells, sub-bass drops, subtle reverse risers and cinematic percussion hits."
        ),
    },
    {
        "slug": "curated_minimax_velvet_rnb_duet",
        "title": "Velvet Late-Night R&B Duet",
        "genre": "R&B",
        "subgenre": "Neo-Soul",
        "model_family": "minimax_music3",
        "format": "structured",
        "bpm": 86,
        "music_key": "Eb",
        "scale": "minor",
        "time_signature": "4/4",
        "vocal": "duet",
        "vocal_register": "tenor",
        "language": "english",
        "instrumental": False,
        "duration": 210.0,
        "core_palette": "Rhodes electric piano, deep pocket bass, warm vinyl crackle, lush vocal harmonies",
        "mood_arc": "velvety slow-burn intro -> conversational call-and-response -> intertwined falsetto climax",
        "pro_tip": "Mark lines with gentle phrasing; MiniMax handles lush stacked R&B harmonies exceptionally well.",
        "moods": ["sensual", "smooth", "warm", "intimate", "soulful"],
        "instruments": ["rhodes electric piano", "deep bass guitar", "pocket snare", "warm synth pad", "clean electric guitar"],
        "tags": ["r&b", "neo-soul", "duet", "late night", "groove"],
        "model_params": {"steps": 30, "guidance": 1.7},
        "caption": (
            "Global Metadata\n"
            "Basic Attributes: bpm is 86. key is Eb, and scale is minor. R&B / Neo-Soul.\n"
            "Global Emotional Progression: Smooth, unhurried late-night intimacy that deepens from tender call-and-response verses into warm, intertwined vocal harmonies.\n"
            "Sonics & Production Profile: Silky analog warmth with deep round sub-bass, laid-back pocket drums slightly behind the beat, and velvety midrange.\n"
            "Vocal Details\n"
            "Vocal Gender & Timbre: Male tenor and female mezzo-soprano duet with silky, expressive tone and effortless falsetto.\n"
            "Vocal Style: Conversational, soulful phrasing with tasteful melisma and close-mic intimacy.\n"
            "Harmony/Backing Vocals: Rich stacked jazz-voiced background harmonies blooming in the chorus.\n"
            "Vocal FX: Warm vintage tube compression and soft hall ambience.\n"
            "Arrangement\n"
            "Primary: Lush Rhodes electric piano seventh chords, deep round bass guitar, crisp laid-back rimshot groove.\n"
            "Secondary: Subtle clean jazz guitar fills, muted brass pad swells, soft analog tape shimmer."
        ),
    },
    {
        "slug": "curated_minimax_orchestral_pop_ballad",
        "title": "Lush Orchestral Piano Ballad",
        "genre": "Pop",
        "subgenre": "Orchestral Ballad",
        "model_family": "minimax_music3",
        "format": "structured",
        "bpm": 72,
        "music_key": "C",
        "scale": "major",
        "time_signature": "4/4",
        "vocal": "female",
        "vocal_register": "soprano",
        "language": "english",
        "instrumental": False,
        "duration": 225.0,
        "core_palette": "felt grand piano, sweeping legato string orchestra, subtle timpani swell",
        "mood_arc": "fragile solo piano -> tender confession -> sweeping orchestral crescendo -> quiet single-note resolution",
        "pro_tip": "Use [verse], [chorus], [bridge], [outro] tags for strong dynamic arc.",
        "moods": ["heartfelt", "sweeping", "tender", "cinematic", "bittersweet"],
        "instruments": ["grand piano", "string orchestra", "cello", "french horn", "soft timpani"],
        "tags": ["ballad", "orchestral", "emotional", "piano", "cinematic"],
        "model_params": {"steps": 30, "guidance": 1.7},
        "caption": (
            "Global Metadata\n"
            "Basic Attributes: bpm is 72. key is C, and scale is major. Pop / Orchestral Ballad.\n"
            "Global Emotional Progression: Begins fragile and hushed with solitary piano before swelling organically into a soaring, cathartic orchestral climax and settling back into stillness.\n"
            "Sonics & Production Profile: Natural concert-hall depth with sparkling close-mic grand piano, lush wide strings, and expressive dynamic range.\n"
            "Vocal Details\n"
            "Vocal Gender & Timbre: Expressive female soprano with crystal clarity, delicate vulnerability in soft passages, and resonant power at the peak.\n"
            "Vocal Style: Story-driven, tender phrasing with natural rubato feel and heartfelt emotional lift.\n"
            "Harmony/Backing Vocals: Subtle airy vocal doubles during the bridge and final chorus.\n"
            "Vocal FX: Natural warm concert-hall reverb.\n"
            "Arrangement\n"
            "Primary: Resonant acoustic grand piano playing flowing arpeggios and rich voicings.\n"
            "Secondary: Sweeping legato violin and cello ensemble, warm distant French horn swells, gentle cymbal rolls."
        ),
    },
    {
        "slug": "curated_minimax_alt_rock_arena",
        "title": "Widescreen Alt-Rock Arena",
        "genre": "Rock",
        "subgenre": "Alternative Rock",
        "model_family": "minimax_music3",
        "format": "structured",
        "bpm": 124,
        "music_key": "E",
        "scale": "minor",
        "time_signature": "4/4",
        "vocal": "male",
        "vocal_register": "tenor",
        "language": "english",
        "instrumental": False,
        "duration": 215.0,
        "core_palette": "crunchy tube guitars, driving live drums, melodic bassline, shimmering delay lead",
        "mood_arc": "taut palm-muted verse -> soaring guitar-wall chorus -> atmospheric bridge -> cathartic finale",
        "pro_tip": "MiniMax excels at classic band separation: drums, bass, dual guitars, and lead vocal.",
        "moods": ["driving", "anthemic", "urgent", "cathartic", "gritty"],
        "instruments": ["electric guitar", "live drum kit", "overdriven bass", "delay lead guitar", "subtle synth pad"],
        "tags": ["alt rock", "indie rock", "arena", "guitars", "driving"],
        "model_params": {"steps": 30, "guidance": 1.7},
        "caption": (
            "Global Metadata\n"
            "Basic Attributes: bpm is 124. key is E, and scale is minor. Rock / Alternative Rock.\n"
            "Global Emotional Progression: Taut, restless verse energy explodes into a huge, cathartic stadium-sized chorus with shimmering guitar hooks.\n"
            "Sonics & Production Profile: Punchy live rock production with roomy acoustic drums, thick tube-amp guitars panned wide, and gritty vocal presence.\n"
            "Vocal Details\n"
            "Vocal Gender & Timbre: Male tenor with slight raw grit, passionate delivery, and strong upper-register projection.\n"
            "Vocal Style: Urgent rhythmic verses opening into sustained, sing-along melodic chorus lines.\n"
            "Harmony/Backing Vocals: Gang-style harmonies supporting the final chorus hook.\n"
            "Vocal FX: Subtle tape saturation and short room slapback.\n"
            "Arrangement\n"
            "Primary: Dual overdriven electric guitars, driving eighth-note bass guitar, punchy acoustic drum kit.\n"
            "Secondary: Shimmering dotted-eighth delay lead guitar riff and subtle atmospheric synth pad beneath the bridge."
        ),
    },

    # === YuE2-3B Specific Templates ===
    {
        "slug": "curated_yue2_city_pop_groove",
        "title": "Tokyo Neon City Pop",
        "genre": "Pop",
        "subgenre": "City Pop",
        "model_family": "yue2",
        "format": "tagline",
        "bpm": 114,
        "music_key": "F",
        "scale": "major",
        "time_signature": "4/4",
        "vocal": "female",
        "vocal_register": "soprano",
        "language": "english",
        "instrumental": False,
        "duration": 200.0,
        "core_palette": "slap bass, glossy FM electric piano, brass stabs, crisp funk guitar",
        "mood_arc": "breezy coastal intro -> sparkling groove -> joyful brass-kissed chorus",
        "pro_tip": "YuE2 responds best to concise comma-separated style tags with Planning set to Full.",
        "moods": ["nostalgic", "breezy", "groovy", "bright", "sophisticated"],
        "instruments": ["slap bass", "fm electric piano", "funk guitar", "horn section", "crisp drums"],
        "tags": ["city pop", "80s", "funk", "neon", "retro"],
        "model_params": {"steps": 32, "guidance": 1.0, "cot": "full", "ode_method": "midpoint"},
        "caption": "English, city pop / funk pop, bright female soprano vocal, slap bass, glossy FM electric piano, crisp rhythm guitar, warm brass stabs, nostalgic, groovy, upbeat, 114 BPM",
    },
    {
        "slug": "curated_yue2_synthpop_hook",
        "title": "Melodic Midnight Synth-Pop",
        "genre": "Pop",
        "subgenre": "Synth-Pop",
        "model_family": "yue2",
        "format": "tagline",
        "bpm": 120,
        "music_key": "F#",
        "scale": "minor",
        "time_signature": "4/4",
        "vocal": "female",
        "vocal_register": "mezzo-soprano",
        "language": "english",
        "instrumental": False,
        "duration": 210.0,
        "core_palette": "pulsing Juno bass, sparkling arpeggios, gated snare, dreamy pads",
        "mood_arc": "pulsing synth opening -> intimate verse -> radiant danceable chorus",
        "pro_tip": "Works cleanly with YuE2 Full planning or Melody planning for catchy vocal melodies.",
        "moods": ["dreamy", "nostalgic", "danceable", "melodic", "bittersweet"],
        "instruments": ["analog synth", "synth bass", "arpeggiator", "drum machine", "shimmering pads"],
        "tags": ["synth-pop", "electronic pop", "night drive", "hooky", "80s"],
        "model_params": {"steps": 32, "guidance": 1.0, "cot": "full", "ode_method": "midpoint"},
        "caption": "English, synth-pop / darkwave pop, silky female mezzo-soprano vocal, pulsing analog synth bass, sparkling arpeggios, lush pads, crisp drum machine, dreamy, melancholic, danceable, 120 BPM",
    },
    {
        "slug": "curated_yue2_mandarin_ballad",
        "title": "Mandarin Acoustic Pop Ballad",
        "genre": "Pop",
        "subgenre": "Mandopop Ballad",
        "model_family": "yue2",
        "format": "tagline",
        "bpm": 76,
        "music_key": "G",
        "scale": "major",
        "time_signature": "4/4",
        "vocal": "male",
        "vocal_register": "tenor",
        "language": "mandarin",
        "instrumental": False,
        "duration": 215.0,
        "core_palette": "warm acoustic piano, gentle nylon guitar, expressive strings",
        "mood_arc": "quiet piano verse -> soaring emotional chorus -> tender stripped coda",
        "pro_tip": "YuE2 handles Mandarin and Cantonese lyrics natively with high vocal naturalness.",
        "moods": ["tender", "emotional", "warm", "nostalgic", "lyrical"],
        "instruments": ["acoustic piano", "acoustic guitar", "strings", "soft drums", "warm bass"],
        "tags": ["mandopop", "mandarin", "ballad", "acoustic", "romantic"],
        "model_params": {"steps": 32, "guidance": 1.0, "cot": "full", "ode_method": "midpoint"},
        "caption": "Mandarin, mandopop / acoustic ballad, warm expressive male tenor vocal, gentle piano, acoustic guitar, sweeping strings, tender, heartfelt, nostalgic, 76 BPM",
    },
    {
        "slug": "curated_yue2_ambient_instrumental",
        "title": "Floating Ambient Soundscape",
        "genre": "Ambient",
        "subgenre": "Space Ambient",
        "model_family": "yue2",
        "format": "tagline",
        "bpm": 70,
        "music_key": "Eb",
        "scale": "major",
        "time_signature": "4/4",
        "vocal": "instrumental",
        "vocal_register": "none",
        "language": "instrumental",
        "instrumental": True,
        "duration": 180.0,
        "core_palette": "warm tape pads, delicate felt piano, granular chimes, gentle sub swell",
        "mood_arc": "weightless drift -> glowing harmonic bloom -> serene fade",
        "pro_tip": "YuE2 supports a Time wish slider when Instrumental is enabled.",
        "moods": ["serene", "ethereal", "meditative", "floating", "spacious"],
        "instruments": ["warm analog pads", "felt piano", "ambient chimes", "soft sub drone"],
        "tags": ["ambient", "instrumental", "focus", "space", "relaxing"],
        "model_params": {"steps": 32, "guidance": 1.0, "cot": "full", "ode_method": "midpoint"},
        "caption": "ambient / space ambient, instrumental, no vocals, warm tape synth pads, delicate felt piano, gentle crystalline chimes, deep soft drone, serene, ethereal, spacious, 70 BPM",
    },

    # === Universal Templates (Adapt cleanly to ACE Music, MiniMax Music 3, and YuE2) ===
    {
        "slug": "curated_univ_synthwave_night_drive",
        "title": "Outrun Synthwave Night Drive",
        "genre": "Electronic",
        "subgenre": "Synthwave",
        "model_family": None,
        "format": "universal",
        "bpm": 108,
        "music_key": "A",
        "scale": "minor",
        "time_signature": "4/4",
        "vocal": "instrumental",
        "vocal_register": "none",
        "language": "instrumental",
        "instrumental": True,
        "duration": 210.0,
        "core_palette": "driving sawtooth bass, gated reverb snare, soaring analog lead synth, lush chorus pads",
        "mood_arc": "neon highway cruise -> glowing melodic lead -> dramatic tom fill -> euphoric midnight chorus",
        "pro_tip": "Universal template: automatically renders as rich prose for ACE, structured metadata for MiniMax, or crisp tagline for YuE2.",
        "moods": ["nostalgic", "cinematic", "driving", "nocturnal", "neon"],
        "instruments": ["analog synth bass", "gated snare", "lead synthesizer", "retro drum machine", "chorus pads"],
        "tags": ["synthwave", "retrowave", "outrun", "cyberpunk", "instrumental"],
        "caption": (
            "Retro-futuristic Outrun Synthwave instrumental built for a midnight highway drive, 108 BPM, A minor. "
            "Driving sixteenth-note analog sawtooth bass locked with punchy gated-reverb drums, glowing chorus-drenched polysynth chords, "
            "and a soaring melancholic analog lead melody with subtle tape warmth."
        ),
    },
    {
        "slug": "curated_univ_progressive_house",
        "title": "Melodic Progressive House",
        "genre": "Electronic",
        "subgenre": "Progressive House",
        "model_family": None,
        "format": "universal",
        "bpm": 124,
        "music_key": "G",
        "scale": "minor",
        "time_signature": "4/4",
        "vocal": "female",
        "vocal_register": "soprano",
        "language": "english",
        "instrumental": False,
        "duration": 240.0,
        "core_palette": "warm rolling house bass, plucky melodic synth, crisp four-on-the-floor kick, atmospheric pads",
        "mood_arc": "hypnotic groove intro -> airy vocal hook -> lush filtered breakdown -> euphoric sunrise drop",
        "pro_tip": "Keep chorus lyrics simple and repetitive for maximum dancefloor impact.",
        "moods": ["uplifting", "hypnotic", "warm", "euphoric", "sleek"],
        "instruments": ["four-on-the-floor kick", "rolling synth bass", "plucky arpeggio", "wide pads", "crisp hi-hats"],
        "tags": ["house", "progressive", "melodic house", "club", "sunset"],
        "caption": (
            "Warm melodic progressive house at 124 BPM in G minor. "
            "Airy, emotive solo female vocal floating over a locked four-on-the-floor kick, warm rolling bassline, "
            "delicate plucky synth arpeggios, and expansive chord swells. Builds patiently through a shimmering filtered breakdown into an uplifting melodic drop."
        ),
    },
    {
        "slug": "curated_univ_liquid_dnb",
        "title": "Liquid Drum & Bass Horizon",
        "genre": "Electronic",
        "subgenre": "Liquid Drum & Bass",
        "model_family": None,
        "format": "universal",
        "bpm": 174,
        "music_key": "F",
        "scale": "minor",
        "time_signature": "4/4",
        "vocal": "female",
        "vocal_register": "alto",
        "language": "english",
        "instrumental": False,
        "duration": 220.0,
        "core_palette": "crisp rolling breakbeats, warm deep Reese sub-bass, jazzy Rhodes chords, airy pads",
        "mood_arc": "lush ambient chord intro -> rolling breakbeat drop -> soulful vocal glide -> smooth outro",
        "pro_tip": "High energy yet smooth — works great with bittersweet, reflective lyrics.",
        "moods": ["flowing", "soulful", "energetic", "dreamy", "uplifting"],
        "instruments": ["breakbeat drums", "deep sub bass", "rhodes piano", "atmospheric synth pads", "shakers"],
        "tags": ["drum and bass", "liquid dnb", "breakbeat", "soulful", "fast"],
        "caption": (
            "Soulful liquid drum and bass at 174 BPM in F minor. "
            "Warm silky female alto vocal gliding over crisp rolling breakbeats, deep smooth sub-bass, "
            "jazzy electric piano chords, and wide atmospheric synth pads. Effortless forward motion with emotional warmth."
        ),
    },
    {
        "slug": "curated_univ_lofi_chillhop",
        "title": "Rainy Window Lo-Fi Chillhop",
        "genre": "Lo-Fi",
        "subgenre": "Chillhop",
        "model_family": None,
        "format": "universal",
        "bpm": 78,
        "music_key": "D",
        "scale": "minor",
        "time_signature": "4/4",
        "vocal": "instrumental",
        "vocal_register": "none",
        "language": "instrumental",
        "instrumental": True,
        "duration": 180.0,
        "core_palette": "dusty Rhodes chords, muted boom-bap drums, warm upright bass, subtle vinyl crackle",
        "mood_arc": "gentle rain-lit Rhodes intro -> head-nodding mellow beat -> jazzy guitar motif -> cozy fade",
        "pro_tip": "Purely instrumental. Ideal for study, focus, and warm tape-saturated beats.",
        "moods": ["cozy", "mellow", "nostalgic", "relaxed", "warm"],
        "instruments": ["rhodes piano", "dusty boom-bap drums", "warm jazz guitar", "upright bass", "tape vinyl texture"],
        "tags": ["lo-fi", "chillhop", "study", "beats", "instrumental"],
        "caption": (
            "Cozy, tape-saturated lo-fi chillhop instrumental at 78 BPM in D minor. No vocals. "
            "Warm dusty Rhodes seventh chords, laid-back swung boom-bap drums with soft snare crack, "
            "deep round bass, delicate clean jazz guitar licks, and gentle vinyl warmth."
        ),
    },
    {
        "slug": "curated_univ_dark_trap",
        "title": "Midnight 808 Dark Trap",
        "genre": "Hip-Hop",
        "subgenre": "Dark Trap",
        "model_family": None,
        "format": "universal",
        "bpm": 140,
        "music_key": "C#",
        "scale": "minor",
        "time_signature": "4/4",
        "vocal": "male",
        "vocal_register": "baritone",
        "language": "english",
        "instrumental": False,
        "duration": 190.0,
        "core_palette": "gliding distorted 808 sub, crisp rolling hi-hats, eerie minor bell motif, sparse dark piano",
        "mood_arc": "eerie filtered bell intro -> hard 808 drop -> rhythmic half-time cadence -> menacing hook",
        "pro_tip": "Keep bars tight and percussive; leave room between lines for 808 glides.",
        "moods": ["dark", "menacing", "confident", "hypnotic", "heavy"],
        "instruments": ["808 sub bass", "rolling hi-hats", "punchy snare", "eerie bells", "dark piano"],
        "tags": ["trap", "hip-hop", "808", "modern rap", "hard"],
        "caption": (
            "Modern dark trap at 140 BPM in C# minor. "
            "Confident, low-register male vocal delivery with crisp rhythmic cadence and subtle dark ad-libs. "
            "Anchored by massive gliding 808 sub-bass, razor-sharp hi-hat rolls, hard snare snaps, "
            "an eerie haunting minor bell loop, and sparse moody piano chords in wide shadowy space."
        ),
    },
    {
        "slug": "curated_univ_boom_bap_jazz",
        "title": "Golden Era Jazz Boom Bap",
        "genre": "Hip-Hop",
        "subgenre": "Boom Bap",
        "model_family": None,
        "format": "universal",
        "bpm": 90,
        "music_key": "Bb",
        "scale": "minor",
        "time_signature": "4/4",
        "vocal": "male",
        "vocal_register": "baritone",
        "language": "english",
        "instrumental": False,
        "duration": 195.0,
        "core_palette": "chopped jazz piano sample, gritty MPC kick and snare, upright bass, warm muted trumpet",
        "mood_arc": "dusty horn intro -> head-nodding boom bap pocket -> laid-back storytelling -> smooth scratch fade",
        "pro_tip": "Storytelling verses with internal rhymes lock naturally into the 90 BPM swing.",
        "moods": ["gritty", "nostalgic", "cool", "soulful", "laid-back"],
        "instruments": ["mpc drums", "jazz piano", "upright bass", "muted trumpet", "vinyl texture"],
        "tags": ["boom bap", "jazz rap", "90s", "old school", "hip-hop"],
        "caption": (
            "Golden-era 90s jazz boom bap hip-hop at 90 BPM in Bb minor. "
            "Crisp, articulated male baritone rap vocal riding an unhurried, deeply swung MPC drum pocket. "
            "Warm chopped jazz piano chords, woody upright bassline, occasional smoky muted trumpet phrases, and authentic dusty analog punch."
        ),
    },
    {
        "slug": "curated_univ_dream_pop_shoegaze",
        "title": "Velvet Dream Pop & Shoegaze",
        "genre": "Indie",
        "subgenre": "Dream Pop",
        "model_family": None,
        "format": "universal",
        "bpm": 112,
        "music_key": "E",
        "scale": "major",
        "time_signature": "4/4",
        "vocal": "female",
        "vocal_register": "soprano",
        "language": "english",
        "instrumental": False,
        "duration": 225.0,
        "core_palette": "chorus-drenched shimmering guitars, lush reverse reverb, melodic bass, steady motorik drums",
        "mood_arc": "hazy guitar shimmer -> floating dreamy verse -> radiant shoegaze wall -> gentle feedback glow",
        "pro_tip": "Poetic, impressionistic lyrics pair effortlessly with the hazy guitar wash.",
        "moods": ["dreamy", "hazy", "bittersweet", "radiant", "nostalgic"],
        "instruments": ["reverb electric guitar", "chorus guitar", "melodic bass", "acoustic drums", "warm synth pad"],
        "tags": ["dream pop", "shoegaze", "indie", "ethereal", "guitars"],
        "caption": (
            "Lush velvet dream pop and melodic shoegaze at 112 BPM in E major. "
            "Ethereal, breathy female soprano vocal floating inside warm hall reverb. "
            "Chorus-drenched shimmering electric guitars weave around a melodic driving bassline and steady hypnotic drums, "
            "blooming into a radiant wall of fuzzy, glowing guitar textures on the chorus."
        ),
    },
    {
        "slug": "curated_univ_darkwave_postpunk",
        "title": "Coldwave & Post-Punk Pulse",
        "genre": "Rock",
        "subgenre": "Darkwave",
        "model_family": None,
        "format": "universal",
        "bpm": 128,
        "music_key": "C",
        "scale": "minor",
        "time_signature": "4/4",
        "vocal": "male",
        "vocal_register": "baritone",
        "language": "english",
        "instrumental": False,
        "duration": 215.0,
        "core_palette": "chorused bass guitar, crisp LinnDrum beats, icy synth strings, angular reverb guitar",
        "mood_arc": "driving bass pulse -> detached brooding verse -> icy chorus lift -> hypnotic outro",
        "pro_tip": "Stark, evocative imagery fits the brooding baritone aesthetic.",
        "moods": ["brooding", "nocturnal", "hypnotic", "cold", "melancholic"],
        "instruments": ["chorus bass guitar", "vintage drum machine", "cold synth strings", "reverb electric guitar"],
        "tags": ["darkwave", "post-punk", "coldwave", "goth", "80s"],
        "caption": (
            "Atmospheric darkwave and post-punk at 128 BPM in C minor. "
            "Deep, resonant male baritone vocal with cool detached intensity and spacious dark hall reverb. "
            "Driven by a relentless chorused bass guitar and crisp vintage drum machine, layered with angular chiming reverb guitar "
            "and icy melancholic analog synth strings."
        ),
    },
    {
        "slug": "curated_univ_modern_metalcore",
        "title": "Atmospheric Modern Metalcore",
        "genre": "Metal",
        "subgenre": "Modern Metalcore",
        "model_family": None,
        "format": "universal",
        "bpm": 146,
        "music_key": "D",
        "scale": "minor",
        "time_signature": "4/4",
        "vocal": "male",
        "vocal_register": "tenor",
        "language": "english",
        "instrumental": False,
        "duration": 220.0,
        "core_palette": "drop-tuned chugging guitars, tight double-kick drums, atmospheric synth layers, soaring clean chorus",
        "mood_arc": "ambient synth tension -> crushing riff verse -> soaring melodic chorus -> massive half-time breakdown",
        "pro_tip": "Contrast intense verse phrasing with wide open melodic lines in the chorus.",
        "moods": ["intense", "cathartic", "heavy", "epic", "dark"],
        "instruments": ["drop-tuned electric guitar", "double-kick drums", "heavy bass", "atmospheric synth", "sub drops"],
        "tags": ["metalcore", "metal", "heavy", "breakdown", "melodic"],
        "caption": (
            "Modern atmospheric metalcore at 146 BPM in D minor. "
            "Dynamic male vocals alternating between fierce gritty intensity in the verses and soaring melodic clean singing in the chorus. "
            "Razor-tight drop-tuned distorted guitars, punchy double-kick drums, growling bass, subtle cinematic synth pads, "
            "and a crushing half-time breakdown with deep sub-bass drops."
        ),
    },
    {
        "slug": "curated_univ_acoustic_jazz_trio",
        "title": "Smoky Midnight Jazz Trio",
        "genre": "Jazz",
        "subgenre": "Acoustic Jazz",
        "model_family": None,
        "format": "universal",
        "bpm": 98,
        "music_key": "F",
        "scale": "major",
        "time_signature": "4/4",
        "vocal": "instrumental",
        "vocal_register": "none",
        "language": "instrumental",
        "instrumental": True,
        "duration": 210.0,
        "core_palette": "warm Steinway grand piano, walking upright bass, brushed ride cymbal, intimate jazz club room",
        "mood_arc": "relaxed piano statement -> swinging trio conversation -> expressive piano solo -> tender reprise",
        "pro_tip": "Purely instrumental. Natural room acoustics and relaxed swing feel.",
        "moods": ["sophisticated", "warm", "intimate", "relaxed", "smoky"],
        "instruments": ["grand piano", "walking upright bass", "brushed drums", "ride cymbal"],
        "tags": ["jazz", "piano trio", "acoustic", "late night", "instrumental"],
        "caption": (
            "Intimate acoustic midnight jazz piano trio instrumental at 98 BPM in F major. No vocals. "
            "Expressive grand piano voicing rich extended jazz chords and lyrical improvised lines over a warm walking upright bass "
            "and delicate brushed snare with shimmering ride cymbal swing in a cozy club acoustic space."
        ),
    },
    {
        "slug": "curated_univ_bossa_nova",
        "title": "Sunlit Rio Bossa Nova",
        "genre": "Jazz",
        "subgenre": "Bossa Nova",
        "model_family": None,
        "format": "universal",
        "bpm": 116,
        "music_key": "C",
        "scale": "major",
        "time_signature": "4/4",
        "vocal": "female",
        "vocal_register": "alto",
        "language": "english",
        "instrumental": False,
        "duration": 195.0,
        "core_palette": "syncopated nylon-string guitar, soft brushed percussion, warm electric piano, gentle flute",
        "mood_arc": "breezy guitar groove -> soft effortless vocal -> warm flute solo -> sunlit fade",
        "pro_tip": "Understated, poetic lyrics work wonderfully with the whisper-soft vocal style.",
        "moods": ["breezy", "warm", "romantic", "sunlit", "relaxed"],
        "instruments": ["nylon-string guitar", "upright bass", "shaker", "brushed drums", "warm flute"],
        "tags": ["bossa nova", "brazilian", "lounge", "acoustic", "summer"],
        "caption": (
            "Sunlit classic bossa nova at 116 BPM in C major. "
            "Soft, whisper-close female alto vocal with effortless understated phrasing and warm intimacy. "
            "Syncopated nylon-string acoustic guitar carries rich jazz-inflected harmonies over gentle upright bass, "
            "crisp light shaker, brushed cross-stick groove, and airy melodic flute accents."
        ),
    },
    {
        "slug": "curated_univ_funk_disco",
        "title": "Nu-Disco & Funk Groove",
        "genre": "Funk",
        "subgenre": "Nu-Disco",
        "model_family": None,
        "format": "universal",
        "bpm": 118,
        "music_key": "G",
        "scale": "minor",
        "time_signature": "4/4",
        "vocal": "female",
        "vocal_register": "mezzo-soprano",
        "language": "english",
        "instrumental": False,
        "duration": 205.0,
        "core_palette": "tight slap bass, wah-wah rhythm guitar, shimmering disco strings, punchy four-on-the-floor drums",
        "mood_arc": "tight bass & guitar intro -> infectious dance groove -> sparkling string chorus -> funky break",
        "pro_tip": "Upbeat, joyful lyrics with rhythmic call-and-response hooks shine here.",
        "moods": ["joyful", "funky", "vibrant", "danceable", "glossy"],
        "instruments": ["slap bass", "wah electric guitar", "disco strings", "claps", "analog synth"],
        "tags": ["disco", "funk", "nu-disco", "groove", "dance"],
        "caption": (
            "Glossy modern nu-disco and funk at 118 BPM in G minor. "
            "Vibrant, soulful female vocal with crisp rhythmic energy and joyful chorus harmonies. "
            "Powered by an irresistible popping bassline, tight muted funk guitar chops, punchy four-on-the-floor kick and handclaps, "
            "sweeping vintage disco string flourishes, and sparkling analog synth stabs."
        ),
    },
    {
        "slug": "curated_univ_epic_orchestral_trailer",
        "title": "Epic Orchestral Fantasy Score",
        "genre": "Cinematic",
        "subgenre": "Orchestral",
        "model_family": None,
        "format": "universal",
        "bpm": 92,
        "music_key": "D",
        "scale": "minor",
        "time_signature": "4/4",
        "vocal": "choir",
        "vocal_register": "choir",
        "language": "instrumental",
        "instrumental": True,
        "duration": 210.0,
        "core_palette": "sweeping string ostinatos, heroic French horns, thundering taiko percussion, wordless choir",
        "mood_arc": "mysterious lone horn -> accelerating string ostinato -> thunderous heroic climax -> resonant coda",
        "pro_tip": "Great for fantasy trailers, game themes, and sweeping instrumental arcs.",
        "moods": ["epic", "heroic", "dramatic", "sweeping", "grand"],
        "instruments": ["full string orchestra", "french horns", "taiko drums", "wordless choir", "low brass"],
        "tags": ["orchestral", "cinematic", "epic", "fantasy", "soundtrack"],
        "caption": (
            "Grand epic orchestral fantasy score at 92 BPM in D minor with wordless ethereal choir accents. "
            "Opens with a solemn solo French horn over hushed low strings, building through driving staccato string ostinatos "
            "and thunderous taiko percussion into a heroic full-orchestra brass and soaring choir climax with immense widescreen depth."
        ),
    },
    {
        "slug": "curated_univ_solo_piano_waltz",
        "title": "Intimate Felt Piano Waltz",
        "genre": "Classical",
        "subgenre": "Neoclassical",
        "model_family": None,
        "format": "universal",
        "bpm": 88,
        "music_key": "A",
        "scale": "minor",
        "time_signature": "3/4",
        "vocal": "instrumental",
        "vocal_register": "none",
        "language": "instrumental",
        "instrumental": True,
        "duration": 180.0,
        "core_palette": "close-mic felt upright piano, subtle pedal mechanics, warm solo cello",
        "mood_arc": "delicate 3/4 motif -> tender cello dialogue -> bittersweet swell -> whispered resolution",
        "pro_tip": "3/4 waltz meter automatically maps to ACE Music's timesignature=3 control.",
        "moods": ["melancholic", "delicate", "poetic", "intimate", "bittersweet"],
        "instruments": ["felt piano", "solo cello", "soft string harmonic"],
        "tags": ["neoclassical", "waltz", "3/4", "piano", "instrumental"],
        "caption": (
            "Intimate neoclassical felt piano waltz in 3/4 time at 88 BPM, A minor. Purely instrumental, no vocals. "
            "Close-miked upright felt piano captures soft hammer warmth and natural sustain, joined midway by a tender lyrical solo cello "
            "before returning to a fragile, hushed solo piano ending."
        ),
    },
    {
        "slug": "curated_univ_deep_meditation_drone",
        "title": "Deep Harmonic Sound Bath",
        "genre": "Ambient",
        "subgenre": "Meditation",
        "model_family": None,
        "format": "universal",
        "bpm": 60,
        "music_key": "F",
        "scale": "major",
        "time_signature": "4/4",
        "vocal": "instrumental",
        "vocal_register": "none",
        "language": "instrumental",
        "instrumental": True,
        "duration": 300.0,
        "core_palette": "crystal singing bowls, warm harmonic drone, distant soft wind texture, gentle chimes",
        "mood_arc": "slow breathing onset -> radiant harmonic stillness -> gentle shimmering overtones -> peaceful fade",
        "pro_tip": "No percussion, pure tonal calm. Great for long-form 5-minute renders.",
        "moods": ["peaceful", "meditative", "healing", "serene", "deep"],
        "instruments": ["crystal singing bowls", "warm analog drone", "soft chimes", "ethereal pad"],
        "tags": ["meditation", "ambient", "sleep", "calm", "instrumental"],
        "caption": (
            "Deeply peaceful harmonic sound bath and meditation ambient piece at 60 BPM in F major. Purely instrumental, no drums, no vocals. "
            "Resonant crystal singing bowls bloom slowly over a warm, grounding low harmonic drone with soft evolving overtones "
            "and vast serene acoustic stillness."
        ),
    },
    {
        "slug": "curated_univ_soulful_blues_rock",
        "title": "Midnight Electric Blues",
        "genre": "Blues",
        "subgenre": "Electric Blues",
        "model_family": None,
        "format": "universal",
        "bpm": 74,
        "music_key": "G",
        "scale": "minor",
        "time_signature": "6/8",
        "vocal": "male",
        "vocal_register": "baritone",
        "language": "english",
        "instrumental": False,
        "duration": 225.0,
        "core_palette": "expressive tube lead guitar, Hammond B3 organ, deep slow 6/8 groove, smoky vocal",
        "mood_arc": "smoky organ intro -> gritty heartfelt verse -> wailing guitar solo -> slow burning finale",
        "pro_tip": "6/8 slow-burn blues meter maps cleanly to ACE timesignature=6.",
        "moods": ["soulful", "gritty", "passionate", "smoky", "raw"],
        "instruments": ["electric blues guitar", "hammond organ", "live drums", "warm bass guitar"],
        "tags": ["blues", "6/8", "guitar solo", "soulful", "vintage"],
        "caption": (
            "Slow-burning midnight electric blues in 6/8 time at 74 BPM, G minor. "
            "Raspy, deeply soulful male baritone vocal steeped in raw emotion. "
            "Warm swirling Hammond B3 organ swells support expressive tube-driven electric guitar bends, "
            "deep pocket bass, and heavy swung 6/8 drums with a passionate soaring guitar solo."
        ),
    },
    {
        "slug": "curated_univ_celtic_ethereal_folk",
        "title": "Misty Highland Celtic Folk",
        "genre": "World",
        "subgenre": "Celtic Folk",
        "model_family": None,
        "format": "universal",
        "bpm": 102,
        "music_key": "D",
        "scale": "minor",
        "time_signature": "6/8",
        "vocal": "female",
        "vocal_register": "soprano",
        "language": "english",
        "instrumental": False,
        "duration": 215.0,
        "core_palette": "Celtic harp, low whistle, warm fiddle, resonant bodhran frame drum",
        "mood_arc": "misty harp & whistle intro -> pure crystalline vocal -> lilting 6/8 lift -> tranquil fade",
        "pro_tip": "Mythic or nature-inspired lyrics fit the lilting 6/8 cadence naturally.",
        "moods": ["mystical", "ethereal", "ancient", "wistful", "cinematic"],
        "instruments": ["celtic harp", "low tin whistle", "fiddle", "bodhran drum", "warm cello"],
        "tags": ["celtic", "world", "folk", "6/8", "fantasy"],
        "caption": (
            "Ethereal highland Celtic folk in lilting 6/8 time at 102 BPM, D minor. "
            "Pure, crystalline solo female soprano with haunting traditional ornamentation and natural open-air reverb. "
            "Flowing Celtic harp arpeggios, breathy low wooden whistle, warm lyrical fiddle, and a grounded pulse of soft bodhran frame drum."
        ),
    },
    {
        "slug": "curated_univ_techno_industrial",
        "title": "Berlin Hypnotic Peak Techno",
        "genre": "Electronic",
        "subgenre": "Techno",
        "model_family": None,
        "format": "universal",
        "bpm": 136,
        "music_key": "F",
        "scale": "minor",
        "time_signature": "4/4",
        "vocal": "instrumental",
        "vocal_register": "none",
        "language": "instrumental",
        "instrumental": True,
        "duration": 260.0,
        "core_palette": "pounding rumble kick, hypnotic acid modular sequence, metallic percussion, dark warehouse reverb",
        "mood_arc": "driving rumble lock -> evolving modular filter sweep -> cavernous tension break -> relentless peak return",
        "pro_tip": "Purely instrumental peak-time warehouse groove with relentless hypnotic energy.",
        "moods": ["hypnotic", "dark", "relentless", "industrial", "raw"],
        "instruments": ["rumble kick", "modular synth sequence", "acid 303", "metallic hats", "warehouse reverb"],
        "tags": ["techno", "berlin", "industrial", "club", "instrumental"],
        "caption": (
            "Hypnotic Berlin warehouse techno instrumental at 136 BPM in F minor. No vocals. "
            "Physical pounding four-on-the-floor kick with rolling sub-bass rumble, crisp metallic offbeat hats, "
            "and a mesmerizing evolving modular synth sequence with resonant filter sweeps inside vast concrete reverb."
        ),
    },
]


# ---------------------------------------------------------------------------
# Default lyric segment blueprints for curated templates (structure only,
# never pre-written song lyrics).
# ---------------------------------------------------------------------------

CURATED_LYRIC_STRUCTURES: dict[str, str] = {
    "curated_ace_cold_nocturnal_wave": (
        "[Intro - Distant echoey cold synth pads, submerged dub stabs, deep sub pulse]\n\n"
        "[Verse 1 - Close dry icy solo soprano over sparse deep sub]\n\n"
        "[Chorus - Full gliding 808 and Reese sub-bass, crisp drums, glassy synth lead]\n\n"
        "[Instrumental Break - Haunting glassy synth lead across wide dub delays]\n\n"
        "[Verse 2 - Minimal dub-echo space with crisp rim clicks and breathing sub]\n\n"
        "[Bridge - Stark freezing breakdown stripping to bare reverbed vocal tail]\n\n"
        "[Final Chorus - Deeper final sub-bass drop, glassy synth lead an octave higher]\n\n"
        "[Outro - Drums pull away cleanly, cold pads and deep sub dissolve into silence]"
    ),
    "curated_ace_desert_trance": (
        "[Intro - Vast stereo space, sparse pulse, slow low-frequency swell]\n\n"
        "[Verse 1 - Intimate close solo female soprano with long luminous reverb tails]\n\n"
        "[Pre-Chorus - Shimmering synth arpeggio rises, offbeat hi-hats enter]\n\n"
        "[Chorus - Full rolling trance sub-bass and tight kick beneath soaring vocal hook]\n\n"
        "[Instrumental Break - Crystalline arpeggio lead expanding across wide hall]\n\n"
        "[Breakdown - Drums vanish, bare ethereal voice hanging in vast luminous reverb]\n\n"
        "[Final Chorus - Full physical bass drop returns with euphoric melodic lift]\n\n"
        "[Outro - Pulse fades softly into warm high-frequency horizon]"
    ),
    "curated_ace_hyper_future_bass": (
        "[Intro - Pitched glassy vocal-chop hook over wide ping-pong delays]\n\n"
        "[Verse 1 - Crisp airy soprano over minimal stuttered hi-hats and centered sub]\n\n"
        "[Chorus - Massive wavetable sub-growl drop, crisp hyperpop drums, vocal-chop lead]\n\n"
        "[Instrumental Break - Futuristic synth textures and stuttered rhythmic drop]\n\n"
        "[Bridge - Sudden collapse into silence, bare ethereal vocal shimmer]\n\n"
        "[Final Chorus - Harder deeper final wavetable bass drop with soaring hook]\n\n"
        "[Outro - Drums pull out cleanly, pitched echoes fade into space]"
    ),
    "curated_ace_uk_cyber_garage": (
        "[Intro - Swung 2-step rimshots, glassy FM bell plucks, warm sub pulse]\n\n"
        "[Verse 1 - Cool dry mezzo-soprano over negative-space 2-step groove]\n\n"
        "[Chorus - Bouncy rubbery sub-bass and wide stereo vocal delays]\n\n"
        "[Verse 2 - Tight shuffled hats and filtered synth chord stabs]\n\n"
        "[Bridge - Filtered low-pass breakdown, intimate stripped vocal]\n\n"
        "[Final Chorus - Full skippy 2-step bounce and icy bell hook]\n\n"
        "[Outro - Clean rhythmic strip-down to rimshots and sub]"
    ),
    "curated_ace_minimal_scifi_cue": (
        "[Intro - Fragile high crystalline motif in vast empty space]\n\n"
        "[Instrumental Break - Slow tectonic sub drone swells underneath]\n\n"
        "[Breakdown - Hushed pause with distant bowed metallic resonance]\n\n"
        "[Outro - Monumental analog brassy swell dissolving cleanly into silence]"
    ),
    "curated_ace_intimate_acoustic_session": (
        "[Intro - Solo fingerpicked steel-string acoustic guitar in warm room]\n\n"
        "[Verse 1 - Close natural male baritone vocal with guitar]\n\n"
        "[Chorus - Woody upright bass, soft brushed snare, warm cello bloom]\n\n"
        "[Verse 2 - Intimate storytelling phrasing with gentle pocket]\n\n"
        "[Bridge - Lyrical cello countermelody and delicate guitar harmonics]\n\n"
        "[Final Chorus - Warm full ensemble lift]\n\n"
        "[Outro - Stripped back to solo fingerpicked guitar and breath]"
    ),
    "curated_minimax_dark_pop_anthem": "[intro]\n\n[verse]\n\n[pre-chorus]\n\n[chorus]\n\n[verse]\n\n[pre-chorus]\n\n[chorus]\n\n[bridge]\n\n[chorus]\n\n[outro]",
    "curated_minimax_velvet_rnb_duet": "[intro]\n\n[verse]\n\n[pre-chorus]\n\n[chorus]\n\n[verse]\n\n[chorus]\n\n[bridge]\n\n[chorus]\n\n[outro]",
    "curated_minimax_orchestral_pop_ballad": "[intro]\n\n[verse]\n\n[chorus]\n\n[verse]\n\n[chorus]\n\n[bridge]\n\n[chorus]\n\n[outro]",
    "curated_minimax_alt_rock_arena": "[intro]\n\n[verse]\n\n[pre-chorus]\n\n[chorus]\n\n[verse]\n\n[chorus]\n\n[bridge]\n\n[solo]\n\n[chorus]\n\n[outro]",
    "curated_yue2_city_pop_groove": "[Intro]\n\n[Verse]\n\n[Pre-Chorus]\n\n[Chorus]\n\n[Verse]\n\n[Chorus]\n\n[Solo]\n\n[Chorus]\n\n[Outro]",
    "curated_yue2_synthpop_hook": "[Intro]\n\n[Verse]\n\n[Pre-Chorus]\n\n[Chorus]\n\n[Verse]\n\n[Chorus]\n\n[Bridge]\n\n[Chorus]\n\n[Outro]",
    "curated_yue2_mandarin_ballad": "[Intro]\n\n[Verse]\n\n[Chorus]\n\n[Verse]\n\n[Chorus]\n\n[Bridge]\n\n[Chorus]\n\n[Outro]",
}

DEFAULT_VOCAL_LYRIC_STRUCTURE = "[Intro]\n\n[Verse 1]\n\n[Pre-Chorus]\n\n[Chorus]\n\n[Verse 2]\n\n[Chorus]\n\n[Bridge]\n\n[Final Chorus]\n\n[Outro]"


def default_lyric_structure_for(tpl: dict[str, Any]) -> str:
    explicit = (tpl.get("lyric_structure") or "").strip()
    if explicit:
        return explicit
    slug = tpl.get("slug", "")
    if slug in CURATED_LYRIC_STRUCTURES:
        return CURATED_LYRIC_STRUCTURES[slug]
    if tpl.get("instrumental") or (tpl.get("vocal") or "").lower() == "instrumental":
        return ""
    if tpl.get("model_family") == "minimax_music3":
        return "[intro]\n\n[verse]\n\n[pre-chorus]\n\n[chorus]\n\n[bridge]\n\n[chorus]\n\n[outro]"
    return DEFAULT_VOCAL_LYRIC_STRUCTURE


# ---------------------------------------------------------------------------
# Metadata extraction helpers
# ---------------------------------------------------------------------------

_BPM_RE = re.compile(r"\b(\d{2,3})\s*bpm\b|\bbpm\s*(?:is|:|=)\s*(\d{2,3})\b", re.IGNORECASE)
_KEY_SCALE_RE = re.compile(
    r"\bkey\s*(?:is|:|=)\s*([A-G][#b♭]?)\s*(?:,?\s*(?:and\s+)?scale\s*(?:is|:|=)\s*(major|minor))?"
    r"|\b([A-G][#b♭]?)\s+(major|minor)\b",
    re.IGNORECASE,
)
_METER_RE = re.compile(r"\b([234567]|12)\s*/\s*([48])\b")

_KNOWN_INSTRUMENTS = [
    "808", "sub bass", "sub-bass", "reese bass", "synth bass", "slap bass", "upright bass", "bass guitar",
    "grand piano", "felt piano", "rhodes", "electric piano", "piano",
    "acoustic guitar", "electric guitar", "nylon-string guitar", "guitar",
    "analog synth", "arpeggiator", "synth lead", "synth pad", "wavetable", "modular synth", "synthesizer",
    "string orchestra", "strings", "cello", "violin", "fiddle", "harp",
    "french horn", "brass", "trumpet", "saxophone", "flute", "whistle",
    "hammond organ", "organ", "breakbeat", "drum machine", "drums", "hi-hats", "kick", "taiko", "singing bowls",
]

_KNOWN_MOODS = [
    "dark", "ethereal", "dreamy", "cinematic", "hypnotic", "nocturnal", "melancholic",
    "uplifting", "euphoric", "energetic", "aggressive", "intense", "heavy",
    "warm", "intimate", "cozy", "mellow", "nostalgic", "serene", "peaceful",
    "meditative", "soulful", "groovy", "funky", "futuristic", "cold", "atmospheric",
    "epic", "heroic", "dramatic", "tender", "bittersweet", "brooding", "sleek",
]


def _normalize_key_note(raw: str | None) -> str | None:
    if not raw:
        return None
    s = raw.strip().replace("♭", "b")
    if not s:
        return None
    note = s[0].upper()
    acc = s[1:] if len(s) > 1 else ""
    if note not in "ABCDEFG":
        return None
    if acc in ("#", "b"):
        return note + acc
    return note


def _normalize_scale(raw: str | None) -> str | None:
    if not raw:
        return None
    low = raw.strip().lower()
    if low in ("major", "maj"):
        return "major"
    if low in ("minor", "min"):
        return "minor"
    return None


def _normalize_time_signature(raw: Any) -> str:
    if raw is None:
        return "4/4"
    s = str(raw).strip()
    if not s or s.lower() == "auto":
        return "4/4"
    if "/" in s:
        return s
    mapping = {"2": "2/4", "3": "3/4", "4": "4/4", "6": "6/8"}
    return mapping.get(s, "4/4")


def _extract_caption_metadata(caption: str) -> dict[str, Any]:
    """Best-effort extraction of BPM, key/scale, meter, vocal, language, moods, instruments."""
    text = (caption or "").strip()
    low = text.lower()
    out: dict[str, Any] = {}

    m_bpm = _BPM_RE.search(text)
    if m_bpm:
        val = int(m_bpm.group(1) or m_bpm.group(2))
        if 30 <= val <= 260:
            out["bpm"] = val

    m_key = _KEY_SCALE_RE.search(text)
    if m_key:
        note = _normalize_key_note(m_key.group(1) or m_key.group(3))
        scale = _normalize_scale(m_key.group(2) or m_key.group(4))
        if note:
            out["music_key"] = note
        if scale:
            out["scale"] = scale

    m_meter = _METER_RE.search(text)
    if m_meter:
        out["time_signature"] = f"{m_meter.group(1)}/{m_meter.group(2)}"

    # Vocal & register inference
    if "no vocals" in low or "purely instrumental" in low or "instrumental only" in low:
        out["vocal"] = "instrumental"
        out["instrumental"] = True
    elif "duet" in low:
        out["vocal"] = "duet"
    elif "choir" in low and "zero choirs" not in low and "no choir" not in low:
        out["vocal"] = "choir"
    elif "female" in low or "soprano" in low or "mezzo-soprano" in low or "alto" in low:
        out["vocal"] = "female"
    elif "male" in low or "baritone" in low or "tenor" in low:
        out["vocal"] = "male"

    for reg in ("mezzo-soprano", "soprano", "alto", "tenor", "baritone", "bass", "choir"):
        if reg in low and not (reg == "choir" and ("zero choirs" in low or "no choir" in low)):
            if reg == "bass" and ("sub bass" in low or "sub-bass" in low or "bass guitar" in low or "808" in low):
                continue
            out["vocal_register"] = reg
            break

    for lang in ("mandarin", "cantonese", "japanese", "korean", "spanish", "french", "german", "english"):
        if re.search(rf"\b{lang}\b", low):
            out["language"] = lang
            break

    out["instruments"] = [inst for inst in _KNOWN_INSTRUMENTS if inst in low][:6]
    out["moods"] = [mood for mood in _KNOWN_MOODS if re.search(rf"\b{re.escape(mood)}\b", low)][:5]
    return out


def infer_model_family(model_id: str | None) -> str | None:
    if not model_id:
        return None
    mid = model_id.strip()
    if ":" in mid:
        return mid.split(":", 1)[0].strip() or None
    low = mid.lower()
    if "ace" in low:
        return "acemusic"
    if "minimax" in low:
        return "minimax_music3"
    if "yue" in low:
        return "yue2"
    return None


def _prompt_format_for(model_family: str | None, caption: str) -> str:
    if "Global Metadata" in caption or "Basic Attributes:" in caption:
        return "structured"
    if model_family == "yue2":
        return "tagline"
    if model_family == "acemusic":
        return "prose"
    if model_family == "minimax_music3":
        return "structured"
    return "universal"


_SECTION_LINE_RE = re.compile(r"^\s*(\[[^\]\n]{1,140}\])\s*$")


def extract_lyric_segments(lyrics: str | None, *, instrumental: bool = False) -> str:
    """Extract only structural lyric segment tags (e.g. ``[Intro - ...]``, ``[Verse 1]``,
    ``[Chorus]``) from a song's lyrics, discarding the song-specific sung words.

    Returns an empty string when no structural segments exist (e.g. plain ``[Instrumental]``).
    """
    text = (lyrics or "").strip()
    if not text:
        return ""
    tags: list[str] = []
    for line in text.splitlines():
        m = _SECTION_LINE_RE.match(line)
        if not m:
            continue
        tag = " ".join(m.group(1).split())
        if tag.lower() == "[instrumental]":
            continue
        if tags and tags[-1].lower() == tag.lower():
            continue
        tags.append(tag)
    if not tags:
        return ""
    # For pure instrumental songs, keep only if the user authored descriptive cues or multi-section structure.
    if instrumental and len(tags) < 2 and not any("-" in t for t in tags):
        return ""
    return "\n\n".join(tags)


_STYLE_UPPER_WORDS = {"edm", "r&b", "uk", "dnb", "808", "fm", "lo-fi", "lofi", "pop", "rap"}
_STYLE_SMALL_WORDS = {"and", "of", "the", "in", "for", "with", "to", "a", "an", "on"}
_CAPTION_LEAD_STRIP_RE = re.compile(
    r"^(?:100%\s+)?(?:pure(?:ly)?\s+)?(?:entirely\s+)?(?:electronic\s+synthesis\s*:\s*|"
    r"genre-busting\s+|ultra-modern\s+|global\s+metadata\s*|basic\s+attributes\s*:\s*|"
    r"bpm\s+is\s+\d+\.?\s*|key\s+is\s+[A-G][#b♭]?,?\s*(?:and\s+)?scale\s+is\s+\w+\.?\s*)+",
    re.IGNORECASE,
)


def _title_case_style(text: str) -> str:
    cleaned = " ".join(text.split()).strip(" ,.-:/")
    if not cleaned:
        return ""
    words = cleaned.split(" ")
    out: list[str] = []
    for idx, w in enumerate(words):
        low = w.lower()
        if low in ("edm", "r&b", "uk", "dnb", "808", "fm"):
            out.append(low.upper())
        elif low in ("lo-fi", "lofi"):
            out.append("Lo-Fi")
        elif low == "synth-pop":
            out.append("Synth-Pop")
        elif low == "hip-hop":
            out.append("Hip-Hop")
        elif low == "neo-soul":
            out.append("Neo-Soul")
        elif low == "post-punk":
            out.append("Post-Punk")
        elif low == "alt-rock":
            out.append("Alt-Rock")
        elif low == "nu-disco":
            out.append("Nu-Disco")
        elif low == "2-step":
            out.append("2-Step")
        elif idx > 0 and low in _STYLE_SMALL_WORDS:
            out.append(low)
        elif w != w.lower() and any(c.isupper() for c in w):
            out.append(w)
        else:
            out.append(w.capitalize())
    return " ".join(out)


_NON_GENRE_TOKEN_RE = re.compile(
    r"^(?:\d{2,3}\s*bpm|[A-G][#b♭]?\s*(?:major|minor)|[234567]|12/\d|\d+/\d+|instrumental|no\s+vocals|unknown)$",
    re.IGNORECASE,
)


def _is_valid_genre_value(val: str) -> bool:
    s = (val or "").strip()
    if not s or len(s) > 48:
        return False
    if _NON_GENRE_TOKEN_RE.match(s):
        return False
    return True


def _infer_genre_from_text(caption: str, known: dict[str, str]) -> tuple[str, str]:
    g_cap, sub_cap = genre_from_caption(caption, known)
    if not _is_valid_genre_value(g_cap):
        g_cap = ""
    if not _is_valid_genre_value(sub_cap):
        sub_cap = ""
    if g_cap:
        return g_cap, sub_cap
    # Fallback: check comma-separated clauses in the first line for a known genre phrase
    first_line = next(
        (ln.strip() for ln in (caption or "").splitlines()
         if ln.strip() and not ln.strip().lower().startswith(("global metadata", "vocal details", "arrangement"))),
        "",
    )
    for part in first_line.split(","):
        p = _CAPTION_LEAD_STRIP_RE.sub("", part).strip(" .")
        if _is_valid_genre_value(p) and (names_genre(p) or p.lower() in known):
            # Prefer a broad or clean style phrase
            return _title_case_style(p), ""
    broad = broad_genre(caption)
    if broad:
        return broad, ""
    return "", ""


def _clean_genre_label(raw: str) -> str:
    text = (raw or "").strip()
    if not text:
        return ""
    cut = text.lower().find(" with ")
    if cut > 0:
        text = text[:cut].strip()
    return _title_case_style(text)


def derive_style_name(
    *,
    genre: str,
    subgenre: str,
    moods: list[str],
    instruments: list[str] | None = None,
    vocal: str = "",
    instrumental: bool = False,
    bpm: int | None = None,
    caption: str = "",
) -> str:
    """Build a human-friendly template name describing the music type / genre / vibe.

    Never uses a generated song's title: templates name the reusable musical style.
    """
    g = _clean_genre_label(genre)
    s = _clean_genre_label(subgenre)

    # Combine genre + subgenre without duplication ("Atmospheric Trance", not "Electronic Atmospheric Trance"
    # when subgenre already clearly names a style, or "Electronic / Dub Techno" when short).
    style_core = ""
    if g and s:
        if s.lower() in g.lower():
            style_core = g
        elif g.lower() in s.lower():
            style_core = s
        elif len(s.split()) >= 2:
            style_core = s
        else:
            style_core = f"{g} {s}"
    elif s:
        style_core = s
    elif g:
        style_core = g

    if not style_core:
        # Infer a concise music-type phrase from the caption when no genre was explicitly set.
        first_line = next(
            (
                ln.strip() for ln in (caption or "").splitlines()
                if ln.strip() and not ln.strip().lower().startswith(("global metadata", "vocal details", "arrangement"))
            ),
            "",
        )
        cleaned = _CAPTION_LEAD_STRIP_RE.sub("", first_line).strip()
        # Take first clause before comma/period/semicolon if it looks descriptive
        clause = re.split(r"[.;\n]", cleaned)[0].strip()
        parts = [p.strip() for p in clause.split(",") if p.strip()]
        # Skip bare language ("English") or bare BPM ("126 BPM") leading tokens in taglines
        useful: list[str] = []
        for p in parts:
            pl = p.lower()
            if pl in ("english", "mandarin", "cantonese", "japanese", "korean", "spanish", "french", "instrumental", "no vocals"):
                continue
            if re.match(r"^\d{2,3}\s*bpm$", pl) or re.match(r"^[a-g][#b♭]?\s+(major|minor)$", pl):
                continue
            useful.append(p)
            if len(useful) == 2:
                break
        if useful:
            style_core = _title_case_style(" / ".join(useful))
        elif instruments:
            style_core = _title_case_style(" ".join(instruments[:2]))
        else:
            style_core = "Electronic Style"

    # Keep core concise before adding mood prefix
    if len(style_core) > 38:
        style_core = " ".join(style_core.split()[:5]).rstrip(" ,.-:/")

    core_words = set(re.findall(r"[a-z0-9]+", style_core.lower()))
    picked_moods: list[str] = []
    for mood in moods:
        m = mood.strip().lower()
        if not m or m in core_words or m in ("instrumental", "unknown"):
            continue
        if any(w in core_words for w in re.findall(r"[a-z0-9]+", m)):
            continue
        picked_moods.append(_title_case_style(m))
        core_words.add(m)
        if len(picked_moods) == 2:
            break

    # Prepend 1-2 vibe/mood words if the core doesn't already have multiple adjectives
    if picked_moods and len(style_core.split()) <= 3:
        prefix_count = 2 if len(style_core.split()) <= 2 else 1
        name = " ".join(picked_moods[:prefix_count]) + " " + style_core
    else:
        name = style_core

    is_inst = instrumental or vocal.strip().lower() == "instrumental"
    if is_inst and "instrumental" not in name.lower() and not any(
        w in name.lower() for w in ("score", "soundtrack", "sound bath", "soundscape", "trio", "waltz")
    ):
        if len(name) + 13 <= 54:
            name = f"{name} Instrumental"

    if len(name) > 54:
        name = name[:54].rsplit(" ", 1)[0].rstrip(" ,.-:/")
    return name or "Custom Music Style"


def _disambiguate_style_name(
    con: sqlite3.Connection,
    base_name: str,
    *,
    model_family: str | None,
    bpm: int | None,
    music_key: str | None,
    scale: str | None,
    vocal: str,
    instrumental: bool,
    exclude_id: int | None = None,
) -> str:
    """If another generated template for the same model already has `base_name`, add a
    meaningful musical qualifier (BPM, key/scale, vocal) instead of ugly `#2` suffixes."""
    def exists(candidate: str) -> bool:
        if exclude_id is not None:
            row = con.execute(
                "SELECT 1 FROM prompts WHERE lower(trim(title)) = lower(trim(?)) "
                "AND COALESCE(model_family, '') = COALESCE(?, '') AND id != ? LIMIT 1",
                (candidate, model_family, exclude_id),
            ).fetchone()
        else:
            row = con.execute(
                "SELECT 1 FROM prompts WHERE lower(trim(title)) = lower(trim(?)) "
                "AND COALESCE(model_family, '') = COALESCE(?, '') LIMIT 1",
                (candidate, model_family),
            ).fetchone()
        return row is not None

    if not exists(base_name):
        return base_name

    qualifiers: list[str] = []
    if bpm and bpm > 0:
        qualifiers.append(f"{bpm} BPM")
    if music_key:
        ks = f"{music_key} {scale}".strip() if scale else music_key
        qualifiers.append(ks)
    if instrumental:
        qualifiers.append("Instrumental")
    elif vocal and vocal.lower() not in ("unknown", ""):
        qualifiers.append(vocal.capitalize())

    for q in qualifiers:
        cand = f"{base_name} · {q}"
        if not exists(cand):
            return cand

    if len(qualifiers) >= 2:
        cand = f"{base_name} · {qualifiers[0]} {qualifiers[1]}"
        if not exists(cand):
            return cand

    return base_name


def _link_keywords(
    con: sqlite3.Connection,
    prompt_id: int,
    moods: list[str],
    instruments: list[str],
    tags: list[str],
) -> None:
    pairs: list[tuple[str, str]] = (
        [(m, "mood") for m in moods]
        + [(i, "instrument") for i in instruments]
        + [(t, "tag") for t in tags]
    )
    seen: set[str] = set()
    for raw_term, kind in pairs:
        term = raw_term.strip().lower()
        if not term or term in seen:
            continue
        seen.add(term)
        con.execute("INSERT OR IGNORE INTO keywords (term, kind, uses) VALUES (?, ?, 0)", (term, kind))
        row = con.execute("SELECT id FROM keywords WHERE term = ?", (term,)).fetchone()
        if row:
            kw_id = int(row[0])
            inserted = con.execute(
                "INSERT OR IGNORE INTO prompt_keywords (prompt_id, keyword_id) VALUES (?, ?)",
                (prompt_id, kw_id),
            ).rowcount
            if inserted:
                con.execute("UPDATE keywords SET uses = uses + 1 WHERE id = ?", (kw_id,))


def _unique_slug(con: sqlite3.Connection, base: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", base.lower()).strip("_") or "template"
    candidate = slug
    suffix = 2
    while con.execute("SELECT 1 FROM prompts WHERE slug = ?", (candidate,)).fetchone():
        candidate = f"{slug}_{suffix}"
        suffix += 1
    return candidate


def _insert_curated_template(con: sqlite3.Connection, tpl: dict[str, Any], created_at: float) -> int:
    slug = tpl["slug"]
    lyric_struct = default_lyric_structure_for(tpl)
    cols = {row[1] for row in con.execute("PRAGMA table_info(prompts)").fetchall()}
    has_lyric_struct = "lyric_structure" in cols

    existing = con.execute("SELECT id FROM prompts WHERE slug = ?", (slug,)).fetchone()
    if existing:
        pid = int(existing[0])
        if has_lyric_struct and lyric_struct:
            con.execute(
                "UPDATE prompts SET lyric_structure = ? WHERE id = ? AND trim(COALESCE(lyric_structure, '')) = ''",
                (lyric_struct, pid),
            )
        return pid

    model_params_json = json.dumps(tpl["model_params"], separators=(",", ":"), sort_keys=True) if tpl.get("model_params") else None
    if has_lyric_struct:
        cur = con.execute(
            """INSERT INTO prompts (
                   slug, title, genre, subgenre, source, format, bpm, music_key, scale, vocal, pro_tip,
                   is_user, is_favorite, created_at, updated_at, time_signature, vocal_register,
                   mood_arc, core_palette, language, model_family, model_id, generation_id,
                   duration, model_params, instrumental, lyric_structure
               ) VALUES (?, ?, ?, ?, 'Curated', ?, ?, ?, ?, ?, ?, 0, 0, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?, ?, ?)""",
            (
                slug,
                tpl["title"],
                tpl.get("genre", ""),
                tpl.get("subgenre", ""),
                tpl.get("format", "universal"),
                tpl.get("bpm"),
                tpl.get("music_key"),
                tpl.get("scale"),
                tpl.get("vocal", "unknown"),
                tpl.get("pro_tip", ""),
                created_at,
                created_at,
                tpl.get("time_signature", "4/4"),
                tpl.get("vocal_register"),
                tpl.get("mood_arc"),
                tpl.get("core_palette"),
                tpl.get("language", "english"),
                tpl.get("model_family"),
                tpl.get("duration"),
                model_params_json,
                1 if tpl.get("instrumental") else 0,
                lyric_struct,
            ),
        )
    else:
        cur = con.execute(
            """INSERT INTO prompts (
                   slug, title, genre, subgenre, source, format, bpm, music_key, scale, vocal, pro_tip,
                   is_user, is_favorite, created_at, updated_at, time_signature, vocal_register,
                   mood_arc, core_palette, language, model_family, model_id, generation_id,
                   duration, model_params, instrumental
               ) VALUES (?, ?, ?, ?, 'Curated', ?, ?, ?, ?, ?, ?, 0, 0, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?, ?)""",
            (
                slug,
                tpl["title"],
                tpl.get("genre", ""),
                tpl.get("subgenre", ""),
                tpl.get("format", "universal"),
                tpl.get("bpm"),
                tpl.get("music_key"),
                tpl.get("scale"),
                tpl.get("vocal", "unknown"),
                tpl.get("pro_tip", ""),
                created_at,
                created_at,
                tpl.get("time_signature", "4/4"),
                tpl.get("vocal_register"),
                tpl.get("mood_arc"),
                tpl.get("core_palette"),
                tpl.get("language", "english"),
                tpl.get("model_family"),
                tpl.get("duration"),
                model_params_json,
                1 if tpl.get("instrumental") else 0,
            ),
        )
    pid = int(cur.lastrowid)
    con.execute(
        "INSERT INTO prompt_segments (prompt_id, section, field, ordinal, content, enabled) VALUES (?, 'raw', 'flat', 0, ?, 1)",
        (pid, tpl.get("caption", "")),
    )
    _link_keywords(
        con,
        pid,
        list(tpl.get("moods") or []),
        list(tpl.get("instruments") or []),
        list(tpl.get("tags") or []),
    )
    return pid


# ---------------------------------------------------------------------------
# Auto-save a generated song's prompt, lyric segments & metadata as a template
# ---------------------------------------------------------------------------

def save_generation_template(
    con: sqlite3.Connection,
    *,
    generation_id: int | None,
    title: str | None = None,
    caption: str,
    lyrics: str = "",
    model_id: str | None,
    model_family: str | None = None,
    genre: str = "",
    subgenre: str = "",
    bpm: int | float | None = None,
    music_key: str | None = None,
    scale: str | None = None,
    time_signature: str | None = None,
    vocal: str | None = None,
    vocal_register: str | None = None,
    language: str | None = None,
    instrumental: bool = False,
    duration: float | None = None,
    model_params: dict[str, Any] | None = None,
    moods: list[str] | None = None,
    instruments: list[str] | None = None,
    tags: list[str] | None = None,
    created_at: float | None = None,
) -> int | None:
    """Save a generated song's vibe, style, prompt, lyric segments, model and parameters
    as a reusable template.

    The template name is derived from the genre / music type / mood (never the song's title).
    If a ``Generated`` template already exists with the exact same caption, lyric segments,
    and model family, updates its timestamp and metadata in place so batch takes don't clutter.
    """
    clean_caption = (caption or "").strip()
    if not clean_caption:
        return None

    # Guard against older databases that haven't run v19 yet.
    cols = {row[1] for row in con.execute("PRAGMA table_info(prompts)").fetchall()}
    if "model_family" not in cols:
        return None
    has_lyric_struct = "lyric_structure" in cols

    family = (model_family or "").strip() or infer_model_family(model_id)
    now = float(created_at) if created_at is not None else time.time()

    extracted = _extract_caption_metadata(clean_caption)
    known = catalog_spellings(con)
    resolved_genre = (genre or "").strip()
    resolved_subgenre = (subgenre or "").strip()
    if not _is_valid_genre_value(resolved_genre):
        resolved_genre = ""
    if not _is_valid_genre_value(resolved_subgenre):
        resolved_subgenre = ""
    if not resolved_genre:
        g_cap, sub_cap = _infer_genre_from_text(clean_caption, known)
        resolved_genre = g_cap
        if not resolved_subgenre:
            resolved_subgenre = sub_cap

    resolved_bpm: int | None = None
    if bpm is not None and float(bpm) > 0:
        resolved_bpm = int(round(float(bpm)))
    elif extracted.get("bpm"):
        resolved_bpm = int(extracted["bpm"])

    resolved_key = _normalize_key_note(music_key) or extracted.get("music_key")
    resolved_scale = _normalize_scale(scale) or extracted.get("scale")
    resolved_ts = _normalize_time_signature(time_signature or extracted.get("time_signature"))

    is_inst = bool(instrumental) or bool(extracted.get("instrumental")) or (vocal or "").strip().lower() == "instrumental"
    resolved_vocal = "instrumental" if is_inst else ((vocal or "").strip().lower() or extracted.get("vocal") or "unknown")
    resolved_reg = "none" if is_inst else (vocal_register or extracted.get("vocal_register"))
    resolved_lang = "instrumental" if is_inst else ((language or "").strip().lower() or extracted.get("language") or "english")
    resolved_duration = round(float(duration), 1) if duration is not None and float(duration) > 0 else None

    clean_params = {k: v for k, v in (model_params or {}).items() if v is not None and v != ""}
    params_json = json.dumps(clean_params, separators=(",", ":"), sort_keys=True) if clean_params else None
    fmt = _prompt_format_for(family, clean_caption)
    lyric_struct = extract_lyric_segments(lyrics, instrumental=is_inst)

    all_moods = list(moods or []) + [m for m in extracted.get("moods", []) if m not in (moods or [])]
    all_insts = list(instruments or []) + [i for i in extracted.get("instruments", []) if i not in (instruments or [])]
    all_tags = list(tags or [])
    if resolved_genre:
        all_tags.append(resolved_genre.lower())
    if resolved_subgenre:
        all_tags.append(resolved_subgenre.lower())
    if family:
        all_tags.append(family.lower())

    base_style_name = derive_style_name(
        genre=resolved_genre,
        subgenre=resolved_subgenre,
        moods=all_moods,
        instruments=all_insts,
        vocal=resolved_vocal,
        instrumental=is_inst,
        bpm=resolved_bpm,
        caption=clean_caption,
    )

    song_ref = (title or "").strip()
    provenance_note = f"Captured from song: {song_ref}" if song_ref and song_ref.lower() != "untitled" else ""

    # Deduplicate identical generated templates (same model_family + caption + lyric_structure)
    if has_lyric_struct:
        existing = con.execute(
            """SELECT p.id
               FROM prompts p
               JOIN prompt_segments ps ON ps.prompt_id = p.id AND ps.section = 'raw' AND ps.field = 'flat'
               WHERE p.source = 'Generated'
                 AND COALESCE(p.model_family, '') = COALESCE(?, '')
                 AND trim(ps.content) = ?
                 AND trim(COALESCE(p.lyric_structure, '')) = ?
               ORDER BY p.updated_at DESC
               LIMIT 1""",
            (family, clean_caption, lyric_struct),
        ).fetchone()
    else:
        existing = con.execute(
            """SELECT p.id
               FROM prompts p
               JOIN prompt_segments ps ON ps.prompt_id = p.id AND ps.section = 'raw' AND ps.field = 'flat'
               WHERE p.source = 'Generated'
                 AND COALESCE(p.model_family, '') = COALESCE(?, '')
                 AND trim(ps.content) = ?
               ORDER BY p.updated_at DESC
               LIMIT 1""",
            (family, clean_caption),
        ).fetchone()

    if existing:
        pid = int(existing[0])
        con.execute(
            """UPDATE prompts
               SET genre = COALESCE(NULLIF(?, ''), genre),
                   subgenre = COALESCE(NULLIF(?, ''), subgenre),
                   bpm = COALESCE(?, bpm),
                   music_key = COALESCE(?, music_key),
                   scale = COALESCE(?, scale),
                   vocal = CASE WHEN ? != 'unknown' THEN ? ELSE vocal END,
                   time_signature = COALESCE(NULLIF(?, ''), time_signature),
                   vocal_register = COALESCE(?, vocal_register),
                   language = COALESCE(NULLIF(?, ''), language),
                   model_id = COALESCE(?, model_id),
                   generation_id = COALESCE(?, generation_id),
                   duration = COALESCE(?, duration),
                   model_params = COALESCE(?, model_params),
                   instrumental = ?,
                   created_at = MAX(created_at, ?),
                   updated_at = MAX(updated_at, ?)
               WHERE id = ?""",
            (
                resolved_genre, resolved_subgenre, resolved_bpm, resolved_key, resolved_scale,
                resolved_vocal, resolved_vocal, resolved_ts, resolved_reg, resolved_lang,
                model_id, generation_id, resolved_duration, params_json,
                1 if is_inst else 0, now, now, pid,
            ),
        )
        if has_lyric_struct and lyric_struct:
            con.execute("UPDATE prompts SET lyric_structure = ? WHERE id = ?", (lyric_struct, pid))
        _link_keywords(con, pid, all_moods, all_insts, all_tags)
        return pid

    resolved_name = _disambiguate_style_name(
        con,
        base_style_name,
        model_family=family,
        bpm=resolved_bpm,
        music_key=resolved_key,
        scale=resolved_scale,
        vocal=resolved_vocal,
        instrumental=is_inst,
    )
    slug = _unique_slug(con, f"gen_{resolved_name}_{int(now)}")
    if has_lyric_struct:
        cur = con.execute(
            """INSERT INTO prompts (
                   slug, title, genre, subgenre, source, format, bpm, music_key, scale, vocal, pro_tip,
                   is_user, is_favorite, created_at, updated_at, time_signature, vocal_register,
                   mood_arc, core_palette, language, model_family, model_id, generation_id,
                   duration, model_params, instrumental, lyric_structure
               ) VALUES (?, ?, ?, ?, 'Generated', ?, ?, ?, ?, ?, ?, 1, 0, ?, ?, ?, ?, NULL, NULL, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                slug, resolved_name, resolved_genre, resolved_subgenre, fmt,
                resolved_bpm, resolved_key, resolved_scale, resolved_vocal, provenance_note,
                now, now, resolved_ts, resolved_reg, resolved_lang,
                family, model_id, generation_id, resolved_duration, params_json,
                1 if is_inst else 0, lyric_struct,
            ),
        )
    else:
        cur = con.execute(
            """INSERT INTO prompts (
                   slug, title, genre, subgenre, source, format, bpm, music_key, scale, vocal, pro_tip,
                   is_user, is_favorite, created_at, updated_at, time_signature, vocal_register,
                   mood_arc, core_palette, language, model_family, model_id, generation_id,
                   duration, model_params, instrumental
               ) VALUES (?, ?, ?, ?, 'Generated', ?, ?, ?, ?, ?, ?, 1, 0, ?, ?, ?, ?, NULL, NULL, ?, ?, ?, ?, ?, ?, ?)""",
            (
                slug, resolved_name, resolved_genre, resolved_subgenre, fmt,
                resolved_bpm, resolved_key, resolved_scale, resolved_vocal, provenance_note,
                now, now, resolved_ts, resolved_reg, resolved_lang,
                family, model_id, generation_id, resolved_duration, params_json,
                1 if is_inst else 0,
            ),
        )
    pid = int(cur.lastrowid)
    con.execute(
        "INSERT INTO prompt_segments (prompt_id, section, field, ordinal, content, enabled) VALUES (?, 'raw', 'flat', 0, ?, 1)",
        (pid, clean_caption),
    )
    _link_keywords(con, pid, all_moods, all_insts, all_tags)
    return pid


# ---------------------------------------------------------------------------
# Schema v18 -> v19 migration: clean junk presets, add model-aware columns,
# seed curated library, and backfill past generations.
# ---------------------------------------------------------------------------

def _add_column_if_missing(con: sqlite3.Connection, table: str, name: str, definition: str) -> None:
    cols = {row[1] for row in con.execute(f"PRAGMA table_info({table})").fetchall()}
    if name not in cols:
        con.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")


def migrate_prompts_v19(con: sqlite3.Connection) -> dict[str, int]:
    """Upgrade the prompts library to v19 (model-aware, curated, auto-captured)."""
    _add_column_if_missing(con, "prompts", "model_family", "TEXT DEFAULT NULL")
    _add_column_if_missing(con, "prompts", "model_id", "TEXT DEFAULT NULL")
    _add_column_if_missing(con, "prompts", "generation_id", "INTEGER DEFAULT NULL REFERENCES generations(id) ON DELETE SET NULL")
    _add_column_if_missing(con, "prompts", "duration", "REAL DEFAULT NULL")
    _add_column_if_missing(con, "prompts", "model_params", "TEXT DEFAULT NULL")
    _add_column_if_missing(con, "prompts", "instrumental", "INTEGER NOT NULL DEFAULT 0")

    con.execute("CREATE INDEX IF NOT EXISTS idx_prompts_created_at ON prompts(created_at DESC)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_prompts_model_family ON prompts(model_family)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_prompts_generation_id ON prompts(generation_id)")

    # Backfill instrumental flag on any kept user/favorite prompts
    con.execute(
        "UPDATE prompts SET instrumental = 1 WHERE lower(COALESCE(vocal, '')) = 'instrumental' AND instrumental = 0"
    )

    # Remove the thousands of mass-generated junk factory presets while keeping
    # ALL user-created presets (is_user = 1) and ALL favorited presets (is_favorite = 1).
    removed_ids = [
        int(r[0]) for r in con.execute(
            "SELECT id FROM prompts WHERE COALESCE(is_user, 0) = 0 AND COALESCE(is_favorite, 0) = 0 AND generation_id IS NULL"
        ).fetchall()
    ]
    if removed_ids:
        con.execute(
            "DELETE FROM prompts WHERE COALESCE(is_user, 0) = 0 AND COALESCE(is_favorite, 0) = 0 AND generation_id IS NULL"
        )

    # Seed the curated high-craft starter library as built-in (created_at = 0)
    # so user-created and auto-saved generated templates always appear newest first.
    seeded = 0
    for tpl in CURATED_TEMPLATES:
        _insert_curated_template(con, tpl, created_at=0.0)
        seeded += 1

    # Backfill templates from existing generations so users immediately get their
    # real song prompts & metadata in the library with exact creation dates.
    backfilled = 0
    gen_cols = {row[1] for row in con.execute("PRAGMA table_info(generations)").fetchall()}
    has_title = "title" in gen_cols
    has_analysis = "analysis" in gen_cols
    has_audio_dur = "audio_duration" in gen_cols
    title_col = "g.title" if has_title else "NULL"
    analysis_col = "g.analysis" if has_analysis else "NULL"
    audio_dur_col = "g.audio_duration" if has_audio_dur else "NULL"

    gen_rows = con.execute(
        f"""SELECT g.id, g.model_id, g.caption, g.lyrics, g.duration, g.steps, g.guidance,
                   g.created_at, {title_col} AS title, {analysis_col} AS analysis,
                   {audio_dur_col} AS audio_duration, j.params AS job_params
            FROM generations g
            LEFT JOIN jobs j ON j.id = g.job_id
            WHERE trim(COALESCE(g.caption, '')) != ''
            ORDER BY g.created_at ASC"""
    ).fetchall()

    for row in gen_rows:
        job_params: dict[str, Any] = {}
        try:
            if row["job_params"]:
                parsed = json.loads(row["job_params"])
                if isinstance(parsed, dict):
                    job_params = parsed
        except (TypeError, ValueError):
            pass

        analysis: dict[str, Any] = {}
        try:
            if row["analysis"]:
                parsed = json.loads(row["analysis"])
                if isinstance(parsed, dict):
                    analysis = parsed
        except (TypeError, ValueError):
            pass

        options = job_params.get("options") if isinstance(job_params.get("options"), dict) else {}
        lyrics_text = (row["lyrics"] or "").strip()
        is_inst = lyrics_text.lower() in ("", "[instrumental]")

        # Extract BPM / Key / Scale from analysis or target/dsp nested groups
        dsp = analysis.get("dsp") if isinstance(analysis.get("dsp"), dict) else {}
        target = analysis.get("target") if isinstance(analysis.get("target"), dict) else {}
        bpm_val = analysis.get("bpm") or target.get("target_bpm") or options.get("bpm")
        key_val = analysis.get("key") or dsp.get("key")
        scale_val = analysis.get("scale") or dsp.get("scale")
        if not key_val and isinstance(options.get("keyscale"), str) and options["keyscale"] != "auto":
            parts = options["keyscale"].split()
            if parts:
                key_val = parts[0]
            if len(parts) > 1:
                scale_val = parts[1]

        model_params_dict: dict[str, Any] = {}
        if row["steps"] is not None:
            model_params_dict["steps"] = row["steps"]
        if row["guidance"] is not None:
            model_params_dict["guidance"] = row["guidance"]
        if job_params.get("cot"):
            model_params_dict["cot"] = job_params["cot"]
        for opt_key, opt_val in options.items():
            if opt_val is not None and opt_val != "" and opt_val != "auto":
                model_params_dict[opt_key] = opt_val

        saved_id = save_generation_template(
            con,
            generation_id=int(row["id"]),
            title=row["title"] or job_params.get("title") or job_params.get("songwriter_title"),
            caption=row["caption"],
            lyrics=row["lyrics"] or "",
            model_id=row["model_id"],
            genre=str(job_params.get("genre") or target.get("genre") or ""),
            subgenre=str(job_params.get("subgenre") or target.get("subgenre") or ""),
            bpm=bpm_val,
            music_key=str(key_val) if key_val else None,
            scale=str(scale_val) if scale_val else None,
            time_signature=options.get("timesignature"),
            instrumental=is_inst,
            duration=row["audio_duration"] or row["duration"],
            model_params=model_params_dict,
            created_at=row["created_at"],
        )
        if saved_id:
            backfilled += 1

    # Prune orphaned keywords from deleted junk presets and recalculate accurate counts
    con.execute("DELETE FROM prompt_keywords WHERE prompt_id NOT IN (SELECT id FROM prompts)")
    con.execute("DELETE FROM prompt_segments WHERE prompt_id NOT IN (SELECT id FROM prompts)")
    con.execute("DELETE FROM keywords WHERE id NOT IN (SELECT DISTINCT keyword_id FROM prompt_keywords)")
    con.execute(
        """UPDATE keywords
           SET uses = (SELECT COUNT(*) FROM prompt_keywords pk WHERE pk.keyword_id = keywords.id)"""
    )

    return {"removed": len(removed_ids), "seeded": seeded, "backfilled": backfilled}


def migrate_prompts_v21(con: sqlite3.Connection) -> dict[str, int]:
    """Schema v20 -> v21:
    1. Add `lyric_structure` column on `prompts` to store reusable lyric segment blueprints.
    2. Populate `lyric_structure` on all Curated templates.
    3. Rename previously auto-saved `Generated` templates from song titles to clean
       music-style / genre / vibe names and backfill their `lyric_structure` from
       linked `generations.lyrics`.
    """
    _add_column_if_missing(con, "prompts", "lyric_structure", "TEXT NOT NULL DEFAULT ''")

    # 1. Populate curated lyric segment structures
    curated_updated = 0
    for tpl in CURATED_TEMPLATES:
        struct = default_lyric_structure_for(tpl)
        if struct:
            rc = con.execute(
                "UPDATE prompts SET lyric_structure = ? WHERE slug = ? AND trim(COALESCE(lyric_structure, '')) = ''",
                (struct, tpl["slug"]),
            ).rowcount
            if rc:
                curated_updated += 1

    # 2. Rename & enrich existing auto-saved Generated templates
    gen_rows = con.execute(
        """SELECT p.id, p.title, p.genre, p.subgenre, p.bpm, p.music_key, p.scale,
                  p.vocal, p.pro_tip, p.model_family, p.instrumental, p.generation_id,
                  COALESCE(p.is_favorite, 0) AS is_favorite,
                  COALESCE(ps.content, '') AS caption,
                  COALESCE(g.lyrics, '') AS gen_lyrics
           FROM prompts p
           LEFT JOIN prompt_segments ps ON ps.prompt_id = p.id AND ps.section = 'raw' AND ps.field = 'flat'
           LEFT JOIN generations g ON g.id = p.generation_id
           WHERE p.source = 'Generated'
           ORDER BY p.created_at DESC, p.id DESC"""
    ).fetchall()

    known = catalog_spellings(con)
    renamed = 0
    deduped = 0
    seen_signatures: dict[tuple[str, str, str], int] = {}

    for row in gen_rows:
        pid = int(row["id"])
        caption = (row["caption"] or "").strip()
        is_inst = bool(row["instrumental"]) or (row["vocal"] or "").lower() == "instrumental"
        lyric_struct = extract_lyric_segments(row["gen_lyrics"], instrumental=is_inst)

        # Deduplicate identical generated styles that previously differed only by song title
        sig = ((row["model_family"] or "").strip(), caption, lyric_struct)
        if caption and sig in seen_signatures:
            keeper_id = seen_signatures[sig]
            if row["is_favorite"]:
                con.execute("UPDATE prompts SET is_favorite = 1 WHERE id = ?", (keeper_id,))
            con.execute("DELETE FROM prompts WHERE id = ?", (pid,))
            deduped += 1
            continue
        if caption:
            seen_signatures[sig] = pid

        extracted = _extract_caption_metadata(caption)
        genre = (row["genre"] or "").strip()
        subgenre = (row["subgenre"] or "").strip()
        if not _is_valid_genre_value(genre):
            genre = ""
        if not _is_valid_genre_value(subgenre):
            subgenre = ""
        if not genre:
            g_cap, sub_cap = _infer_genre_from_text(caption, known)
            genre = g_cap
            if not subgenre:
                subgenre = sub_cap

        kw_rows = con.execute(
            """SELECT k.term, k.kind FROM prompt_keywords pk
               JOIN keywords k ON k.id = pk.keyword_id
               WHERE pk.prompt_id = ?""",
            (pid,),
        ).fetchall()
        moods = [r["term"] for r in kw_rows if r["kind"] == "mood"]
        for m in extracted.get("moods", []):
            if m not in moods:
                moods.append(m)
        insts = [r["term"] for r in kw_rows if r["kind"] == "instrument"]
        for i in extracted.get("instruments", []):
            if i not in insts:
                insts.append(i)

        base_name = derive_style_name(
            genre=genre,
            subgenre=subgenre,
            moods=moods,
            instruments=insts,
            vocal=row["vocal"] or "",
            instrumental=is_inst,
            bpm=row["bpm"],
            caption=caption,
        )
        new_name = _disambiguate_style_name(
            con,
            base_name,
            model_family=row["model_family"],
            bpm=row["bpm"],
            music_key=row["music_key"],
            scale=row["scale"],
            vocal=row["vocal"] or "",
            instrumental=is_inst,
            exclude_id=pid,
        )
        old_title = (row["title"] or "").strip()
        pro_tip = (row["pro_tip"] or "").strip()
        if not pro_tip and old_title and old_title.lower() != new_name.lower() and old_title.lower() != "untitled":
            pro_tip = f"Captured from song: {old_title}"

        con.execute(
            """UPDATE prompts
               SET title = ?, genre = ?, subgenre = ?, pro_tip = ?, lyric_structure = ?
               WHERE id = ?""",
            (new_name, genre, subgenre, pro_tip, lyric_struct, pid),
        )
        renamed += 1

    if deduped:
        con.execute("DELETE FROM prompt_keywords WHERE prompt_id NOT IN (SELECT id FROM prompts)")
        con.execute("DELETE FROM prompt_segments WHERE prompt_id NOT IN (SELECT id FROM prompts)")
        con.execute("DELETE FROM keywords WHERE id NOT IN (SELECT DISTINCT keyword_id FROM prompt_keywords)")
        con.execute(
            """UPDATE keywords
               SET uses = (SELECT COUNT(*) FROM prompt_keywords pk WHERE pk.keyword_id = keywords.id)"""
        )

    return {"curated_updated": curated_updated, "renamed": renamed, "deduped": deduped}
