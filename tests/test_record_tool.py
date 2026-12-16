import importlib.util
import json
import math
import sys
import wave
from pathlib import Path

import numpy as np
import pytest

from tempobeat.classifier.recordings import RecordingName
from tempobeat.shared import SoundLabel

_RECORD_PATH = Path(__file__).resolve().parent.parent / "tools" / "record.py"


def _load_record_module():
    module_name = "tempobeat_tools_record"
    if module_name in sys.modules:
        return sys.modules[module_name]
    spec = importlib.util.spec_from_file_location(module_name, _RECORD_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


record = _load_record_module()


def _write_silence_wav(path: Path, seconds: float, samplerate: int = 8_000) -> None:
    nframes = round(seconds * samplerate)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(samplerate)
        w.writeframes(b"\x00\x00" * nframes)


# --- levels & meter ---------------------------------------------------------


def test_to_dbfs_converts_linear_amplitude_and_handles_non_positive():
    assert record.to_dbfs(1.0) == pytest.approx(0.0)
    assert record.to_dbfs(0.1) == pytest.approx(-20.0)
    assert record.to_dbfs(0.5) == pytest.approx(-6.0206, abs=1e-3)
    assert record.to_dbfs(0.0) == -math.inf
    assert record.to_dbfs(-0.25) == -math.inf


def test_block_levels_for_full_scale_square_wave():
    square = np.array([32767, -32768] * 64, dtype=np.int16)
    rms, peak = record.block_levels(square)
    assert rms == pytest.approx(0.0, abs=0.01)
    assert peak == pytest.approx(0.0, abs=0.01)


def test_block_levels_for_silence_and_empty_block():
    assert record.block_levels(np.zeros(64, dtype=np.int16)) == (-math.inf, -math.inf)
    assert record.block_levels(np.array([], dtype=np.int16)) == (-math.inf, -math.inf)


def test_count_clipped_counts_both_int16_rails():
    block = np.array([-32768, -32767, 0, 32766, 32767, -32768], dtype=np.int16)
    assert record.count_clipped(block) == 3
    assert record.count_clipped(np.array([-32767, 0, 32766], dtype=np.int16)) == 0
    assert record.count_clipped(np.array([], dtype=np.int16)) == 0


def test_meter_bar_width_floor_inf_and_full_scale():
    assert len(record.meter_bar(-30.0)) == record.METER_WIDTH
    assert record.meter_bar(-math.inf, width=10, floor=-60.0) == "-" * 10
    assert record.meter_bar(-60.0, width=10, floor=-60.0) == "-" * 10
    assert record.meter_bar(-80.0, width=10, floor=-60.0) == "-" * 10
    assert record.meter_bar(0.0, width=10, floor=-60.0) == "#" * 10
    assert record.meter_bar(-20.0, width=10, floor=-40.0) == "#####-----"


# --- TakeWriter -------------------------------------------------------------


def test_take_writer_commit_writes_wav_and_sidecar_json(tmp_path):
    samplerate = 16_000
    name = RecordingName(person="p1", label=SoundLabel.REJECT, number=2, kind="speech")
    block1 = np.array([0, 1000, -1000, 32767], dtype=np.int16)
    block2 = np.concatenate(
        [np.array([-32768, 500, -500, 0], dtype=np.int16), np.zeros(1592, dtype=np.int16)]
    )
    expected_samples = np.concatenate([block1, block2])

    writer = record.TakeWriter(tmp_path, name, samplerate)
    writer.write(block1)
    writer.write(block2)
    assert writer.part_path.exists()
    assert not writer.final_path.exists()

    extra = {"device": "Mock Mic", "note": "quiet room", "partial": False}
    final_path = writer.commit(extra)

    assert final_path == tmp_path / "p1_reject_speech-02.wav"
    assert final_path.exists()
    assert not writer.part_path.exists()

    with wave.open(str(final_path), "rb") as w:
        assert w.getnchannels() == 1
        assert w.getsampwidth() == 2
        assert w.getframerate() == samplerate
        assert w.getnframes() == len(expected_samples)
        samples = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
    assert np.array_equal(samples, expected_samples)

    sidecar = json.loads((tmp_path / "p1_reject_speech-02.json").read_text(encoding="utf-8"))
    assert sidecar["person"] == "p1"
    assert sidecar["label"] == "reject"
    assert sidecar["kind"] == "speech"
    assert sidecar["session"] == "speech-02"
    assert sidecar["samplerate"] == samplerate
    assert sidecar["frames"] == 1600
    assert sidecar["duration_s"] == pytest.approx(0.1)
    assert sidecar["clipped_samples"] == 2
    assert sidecar["device"] == "Mock Mic"
    assert sidecar["note"] == "quiet room"
    assert sidecar["partial"] is False


def test_take_writer_abort_removes_part_file_and_leaves_no_wav(tmp_path):
    name = RecordingName(person="p1", label=SoundLabel.CLAP, number=1)
    writer = record.TakeWriter(tmp_path, name, 48_000)
    writer.write(np.zeros(128, dtype=np.int16))
    assert writer.part_path.exists()

    writer.abort()

    assert not writer.part_path.exists()
    assert not writer.final_path.exists()
    assert not writer.sidecar_path.exists()


def test_take_writer_refuses_to_overwrite_existing_wav(tmp_path):
    name = RecordingName(person="p1", label=SoundLabel.KNOCK, number=1)
    existing = tmp_path / name.filename
    existing.write_bytes(b"already here")

    with pytest.raises(FileExistsError):
        record.TakeWriter(tmp_path, name, 48_000)
    assert existing.read_bytes() == b"already here"


# --- summarize & format_status ----------------------------------------------


def test_summarize_counts_takes_and_seconds_per_person_and_column(tmp_path):
    _write_silence_wav(tmp_path / "p1_clap_01.wav", seconds=1.0)
    _write_silence_wav(tmp_path / "p1_clap_02.wav", seconds=2.5)
    _write_silence_wav(tmp_path / "p1_reject_speech-01.wav", seconds=3.0)
    _write_silence_wav(tmp_path / "p2_knock_01.wav", seconds=1.5)
    _write_silence_wav(tmp_path / "stray_name.wav", seconds=5.0)
    (tmp_path / "p1_clap_03.wav.part").write_bytes(b"incomplete")

    table = record.summarize(tmp_path)
    assert set(table.keys()) == {
        ("p1", "clap"),
        ("p1", "reject:speech"),
        ("p2", "knock"),
    }
    assert table[("p1", "clap")] == (2, pytest.approx(3.5))
    assert table[("p1", "reject:speech")] == (1, pytest.approx(3.0))
    assert table[("p2", "knock")] == (1, pytest.approx(1.5))


def test_format_status_reports_empty_dir(tmp_path):
    output = record.format_status(tmp_path)
    assert "還沒有錄音" in output


def test_format_status_lists_recordings_stray_wavs_and_leftover_part_files(tmp_path):
    _write_silence_wav(tmp_path / "p1_reject_speech-01.wav", seconds=6.0)
    _write_silence_wav(tmp_path / "bad_name.wav", seconds=1.0)
    (tmp_path / "p1_clap_01.wav.part").write_bytes(b"partial")

    output = record.format_status(tmp_path)
    assert "p1" in output
    assert "reject:speech" in output
    assert "bad_name.wav" in output
    assert "p1_clap_01.wav.part" in output


# --- CLI parser & early cmd_record validation -------------------------------


@pytest.mark.parametrize(
    "argv",
    [
        ["record", "--label", "clap"],
        ["record", "--person", "p1"],
    ],
)
def test_build_parser_record_requires_person_and_label(argv):
    parser = record.build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(argv)


@pytest.mark.parametrize("label", ["clap", "knock", "reject"])
def test_build_parser_accepts_expected_label_choices(label):
    args = record.build_parser().parse_args(["record", "--person", "p1", "--label", label])
    assert args.person == "p1"
    assert args.label == label


@pytest.mark.parametrize("bad_label", ["snare", "speech", "CLAP"])
def test_build_parser_rejects_unknown_label_choice(bad_label):
    parser = record.build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["record", "--person", "p1", "--label", bad_label])


def test_cmd_record_exits_for_reject_without_kind_before_importing_sounddevice(
    tmp_path, monkeypatch
):
    def fail_if_called():
        raise AssertionError("import_sounddevice should not be called")

    monkeypatch.setattr(record, "import_sounddevice", fail_if_called)
    args = record.build_parser().parse_args(
        ["record", "--person", "p1", "--label", "reject", "--raw-dir", str(tmp_path)]
    )
    with pytest.raises(SystemExit) as exc_info:
        record.cmd_record(args)
    assert exc_info.value.code


@pytest.mark.parametrize("bad_person", ["P1", "1p", "bad_person"])
def test_cmd_record_exits_for_bad_person_before_importing_sounddevice(
    tmp_path, monkeypatch, bad_person
):
    def fail_if_called():
        raise AssertionError("import_sounddevice should not be called")

    monkeypatch.setattr(record, "import_sounddevice", fail_if_called)
    args = record.build_parser().parse_args(
        ["record", "--person", bad_person, "--label", "clap", "--raw-dir", str(tmp_path)]
    )
    with pytest.raises(SystemExit) as exc_info:
        record.cmd_record(args)
    assert exc_info.value.code
