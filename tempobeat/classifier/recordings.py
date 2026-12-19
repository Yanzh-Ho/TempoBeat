"""Naming convention for raw training recordings (DESIGN §4.2).

Every raw recording is one take of one kind of sound, stored as

    data/raw/{person}_{label}_{session}.wav

plus a sidecar ``{stem}.json`` with recording metadata. The label of the
whole file becomes the label of every hit segmented out of it, and the
person code drives leave-one-person-out validation, so record.py,
segment.py and train.py must all agree on this format: use this module,
never split file names by hand.

    person   lowercase letters and digits, starts with a letter (``p1``, ``amy``)
    label    ``clap`` / ``knock`` / ``reject``
    session  ``{kind}-{NN}`` or ``{NN}``; ``kind`` is lowercase letters and
             digits (``speech``, ``music``), required for reject so we can
             tell later which kind of false trigger the model confuses.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from tempobeat.shared import SoundLabel

RAW_DIR = Path("data") / "raw"

# Person code for recordings with no player in them (speaker-only music).
# Leave-one-person-out validation always keeps these in the training set.
TEAM_PERSON = "team"

# Suggested reject kinds (DESIGN §4.2). Others are allowed, these are the
# ones the recording guide asks everyone to cover.
REJECT_KINDS: tuple[str, ...] = ("speech", "laugh", "cough", "keyboard", "mouse", "bump", "music", "mixed")

_PERSON_RE = re.compile(r"[a-z][a-z0-9]*")
_KIND_RE = re.compile(r"[a-z][a-z0-9]*")
_SESSION_RE = re.compile(r"(?:(?P<kind>[a-z][a-z0-9]*)-)?(?P<num>[0-9]{2,})")


@dataclass(frozen=True)
class RecordingName:
    """The parts of a raw recording's file name."""

    person: str
    label: SoundLabel
    number: int
    kind: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.label, SoundLabel):
            raise TypeError(f"label must be a SoundLabel, got {self.label!r}")
        if not _PERSON_RE.fullmatch(self.person):
            raise ValueError(
                f"person code {self.person!r} must be lowercase letters/digits starting with a letter"
            )
        if self.kind is not None and not _KIND_RE.fullmatch(self.kind):
            raise ValueError(
                f"kind {self.kind!r} must be lowercase letters/digits starting with a letter"
            )
        if self.label is SoundLabel.REJECT and self.kind is None:
            raise ValueError("reject recordings need a kind, e.g. 'speech' or 'music'")
        if self.number < 1:
            raise ValueError(f"session number must be >= 1, got {self.number}")

    @property
    def session(self) -> str:
        num = f"{self.number:02d}"
        return num if self.kind is None else f"{self.kind}-{num}"

    @property
    def stem(self) -> str:
        return f"{self.person}_{self.label.value}_{self.session}"

    @property
    def filename(self) -> str:
        return f"{self.stem}.wav"

    @classmethod
    def parse(cls, name: str | Path) -> RecordingName:
        """Parse a file name or path (``.wav``/``.json`` suffix optional)."""
        stem = Path(name).name
        for suffix in (".wav", ".json"):
            if stem.endswith(suffix):
                stem = stem[: -len(suffix)]
                break
        parts = stem.split("_")
        if len(parts) != 3:
            raise ValueError(f"not a recording name (want person_label_session): {name!s}")
        person, label_text, session = parts
        try:
            label = SoundLabel(label_text)
        except ValueError:
            raise ValueError(f"unknown label {label_text!r} in {name!s}") from None
        m = _SESSION_RE.fullmatch(session)
        if m is None:
            raise ValueError(f"bad session {session!r} in {name!s} (want NN or kind-NN)")
        return cls(person=person, label=label, number=int(m["num"]), kind=m["kind"])


def next_recording_name(
    raw_dir: Path, person: str, label: SoundLabel, kind: str | None = None
) -> RecordingName:
    """The first unused session number for this person, label and kind."""
    used = set()
    if raw_dir.is_dir():
        for path in raw_dir.glob(f"{person}_{label.value}_*.wav"):
            try:
                existing = RecordingName.parse(path)
            except ValueError:
                continue
            if existing.person == person and existing.label is label and existing.kind == kind:
                used.add(existing.number)
    number = 1
    while number in used:
        number += 1
    return RecordingName(person=person, label=label, number=number, kind=kind)


def list_recordings(raw_dir: Path) -> list[tuple[Path, RecordingName]]:
    """All correctly named ``.wav`` files in ``raw_dir``, sorted by path.

    Files that do not follow the convention are skipped; callers that care
    can compare against a plain glob.
    """
    found = []
    if raw_dir.is_dir():
        for path in sorted(raw_dir.glob("*.wav")):
            try:
                found.append((path, RecordingName.parse(path)))
            except ValueError:
                continue
    return found
