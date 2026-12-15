"""A small inline SVG preview of a time series, shown in SpeasyVariable's Jupyter display.

Plain numpy instead of matplotlib: a notebook redraws it on every display and saves it in the file, so it must
be fast and a few KB. Each pixel column keeps only the min and max of its samples, so the cost and the size stay
flat however long the variable is, and a single spike still shows.
"""
from html import escape
from typing import Optional, Sequence

import numpy as np

WIDTH, HEIGHT, MARGIN = 300, 60, 2
MAX_LINES = 8
_COLORS = ("#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd", "#8c564b", "#e377c2", "#7f7f7f")


def _as_columns(values: np.ndarray, log: bool) -> Optional[np.ndarray]:
    if not np.issubdtype(values.dtype, np.number) or values.ndim > 2:
        return None
    columns = values.reshape(len(values), -1).astype(float)
    if columns.shape[1] > MAX_LINES:
        return None
    if log:
        with np.errstate(divide="ignore", invalid="ignore"):
            columns = np.log10(np.where(columns > 0, columns, np.nan))
    return columns


def _pixel_positions(time: np.ndarray) -> np.ndarray:
    t = time.astype("datetime64[ns]").astype(np.int64).astype(float)
    return (t - t[0]) / max(t[-1] - t[0], 1.) * (WIDTH - 1)


def _gap_threshold(x: np.ndarray) -> float:
    """Samples further apart than this are not joined: three usual steps, and never less than a pixel."""
    steps = np.diff(x)
    steps = steps[steps > 0]
    return max(3 * float(np.median(steps)), 1.) if steps.size else np.inf


def _column_path(x: np.ndarray, y: np.ndarray, to_pixel_y, gap: float) -> str:
    finite = np.isfinite(y)
    x, y = x[finite], y[finite]
    if not x.size:
        return ""
    segment = np.concatenate([[0], np.cumsum(np.diff(x) > gap)])
    pixel = x.astype(int)
    starts = np.flatnonzero(np.diff(segment * WIDTH + pixel, prepend=-1))
    lows, highs = to_pixel_y(np.minimum.reduceat(y, starts)), to_pixel_y(np.maximum.reduceat(y, starts))
    opens = np.diff(segment[starts], prepend=-1) != 0
    return "".join(f"{'M' if new else 'L'}{px},{lo}" + (f"L{px},{hi}" if hi != lo else "")
                   for px, lo, hi, new in zip(pixel[starts], lows, highs, opens))


def _range_label(low: float, high: float, log: bool) -> str:
    def shown(v):
        return f"{10 ** v:.3g}" if log else f"{v:.3g}"
    scale = "<br>log" if log else ""
    return f"<div style='font-size:.8em;opacity:.7;line-height:{HEIGHT // 2}px'>{shown(high)}<br>{shown(low)}{scale}</div>"


def sparkline_svg(time: np.ndarray, values: np.ndarray, labels: Sequence[str] = (), log: bool = False) -> str:
    """An SVG preview with its value range, or "" when there is no line to draw."""
    columns = None if len(time) < 2 else _as_columns(values, log)
    finite = columns[np.isfinite(columns)] if columns is not None else np.empty(0)
    if not finite.size:
        return ""
    low, high = float(finite.min()), float(finite.max())
    span = (high - low) or 1.

    def to_pixel_y(v):
        return np.round(HEIGHT - MARGIN - (v - low) / span * (HEIGHT - 2 * MARGIN)).astype(int)

    x = _pixel_positions(time)
    gap = _gap_threshold(x)
    labels = list(labels) + [""] * (columns.shape[1] - len(labels))
    paths = "".join(
        f"<path d='{_column_path(x, column, to_pixel_y, gap)}' stroke='{color}'><title>{escape(str(label))}</title></path>"
        for column, color, label in zip(columns.T, _COLORS, labels))
    svg = (f"<svg width='{WIDTH}' height='{HEIGHT}' viewBox='0 0 {WIDTH} {HEIGHT}' fill='none' stroke-width='1' "
           f"stroke-linecap='round' stroke-linejoin='round'>"
           f"<rect width='{WIDTH}' height='{HEIGHT}' stroke='currentColor' stroke-opacity='.15'/>{paths}</svg>")
    return f"<div style='display:flex;gap:6px;margin:4px 0 4px 1em'>{svg}{_range_label(low, high, log)}</div>"
