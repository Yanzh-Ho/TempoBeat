"""Tests for the launcher: the audio process link and the game wired to it."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

pygame = pytest.importorskip("pygame")

from tempobeat import __main__ as launcher  # noqa: E402
from tempobeat.audio_link import AudioLink  # noqa: E402
from tempobeat.game.judge import JudgementType  # noqa: E402
from tempobeat.game.leaderboard import LeaderboardStore  # noqa: E402
from tempobeat.game.loop import GameContext, GameState  # noqa: E402
from tempobeat.shared import HitEvent, SoundLabel  # noqa: E402

PROCESS_TIMEOUT_S = 30.0  # spawning re-imports numpy; slow on a busy machine


# Workers below run in the spawned audio process, so they must be top-level functions.
def _send_hits_worker(hit_queue, stop_event, model_path, device) -> None:
    hit_queue.put(HitEvent(t=time.monotonic(), label=SoundLabel.CLAP, conf=0.9))
    hit_queue.put(HitEvent(t=time.monotonic(), label=SoundLabel.KNOCK, conf=0.8))
    stop_event.wait()


def _failing_worker(hit_queue, stop_event, model_path, device) -> None:
    raise RuntimeError(f"no microphone {device}")


def _crashing_worker(hit_queue, stop_event, model_path, device) -> None:
    os._exit(3)


def _stuck_worker(hit_queue, stop_event, model_path, device) -> None:
    hit_queue.put(HitEvent(t=0.0, label=SoundLabel.CLAP, conf=0.9))
    while True:
        time.sleep(0.1)


def _wait_for_error(link: AudioLink) -> str:
    deadline = time.monotonic() + PROCESS_TIMEOUT_S
    while time.monotonic() < deadline:
        error = link.poll_error()
        if error is not None:
            return error
        time.sleep(0.02)
    raise AssertionError("the audio process did not report an error")


@pytest.fixture
def start_link():
    links: list[AudioLink] = []

    def start(worker=None, model_path: Path = Path("model"), device=None) -> AudioLink:
        kwargs = {"worker": worker} if worker else {}
        link = AudioLink(model_path, device, **kwargs)
        links.append(link)
        link.start()
        return link

    yield start
    for link in links:
        link.stop()


@pytest.fixture
def headless(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("tempobeat.game.loop.LeaderboardStore", lambda: LeaderboardStore(tmp_path / "scores.db"))
    monkeypatch.setattr("tempobeat.game.loop.load_audio_offset", lambda: 0.0)
    pygame.init()
    yield
    pygame.quit()


@pytest.fixture
def music_calls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Replace the mixer's music player; the test chart's audio file is empty."""
    calls: list[str] = []
    monkeypatch.setattr(pygame.mixer.music, "load", lambda _path: calls.append("load"))
    monkeypatch.setattr(pygame.mixer.music, "play", lambda: calls.append("play"))
    return calls


def _write_chart(tmp_path: Path) -> Path:
    path = tmp_path / "song.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": 1, "title": "Song", "audio": "song.ogg", "bpm": 120,
                "beats_per_bar": 4, "offset_ms": 0,
                "notes": [{"beat": 1, "type": "clap"}, {"beat": 2, "type": "knock"}],
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "song.ogg").write_bytes(b"")
    return path


def _game(tmp_path: Path, audio: AudioLink | None = None) -> launcher.TempoBeatGame:
    return launcher.TempoBeatGame(
        screen=pygame.Surface((1280, 720)),
        audio=audio,
        chart_paths=[_write_chart(tmp_path)],
        music_dir=tmp_path,
        stop_music_fn=lambda _ms: None,
    )


def test_hits_from_the_audio_process_are_judged_by_the_game(tmp_path, headless, music_calls, start_link) -> None:
    link = start_link(_send_hits_worker)
    game = _game(tmp_path, link)
    assert game.start_song(game.ctx.available_charts[0])
    # Make the process's hits fall on the notes: wait for them, then place the song under them.
    game._music_pending = False
    hits = [link.hit_queue.get(timeout=PROCESS_TIMEOUT_S) for _ in range(2)]
    game.ctx.timeline.start(hits[0].t - 0.5)
    link.hit_queue.put(hits[0])

    deadline = time.monotonic() + PROCESS_TIMEOUT_S
    while game.ctx.last_judgement is None and time.monotonic() < deadline:
        game.step([], now=hits[0].t)
        time.sleep(0.01)
    assert game.ctx.last_detection == hits[0]
    assert game.ctx.last_judgement.judgement == JudgementType.PERFECT


