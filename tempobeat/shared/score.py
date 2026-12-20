"""Score reports sent from the game laptop to the leaderboard server on the Pi.

TEAM CONTRACT: do not change this module without agreement from the whole
team (see AGENTS.md). Changes must also update docs/DESIGN.md and the tests.

The server (server/api.py) runs in its own container and cannot import this
module, so it repeats the same limits. tests/test_server_api.py checks that
both sides agree.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

_USERNAME = re.compile(r"[A-Za-z0-9_]{1,16}")
_SONG = re.compile(r"[^\x00-\x1f\x7f]{1,64}")


def is_valid_username(name: str) -> bool:
    """The account name rule, for registration and for score reports."""
    return _USERNAME.fullmatch(name) is not None


@dataclass(frozen=True)
class ScoreReport:
    """One finished song, as posted to /api/scores.

    Never add a password or password hash here.

    id         UUID created by the game. A resend keeps the same id, which is
               how the server recognises duplicates.
    username   Account name, see is_valid_username().
    song       Chart.title, 1-64 characters.
    hit_rate   Share of notes judged PERFECT or GOOD, in [0, 1].
    played_at  When the song was finished. Must have a time zone.
    """

    id: UUID
    username: str
    song: str
    score: int
    hit_rate: float
    stars: int
    max_combo: int
    played_at: datetime

    def __post_init__(self) -> None:
        if not isinstance(self.id, UUID):
            raise TypeError(f"id must be a UUID, got {self.id!r}")
        if not is_valid_username(self.username):
            raise ValueError(f"username must be 1-16 of A-Z a-z 0-9 _, got {self.username!r}")
        if not _SONG.fullmatch(self.song):
            raise ValueError(f"song must be 1-64 printable characters, got {self.song!r}")
        for name, limit in (("score", 10_000_000), ("stars", 3), ("max_combo", 100_000)):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int):
                raise TypeError(f"{name} must be an int, got {value!r}")
            if not 0 <= value <= limit:
                raise ValueError(f"{name} must be in [0, {limit}], got {value}")
        if not 0.0 <= self.hit_rate <= 1.0:
            raise ValueError(f"hit_rate must be in [0, 1], got {self.hit_rate!r}")
        if self.played_at.utcoffset() is None:
            raise ValueError("played_at must have a time zone")

    def to_payload(self) -> dict[str, Any]:
        """The JSON body of POST /api/scores."""
        return asdict(self) | {"id": str(self.id), "played_at": self.played_at.isoformat()}
