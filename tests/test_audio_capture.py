"""錄音的時間戳：每個樣本的時間要等於實際錄到的時間，不受 callback 晚到或 PortAudio 回報的時間影響。"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

try:
    from tempobeat.audio import capture
except (ImportError, OSError) as exc:  # 沒有 sounddevice，或 Linux 上沒有 libportaudio2
    pytest.skip(f"sounddevice 無法使用：{exc}", allow_module_level=True)

RATE = 48_000
BLOCK = 480
BLOCK_S = BLOCK / RATE
START_T = 1000.0  # 第一個樣本實際錄到的時間


@pytest.fixture
def deliver(monkeypatch: pytest.MonkeyPatch):
    """送出下一塊聲音，回傳推算出來的「第一個樣本的時間」。

    callback 在最後一個樣本錄到之後 late 秒才執行；lost 是這一塊之前掉了幾秒的聲音。
    """
    now = [0.0]
    monkeypatch.setattr(capture.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(capture.sd, "InputStream", lambda **kwargs: SimpleNamespace())
    audio = capture.AudioCapture(RATE)
    recorded_until = [START_T]
    # PortAudio 19.7.0 在 WASAPI 上的回報：比 callback 晚 10 ms，實際上應該早 10 ms
    wrong_timing = SimpleNamespace(inputBufferAdcTime=5.010, currentTime=5.0)

    def deliver(late: float = 0.0, lost: float = 0.0, overflow: bool = False) -> tuple[float, float]:
        true_start = recorded_until[0] + lost
        recorded_until[0] = true_start + BLOCK_S
        now[0] = recorded_until[0] + late
        audio._callback(np.zeros((BLOCK, 1), np.float32), BLOCK, wrong_timing, SimpleNamespace(input_overflow=overflow))
        return audio.read(timeout=0).first_sample_t, true_start

    return deliver


def test_times_are_right_when_callbacks_are_on_time(deliver) -> None:
    for _ in range(5):
        estimate, truth = deliver()
        assert estimate == pytest.approx(truth, abs=1e-6)


def test_late_callbacks_do_not_shift_the_times(deliver) -> None:
    deliver()
    # 先是 WASAPI 的小幅抖動，再來是 MME 一次送三塊，最後是電腦卡住 80 ms
    for late in (0.003, 0.001, 0.0025, 0.020, 0.010, 0.0, 0.080, 0.070):
        estimate, truth = deliver(late=late)
        assert estimate == pytest.approx(truth, abs=1e-6)


def test_overflow_restarts_the_clock_at_once(deliver) -> None:
    for _ in range(10):
        deliver()
    estimate, truth = deliver(lost=0.5, overflow=True)
    assert estimate == pytest.approx(truth, abs=1e-6)


def test_unreported_loss_is_corrected_within_the_window(deliver) -> None:
    for _ in range(10):
        deliver()
    deliver(lost=0.03)
    for _ in range(round(capture.CLOCK_WINDOW_S / BLOCK_S) + 1):
        estimate, truth = deliver()
    assert estimate == pytest.approx(truth, abs=1e-6)
