"""Validate PCM WAV data and rank candidate loop boundaries by waveform continuity."""

from __future__ import annotations

import heapq
import math
import sys
from array import array
from fractions import Fraction
from typing import BinaryIO

from .pcm import (
    WavEditError,
    _nearest_frame,
    _PcmLayout,
    _read_exact,
    _read_layout,
    _seconds,
)

MAX_SELECTED_PCM_BYTES = 64 * 1024 * 1024
MAX_CANDIDATES = 10
_READ_BYTES = 64 * 1024
_COARSE_POINTS = 128
_REFINEMENT_SEEDS = 32


def _read_selected(
    source: BinaryIO, layout: _PcmLayout, start: int, count: int
) -> tuple[array, ...]:
    source.seek(layout.data_offset + start * layout.frame_size)
    channels = tuple(array("h") for _ in range(layout.channels))
    remaining = count * layout.frame_size
    while remaining:
        size = min(_READ_BYTES, remaining)
        data = _read_exact(source, size)
        if layout.channels == 1:
            channels[0].frombytes(data)
        else:
            block = array("h")
            block.frombytes(data)
            channels[0].extend(block[::2])
            channels[1].extend(block[1::2])
        remaining -= size
    if sys.byteorder != "little":
        for channel in channels:
            channel.byteswap()
    return channels


def _channel_span(channel: array) -> int:
    low, high = channel[0], channel[0]
    block_samples = _READ_BYTES // channel.itemsize
    view = memoryview(channel)
    # Keep each C-level extrema scan short so a worker thread does not
    # hold the interpreter lock across the entire selection.
    for offset in range(0, len(view), block_samples):
        block = view[offset : offset + block_samples]
        low = min(low, min(block))
        high = max(high, max(block))
    return high - low


# score, negative duration, start, end. Equal scores favor longer loops,
# then earlier boundaries, independent of discovery/refinement order.
_RankedPair = tuple[float, int, int, int]


