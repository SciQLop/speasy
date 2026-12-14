"""HTML building blocks for the ``_repr_html_`` methods Jupyter uses to display speasy objects.

Standard library only: the inventory modules import this before any product module is loaded.
"""
from html import escape
from itertools import islice
from typing import Any, Iterable, Sequence, Tuple

MAX_ROWS = 50
MAX_CELL_CHARS = 200

_STYLE = ("<style>"
          ".spz-repr{font-family:var(--jp-code-font-family,monospace);font-size:.9em;line-height:1.4}"
          ".spz-repr table{border-collapse:collapse;margin:2px 0 2px 1em}"
          ".spz-repr th,.spz-repr td{text-align:left!important;padding:1px 10px 1px 0;vertical-align:top}"
          ".spz-repr th{opacity:.7;font-weight:normal}"
          ".spz-repr thead th{font-weight:bold;opacity:1}"
          ".spz-repr summary{cursor:pointer}"
          ".spz-repr .spz-more{opacity:.7;margin-left:1em}"
          "</style>")


def _cell(value: Any) -> str:
    text = str(value)
    if len(text) > MAX_CELL_CHARS:
        text = text[:MAX_CELL_CHARS] + "…"
    return escape(text)


def _more_note(total: int, shown: int) -> str:
    return f"<div class='spz-more'>… {total - shown} more</div>" if total > shown else ""


def fields(rows: Iterable[Tuple[str, Any]]) -> str:
    """A two-column label/value table."""
    body = "".join(f"<tr><th>{escape(str(label))}</th><td>{_cell(value)}</td></tr>" for label, value in rows)
    return f"<table>{body}</table>"


def grid(header: Sequence[str], rows: Iterable[Sequence[Any]], total: int) -> str:
    """A table with a header row; only the first MAX_ROWS of ``rows`` are read, so they can be generated lazily."""
    head = "".join(f"<th>{escape(str(h))}</th>" for h in header)
    body = "".join("<tr>" + "".join(f"<td>{_cell(v)}</td>" for v in row) + "</tr>"
                   for row in islice(rows, MAX_ROWS))
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>" + _more_note(total, MAX_ROWS)


def time_span(ranges: Sequence[Any]) -> str:
    """First start to last stop of DateTimeRange-like objects."""
    if not ranges:
        return "empty"
    return f"{min(r.start_time for r in ranges).isoformat()} -> {max(r.stop_time for r in ranges).isoformat()}"


def section(title: str, content: str, count: int, expanded: bool = False) -> str:
    """A collapsible block; empty when there is nothing to show."""
    if not count:
        return ""
    return f"<details{' open' if expanded else ''}><summary>{escape(title)} ({count})</summary>{content}</details>"


def meta_section(meta: Iterable[Tuple[str, Any]]) -> str:
    """Collapsed metadata, without speasy's own ``__spz_*__`` bookkeeping that some providers copy into it."""
    rows = [(key, value) for key, value in meta if not str(key).startswith('__')]
    return section("Meta", fields(rows), len(rows))


def card(kind: str, name: str, *parts: str) -> str:
    return (f"<div class='spz-repr'>{_STYLE}<div><strong>{escape(kind)}</strong> {escape(str(name))}</div>"
            + "".join(parts) + "</div>")
