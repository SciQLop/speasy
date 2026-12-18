"""
.. testsetup:: *

   from speasy.core.direct_archive_downloader.direct_archive_downloader import *
"""
import logging
import re
from collections import defaultdict
from datetime import timedelta, datetime
from functools import partial
from typing import Dict, List, Callable, Tuple

from dateutil.relativedelta import relativedelta

from speasy.core import make_utc_datetime, AnyDateTimeType
from speasy.core.cache import CacheCall
from speasy.core.any_files import list_files as list_remote_files
from speasy.core.codecs import get_codec
from speasy.core.span_utils import intersects
from speasy.products import SpeasyVariable
from speasy.products.variable import merge
from speasy.core.algorithms import randomized_map

log = logging.getLogger(__name__)

# Change to this when we drop Python 3.8
# FileLoaderCallable = Callable[[str | None, str, ...], SpeasyVariable | None]
FileLoaderCallable = Callable[..., SpeasyVariable | None]


def apply_date_format(txt: str, date: datetime) -> str:
    if date.hour // 12:
        p = 'PM'
    else:
        p = 'AM'
    return txt.format(Y=date.year, y=date.year % 100, M=date.month, D=date.day, H=date.hour,
                      j=date.timetuple().tm_yday, I=date.hour % 12,
                      p=p)


@CacheCall(cache_retention=timedelta(hours=12), is_pure=True)
def _read_cdf(url: str | None, variable: str, master_cdf_url: str | None = None) -> SpeasyVariable | None:
    if url is None:
        return None
    return get_codec('application/x-cdf').load_variable(file=url, variable=variable, master_cdf_url=master_cdf_url,
                                                        cache_remote_files=True)


_DIGITS = re.compile(r'(\d+)')


def _natural_order(file_name: str) -> List[Tuple[int, int | str]]:
    """Sort key comparing digit runs as numbers, so 'f_v10.cdf' comes after 'f_v9.cdf'.

    The leading rank keeps numbers and text from ever being compared to each other.

    Examples
    --------
    >>> max(['f_v9.cdf', 'f_v10.cdf'], key=_natural_order)
    'f_v10.cdf'
    """
    return [(1, int(chunk)) if chunk.isdigit() else (0, chunk) for chunk in _DIGITS.split(file_name)]


def _build_url(url_pattern: str, date: datetime, use_file_list=False, force_refresh=False,
               prefer_cache=False) -> str | None:
    base_ulr = apply_date_format(url_pattern, date)
    if not use_file_list:
        return base_ulr
    folder_url, rx = base_ulr.rsplit('/', 1)
    files = list_remote_files(folder_url, re.compile(rx), force_refresh=force_refresh, prefer_cache=prefer_cache)
    if len(files):
        return '/'.join((folder_url, max(files, key=_natural_order)))
    return None


def spilt_range(split_frequency: str, start_time: AnyDateTimeType, stop_time: AnyDateTimeType):
    """Given a split frequency (daily, yearly) and a time range, generate the list of start time of each fragment given
    a split frequency (daily, yearly) and a time range to split.

    Parameters
    ----------
    split_frequency : str
        Fragments spilt frequency (daily, monthly, yearly)
    start_time : AnyDateTimeType
        Time range start
    stop_time : AnyDateTimeType
        Time range stop

    Returns
    -------
    List[datetime]
        Ordered list of start time of each fragment composing the given input range

    Examples
    --------
    >>> spilt_range('daily', "2018-01-02", "2018-01-03")
    [datetime.datetime(2018, 1, 2, 0, 0, tzinfo=datetime.timezone.utc), datetime.datetime(2018, 1, 3, 0, 0, tzinfo=datetime.timezone.utc)]
    """
    start: datetime = make_utc_datetime(start_time)
    stop: datetime = make_utc_datetime(stop_time)
    if split_frequency.lower() == "daily":
        start = start.replace(hour=0, minute=0, second=0, microsecond=0)
        return [start + timedelta(days=d) for d in range((stop - start).days + 1)]
    if split_frequency.lower() == "monthly":
        start = start.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        # relativedelta's months field only holds the months left over after whole years
        elapsed = relativedelta(stop, start)
        return [start + relativedelta(months=m) for m in range(elapsed.years * 12 + elapsed.months + 1)]
    if split_frequency.lower() == "yearly":
        start = start.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
        return [start + relativedelta(years=y) for y in range(relativedelta(stop, start).years + 1)]
    if split_frequency.lower() == "none":
        return [start]
    raise ValueError(f"Unknown split {split_frequency!r}: use daily, monthly, yearly or none")


