from speasy.core.datetime_range import DateTimeRange
from .base_product import SpeasyProduct
from typing import TYPE_CHECKING, List
from speasy.core import all_of_type, html_repr, listify

if TYPE_CHECKING:
    import pandas as pds


def _all_are_datetime_ranges(dt_list):
    return all_of_type(dt_list, DateTimeRange)


class TimeTable(SpeasyProduct):
    """A TimeTable is basically a collection of DateTimeRange

    """
    __slots__ = ['name', 'meta', '_storage']

    def __init__(self, name: str, meta: dict = None, dt_ranges: List[DateTimeRange] = None):
        super().__init__()
        self.name = name
        self.meta = meta or {}
        self._storage = dt_ranges or []
        if not _all_are_datetime_ranges(self._storage):
            raise TypeError(f"You must provide a list of {DateTimeRange}")

    def __getitem__(self, index):
        return self._storage[index]

    def __len__(self):
        return len(self._storage)

    def __iter__(self):
        return self._storage.__iter__()

    def append(self, dt_range: DateTimeRange or List[DateTimeRange]):
        dt_range = listify(dt_range)
        if not _all_are_datetime_ranges(dt_range):
            raise TypeError(
                f"You must provide a {DateTimeRange} or a List of {DateTimeRange} instead of {type(dt_range)}")
        self._storage += dt_range

    def __iadd__(self, other: DateTimeRange or List[DateTimeRange]):
        self.append(other)
        return self

    def pop(self, index=-1):
        return self._storage.pop(index)

    def to_dataframe(self) -> "pds.DataFrame":
        import pandas as pds
        return pds.DataFrame(columns=['start_time', 'stop_time'], data=[(*r,) for r in self])

    def __repr__(self):
        return f"<TimeTable: {self.name} | {len(self)} ranges>"

    def _repr_html_(self) -> str:
        rows = ((r.start_time, r.stop_time) for r in self._storage)
        return html_repr.card(
            "TimeTable", self.name,
            html_repr.fields([("Ranges", len(self)), ("Span", html_repr.time_span(self._storage))]),
            html_repr.meta_section(self.meta.items()),
            html_repr.section("Ranges", html_repr.grid(("Start", "Stop"), rows, len(self)), len(self)))
