import json
from fractions import Fraction
from pathlib import Path

import pytest

from tempobeat.shared import load_chart, parse_chart
from tools.gen_chart import SourceError, check_rules, main, parse_source, to_chart_json

ROOT = Path(__file__).resolve().parent.parent
HEADER = """\
title: Test
audio: test.ogg
bpm: 120
beats_per_bar: 4
offset_ms: 1000
"""


def src(body: str, header: str = HEADER):
    return parse_source(header + body)


def beats(source):
    return [(n.beat, n.type) for n in source.notes]


def test_bar_cells_become_beats():
    s = src("| C . K . |\n| . C . . |\n")
    assert beats(s) == [(0, "clap"), (2, "knock"), (5, "clap")]


def test_repeat_and_jump():
    s = src("2x | C . . . |\n@bar 5\nC . . .\n")
    assert [b for b, _ in beats(s)] == [0, 4, 20]


def test_eighth_notes_and_negative_start_bar():
    s = src("| . . . . . . C . |\n| C . . . |\n", HEADER + "start_bar: -1\n")
    assert beats(s) == [(Fraction(-1), "clap"), (0, "clap")]


def test_json_round_trips_through_the_team_loader():
    s = src("| C . . . . . . C |\n")
    chart = parse_chart(to_chart_json(s))
    assert [n.beat for n in chart.notes] == [0.0, 3.5]
    assert chart.notes[0].time == pytest.approx(1.0)


@pytest.mark.parametrize(
    "body, message",
    [
        ("| C . K |\n", "倍數"),
        ("| C . X . |\n", "不認得"),
        ("@bar 3\n@bar 1\n", "往回跳"),
    ],
)
def test_malformed_source(body, message):
    with pytest.raises(SourceError, match=message):
        src(body)


def test_unknown_header_key():
    with pytest.raises(SourceError, match="未知的欄位"):
        parse_source("titel: x\n" + HEADER + "| C . . . |\n")


def test_valid_chart_has_no_problems():
    s = src("4x | C . C . |\n| C . K . |\n")
    assert check_rules(s) == []


def test_min_gap_rule():
    # 120 BPM: 1 beat = 0.5s is fine, half a beat = 0.25s is not
    assert check_rules(src("| C C . . |\n")) == []
    problems = check_rules(src("| C . . . . . . . |\n| . C . . . . . . |\n"))
    assert problems == []
    problems = check_rules(src("| C C . . . . . . |\n"))
    assert len(problems) == 1 and "0.25s" in problems[0]


def test_switch_needs_an_empty_beat():
    body = "4x | C . . . |\n| C K . . |\n"
    problems = check_rules(src(body))
    assert len(problems) == 1 and "切換" in problems[0]


def test_first_four_bars_clap_only():
    problems = check_rules(src("| C . K . |\n"))
    assert any("只能有拍手" in p for p in problems)
    # counted from the first note, not from bar 0
    assert check_rules(src("@bar 2\n4x | C . C . |\n| K . . . |\n")) == []


def test_header_can_relax_spacing_rules():
    body = "4x | C . . . |\n| C K C K C K C K |\n"
    assert len(check_rules(src(body))) > 0
    relaxed = HEADER + "min_gap_s: 0\nswitch_gap_beats: 0\n"
    assert check_rules(src(body, relaxed)) == []
    assert "min_gap_s" not in to_chart_json(src(body, relaxed))


def test_header_can_turn_off_clap_only_intro():
    assert check_rules(src("| K . . . |\n", HEADER + "clap_only_bars: 0\n")) == []


def test_note_after_audio_end():
    problems = check_rules(src("4x | C . . . |\n"), audio_length_s=5.0)
    assert len(problems) == 1 and "結束" in problems[0]


@pytest.mark.parametrize("source", sorted((ROOT / "charts" / "src").glob("*.txt")), ids=lambda p: p.name)
def test_committed_charts_are_up_to_date_and_valid(source, tmp_path):
    out = tmp_path / "out.json"
    assert main([str(source), "-o", str(out)]) == 0
    committed = ROOT / "charts" / f"{source.stem}.json"
    assert json.loads(out.read_text(encoding="utf-8")) == json.loads(committed.read_text(encoding="utf-8")), (
        f"{committed.name} 跟原稿不一致，請重新執行 python tools/gen_chart.py {source.relative_to(ROOT)}"
    )
    load_chart(committed)