_ONE_PERIOD = {'daily': relativedelta(days=1), 'monthly': relativedelta(months=1), 'yearly': relativedelta(years=1)}


def _folder_dates(split_frequency: str, start: datetime, stop: datetime, list_next_folder: bool,
                  list_previous_folder: bool) -> List[datetime]:
    """The dates whose folders hold the files of [start, stop], extended one period on each side when asked."""
    one_period = _ONE_PERIOD.get(split_frequency.lower(), relativedelta())
    if list_next_folder:
        stop = stop + one_period
    if list_previous_folder:
        start = start - one_period
    return spilt_range(split_frequency, start, stop)


def _names_hold_only_starts(fname_regex: str | re.Pattern) -> bool:
    return 'stop' not in re.compile(fname_regex).groupindex


def _end_at_next_start(ranges: List[Tuple[str, Tuple[datetime, datetime | None]]]) -> List[
        Tuple[str, Tuple[datetime, datetime | None]]]:
    """Ranges sorted by start; a file with no stop ends where the next one starts, whichever folder holds it."""
    next_starts = [start for _, (start, _) in ranges[1:]] + [None]
    return [(f, (s, e if e is not None else next_start)) for (f, (s, e)), next_start in zip(ranges, next_starts)]


def _parse_date(date: str | datetime, date_format: str | None = None) -> datetime | None:
    if isinstance(date, datetime) or date_format is None:
        return make_utc_datetime(date)
    return make_utc_datetime(datetime.strptime(date, date_format))


def _group_by_time_range(files: List[re.Match]) -> Dict[Tuple[str, str | None], List[re.Match]]:
    grouped = defaultdict(list)
    for file in files:
        groups = file.groupdict()
        grouped[(groups['start'], groups.get('stop'))].append(file)
    return grouped


def _warn_about_undecidable_duplicates(grouped: Dict[Tuple[str, str | None], List[re.Match]]) -> None:
    duplicated = [group for group in grouped.values() if len(group) > 1]
    if duplicated:
        example = sorted(file.string for file in duplicated[0])
        log.warning(
            f"{len(duplicated)} time range(s) are covered by more than one file, for instance "
            f"{example}, and fname_regex declares no (?P<version>...) group to tell which one "
            f"supersedes the others. All of them are loaded and merged, which keeps whichever "
            f"holds the most records. Add a version group to always get the newest file.")


def _drop_superseded_versions(files: List[re.Match]) -> List[re.Match]:
    """Keeps only the newest file of each time range, when fname_regex declares a 'version' group.

    Without that group nothing says which of two files covering the same range supersedes the
    other, so they are all kept, left to merge(), and reported.
    """
    if not files:
        return files
    grouped = _group_by_time_range(files)
    if 'version' not in files[0].groupdict():
        _warn_about_undecidable_duplicates(grouped)
        return files
    return [max(group, key=lambda file: _natural_order(file.groupdict()['version']))
            for group in grouped.values()]


@CacheCall(cache_retention=timedelta(hours=24), is_pure=True)
def map_ranges(url, fname_regex: str | re.Pattern, date_format: str | None = None) -> List[
    Tuple[str, Tuple[datetime, datetime]]]:
    if type(fname_regex) is str:
        fname_regex = re.compile(fname_regex)
    files: List[re.Match] = _drop_superseded_versions(list(
        filter(lambda m: m is not None, map(fname_regex.match,
                                            list_remote_files(url.rsplit('/', 1)[0],
                                                       re.compile(url.rsplit('/', 1)[1]))))))
    dated = _dated(files, date_format)
    if dated and dated[0][2] is not None:
        ranges = [(file.string, (start, stop)) for file, start, stop in dated]
    else:
        # a file ends where the next one starts, which only holds once they are in
        # chronological order -- a directory listing is alphabetical, which is not the same
        dated = sorted(dated, key=lambda d: d[1])
        start_dates = [start for _, start, _ in dated] + [None]
        ranges = list(zip([file.string for file, _, _ in dated], zip(start_dates, start_dates[1:])))
    return sorted(ranges, key=lambda r: r[1][0])


