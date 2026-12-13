"""Hit events sent from the audio process to the game process.

TEAM CONTRACT: do not change this module without agreement from the whole
team (see AGENTS.md). Changes must also update docs/DESIGN.md and the tests.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class SoundLabel(str, Enum):
    """What the classifier decided a detected onset was."""

    CLAP = "clap"
    KNOCK = "knock"
    REJECT = "reject"  # not a playable sound: speech, music bleed, bumps...


# Labels that can appear as notes in a chart. REJECT never can.
NOTE_LABELS: frozenset[SoundLabel] = frozenset({SoundLabel.CLAP, SoundLabel.KNOCK})


@dataclass(frozen=True)
class HitEvent:
    """One detected, classified hit, as put on the multiprocessing queue.

    t      time.monotonic() seconds at which the hit physically happened:
           the onset's sample position recovered from the audio callback's
           timing info. Never the moment classification finished.
    label  The classifier's decision. REJECT events are still sent, because
           the detection indicator shows them, but judgment ignores them.
    conf   Classifier confidence, in [0, 1].
    """

    t: float
    label: SoundLabel
    conf: float

    def __post_init__(self) -> None:
        if not isinstance(self.label, SoundLabel):
            raise TypeError(f"label must be a SoundLabel, got {self.label!r}")
        if not 0.0 <= self.conf <= 1.0:
            raise ValueError(f"conf must be in [0, 1], got {self.conf!r}")
