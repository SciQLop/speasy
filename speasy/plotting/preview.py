"""Small previews shown in SpeasyVariable's Jupyter display: an SVG line plot, or a heatmap image for spectrograms.

Plain numpy instead of matplotlib: a notebook redraws them on every display and saves them in the file, so they
must be fast and a few KB. Each pixel column summarises its samples (min and max for lines, mean for heatmaps),
so the cost and the size stay flat however long the variable is.
"""
import base64
import struct
import zlib
from html import escape
from typing import Optional, Sequence

import numpy as np

WIDTH, HEIGHT, MARGIN = 300, 60, 2
MAX_LINES = 8
_COLORS = ("#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd", "#8c564b", "#e377c2", "#7f7f7f")
_VIRIDIS_ANCHORS = np.array([(68, 1, 84), (72, 40, 120), (62, 74, 137), (49, 104, 142), (38, 130, 142),
                             (31, 158, 137), (53, 183, 121), (110, 206, 88), (181, 222, 43), (253, 231, 37)])


def _viridis(count: int) -> np.ndarray:
    steps, anchors = np.linspace(0, 1, count), np.linspace(0, 1, len(_VIRIDIS_ANCHORS))
    return np.stack([np.interp(steps, anchors, _VIRIDIS_ANCHORS[:, c]) for c in range(3)], axis=1).round()


# Palette index 0 is transparent (gaps), 1..255 run through viridis.
_PALETTE = np.vstack([[0, 0, 0], _viridis(255)]).astype(np.uint8)


def _numeric(values: np.ndarray, log: bool) -> Optional[np.ndarray]:
    if not np.issubdtype(values.dtype, np.number):
        return None
    values = values.astype(float)
    if log:
        with np.errstate(divide="ignore", invalid="ignore"):
            values = np.log10(np.where(values > 0, values, np.nan))
    return values


def _pixel_positions(time: np.ndarray) -> np.ndarray:
    t = time.astype("datetime64[ns]").astype(np.int64).astype(float)
    return (t - t[0]) / max(t[-1] - t[0], 1.) * (WIDTH - 1)


def _gap_threshold(x: np.ndarray) -> float:
    """Samples further apart than this are not joined: three usual steps, and never less than a pixel."""
    steps = np.diff(x)
    steps = steps[steps > 0]
    return max(3 * float(np.median(steps)), 1.) if steps.size else np.inf


def _finite_range(values: np.ndarray):
    finite = values[np.isfinite(values)]
    return (float(finite.min()), float(finite.max())) if finite.size else None


def _with_range(image: str, low: float, high: float, log: bool) -> str:
    def shown(v):
        return f"{10 ** v:.3g}" if log else f"{v:.3g}"
    scale = " (log)" if log else ""
    label = (f"<div style='font-size:.8em;opacity:.7;line-height:{HEIGHT // 2}px'>"
             f"{shown(high)}{scale}<br>{shown(low)}</div>")
    return f"<div style='display:flex;gap:6px;margin:4px 0 4px 1em'>{image}{label}</div>"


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


def sparkline_svg(time: np.ndarray, values: np.ndarray, labels: Sequence[str] = (), log: bool = False) -> str:
    """An SVG line preview with its value range, or "" when there is no line to draw."""
    columns = _numeric(values, log) if len(time) >= 2 and values.ndim <= 2 else None
    if columns is None:
        return ""
    columns = columns.reshape(len(columns), -1)
    value_range = _finite_range(columns) if columns.shape[1] <= MAX_LINES else None
    if value_range is None:
        return ""
    low, high = value_range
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
    return _with_range(svg, low, high, log)


def _pixel_columns(x: np.ndarray, z: np.ndarray, gap: float) -> np.ndarray:
    """One row of bins per pixel: the mean of the samples inside it, else the last sample before it if it is
    near enough, else NaN."""
    pixels = np.arange(WIDTH)
    last = np.searchsorted(x, pixels + 1, side="left") - 1
    near = (last >= 0) & (pixels - x[np.maximum(last, 0)] <= gap)
    columns = np.full((WIDTH, z.shape[1]), np.nan)
    columns[near] = z[last[near]]
    pixel = x.astype(int)
    starts = np.flatnonzero(np.diff(pixel, prepend=-1))
    finite = np.isfinite(z)
    with np.errstate(divide="ignore", invalid="ignore"):
        columns[pixel[starts]] = (np.add.reduceat(np.where(finite, z, 0.), starts)
                                  / np.add.reduceat(finite, starts))
    return columns


def _rows_top_down(axis_values: np.ndarray, bins: int) -> np.ndarray:
    """Bin index for each image row, highest axis value on top.

    simplify: rows follow bin order and ignore the bins' spacing; a real y axis needs the bin edges.
    """
    reference = axis_values if axis_values.ndim == 1 else axis_values[0]
    descending = reference.shape == (bins,) and reference[0] > reference[-1]
    upward = np.arange(bins)[::-1] if descending else np.arange(bins)
    return upward[np.linspace(0, bins - 1, HEIGHT).round().astype(int)][::-1]


def _png(indices: np.ndarray) -> bytes:
    """An 8-bit palette PNG (https://www.w3.org/TR/png/) using _PALETTE, index 0 transparent."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    height, width = indices.shape
    raw = b"".join(b"\x00" + row.tobytes() for row in indices)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 3, 0, 0, 0))
            + chunk(b"PLTE", _PALETTE.tobytes()) + chunk(b"tRNS", b"\x00")
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def heatmap_html(time: np.ndarray, values: np.ndarray, axis_values: np.ndarray, log: bool = False) -> str:
    """A heatmap preview of a (time, bins) array with its colour range, or "" when there is nothing to draw."""
    z = _numeric(values, log) if len(time) >= 2 and values.ndim == 2 else None
    if z is None or _finite_range(z) is None:
        return ""
    x = _pixel_positions(time)
    image = _pixel_columns(x, z, _gap_threshold(x))[:, _rows_top_down(np.asarray(axis_values), z.shape[1])].T
    finite = np.isfinite(image)
    if not finite.any():
        return ""
    # Percentiles of the image, not min/max: a few outliers would otherwise squash every other colour.
    low, high = (float(v) for v in np.percentile(image[finite], [1, 99]))
    scaled = np.clip((image - low) / ((high - low) or 1.), 0, 1)
    with np.errstate(invalid="ignore"):
        indices = np.where(finite, 1 + np.round(scaled * 254), 0)
    encoded = base64.b64encode(_png(indices.astype(np.uint8))).decode()
    return _with_range(f"<img width='{WIDTH}' height='{HEIGHT}' src='data:image/png;base64,{encoded}'/>",
                       low, high, log)