def _dated(files: List[re.Match], date_format: str | None) -> List[Tuple[re.Match, datetime, datetime | None]]:
    """Each file with the start and stop dates of its name; a name holding no valid date is skipped.

    CDAWeb lists voyager2_48s_mag_19840532_v02.cdf: one such name must not fail every request of its folder.
    """
    dated = []
    for file in files:
        groups = file.groupdict()
        try:
            dated.append((file, _parse_date(groups['start'], date_format),
                          _parse_date(groups['stop'], date_format) if groups.get('stop') else None))
        except ValueError as e:
            log.warning(f"Skipping {file.string}: its name does not hold a valid date ({e})")
    return dated


def filter_ranges(ranges: List[Tuple[str, Tuple[datetime, datetime]]], start: AnyDateTimeType,
                  stop: AnyDateTimeType) -> List[str]:
    """Given a list of (file, (start, stop)) tuples, filter those that overlap with the specified time range.
    Parameters
    ----------
    ranges : List[Tuple[str, Tuple[datetime, datetime]]]
        List of (file, (start, stop)) tuples sorted by start time of each range in ascending order.
    start : AnyDateTimeType
        Time range start
    stop : AnyDateTimeType
        Time range stop
    Returns
    -------
    List[str]
        List of files that overlap with the specified time range.
    """
    start = make_utc_datetime(start)
    stop = make_utc_datetime(stop)
    keep = []
    for f, (s, e) in ranges:
        if e is None:
            e = max(stop, s)
        if intersects((start, stop), (s, e)):
            keep.append(f)
        elif len(keep) and stop < s:
            break
    return keep


class RandomSplitDirectDownload:

    @staticmethod
    def overlaps_range(range_start, range_stop, start, stop, version=None):
        start = make_utc_datetime(start)
        stop = make_utc_datetime(stop)
        if start == stop:
            return range_start <= start and range_stop >= stop
        return intersects((start, stop), (range_start, range_stop))

    @staticmethod
    def list_files(split_frequency, url_pattern: str, start_time: AnyDateTimeType, stop_time: AnyDateTimeType,
                   fname_regex: str, date_format=None, force_refresh=False, prefer_cache=False,
                   list_next_folder=False) -> List[str]:

        start_time = make_utc_datetime(start_time)
        stop_time = make_utc_datetime(stop_time)
        # a file named with its start only can cover the beginning of the next period: list the previous folder too
        # simplify: one period back; a file spanning more than a whole period would still be missed
        only_starts = _names_hold_only_starts(fname_regex)
        ranges = []
        for start in _folder_dates(split_frequency, start_time, stop_time, list_next_folder, only_starts):

            base_ulr = apply_date_format(url_pattern, start)
            folder_url, folder_regex = base_ulr.rsplit('/', 1)

            if force_refresh:
                # map_ranges cannot pass it on: CacheCall owns the force_refresh keyword and keeps
                # it for itself, so the listing map_ranges reads is refreshed from here instead.
                list_remote_files(folder_url, re.compile(folder_regex), force_refresh=True)

            ranges += [(f'{folder_url}/{f}', r) for f, r in map_ranges(
                base_ulr, fname_regex=fname_regex, date_format=date_format, force_refresh=force_refresh,
                prefer_cache=prefer_cache)]
        return filter_ranges(_end_at_next_start(sorted(ranges, key=lambda r: r[1][0])), start_time, stop_time)

    @staticmethod
    def get_product(url_pattern: str, variable: str, start_time: AnyDateTimeType, stop_time: AnyDateTimeType,
                    fname_regex: str, split_frequency: str = "daily", date_format=None,
                    file_reader: FileLoaderCallable = _read_cdf, list_next_folder=False,
                    **kwargs) -> SpeasyVariable | None:

        # kept in kwargs on purpose: they must also reach the file reader's own cache
        force_refresh = kwargs.get('force_refresh', False)
        prefer_cache = kwargs.get('prefer_cache', False)
        downloader = lambda force_refresh: merge(
            randomized_map(
                partial(file_reader, variable=variable, **kwargs),
                RandomSplitDirectDownload.list_files(split_frequency=split_frequency,
                                                     url_pattern=url_pattern,
                                                     start_time=start_time, stop_time=stop_time,
                                                     fname_regex=fname_regex,
                                                     date_format=date_format,
                                                     force_refresh=force_refresh,
                                                     prefer_cache=prefer_cache,
                                                     list_next_folder=list_next_folder
                                                     )
            )
        )

        try:
            v = downloader(force_refresh=force_refresh)
        except IOError as e:
            if isinstance(e, FileNotFoundError) or '404' in str(e):
                # try once more forcing a refresh of the file list cache in case file names have changed recently
                # this could happen for example when a new version of the data is released
                v = downloader(force_refresh=True)
            else:
                raise e
        if v is not None:
            return v[make_utc_datetime(start_time):make_utc_datetime(stop_time)]
        return None


