"""Finds lettering in a drawn cover with macOS Vision text recognition."""
from __future__ import annotations


def find_text(jpeg: bytes, min_confidence: float = 0.5) -> list[str]:
    """Words recognised in the image at or above `min_confidence`; empty when it has none.
    Single characters are ignored: brush marks are often read as one letter."""
    import Vision
    from Foundation import NSData

    handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(
        NSData.dataWithBytes_length_(jpeg, len(jpeg)), None)
    request = Vision.VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    ok, error = handler.performRequests_error_([request], None)
    if not ok:
        raise RuntimeError(f"Text recognition failed: {error}")
    found = []
    for observation in request.results() or []:
        candidates = observation.topCandidates_(1)
        if not candidates or candidates[0].confidence() < min_confidence:
            continue
        text = str(candidates[0].string()).strip()
        if sum(ch.isalnum() for ch in text) >= 2:
            found.append(text)
    return found
