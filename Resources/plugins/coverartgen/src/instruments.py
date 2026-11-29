"""Finds musical instruments in a drawn cover with macOS Vision image classification."""
from __future__ import annotations

# Vision classifier identifiers for things a song cover should not show.
LABELS = frozenset({
    "musical_instrument", "piano", "guitar", "string_instrument", "drum", "bongo_drum",
    "accordion", "organ_instrument", "violin", "cello", "ukulele", "saxophone", "trumpet",
    "flute", "harp", "brass_music",
})


def find_instruments(jpeg: bytes, max_confidence: float) -> list[str]:
    """Instrument labels Vision gives a confidence above `max_confidence`, strongest first."""
    import Vision
    from Foundation import NSData

    handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(
        NSData.dataWithBytes_length_(jpeg, len(jpeg)), None)
    request = Vision.VNClassifyImageRequest.alloc().init()
    ok, error = handler.performRequests_error_([request], None)
    if not ok:
        raise RuntimeError(f"Image classification failed: {error}")
    hits = [(o.confidence(), str(o.identifier())) for o in request.results() or []
            if str(o.identifier()) in LABELS and o.confidence() > max_confidence]
    return [label for _, label in sorted(hits, reverse=True)]
