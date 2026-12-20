import copy
import json
import pickle
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

import pytest

from tempobeat.shared import ChartError, HitEvent, ScoreReport, SoundLabel, load_chart, parse_chart

FIXTURES = Path(__file__).parent / "fixtures"


# --- HitEvent ---------------------------------------------------------------


def test_hit_event_survives_pickling_for_the_multiprocessing_queue():
    event = HitEvent(t=12.345, label=SoundLabel.CLAP, conf=0.93)
    assert pickle.loads(pickle.dumps(event)) == event


def test_hit_event_rejects_plain_string_label():
    with pytest.raises(TypeError):
        HitEvent(t=1.0, label="clap", conf=0.5)


@pytest.mark.parametrize("conf", [-0.01, 1.01])
def test_hit_event_rejects_confidence_outside_unit_interval(conf):
    with pytest.raises(ValueError):
        HitEvent(t=1.0, label=SoundLabel.KNOCK, conf=conf)


# --- ScoreReport ------------------------------------------------------------


def _report(**changes) -> ScoreReport:
    fields = {
        "id": UUID("11111111-1111-4111-8111-111111111111"),
        "username": "dio",
        "song": "APT.",
        "score": 12000,
        "hit_rate": 0.95,
        "stars": 3,
        "max_combo": 40,
        "played_at": datetime(2026, 12, 20, 20, 0, tzinfo=timezone(timedelta(hours=8))),
    }
    return ScoreReport(**(fields | changes))


def test_score_report_payload_is_exactly_what_the_server_expects():
    payload = _report().to_payload()
    assert json.loads(json.dumps(payload)) == {
        "id": "11111111-1111-4111-8111-111111111111",
        "username": "dio",
        "song": "APT.",
        "score": 12000,
        "hit_rate": 0.95,
        "stars": 3,
        "max_combo": 40,
        "played_at": "2026-12-20T20:00:00+08:00",
    }


@pytest.mark.parametrize(
    "changes",
    [
        {"username": ""},
        {"username": "a" * 17},
        {"username": "中文"},
        {"username": "dio\n"},
        {"song": ""},
        {"song": "a" * 65},
        {"song": "a\nb"},
        {"score": -1},
        {"score": 10_000_001},
        {"hit_rate": 1.01},
        {"hit_rate": float("nan")},
        {"stars": 4},
        {"max_combo": -1},
        {"played_at": datetime(2026, 12, 20, 20, 0)},  # no time zone
    ],
)
def test_score_report_rejects_values_the_server_would_refuse(changes):
    with pytest.raises(ValueError):
        _report(**changes)


@pytest.mark.parametrize("changes", [{"id": "not-a-uuid"}, {"score": 1.5}, {"stars": True}])
def test_score_report_rejects_wrong_types(changes):
    with pytest.raises(TypeError):
        _report(**changes)


# --- Chart --------------------------------------------------------------------


def _raw():
    return json.loads((FIXTURES / "example_chart.json").read_text(encoding="utf-8"))


def test_example_chart_loads_sorted_with_times_in_seconds():
    chart = load_chart(FIXTURES / "example_chart.json")
    assert chart.beats_per_bar == 3
    # 120 BPM = 0.5 s per beat, beat 0 at 1.0 s. Beat -1 is a pickup.
    assert [n.beat for n in chart.notes] == [-1, 0, 1.5, 3, 4.5]
    assert [n.time for n in chart.notes] == pytest.approx([0.5, 1.0, 1.75, 2.5, 3.25])
    assert chart.notes[-1].label is SoundLabel.KNOCK


def test_reject_is_not_a_playable_note_type():
    raw = _raw()
    raw["notes"][0]["type"] = "reject"
    with pytest.raises(ChartError, match="type"):
        parse_chart(raw)


def test_two_notes_on_one_beat_are_rejected():
    raw = _raw()
    raw["notes"].append({"beat": 0, "type": "knock"})
    with pytest.raises(ChartError, match="same beat"):
        parse_chart(raw)


def test_note_before_audio_start_is_rejected():
    raw = _raw()
    raw["notes"].append({"beat": -3, "type": "clap"})  # 1.0 s - 1.5 s < 0
    with pytest.raises(ChartError, match="before the start"):
        parse_chart(raw)


def test_misspelled_key_is_reported_instead_of_ignored():
    raw = _raw()
    raw["offest_ms"] = raw.pop("offset_ms")
    with pytest.raises(ChartError, match="offest_ms|offset_ms"):
        parse_chart(raw)


@pytest.mark.parametrize(
    "key, value",
    [
        ("schema_version", 2),
        ("bpm", 0),
        ("bpm", True),
        ("beats_per_bar", 3.0),
        ("title", ""),
        ("notes", []),
    ],
)
def test_invalid_header_values_are_rejected(key, value):
    raw = copy.deepcopy(_raw())
    raw[key] = value
    with pytest.raises(ChartError):
        parse_chart(raw)
