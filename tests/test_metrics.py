"""監控指標：計數、HTTP 輸出、.env 設定，以及和 Prometheus、Grafana 設定檔是否一致。"""

from __future__ import annotations

import json
import queue
import re
import socket
import urllib.error
import urllib.request
from pathlib import Path

import pytest

pygame = pytest.importorskip("pygame")

from tempobeat import __main__ as launcher  # noqa: E402
from tempobeat.game.leaderboard import LeaderboardStore  # noqa: E402
from tempobeat.game.loop import GameLoop  # noqa: E402
from tempobeat.game.metrics import PORT_KEY, GameMetrics, MetricsServer, load_metrics_port  # noqa: E402
from tempobeat.shared import HitEvent, SoundLabel  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
LATENCY = "tempobeat_event_latency_seconds"


def _samples(metrics: GameMetrics) -> dict[str, float]:
    lines = [line for line in metrics.render().splitlines() if not line.startswith("#")]
    return {name: float(value) for name, value in (line.rsplit(" ", 1) for line in lines)}


@pytest.fixture(autouse=True)
def _no_port_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(PORT_KEY, raising=False)


@pytest.fixture
def make_loop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("tempobeat.game.loop.load_audio_offset", lambda: 0.0)
    pygame.init()

    def make(**kwargs) -> GameLoop:
        return GameLoop(
            screen=pygame.Surface((1280, 720)),
            chart_paths=[],
            leaderboard_store=LeaderboardStore(tmp_path / "scores.db"),
            **kwargs,
        )

    yield make
    pygame.quit()


def test_latency_buckets_are_cumulative() -> None:
    metrics = GameMetrics()
    for seconds in (0.1, 0.104, 7.0, -0.01):
        metrics.observe_latency(SoundLabel.CLAP, seconds)
    samples = _samples(metrics)
    assert samples[f'{LATENCY}_bucket{{sound="clap",le="0.05"}}'] == 1  # 負數當作 0
    assert samples[f'{LATENCY}_bucket{{sound="clap",le="0.1"}}'] == 2  # 上限包含在內
    assert samples[f'{LATENCY}_bucket{{sound="clap",le="0.11"}}'] == 3
    assert samples[f'{LATENCY}_bucket{{sound="clap",le="1.0"}}'] == 3
    assert samples[f'{LATENCY}_bucket{{sound="clap",le="+Inf"}}'] == 4
    assert samples[f'{LATENCY}_count{{sound="clap"}}'] == 4
    assert samples[f'{LATENCY}_sum{{sound="clap"}}'] == pytest.approx(7.204)
    assert samples[f'{LATENCY}_count{{sound="knock"}}'] == 0  # 還沒發生的類型也要列出


def test_game_records_latency_of_microphone_hits_only(make_loop) -> None:
    hits = queue.Queue()
    loop = make_loop(hit_queue=hits)
    hits.put(HitEvent(t=10.0, label=SoundLabel.KNOCK, conf=0.9))
    hits.put(HitEvent(t=10.0, label=SoundLabel.REJECT, conf=0.9))
    loop.step([pygame.event.Event(pygame.KEYDOWN, key=pygame.K_f)], now=10.12)

    loop.toggle_mic()  # 關掉麥克風之後的打擊沒有進入判定，不算
    hits.put(HitEvent(t=11.0, label=SoundLabel.KNOCK, conf=0.9))
    loop.step([], now=11.12)

    samples = _samples(loop.metrics)
    assert samples[f'{LATENCY}_count{{sound="knock"}}'] == 1
    assert samples[f'{LATENCY}_sum{{sound="knock"}}'] == pytest.approx(0.12)
    assert samples[f'{LATENCY}_count{{sound="reject"}}'] == 1
    assert samples[f'{LATENCY}_count{{sound="clap"}}'] == 0


def test_game_counts_frames(make_loop) -> None:
    metrics = GameMetrics()
    loop = make_loop(hit_queue=None, metrics=metrics, fps=0)

    class StopAfterThreeFrames:
        frames = 0

        def render(self, screen, ctx) -> None:
            self.frames += 1
            loop.running = self.frames < 3

    pygame.display.set_mode((64, 64), pygame.HIDDEN)
    loop.renderer = StopAfterThreeFrames()
    loop.run()
    assert _samples(metrics)["tempobeat_frames_total"] == 3


def test_server_serves_only_the_metrics_page() -> None:
    metrics = GameMetrics()
    server = MetricsServer(metrics, port=0, host="127.0.0.1")
    server.start()
    try:
        url = f"http://127.0.0.1:{server.port}"
        metrics.count_frame()
        with urllib.request.urlopen(f"{url}/metrics", timeout=5) as response:
            # Prometheus 3 不接受沒有版本的 Content-Type
            assert response.headers["Content-Type"] == "text/plain; version=0.0.4; charset=utf-8"
            assert response.read().decode() == metrics.render()
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(f"{url}/.env", timeout=5)
        assert error.value.code == 404
        error.value.close()
    finally:
        server.stop()


def test_port_comes_from_the_env_file(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    assert load_metrics_port(env) is None
    env.write_text(f"{PORT_KEY}=\n", encoding="utf-8")
    assert load_metrics_port(env) is None
    env.write_text(f"{PORT_KEY}=9101\n", encoding="utf-8")
    assert load_metrics_port(env) == 9101
    for bad in ("abc", "0", "65536", "-1", "９０９１"):
        env.write_text(f"{PORT_KEY}={bad}\n", encoding="utf-8")
        with pytest.raises(ValueError, match=PORT_KEY):
            load_metrics_port(env)


def test_game_starts_without_metrics_when_the_port_is_unusable(tmp_path: Path, capsys) -> None:
    env = tmp_path / ".env"
    assert launcher.start_metrics_server(GameMetrics(), env) is None
    assert capsys.readouterr().err == ""

    with socket.socket() as other:
        other.bind(("", 0))  # 只佔用 port，不 listen，Windows 才不會跳出防火牆視窗
        env.write_text(f"{PORT_KEY}={other.getsockname()[1]}\n", encoding="utf-8")
        assert launcher.start_metrics_server(GameMetrics(), env) is None
    assert "監控" in capsys.readouterr().err


def test_config_files_agree_with_the_exporter() -> None:
    """範例的 port 要和 Prometheus 抓的一樣；儀表板只能用真的存在的指標。"""
    port = load_metrics_port(ROOT / "deploy" / "laptop.env.example")
    assert f'targets: ["laptop:{port}"]' in (ROOT / "monitoring" / "prometheus.yml").read_text(encoding="utf-8")

    dashboard = json.loads((ROOT / "monitoring/grafana/dashboards/tempobeat.json").read_text(encoding="utf-8"))
    queries = " ".join(target["expr"] for panel in dashboard["panels"] for target in panel["targets"])
    used = set(re.findall(r"tempobeat_\w+", queries))
    exported = {name.partition("{")[0] for name in _samples(GameMetrics())}
    assert used
    assert used <= exported
