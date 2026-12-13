"""Chart (譜面) files: load and validate them.

TEAM CONTRACT: do not change this module without agreement from the whole
team (see AGENTS.md). Changes must also update docs/DESIGN.md and the tests.

Game and UI code only use Chart and Note, whose note times are already in
seconds. The JSON layout can therefore grow later (for example tempo changes)
without touching any consumer. The JSON format is documented in
docs/DESIGN.md, section "譜面格式".
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .events import NOTE_LABELS, SoundLabel

SCHEMA_VERSION = 1

_REQUIRED_KEYS = {"schema_version", "title", "audio", "bpm", "beats_per_bar", "offset_ms", "notes"}
_OPTIONAL_KEYS = {"artist"}
_NOTE_KEYS = {"beat", "type"}


class ChartError(ValueError):
    """A chart file is malformed."""


@dataclass(frozen=True)
class Note:
    time: float  # seconds from the start of the audio file
    label: SoundLabel  # CLAP or KNOCK
    beat: float  # beats from the reference beat at offset_ms; negative = pickup


@dataclass(frozen=True)
class Chart:
    title: str
    artist: str | None
    audio: str  # file name under assets/music/ (audio is not in git)
    bpm: float
    beats_per_bar: int
    offset_ms: float  # audio time of beat 0, the first downbeat
    notes: tuple[Note, ...]  # sorted by time

    def beat_to_time(self, beat: float) -> float:
        """Seconds from the start of the audio file at the given beat."""
        return self.offset_ms / 1000.0 + beat * 60.0 / self.bpm


def load_chart(path: str | Path) -> Chart:
    with open(path, encoding="utf-8") as f:
        try:
            raw = json.load(f)
        except json.JSONDecodeError as e:
            raise ChartError(f"{path}: not valid JSON: {e}") from e
    return parse_chart(raw, source=str(path))


def parse_chart(raw: Any, source: str = "<chart>") -> Chart:
    def fail(msg: str) -> ChartError:
        return ChartError(f"{source}: {msg}")

    if not isinstance(raw, dict):
        raise fail("top level must be a JSON object")
    missing = _REQUIRED_KEYS - raw.keys()
    if missing:
        raise fail(f"missing keys: {sorted(missing)}")
    unknown = raw.keys() - _REQUIRED_KEYS - _OPTIONAL_KEYS
    if unknown:
        raise fail(f"unknown keys (typo?): {sorted(unknown)}")

    if raw["schema_version"] != SCHEMA_VERSION:
        raise fail(f"schema_version must be {SCHEMA_VERSION}, got {raw['schema_version']!r}")
    title = _nonempty_str(raw["title"], "title", fail)
    audio = _nonempty_str(raw["audio"], "audio", fail)
    artist = raw.get("artist")
    if artist is not None:
        artist = _nonempty_str(artist, "artist", fail)

    bpm = _number(raw["bpm"], "bpm", fail)
    if bpm <= 0:
        raise fail(f"bpm must be > 0, got {bpm}")
    beats_per_bar = raw["beats_per_bar"]
    if isinstance(beats_per_bar, bool) or not isinstance(beats_per_bar, int) or beats_per_bar < 1:
        raise fail(f"beats_per_bar must be an integer >= 1, got {beats_per_bar!r}")
    offset_ms = _number(raw["offset_ms"], "offset_ms", fail)

    raw_notes = raw["notes"]
    if not isinstance(raw_notes, list) or not raw_notes:
        raise fail("notes must be a non-empty list")

    chart = Chart(title, artist, audio, float(bpm), beats_per_bar, float(offset_ms), ())
    notes: list[Note] = []
    for i, n in enumerate(raw_notes):
        where = f"notes[{i}]"
        if not isinstance(n, dict) or n.keys() != _NOTE_KEYS:
            raise fail(f"{where} must be an object with exactly the keys {sorted(_NOTE_KEYS)}")
        beat = float(_number(n["beat"], f"{where}.beat", fail))
        try:
            label = SoundLabel(n["type"])
        except ValueError:
            label = None
        if label not in NOTE_LABELS:
            raise fail(f"{where}.type must be one of {sorted(l.value for l in NOTE_LABELS)}, got {n['type']!r}")
        time = chart.beat_to_time(beat)
        if time < 0:
            raise fail(f"{where} at beat {beat} falls before the start of the audio ({time:.3f}s)")
        notes.append(Note(time=time, label=label, beat=beat))

    notes.sort(key=lambda note: note.beat)
    for a, b in zip(notes, notes[1:]):
        if a.beat == b.beat:
            raise fail(f"two notes on the same beat {a.beat}: one hit cannot be both")

    return Chart(title, artist, audio, float(bpm), beats_per_bar, float(offset_ms), tuple(notes))


def _nonempty_str(value: Any, name: str, fail) -> str:
    if not isinstance(value, str) or not value.strip():
        raise fail(f"{name} must be a non-empty string, got {value!r}")
    return value


def _number(value: Any, name: str, fail) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise fail(f"{name} must be a number, got {value!r}")
    return value
