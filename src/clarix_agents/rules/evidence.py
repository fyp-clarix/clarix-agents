"""Delivery evidence review (evidence-v2), 2026-12-14. A flag asks people to look; it never changes a mission,
commitment or request.

Two kinds of signal. From code: a photo whose exact bytes were already proof of another mission (strong); the
completion declared within 15 minutes of the portion being accepted; every photo under 20 KB; the same photo attached
twice (weak). From the model, which looks at the photos with the mission's item in mind (see graphs/background/
evidence.py): photos that clearly don't show the item, or that are a screenshot or stock image rather than a photo
taken at the delivery, at high confidence (strong); a lower-confidence or unsure reading (weak). Strong flags alone;
weak signals flag only two together. All reasons found are listed.

The model's reading is an exception, recorded in docs/decisions.md, to "the model never decides": here it may raise a
flag (never anything more), and the flag says an AI read the photos and can be wrong.
"""

from dataclasses import dataclass
from typing import Literal

RULE_VERSION = "evidence-v2"
FAST_MINUTES = 15
SMALL_PHOTO_BYTES = 20_000
SURE = 0.7  # the model's confidence from which its reading counts as strong

REUSED_PHOTO = "REUSED_PHOTO"
TOO_FAST = "TOO_FAST"
SMALL_PHOTOS = "SMALL_PHOTOS"
REPEATED_PHOTO = "REPEATED_PHOTO"
PHOTO_MISMATCH = "PHOTO_MISMATCH"
NOT_A_PHOTO = "NOT_A_PHOTO"
PHOTO_DOUBT = "PHOTO_DOUBT"
QUANTITY_MISMATCH = "QUANTITY_MISMATCH"

_STRONG = {REUSED_PHOTO, PHOTO_MISMATCH, NOT_A_PHOTO, QUANTITY_MISMATCH}

Answer = Literal["YES", "NO", "UNSURE"]


@dataclass(frozen=True)
class Photo:
    sha256: str
    byte_size: int


@dataclass(frozen=True)
class PhotoReading:
    """What the model saw in the photos, as its structured answer."""

    shows_item: Answer
    quantity_plausible: Answer
    not_a_real_photo: bool
    confidence: float
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class EvidenceFacts:
    completion_id: str
    minutes_to_declare: float  # from the portion's acceptance to the completion declaration
    photos: tuple[Photo, ...]
    used_elsewhere: frozenset[str]  # the hashes among ``photos`` also attached to another mission's completion
    reading: PhotoReading | None = None  # None: no model, or it couldn't look


def _reading_reasons(r: PhotoReading) -> list[str]:
    sure = r.confidence >= SURE
    found = []
    if r.shows_item == "NO" and sure:
        found.append(PHOTO_MISMATCH)
    if r.not_a_real_photo and sure:
        found.append(NOT_A_PHOTO)
    # Off while the demo runs on test photos whose quantities don't match their missions (2026-12-14, the user's
    # choice). To turn it on, uncomment these two lines (and the quantity line of the prompt in graphs/background/
    # evidence.py); the backend and frontend already know QUANTITY_MISMATCH.
    # if r.quantity_plausible == "NO" and sure:
    #     found.append(QUANTITY_MISMATCH)
    if not found and (r.shows_item != "YES" or r.not_a_real_photo):
        found.append(PHOTO_DOUBT)
    return found


def reasons(e: EvidenceFacts) -> list[str]:
    """The reason codes to look at this evidence, or [] when it should not be flagged."""
    found = []
    hashes = [p.sha256 for p in e.photos]
    if any(h in e.used_elsewhere for h in hashes):
        found.append(REUSED_PHOTO)
    if e.reading:
        found += _reading_reasons(e.reading)
    if e.minutes_to_declare < FAST_MINUTES:
        found.append(TOO_FAST)
    if e.photos and all(p.byte_size < SMALL_PHOTO_BYTES for p in e.photos):
        found.append(SMALL_PHOTOS)
    if len(set(hashes)) < len(hashes):
        found.append(REPEATED_PHOTO)
    return found if _STRONG & set(found) or len(found) >= 2 else []


def describe(code: str, e: EvidenceFacts) -> str:
    """One reason in words, for the flag's explanation."""
    if code == REUSED_PHOTO:
        n = sum(1 for p in e.photos if p.sha256 in e.used_elsewhere)
        return f"{n} of {len(e.photos)} proof photos were already used for another mission"
    if code == TOO_FAST:
        return f"declared complete {e.minutes_to_declare:.0f} minutes after the portion was accepted"
    if code == SMALL_PHOTOS:
        return f"every photo is under {SMALL_PHOTO_BYTES // 1000} KB"
    if code == REPEATED_PHOTO:
        return "the same photo is attached more than once"
    if code == PHOTO_MISMATCH:
        return "an AI reading of the photos says they don't show the item"
    if code == NOT_A_PHOTO:
        return "an AI reading says the photos look like a screenshot or stock image, not a photo of the delivery"
    if code == QUANTITY_MISMATCH:
        return "an AI reading says the photos can't show the quantity claimed"
    return "an AI reading of the photos wasn't sure they show the delivery"
