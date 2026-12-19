"""Run the audio worker in its own process and hand its hits to the game.

The game creates one AudioLink, passes `hit_queue` to GameLoop and calls
`poll_error()` every frame. This module must not import pygame: the audio
process imports it too, and memory on the Pi is tight.
"""

from __future__ import annotations

import multiprocessing as mp
import signal
from pathlib import Path
from typing import Callable

from tempobeat.audio.worker import run_audio_worker

HIT_QUEUE_SIZE = 64  # the game drains it every frame; the worker drops hits when it is full
STOP_TIMEOUT_S = 2.0


def _audio_main(worker: Callable, hit_queue, stop_event, errors, model_path: Path, device) -> None:
    """Entry point of the audio process: report why it failed instead of dying silently."""
    # Ctrl+C reaches both processes; the game stops this one through stop_event.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    # On exit, do not wait for the game to read the hits that are still queued.
    hit_queue.cancel_join_thread()
    try:
        worker(hit_queue, stop_event, model_path, device)
    except FileNotFoundError as exc:
        errors.send(f"找不到檔案 {exc.filename}" if exc.filename else str(exc))
    except Exception as exc:  # noqa: BLE001 - whatever it is, the player has to see it
        errors.send(f"{type(exc).__name__}: {exc}")


class AudioLink:
    """The audio process as seen from the game process."""

    def __init__(
        self,
        model_path: Path,
        device: int | str | None = None,
        worker: Callable = run_audio_worker,
    ) -> None:
        # spawn everywhere: forking a process that has SDL and audio threads is unsafe.
        ctx = mp.get_context("spawn")
        self.hit_queue = ctx.Queue(maxsize=HIT_QUEUE_SIZE)
        self._stop_event = ctx.Event()
        self._errors, self._child_errors = ctx.Pipe(duplex=False)
        self._process = ctx.Process(
            target=_audio_main,
            args=(worker, self.hit_queue, self._stop_event, self._child_errors, model_path, device),
            name="tempobeat-audio",
            daemon=True,
        )
        self.error: str | None = None  # why the audio process failed, once poll_error() saw it

    def start(self) -> None:
        self._process.start()
        # Only the child holds the writing end now, so its death shows up as end-of-file.
        self._child_errors.close()

    def is_alive(self) -> bool:
        return self._process.is_alive()

    def poll_error(self) -> str | None:
        """Return the failure the first time it is seen, otherwise None. Never blocks."""
        if self.error is not None:
            return None
        try:
            if not self._errors.poll():
                return None
            self.error = self._errors.recv()
        except (EOFError, OSError):
            self.error = "音訊 process 意外結束"
        return self.error

    def stop(self) -> None:
        """Ask the audio process to finish; kill it if it does not."""
        if self._process.pid is None:
            return
        self._stop_event.set()
        self._process.join(STOP_TIMEOUT_S)
        if self._process.is_alive():
            self._process.terminate()
            self._process.join(STOP_TIMEOUT_S)
