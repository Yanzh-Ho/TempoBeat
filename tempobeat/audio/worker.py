"""Run audio capture and send classified hits to the game process."""

from __future__ import annotations

from collections import deque
from pathlib import Path
from queue import Empty, Full

from tempobeat.shared import HitEvent

from .onset import THRESHOLD_DB, OnsetDetector


def run_audio_worker(
    hit_queue,
    stop_event,
    model_path: str | Path,
    device: int | str | None = None,
    threshold_db: float = THRESHOLD_DB,
) -> None:
    """Entry point for the audio process."""
    from tempobeat.classifier.features import window_start
    from tempobeat.classifier.model import HitClassifier

    from .capture import AudioCapture

    classifier = HitClassifier.load(Path(model_path))
    rate = classifier.samplerate

    with AudioCapture(samplerate=rate, device=device) as capture:
        process_hits(
            capture, classifier, window_start, hit_queue, stop_event,
            threshold_db,
        )


def process_hits(
    capture,
    classifier,
    window_start,
    hit_queue,
    stop_event,
    threshold_db: float = THRESHOLD_DB,
) -> None:
    """Turn timestamped audio blocks into classified hit events."""
    rate = classifier.samplerate
    detector = OnsetDetector(rate, threshold_db=threshold_db)
    anchors = deque()
    pending = deque()
    stream_origin = 0
    expected_start = 0

    while not stop_event.is_set():
        try:
            block = capture.read(timeout=0.2)
        except Empty:
            continue

        if block.input_overflow or block.start_sample != expected_start:
            detector = OnsetDetector(rate, threshold_db=threshold_db)
            anchors.clear()
            pending.clear()
            stream_origin = block.start_sample

        expected_start = block.start_sample + len(block.samples)
        anchors.append(block)

        for onset in detector.feed(block.samples):
            absolute_sample = stream_origin + onset
            anchor = next(
                b for b in reversed(anchors)
                if b.start_sample <= absolute_sample < b.start_sample + len(b.samples)
            )
            hit_t = anchor.first_sample_t + (
                absolute_sample - anchor.start_sample
            ) / rate
            start = window_start(onset, rate)
            if start >= 0:
                pending.append((start, hit_t))

        while pending:
            start, hit_t = pending[0]
            end = start + classifier.window_length
            if end > detector.samples_seen:
                break

            pending.popleft()
            window = detector.samples(start, end)
            if window is None:
                continue

            label, conf = classifier.classify(window)
            try:
                hit_queue.put_nowait(HitEvent(t=hit_t, label=label, conf=conf))
            except Full:
                continue

        while anchors and anchors[0].start_sample + len(
            anchors[0].samples
        ) <= expected_start - rate:
            anchors.popleft()