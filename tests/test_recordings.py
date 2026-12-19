from pathlib import Path

import pytest

from tempobeat.classifier.recordings import (
    RecordingName,
    list_recordings,
    next_recording_name,
)
from tempobeat.shared import SoundLabel


# --- RecordingName formatting & parsing -------------------------------------


@pytest.mark.parametrize(
    "rec, expected_session, expected_stem",
    [
        (
            RecordingName(person="p1", label=SoundLabel.CLAP, number=1),
            "01",
            "p1_clap_01",
        ),
        (
            RecordingName(person="amy", label=SoundLabel.REJECT, number=3, kind="speech"),
            "speech-03",
            "amy_reject_speech-03",
        ),
        (
            RecordingName(person="p2", label=SoundLabel.KNOCK, number=100),
            "100",
            "p2_knock_100",
        ),
        (
            RecordingName(person="p2", label=SoundLabel.REJECT, number=105, kind="music"),
            "music-105",
            "p2_reject_music-105",
        ),
    ],
)
def test_recording_name_formatting_and_round_trip(rec, expected_session, expected_stem):
    assert rec.session == expected_session
    assert rec.stem == expected_stem
    assert rec.filename == f"{expected_stem}.wav"
    assert RecordingName.parse(rec.stem) == rec
    assert RecordingName.parse(rec.filename) == rec


@pytest.mark.parametrize(
    "raw",
    [
        "p1_reject_speech-03",
        "p1_reject_speech-03.wav",
        "p1_reject_speech-03.json",
        "data/raw/p1_reject_speech-03.wav",
        Path("data/raw/p1_reject_speech-03.wav"),
        Path("data/raw/p1_reject_speech-03.json"),
    ],
)
def test_parse_accepts_names_paths_and_wav_or_json_suffixes(raw):
    expected = RecordingName(person="p1", label=SoundLabel.REJECT, number=3, kind="speech")
    assert RecordingName.parse(raw) == expected


@pytest.mark.parametrize(
    "bad_name",
    [
        "p1_clap",
        "p1_clap_01_extra.wav",
        "p1_snare_01.wav",
        "p1_CLAP_01.wav",
        "p1_clap_1.wav",
        "p1_clap_00.wav",
        "p1_clap_speech.wav",
        "p1_clap_-01.wav",
        "p1_clap_Speech-01.wav",
        "p1_clap_01.wav.part",
        "p1_reject_01.wav",
        "P1_clap_01.wav",
        "p_1_clap_01.wav",
        "1p_clap_01.wav",
    ],
)
def test_parse_rejects_invalid_recording_names(bad_name):
    with pytest.raises(ValueError):
        RecordingName.parse(bad_name)


# --- RecordingName constructor validation -----------------------------------


def test_constructor_rejects_reject_label_without_kind():
    with pytest.raises(ValueError, match="kind"):
        RecordingName(person="p1", label=SoundLabel.REJECT, number=1)


@pytest.mark.parametrize("number", [0, -1, -10])
def test_constructor_rejects_session_number_below_one(number):
    with pytest.raises(ValueError, match="number"):
        RecordingName(person="p1", label=SoundLabel.CLAP, number=number)


@pytest.mark.parametrize("label", ["clap", "knock", None, 1])
def test_constructor_rejects_non_sound_label(label):
    with pytest.raises(TypeError):
        RecordingName(person="p1", label=label, number=1)


@pytest.mark.parametrize("kind", ["", "Speech", "1speech", "bad_kind", "bad-kind"])
def test_constructor_rejects_bad_kind(kind):
    with pytest.raises(ValueError, match="kind"):
        RecordingName(person="p1", label=SoundLabel.REJECT, number=1, kind=kind)


@pytest.mark.parametrize("person", ["", "P1", "p_1", "1p", "p-1"])
def test_constructor_rejects_bad_person(person):
    with pytest.raises(ValueError, match="person"):
        RecordingName(person=person, label=SoundLabel.CLAP, number=1)


# --- next_recording_name ----------------------------------------------------


def test_next_recording_name_returns_01_when_dir_is_missing(tmp_path):
    missing = tmp_path / "does_not_exist"
    rec = next_recording_name(missing, "p1", SoundLabel.CLAP)
    assert rec == RecordingName(person="p1", label=SoundLabel.CLAP, number=1)
    assert rec.session == "01"


def test_next_recording_name_skips_used_numbers_and_fills_gaps(tmp_path):
    (tmp_path / "p1_clap_01.wav").touch()
    (tmp_path / "p1_clap_03.wav").touch()
    assert next_recording_name(tmp_path, "p1", SoundLabel.CLAP).number == 2

    (tmp_path / "p1_clap_02.wav").touch()
    assert next_recording_name(tmp_path, "p1", SoundLabel.CLAP).number == 4


def test_next_recording_name_numbers_each_kind_independently(tmp_path):
    (tmp_path / "p1_reject_speech-01.wav").touch()
    (tmp_path / "p1_reject_speech-02.wav").touch()
    (tmp_path / "p1_clap_01.wav").touch()

    assert next_recording_name(tmp_path, "p1", SoundLabel.REJECT, kind="speech").session == "speech-03"
    assert next_recording_name(tmp_path, "p1", SoundLabel.REJECT, kind="laugh").session == "laugh-01"
    assert next_recording_name(tmp_path, "p1", SoundLabel.CLAP, kind="soft").session == "soft-01"
    assert next_recording_name(tmp_path, "p1", SoundLabel.CLAP, kind=None).session == "02"


def test_next_recording_name_ignores_other_people_including_prefix_codes_and_bad_files(tmp_path):
    (tmp_path / "p10_clap_01.wav").touch()
    (tmp_path / "amy_clap_01.wav").touch()
    (tmp_path / "p1_knock_01.wav").touch()
    (tmp_path / "p1_clap_bad.wav").touch()
    (tmp_path / "p1_clap_01.wav.part").touch()
    (tmp_path / "notes.wav").touch()

    assert next_recording_name(tmp_path, "p1", SoundLabel.CLAP).session == "01"

    (tmp_path / "p1_clap_01.wav").touch()
    assert next_recording_name(tmp_path, "p10", SoundLabel.CLAP).session == "02"


# --- list_recordings --------------------------------------------------------


def test_list_recordings_returns_sorted_valid_wavs_and_skips_bad_and_part_files(tmp_path):
    (tmp_path / "p2_knock_02.wav").touch()
    (tmp_path / "p1_clap_01.wav").touch()
    (tmp_path / "p1_reject_speech-01.wav").touch()
    (tmp_path / "p1_clap_02.wav.part").touch()
    (tmp_path / "p1_clap_01.json").touch()
    (tmp_path / "badly_named.wav").touch()
    (tmp_path / "P9_clap_01.wav").touch()
    (tmp_path / "p1_reject_01.wav").touch()

    found = list_recordings(tmp_path)
    assert [path.name for path, _ in found] == [
        "p1_clap_01.wav",
        "p1_reject_speech-01.wav",
        "p2_knock_02.wav",
    ]
    assert [rec for _, rec in found] == [
        RecordingName(person="p1", label=SoundLabel.CLAP, number=1),
        RecordingName(person="p1", label=SoundLabel.REJECT, number=1, kind="speech"),
        RecordingName(person="p2", label=SoundLabel.KNOCK, number=2),
    ]


def test_list_recordings_returns_empty_list_for_missing_dir(tmp_path):
    assert list_recordings(tmp_path / "missing") == []