class _SeamSearch:
    def __init__(
        self, channels: tuple[array, ...], sample_rate: int, min_frames: int
    ) -> None:
        self.count = len(channels[0])
        self.min_frames = max(2, min_frames)
        active = [(channel, _channel_span(channel)) for channel in channels]
        self.active = [(channel, 1.0 / span) for channel, span in active if span]
        radius = max(2, min(128, sample_rate // 250))
        offsets = {1, 2, radius // 2, radius}
        self.offsets = tuple(sorted({0, *offsets, *(-offset for offset in offsets)}))
        self.exclusion_radius = max(1, sample_rate // 200)

    def _rank(self, start: int, end: int) -> _RankedPair:
        offsets = [
            offset
            for offset in self.offsets
            if start + offset >= 0 and end + offset < self.count
        ]
        worst_score = 0.0
        for channel, scale in self.active:
            jump = channel[start] - channel[end - 1]
            # Compare the actual wrap step with the original step at each
            # cut. Matching phases can curve sharply at a seamless join.
            step_error = 0.0
            if start > 0:
                step_error = abs(jump - (channel[start] - channel[start - 1]))
            if end < self.count:
                step_error = max(
                    step_error, abs(jump - (channel[end] - channel[end - 1]))
                )
            if start == 0 and end == self.count:
                # The full selection has no samples outside it. Estimate the
                # original step from the neighboring slopes on each side.
                before = channel[end - 1] - channel[end - 2]
                after = channel[start + 1] - channel[start]
                step_error = max(
                    abs(2 * jump - before - after) * 0.25, abs(before - after) * 0.5
                )
            squared_distance = 0
            for offset in offsets:
                difference = channel[start + offset] - channel[end + offset]
                squared_distance += difference * difference
            # At file/range endpoints no samples may be available on the
            # same side of both cuts. The wrap step and slopes still score it.
            waveform_error = (
                math.sqrt(squared_distance / len(offsets)) if offsets else 0.0
            )
            worst_score = max(worst_score, max(step_error, waveform_error) * scale)
        return worst_score, start - end, start, end

    def _refine(self, pair: _RankedPair, step: int) -> _RankedPair:
        while step > 1:
            step = (step + 1) // 2
            _, _, start, end = pair
            for start_delta, end_delta in (
                (-step, -step),
                (-step, 0),
                (-step, step),
                (0, -step),
                (0, step),
                (step, -step),
                (step, 0),
                (step, step),
            ):
                left, right = start + start_delta, end + end_delta
                if (
                    left >= 0
                    and right <= self.count
                    and right - left >= self.min_frames
                ):
                    pair = min(pair, self._rank(left, right))
        return pair

    def candidates(self, limit: int) -> list[_RankedPair]:
        # A bounded all-pairs coarse search, even for a very long selected
        # range. Refinement uses a fixed number of seeds and log(grid_step)
        # neighborhoods, ending with adjacent one-frame boundaries.
        step = (self.count + _COARSE_POINTS - 2) // (_COARSE_POINTS - 1)
        edges = (*range(0, self.count, step), self.count)
        coarse = (
            self._rank(left, right)
            for left in edges
            for right in edges
            if right - left >= self.min_frames
        )
        seeds = heapq.nsmallest(_REFINEMENT_SEEDS, coarse)
        refined = sorted({self._refine(seed, step) for seed in seeds})
        chosen: list[_RankedPair] = []
        for pair in refined:
            _, _, start, end = pair
            if any(
                abs(start - previous[2]) <= self.exclusion_radius
                and abs(end - previous[3]) <= self.exclusion_radius
                for previous in chosen
            ):
                continue
            chosen.append(pair)
            if len(chosen) == limit:
                break
        return chosen


def find_pcm_wav_loops(
    source_binary_stream: BinaryIO,
    *,
    start_seconds: float | None = None,
    end_seconds: float | None = None,
    min_loop_seconds: float = 0.5,
    max_candidates: int = 3,
) -> dict:
    """Find bounded, deterministic loop suggestions with exclusive end frames."""
    if type(max_candidates) is not int or not 1 <= max_candidates <= MAX_CANDIDATES:
        raise WavEditError(
            "invalid_max_candidates",
            f"max_candidates must be an integer from 1 to {MAX_CANDIDATES}.",
        )
    minimum = _seconds(min_loop_seconds, "min_loop_seconds")
    if minimum == 0:
        raise WavEditError(
            "invalid_time", "min_loop_seconds must be greater than zero."
        )
    start = (
        _seconds(start_seconds, "start_seconds")
        if start_seconds is not None
        else Fraction(0)
    )
    end = _seconds(end_seconds, "end_seconds") if end_seconds is not None else None

    layout = _read_layout(source_binary_stream)
    rate = layout.sample_rate
    duration = Fraction(layout.frame_count, rate)
    if end is None:
        end = duration
    # Allow the usual float representation of the exact final frame even
    # when the rational duration rounds up to that float.
    full_empty_range = (
        layout.frame_count == 0 and start_seconds is None and end_seconds is None
    )
    if not full_empty_range and (
        start >= end or (end > duration and end_seconds != float(duration))
    ):
        raise WavEditError(
            "invalid_range",
            f"Choose 0 <= start_seconds < end_seconds <= {float(duration):.17g}.",
        )
    first = _nearest_frame(start, rate)
    last = _nearest_frame(end, rate)
    frame_count = last - first
    min_frames = math.ceil(minimum * rate)
    if frame_count * layout.frame_size > MAX_SELECTED_PCM_BYTES:
        raise WavEditError(
            "edit_too_large", "Select at most 64 MiB of PCM audio for loop analysis."
        )

    result = {
        "sample_rate": rate,
        "channels": layout.channels,
        "start_frame": first,
        "end_frame": last,
        "frame_count": frame_count,
        "min_loop_frames": min_frames,
        "candidates": [],
    }
    if frame_count < max(2, min_frames):
        return {**result, "reason": "range_too_short"}
    samples = _read_selected(source_binary_stream, layout, first, frame_count)
    search = _SeamSearch(samples, rate, min_frames)
    if not search.active:
        return {**result, "reason": "silence_or_constant"}

    for score, _, start_frame, end_frame in search.candidates(max_candidates):
        length = end_frame - start_frame
        result["candidates"].append(
            {
                "start_frame": first + start_frame,
                "end_frame": first + end_frame,
                "start_seconds": (first + start_frame) / rate,
                "end_seconds": (first + end_frame) / rate,
                "frame_count": length,
                "duration_seconds": length / rate,
                "seam_error": score,
            }
        )
    return result