class RegularSplitDirectDownload:

    @staticmethod
    def get_product(url_pattern: str, variable: str, start_time: AnyDateTimeType,
                    stop_time: AnyDateTimeType, use_file_list: bool = False, split_frequency: str = "daily",
                    file_reader: FileLoaderCallable = _read_cdf,
                    **kwargs) -> \
        SpeasyVariable | None:
        # kept in kwargs on purpose: they must also reach the file reader's own cache
        force_refresh = kwargs.get('force_refresh', False)
        prefer_cache = kwargs.get('prefer_cache', False)
        v = merge(randomized_map(
            lambda date: file_reader(_build_url(url_pattern, date, use_file_list=use_file_list,
                                                force_refresh=force_refresh, prefer_cache=prefer_cache),
                                     variable=variable, **kwargs),
            spilt_range(split_frequency=split_frequency, start_time=start_time, stop_time=stop_time)))
        if v is not None:
            return v[make_utc_datetime(start_time):make_utc_datetime(stop_time)]
        return None


def _unknown_split_rule(split_rule: str) -> ValueError:
    return ValueError(f"split_rule '{split_rule}' is not supported, expected one of: regular, random")


def first_file(url_pattern: str, split_rule: str, start_time: AnyDateTimeType, stop_time: AnyDateTimeType,
               use_file_list: bool = False, split_frequency: str = "daily", fname_regex: str | None = None,
               date_format=None, list_next_folder=False, **kwargs) -> str | None:
    """URL of the first file this archive would read for that range, None when it resolves none.

    Lets a caller look at one real file -- its variable list, its metadata -- without loading data.
    """
    if split_rule.lower() == "random":
        files = RandomSplitDirectDownload.list_files(split_frequency=split_frequency, url_pattern=url_pattern,
                                                     start_time=start_time, stop_time=stop_time,
                                                     fname_regex=fname_regex, date_format=date_format,
                                                     list_next_folder=list_next_folder)
        return files[0] if len(files) else None
    if split_rule.lower() == "regular":
        urls = (_build_url(url_pattern, date, use_file_list=use_file_list)
                for date in spilt_range(split_frequency=split_frequency, start_time=start_time,
                                        stop_time=stop_time))
        return next(filter(None, urls), None)
    raise _unknown_split_rule(split_rule)


def get_product(url_pattern: str, split_rule: str, variable: str, start_time: AnyDateTimeType,
                stop_time: AnyDateTimeType, use_file_list: bool = False, file_reader: FileLoaderCallable = _read_cdf,
                codec: str | None = None,
                **kwargs) -> SpeasyVariable | None:
    if codec is not None:
        selected_codec = get_codec(codec)

        def file_reader(url, variable, **kw):   # url-first adapter -> codec's variable-first load_variable
            if url is None:
                return None
            return selected_codec.load_variable(file=url, variable=variable, cache_remote_files=True, **kw)
    if split_rule.lower() == "regular":
        return RegularSplitDirectDownload.get_product(url_pattern, variable, start_time, stop_time,
                                                      use_file_list, file_reader=file_reader, **kwargs)
    if split_rule.lower() == "random":
        return RandomSplitDirectDownload.get_product(url_pattern, variable, start_time, stop_time,
                                                     file_reader=file_reader, **kwargs)
    raise _unknown_split_rule(split_rule)
