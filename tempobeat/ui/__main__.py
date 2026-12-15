"""Standalone keyboard-mode preview runner for the TempoBeat UI."""

from __future__ import annotations

from pathlib import Path

import pygame

from tempobeat.game.loop import GameLoop
from tempobeat.ui.renderer import TempoBeatRenderer
from tempobeat.ui.theme import SCREEN_HEIGHT, SCREEN_WIDTH


def main() -> None:
    pygame.init()
    screen = pygame.display.set_mode((SCREEN_WIDTH, SCREEN_HEIGHT))
    pygame.display.set_caption("TempoBeat — UI Preview (720p)")

    root = Path(__file__).resolve().parents[2]
    charts_dir = root / "charts"
    ordered_names = ["happy_birthday.json", "attention.json", "apt.json", "inmu_king.json"]
    chart_paths = []
    for name in ordered_names:
        p = charts_dir / name
        if p.exists():
            chart_paths.append(p)
        elif name == "happy_birthday.json":
            fixture = root / "tests" / "fixtures" / "example_chart.json"
            if fixture.exists():
                chart_paths.append(fixture)
    if charts_dir.exists():
        for p in sorted(charts_dir.glob("*.json")):
            if p not in chart_paths:
                chart_paths.append(p)

    def _silent_play(_audio_path: Path) -> float:
        import time

        target = _audio_path
        if not target.exists() and target.with_suffix(".mp3").exists():
            target = target.with_suffix(".mp3")
        if target.exists():
            try:
                pygame.mixer.music.load(str(target))
                pygame.mixer.music.play()
            except pygame.error:
                pass
        return time.monotonic()

    renderer = TempoBeatRenderer()
    loop = GameLoop(
        screen=screen,
        hit_queue=None,
        chart_paths=chart_paths,
        music_dir=root / "assets" / "music",
        renderer=renderer,
        start_in_keyboard_mode=True,
        play_music_fn=_silent_play,
    )
    loop.run()
    pygame.quit()


if __name__ == "__main__":
    main()