def test_missing_model_is_reported_and_turns_the_microphone_off(tmp_path, headless, start_link) -> None:
    """Runs the real worker: it fails on the model before opening any microphone."""
    missing = tmp_path / "missing.joblib"
    link = start_link(model_path=missing)
    game = _game(tmp_path, link)
    assert game.ctx.mic_on

    deadline = time.monotonic() + PROCESS_TIMEOUT_S
    while link.error is None and time.monotonic() < deadline:
        game.step([])
        time.sleep(0.02)
    assert "missing.joblib" in link.error
    assert not game.ctx.mic_available

    # S cannot turn a broken microphone back on; the keyboard still works.
    game.step([pygame.event.Event(pygame.KEYDOWN, key=key) for key in (pygame.K_s, pygame.K_f)])
    assert not game.ctx.mic_on
    assert game.ctx.last_detection.label == SoundLabel.CLAP


def test_worker_exception_and_crash_are_both_reported(start_link) -> None:
    failing = start_link(_failing_worker, device="Seiren")
    crashing = start_link(_crashing_worker)
    assert _wait_for_error(failing) == "RuntimeError: no microphone Seiren"
    assert _wait_for_error(crashing) == "音訊 process 意外結束"
    assert failing.poll_error() is None


@pytest.mark.parametrize("worker", [_send_hits_worker, _stuck_worker])
def test_stop_ends_the_process_even_if_it_hangs(start_link, worker) -> None:
    link = start_link(worker)
    link.hit_queue.get(timeout=PROCESS_TIMEOUT_S)
    assert link.is_alive()
    link.stop()
    assert not link.is_alive()


def test_lead_in_delays_the_music_and_pauses_with_the_game(tmp_path, headless, music_calls) -> None:
    game = _game(tmp_path)
    assert game.start_song(game.ctx.available_charts[0])
    start = game.ctx.timeline.song_start
    assert music_calls == ["load"]

    game.step([], now=start - 2.0)
    assert game.ctx.countdown_sec == pytest.approx(2.0)
    pause_key = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_p)
    game.step([pause_key], now=start - 2.0)
    game.step([], now=start + 5.0)
    assert music_calls == ["load"]
    game.step([pause_key], now=start + 8.0)  # paused for 10 s

    game.step([], now=start + 9.0)
    assert game.ctx.countdown_sec == pytest.approx(1.0)
    game.step([], now=start + 10.0)
    assert music_calls == ["load", "play"]
    assert game.ctx.countdown_sec == 0.0
    assert game.ctx.timeline.song_start == pytest.approx(time.monotonic(), abs=1.0)


def test_notice_shows_errors_but_never_while_playing(headless) -> None:
    class Inner:
        def render(self, screen, ctx) -> None:
            screen.fill((0, 0, 0))

    link = AudioLink(Path("model"))
    notice = launcher.NoticeRenderer(Inner(), link)
    ctx = GameContext(state=GameState.SONG_SELECT)
    assert notice.message(ctx) is None

    link.error = "找不到麥克風\n" * 50  # long and multi-line: must still fit on the screen
    screen = pygame.Surface((1280, 720))
    notice.render(screen, ctx)
    assert notice._banner(notice.message(ctx)).get_width() <= 1280
    assert screen.get_at((640, 684)) != pygame.Color(0, 0, 0)

    ctx.error_message = "找不到音檔"
    assert notice.message(ctx) == "找不到音檔"
    ctx.state = GameState.PLAYING
    assert notice.message(ctx) is None


def test_arguments_and_chart_order(tmp_path) -> None:
    assert launcher.parse_args(["--device", "12"]).device == 12
    assert launcher.parse_args(["--device", "Seiren"]).device == "Seiren"
    for name in ("zzz", "apt", "happy_birthday"):
        (tmp_path / f"{name}.json").write_text("{}", encoding="utf-8")
    assert [p.stem for p in launcher.find_charts(tmp_path)] == ["happy_birthday", "apt", "zzz"]


def test_game_runs_without_a_configured_server(tmp_path, monkeypatch, capsys) -> None:
    for key in ("TEMPOBEAT_SERVER_URL", "TEMPOBEAT_API_TOKEN"):
        monkeypatch.delenv(key, raising=False)
    store = LeaderboardStore(tmp_path / "scores.db")
    assert launcher.start_score_sync(store, tmp_path / ".env") is None
    assert "TEMPOBEAT_SERVER_URL" in capsys.readouterr().err


def test_audio_process_does_not_load_pygame() -> None:
    """The audio process imports audio_link; pygame there would waste memory on the Pi."""
    code = "import sys, tempobeat.audio_link; sys.exit('pygame' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], cwd=launcher.ROOT).returncode == 0
