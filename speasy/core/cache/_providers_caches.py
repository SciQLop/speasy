import logging
import warnings
import math
from contextlib import contextmanager
import numpy as np
from datetime import datetime, timedelta, timezone
from functools import wraps
from typing import List, NamedTuple, Tuple, Optional, Union

from speasy import SpeasyVariable
from speasy.core import progress_bar, randomized_map
from speasy.core.datetime_range import DateTimeRange
from speasy.core.inventory.indexes import ParameterIndex
from speasy.products.variable import merge as merge_variables, to_dictionary, from_dictionary
from ._request_locker import PendingRequest, lock_expiry, release_lock, wait_for_lock
from ._instance import _cache
from .cache import CacheItem, Cache, add_or_get
from ..platform import is_running_on_wasm

log = logging.getLogger(__name__)

CACHE_ALLOWED_KWARGS = ['disable_cache', 'prefer_cache', 'force_refresh']

# A fragment ending after the dataset's coverage end can still receive data (AMDA appends without changing
# lastModificationDate), so it is only kept this long.
# simplify: fixed for every provider; make it per provider when one updates much faster or slower than hourly.
PROVISIONAL_FRAGMENT_LIFETIME = timedelta(hours=1)

# AMDA pads coverage gaps with a couple of all-NaN rows; real data has many
# more finite rows than that. Scanning only up to this many rows keeps
# _is_empty() cheap on the hot read path for legitimately large fragments.
_EMPTY_SCAN_ROW_LIMIT = 64


def _is_empty(data) -> bool:
    """True when a cached fragment's payload holds no usable data: zero rows,
    or (for a small fragment) every value is non-finite (NaN/inf).

    Used to detect cache entries broken by a since-fixed bug that wrote
    permanent empty/NaN-padded fragments (see DISCARD_RULES). Must never
    flag finite data (e.g. a short but real ephemeris fragment) as empty.
    """
    if not isinstance(data, dict):
        # A CacheCall payload, or a pre-"dict repr" entry that stored a
        # SpeasyVariable object directly (indexing one raises ValueError).
        # Not our dict format -> can't judge -> never discard.
        return False
    try:
        n_rows = len(data["axes"][0]["values"])
        values = data["values"]["values"]
    except (KeyError, IndexError, TypeError, ValueError):
        return False  # not a SpeasyVariable dict (e.g. a CacheCall payload) -> never discard
    if n_rows == 0:
        return True
    if n_rows > _EMPTY_SCAN_ROW_LIMIT:
        return False  # assume real data, skip the scan (hot-path perf)
    try:
        if not np.issubdtype(values.dtype, np.floating):
            return False  # ints/datetimes can't be NaN-empty
        return not np.isfinite(values).any()
    except (TypeError, AttributeError):
        return False


# (min_epoch, predicate): an entry written before min_epoch for which predicate(data)
# is True is treated as broken -> refetched. Grows when new broken-entry classes are found.
DISCARD_RULES = (
    # Up to 1.8.1 a chunked AMDA download could silently drop a failed chunk and get the hole
    # cached as empty fragments, so no empty written before 1.8.2 can be trusted.
    (1_008_002, _is_empty),
)


def _should_discard(item: CacheItem, extra_rules=()) -> bool:
    epoch = getattr(item, "cache_epoch", 0)
    return any(epoch < min_epoch and predicate(item.data)
               for min_epoch, predicate in (*DISCARD_RULES, *extra_rules))


def lower_hour_bound(dt: datetime, factor: int):
    return math.floor(dt.hour / factor) * factor


def upper_hour_bound(dt: datetime, factor: int):
    offset = int(bool(dt - dt.replace(minute=0, second=0, microsecond=0)))
    return max(math.ceil((dt.hour + offset) / factor), 1) * factor


def round_for_cache(dt_range: DateTimeRange, fragment_hours: int):
    start_time = dt_range.start_time.replace(hour=lower_hour_bound(dt_range.start_time, fragment_hours), minute=0,
                                             second=0, microsecond=0)
    stop_time = dt_range.stop_time.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(
        hours=upper_hour_bound(dt_range.stop_time, fragment_hours))
    return DateTimeRange(start_time, stop_time)


def is_up_to_date(item: CacheItem, version):
    if item.is_expired():
        return False
    try:
        return (item.version is None) or (item.version >= version)
    except TypeError:
        # Cache entries live for years and older Speasy versions stored other
        # version types (e.g. datetime before v1.7.0); incomparable means outdated.
        return False


def _fragment_lifetime(fragment_end: datetime, coverage_end: Optional[datetime], lifetime):
    if coverage_end is not None and fragment_end > coverage_end:
        return PROVISIONAL_FRAGMENT_LIFETIME if lifetime is None else min(lifetime, PROVISIONAL_FRAGMENT_LIFETIME)
    return lifetime


def _coverage_end(provider, product) -> Optional[datetime]:
    parameter_range = getattr(provider, "parameter_range", None)
    coverage = parameter_range(product) if parameter_range is not None else None
    return coverage.stop_time if coverage is not None else None


def group_fragments_if(fragments, predicate):
    merged = []
    if len(fragments):
        merged = [[fragments[0]]]
        for fragment in fragments[1:]:
            if predicate(merged[-1][-1], fragment):
                merged[-1].append(fragment)
            else:
                merged.append([fragment])
    return merged


def group_contiguous_fragments(fragments, duration):
    return group_fragments_if(fragments, lambda previous, current: (previous + (duration * 1.5)) > current)


def filter_requests_for_me(requests: List[Union[PendingRequest, SpeasyVariable]], fragments: List[datetime]) -> List[
    datetime]:
    return [fragment for request, fragment in zip(requests, fragments) if
            isinstance(request, PendingRequest) and request.is_from_current_thread]


def filter_requests_locked_by_others(requests: List[Union[PendingRequest, SpeasyVariable]],
                                     fragments: List[datetime]) -> List[datetime]:
    return [fragment for request, fragment in zip(requests, fragments) if
            isinstance(request, PendingRequest) and not request.is_from_current_thread]


def _split_taken_over(fragments: List[datetime], waited: list) -> Tuple[list, List[datetime]]:
    """Splits what waiting on other threads gave: data (or None), and the fragments whose dead lock this thread took
    over and must now fetch."""
    taken_over = [fragment for fragment, result in zip(fragments, waited) if isinstance(result, PendingRequest)]
    return [result for result in waited if not isinstance(result, PendingRequest)], taken_over


def _trim_to_range(chunk: Union[SpeasyVariable, PendingRequest], dt_range: DateTimeRange):
    if not isinstance(chunk, SpeasyVariable):
        return chunk
    trimmed = chunk[dt_range.start_time:dt_range.stop_time]
    # A view would keep the whole fragment alive, margins included; copying the kept part lets it be freed now.
    return trimmed if len(trimmed) == len(chunk) else trimmed.copy()


def _hand_over_trimmed(chunks: List[Optional[SpeasyVariable]], dt_range: DateTimeRange):
    # Popping leaves merge_variables the only reference to each chunk, so it frees them one by one
    # while filling the result instead of keeping every fragment alive until the end.
    while chunks:
        chunk = chunks.pop()
        if chunk is not None:
            yield chunk[dt_range.start_time:dt_range.stop_time]


def _pop_force_refresh(kwargs: dict) -> bool:
    """Pop force_refresh, and when set make the fetch skip the proxy.

    The proxy is shared by every user: letting clients force it to refetch upstream would be a DoS vector,
    so a forced refresh goes straight to the provider instead."""
    force_refresh = kwargs.pop("force_refresh", False)
    if force_refresh:
        kwargs["disable_proxy"] = True
    return force_refresh


def default_cache_entry_name(prefix: str, product: str, start_time: str, **kwargs):
    return f"{prefix}/{product}/{start_time}"


def product_name(product: Union[str, ParameterIndex]) -> str:
    if type(product) is str:
        return product
    elif isinstance(product, ParameterIndex):
        return product.spz_uid()
    else:
        raise TypeError(f'Product must either be str or ParameterIndex got {type(product)}')


class _Cacheable:
    def __init__(self, prefix, cache_instance: Optional[Cache] = None, start_time_arg='start_time',
                 stop_time_arg='stop_time',
                 version=None,
                 fragment_hours=lambda x: 1, cache_margins=1.2, leak_cache=False, entry_name=default_cache_entry_name,
                 deduplication_timeout=600, discard_rules=()
                 ):
        self.start_time_arg = start_time_arg
        self.stop_time_arg = stop_time_arg
        self.version = (lambda x, y: 0) if version is None else version
        self.fragment_hours = fragment_hours
        self.cache_margins = cache_margins
        self.cache: Cache = cache_instance or _cache
        self.prefix = prefix
        self.leak_cache = leak_cache
        self.entry_name = entry_name
        self.deduplication_timeout = deduplication_timeout
        # DISCARD_RULES that only apply to this cache
        self.discard_rules = discard_rules

    def add_to_cache(self, variable: Optional[SpeasyVariable], fragments, product: str, fragment_duration: timedelta,
                     version,
                     lifetime=None,
                     coverage_end: Optional[datetime] = None,
                     **kwargs) -> Optional[SpeasyVariable]:
        """Add a variable to the cache, splitting it into fragments. If the variable is None, nothing is added to the cache.
        Parameters
        ----------
        variable : Optional[SpeasyVariable]
            The variable to add to the cache. If None, nothing is added to the cache.
        fragments : List[datetime]
            The list of fragment start times.
        product : str
            The product name.
        fragment_duration : timedelta
            The duration of each fragment.
        version : any
            The version to store with the cache entry.
        lifetime : Optional[timedelta]
            The lifetime of the cache entry. If None, the entry does not expire.
        coverage_end : Optional[datetime]
            The end of the product's coverage. Fragments ending after it only live PROVISIONAL_FRAGMENT_LIFETIME.
        **kwargs : dict
            Additional keyword arguments to pass to the entry_name function.
        Returns
        -------
        Optional[SpeasyVariable]
            The variable that was added to the cache, or None if the variable was None.
        """
        if variable is None:
            # Nothing is cached for "no data": release our locks or other callers wait deduplication_timeout.
            self.release_locks(fragments, product, **kwargs)
            return None
        try:
            for fragment in fragments:
                # simplify: not in a transaction, which would make every process wait for this write. If another one
                # takes over right here, its data gets replaced by ours, a few minutes older.
                if not self._can_write(fragment, product, **kwargs):
                    continue
                fragment_end = fragment + fragment_duration
                self.set_cache_entry(fragment, product,
                                     CacheItem(to_dictionary(variable[fragment:fragment_end]), version,
                                               lifetime=_fragment_lifetime(fragment_end, coverage_end, lifetime)),
                                     **kwargs)
        except OSError as e:
            # e.g. a full disk: the data is already downloaded, only caching it failed
            warnings.warn(f"Could not cache {product}: {e}", UserWarning)
            self.release_locks(fragments, product, **kwargs)
        return variable

    def _can_write(self, fragment, product, **kwargs) -> bool:
        """False once another thread took the fragment over: its data is newer, or about to be."""
        entry = self.get_cache_entry(fragment, product, **kwargs)
        return entry is None or (isinstance(entry, PendingRequest) and entry.is_from_current_thread)

    def set_cache_entry(self, fragment, product: str, entry, **kwargs):
        key = self.entry_name(self.prefix, product, fragment.isoformat(), **kwargs)
        self.cache[key] = entry

    def get_cache_entry(self, fragment: datetime, product, **kwargs):
        key = self.entry_name(self.prefix, product, fragment.isoformat(), **kwargs)
        return self.cache.get(key, None)

    def drop_cache_entry(self, fragment: datetime, product, **kwargs):
        key = self.entry_name(self.prefix, product, fragment.isoformat(), **kwargs)
        if key in self.cache:
            self.cache.drop(key)

    def release_locks(self, fragments: List[datetime], product, replace_by=None, **kwargs):
        for fragment in fragments:
            release_lock(self.cache, self.entry_name(self.prefix, product, fragment.isoformat(), **kwargs), replace_by)

    @contextmanager
    def releasing_locks_on_failure(self, fragments: List[datetime], product, **kwargs):
        """Leaving locks behind would make every other caller wait deduplication_timeout for nothing. BaseException:
        in a notebook, the process and its locks survive Ctrl-C."""
        try:
            yield
        except BaseException:
            self.release_locks(fragments, product, **kwargs)
            raise

    def get_or_lock_cache_entry(self, fragment: datetime, product, **kwargs) -> Union[CacheItem, PendingRequest]:
        """Get a cache entry or create a lock for it if it does not exist.
        Parameters
        ----------
        fragment : datetime
            The fragment start time.
        product : str
            The product name.
        **kwargs : dict
            Additional keyword arguments to pass to the entry_name function.
        Returns
        -------
        Union[CacheItem, PendingRequest]
            The cache entry if it exists, or a PendingRequest if it does not.

        Notes
        -----
        The caller is responsible for checking if the returned PendingRequest is from the current thread or not.
        If it is from the current thread, the caller should proceed to fetch the data and update the cache.
        If it is from another thread, the caller should wait for the data to be available in the cache.
        """
        key = self.entry_name(self.prefix, product, fragment.isoformat(), **kwargs)
        # Optimistic lock acquisition: either the cached CacheItem or a PendingRequest, ours or another thread's.
        entry = add_or_get(self.cache, key, PendingRequest(), expire=lock_expiry(self.deduplication_timeout))
        if not isinstance(entry, (CacheItem, PendingRequest)):
            # Something else under a fragment key: replace it by our lock rather than hand it to is_up_to_date().
            self.cache.drop(key)
            entry = add_or_get(self.cache, key, PendingRequest(), expire=lock_expiry(self.deduplication_timeout))
        return entry

    def get_from_cache(self, fragment, product, version, prefer_cache=False, wait_for_pending=True, **kwargs) -> \
        Optional[SpeasyVariable | PendingRequest]:
        """The cached fragment, or None. Waiting on another thread's lock can end with this thread's own lock: the
        owner died or timed out and this thread took over, so the caller must fetch the fragment. Without
        ``wait_for_pending``, a lock is returned as is."""
        entry = self.get_cache_entry(fragment, product, **kwargs)
        if not wait_for_pending and isinstance(entry, PendingRequest):
            return entry
        if isinstance(entry, PendingRequest) and not entry.is_from_current_thread:
            key = self.entry_name(self.prefix, product, fragment.isoformat(), **kwargs)
            entry = wait_for_lock(self.cache, key, entry, self.deduplication_timeout, poll=.001)
            if isinstance(entry, PendingRequest):
                return entry
        if isinstance(entry, CacheItem):
            if (is_up_to_date(entry, version) or prefer_cache) and not _should_discard(entry, self.discard_rules):
                try:
                    return from_dictionary(entry.data)
                except Exception as e:
                    log.warning(f"got an exception {e} while loading fragment {fragment} for {product}")
                    return None
            log.debug(f"Cache entry is outdated")
        return None

    def get_or_lock_from_cache(self, fragment, product, version, prefer_cache=False, force_refresh=False,
                               **kwargs) -> SpeasyVariable | PendingRequest:
        """Get a cache entry or create a lock for it if it does not exist.
        Parameters
        ----------
        fragment : datetime
            The fragment start time.
        product : str
            The product name.
        version : any
            The version to check against the cache entry.
        prefer_cache : bool
            If True, return the cache entry even if it is outdated.
        force_refresh : bool
            If True, lock the entry for a refetch even if it is up-to-date.
        **kwargs : dict
            Additional keyword arguments to pass to the entry_name function.
        Returns
        -------
        Union[SpeasyVariable, PendingRequest]
            The cache entry if it exists and is up-to-date, or a PendingRequest if it does not exist or is outdated.
        Notes
        -----
        The caller is responsible for checking if the returned PendingRequest is from the current thread or not.
        If it is from the current thread, the caller should proceed to fetch the data and update the cache.
        If it is from another thread, the caller should wait for the data to be available in the cache.
        """
        entry = self.get_or_lock_cache_entry(fragment, product, **kwargs)
        if isinstance(entry, PendingRequest):
            return entry
        if not force_refresh and (is_up_to_date(entry, version) or prefer_cache) \
            and not _should_discard(entry, self.discard_rules):
            try:
                return from_dictionary(entry.data)
            except Exception as e:
                log.warning(f"got an exception {e} while loading fragment {fragment} for {product}")
        log.debug("Cache entry is outdated")
        # either outdated or corrupted
        self.drop_cache_entry(fragment, product, **kwargs)
        return self.get_or_lock_cache_entry(fragment, product, **kwargs)

    def fragment_list(self, product, dt_range) -> Tuple[timedelta, List[datetime]]:
        fragment_hours = self.fragment_hours(product)
        cache_dt_range = round_for_cache(dt_range * self.cache_margins, fragment_hours)
        fragment_duration = timedelta(hours=fragment_hours)
        fragments = [cache_dt_range.start_time + i * fragment_duration for i in
                     range(math.ceil(cache_dt_range.duration / fragment_duration))]
        return fragment_duration, fragments

    def look_then_lock(self, fragments: List[datetime], product: str, look, lock) -> list:
        """What ``look`` finds for each fragment, or what ``lock`` returns where it finds None.

        ``look`` runs without the cache's write lock, which is shared by all processes: with everything cached it is
        never taken. ``lock`` runs in a single transaction, so that concurrent requests don't interleave their locks
        and split each other's downloads. It must check the fragment again, another process may have written it since.
        """
        found = [look(fragment) for fragment in fragments]
        if all(result is not None for result in found):
            return found
        with self.cache.transact(product):
            return [lock(fragment) if result is None else result for fragment, result in zip(fragments, found)]

    def get_or_lock_fragments_from_cache(self, fragments: List[datetime], product: str, version,
                                         dt_range: DateTimeRange, prefer_cache=False, force_refresh=False,
                                         **kwargs) -> List[Union[SpeasyVariable, PendingRequest]]:
        def look(fragment):
            if force_refresh:
                return None
            return _trim_to_range(self.get_from_cache(fragment, product, version, prefer_cache,
                                                      wait_for_pending=False, **kwargs), dt_range)

        def lock(fragment):
            return _trim_to_range(self.get_or_lock_from_cache(fragment, product, version, prefer_cache, force_refresh,
                                                              **kwargs), dt_range)

        return self.look_then_lock(fragments, product, look, lock)

    def get_cache_entries(self, fragments: List[datetime], product: str, **kwargs):
        return [self.get_cache_entry(fragment, product, **kwargs) for fragment in fragments]


class Cacheable(object):
    def __init__(self, prefix, cache_instance=None, start_time_arg='start_time', stop_time_arg='stop_time',
                 version=None, fragment_hours=lambda x: 1, cache_margins=1.2, leak_cache=False,
                 entry_name=default_cache_entry_name, deduplication_timeout=600, discard_rules=()
                 ):
        self._cache = _Cacheable(prefix, cache_instance=cache_instance, start_time_arg=start_time_arg,
                                 stop_time_arg=stop_time_arg,
                                 version=version,
                                 fragment_hours=fragment_hours, cache_margins=cache_margins, leak_cache=leak_cache,
                                 entry_name=entry_name,
                                 deduplication_timeout=deduplication_timeout, discard_rules=discard_rules)
        self._disable_cache = is_running_on_wasm()

    def _get_and_wb_fragment_group(self, fragments: List[datetime], fragment_duration: timedelta, get_data,
                                   wrapped_self, product, version, **kwargs) -> Optional[SpeasyVariable]:
        return self._cache.add_to_cache(
            get_data(
                wrapped_self, product=product, start_time=fragments[0],
                stop_time=fragments[-1] + fragment_duration, **kwargs),
            fragments=fragments, product=product, fragment_duration=fragment_duration,
            version=version, coverage_end=_coverage_end(wrapped_self, product), **kwargs)

    def _fetch_fragment_groups(self, groups, fragment_duration, get_data, wrapped_self, product, version, **kwargs):
        if not groups:
            return []
        return randomized_map(self._get_and_wb_fragment_group, groups, fragment_duration, get_data, wrapped_self,
                              product, version, **kwargs)

    def _retrieve_concurrently_requested_fragments(self, fragments: List[datetime], fragment_duration, get_data,
                                                   wrapped_self, product: str, version, **kwargs):
        """Waits for the fragments other threads are fetching, and fetches those whose lock died: this thread
        took them over."""
        waited, taken_over = _split_taken_over(
            fragments, [self._cache.get_from_cache(fragment, product, version, **kwargs) for fragment in fragments])
        return waited + self._fetch_fragment_groups(group_contiguous_fragments(taken_over, fragment_duration),
                                                    fragment_duration, get_data, wrapped_self, product, version,
                                                    **kwargs)

    def _lookup_fragments(self, fragments, fragment_duration, dt_range, product, version, prefer_cache,
                          force_refresh, **kwargs):
        maybe_data_chunks = self._cache.get_or_lock_fragments_from_cache(fragments, product, version, dt_range,
                                                                         prefer_cache=prefer_cache,
                                                                         force_refresh=force_refresh, **kwargs)
        cached_chunks = [d for d in maybe_data_chunks if isinstance(d, SpeasyVariable)]
        missing_fragments_for_me = group_contiguous_fragments(
            filter_requests_for_me(maybe_data_chunks, fragments),
            duration=fragment_duration)
        locked_by_others = filter_requests_locked_by_others(maybe_data_chunks, fragments)
        return cached_chunks, missing_fragments_for_me, locked_by_others

    def _get_data_with_cache(self, get_data, wrapped_self, product, start_time, stop_time, **kwargs):
        product = product_name(product)
        version = self._cache.version(wrapped_self, product)
        dt_range = DateTimeRange(start_time, stop_time)
        prefer_cache = kwargs.pop("prefer_cache", False)
        force_refresh = _pop_force_refresh(kwargs)
        fragment_duration, fragments = self._cache.fragment_list(product, dt_range)
        with self._cache.releasing_locks_on_failure(fragments, product, **kwargs):
            data_chunks, missing_fragments_for_me, locked_by_others = self._lookup_fragments(
                fragments, fragment_duration, dt_range, product, version, prefer_cache, force_refresh, **kwargs)

            data_chunks += self._fetch_fragment_groups(missing_fragments_for_me, fragment_duration, get_data,
                                                       wrapped_self, product, version, **kwargs)
            data_chunks += self._retrieve_concurrently_requested_fragments(
                locked_by_others, fragment_duration, get_data, wrapped_self, product, version, **kwargs)

        return merge_variables(_hand_over_trimmed(data_chunks, dt_range))

    @staticmethod
    def _get_data_without_cache(get_data, wrapped_self, product, start_time, stop_time, **kwargs):
        product = product_name(product)
        return get_data(wrapped_self, product=product, start_time=start_time, stop_time=stop_time, **kwargs)

    def __call__(self, get_data):
        @wraps(get_data)
        def wrapped(wrapped_self, product, start_time, stop_time, disable_cache=False, **kwargs):
            if disable_cache or self._disable_cache:
                return self._get_data_without_cache(get_data, wrapped_self, product, start_time, stop_time, **kwargs)
            else:
                return self._get_data_with_cache(get_data, wrapped_self, product, start_time, stop_time, **kwargs)

        if self._cache.leak_cache:
            wrapped.cache = self._cache.cache
        return wrapped


class _Fetch(NamedTuple):
    """A fragment this thread locked: missing when stale_entry is None, else to revalidate."""
    fragment: datetime
    stale_entry: Optional[CacheItem]


class _Wait(NamedTuple):
    """A fragment another thread or process is fetching."""
    fragment: datetime


class UnversionedProviderCache(object):
    def __init__(self, prefix, cache_instance=_cache, start_time_arg='start_time', stop_time_arg='stop_time',
                 fragment_hours=lambda x: 1, cache_margins=1.2, leak_cache=False, entry_name=default_cache_entry_name,
                 cache_retention=None):
        self._cache = _Cacheable(prefix, cache_instance=cache_instance, start_time_arg=start_time_arg,
                                 stop_time_arg=stop_time_arg,
                                 version=lambda x, y: datetime.now(tz=timezone.utc).isoformat(),
                                 fragment_hours=fragment_hours, cache_margins=cache_margins, leak_cache=leak_cache,
                                 entry_name=entry_name)
        self.cache_retention = cache_retention or timedelta(days=14)
        self.version = "1.0.0"
        self._disable_cache = is_running_on_wasm()

    def _is_fresh(self, entry: CacheItem, prefer_cache: bool) -> bool:
        return (not entry.is_expired() and entry.lifetime is not None) or prefer_cache

    def _is_trusted(self, entry: CacheItem) -> bool:
        # An entry written under another version scheme (e.g. the pre-v1.7.0 datetime.now() versions) may hold a
        # payload whose shape or coverage no longer matches what the service serves today, and the
        # if_newer_than/304 refresh would keep it alive forever. A broken entry (e.g. permanently cached as empty
        # by a since-fixed bug) must be refetched too, regardless of expiry or prefer_cache.
        return entry.version == self.version and not _should_discard(entry)

    def _load_if_usable(self, entry, fragment, product, prefer_cache) -> Optional[SpeasyVariable]:
        if self._is_trusted(entry) and self._is_fresh(entry, prefer_cache):
            try:
                return from_dictionary(entry.data)
            except Exception as e:
                log.warning(f"got an exception {e} while loading fragment {fragment} for {product}")
        return None

    def _lookup(self, fragment, product, prefer_cache, **kwargs) -> Optional[SpeasyVariable | _Fetch | _Wait]:
        entry = self._cache.get_cache_entry(fragment, product, **kwargs)
        if isinstance(entry, PendingRequest):
            return _Fetch(fragment, None) if entry.is_from_current_thread else _Wait(fragment)
        return self._load_if_usable(entry, fragment, product, prefer_cache) if isinstance(entry, CacheItem) else None

    def _lookup_or_lock(self, fragment, product, prefer_cache, force_refresh,
                        **kwargs) -> SpeasyVariable | _Fetch | _Wait:
        entry = self._cache.get_or_lock_cache_entry(fragment, product, **kwargs)
        stale_entry = None
        if isinstance(entry, CacheItem):
            if not force_refresh and self._is_trusted(entry) and self._is_fresh(entry, prefer_cache):
                loaded = self._load_if_usable(entry, fragment, product, prefer_cache)
                if loaded is not None:
                    return loaded
            else:
                stale_entry = entry if self._is_trusted(entry) else None
            self._cache.drop_cache_entry(fragment, product, **kwargs)
            entry = self._cache.get_or_lock_cache_entry(fragment, product, **kwargs)
        if isinstance(entry, PendingRequest) and entry.is_from_current_thread:
            return _Fetch(fragment, stale_entry)
        return _Wait(fragment)

    def split_fragments(self, fragments, product, fragment_duration, prefer_cache=False, force_refresh=False,
                        **kwargs):
        """Sort fragments into cached data, groups this thread locked and must fetch, and fragments another
        thread or process is already fetching.

        Fetch groups hold either only missing fragments or only stale ones, the latter being revalidated with
        if_newer_than.
        """
        lookups = self._cache.look_then_lock(
            fragments, product,
            look=lambda fragment: None if force_refresh else self._lookup(fragment, product, prefer_cache, **kwargs),
            lock=lambda fragment: self._lookup_or_lock(fragment, product, prefer_cache, force_refresh, **kwargs))
        data_chunks = [chunk for chunk in lookups if isinstance(chunk, SpeasyVariable)]
        to_fetch = [chunk for chunk in lookups if isinstance(chunk, _Fetch)]
        waiting = [chunk.fragment for chunk in lookups if isinstance(chunk, _Wait)]
        # This is a deliberate choice here to group fragments in order to reduce requests count, the bet here is
        # that it costs less to asks for more data in one shot then doing several requests. To be more clear about
        # the issue here, grouping fragments implies choosing a date to compare for the whole group and by
        # construction each fragment inside the group is likely to have different date.
        fetch_groups = group_fragments_if(
            to_fetch,
            lambda previous, current: (previous.stale_entry is None) == (current.stale_entry is None)
                                      and (previous.fragment + fragment_duration * 1.01) > current.fragment)
        return data_chunks, fetch_groups, waiting

    def _release(self, group: List[_Fetch], product, **kwargs):
        for item in group:
            self._cache.release_locks([item.fragment], product, replace_by=item.stale_entry, **kwargs)

    def _keep_stale_entries(self, group: List[_Fetch], product, **kwargs) -> List[SpeasyVariable]:
        for item in group:
            if item.stale_entry is not None:
                item.stale_entry.bump_creation_time()
        self._release(group, product, **kwargs)
        return [from_dictionary(item.stale_entry.data) for item in group if item.stale_entry is not None]

    def _fetch_group(self, get_data, wrapped_self, product, group: List[_Fetch], fragment_duration, force_refresh,
                     **kwargs) -> List[SpeasyVariable]:
        fragments = [item.fragment for item in group]
        # A forced refresh keeps stale entries only to restore them on failure: with if_newer_than the server could
        # answer "not modified" and keep the old data.
        if group[0].stale_entry is not None and not force_refresh:
            kwargs['if_newer_than'] = max(item.stale_entry.created for item in group)
        data = get_data(wrapped_self, product=product, start_time=fragments[0],
                        stop_time=fragments[-1] + fragment_duration, **kwargs)
        if data is None:
            if force_refresh:
                # the server has nothing there any more, so what we had is gone too
                self._release([item._replace(stale_entry=None) for item in group], product, **kwargs)
                return []
            return self._keep_stale_entries(group, product, **kwargs)
        self._cache.add_to_cache(data, fragments, product, fragment_duration=fragment_duration,
                                 version=self.version, lifetime=self.cache_retention,
                                 coverage_end=_coverage_end(wrapped_self, product), **kwargs)
        return [data]

    def _wait_for_others(self, fragments: List[datetime], product, fragment_duration,
                         **kwargs) -> Tuple[List[Optional[SpeasyVariable]], List[List[_Fetch]]]:
        """What other threads fetched, and the groups of fragments whose dead lock this thread took over."""
        # prefer_cache: whatever the other caller just wrote is as fresh as this request can get.
        waited, taken_over = _split_taken_over(
            fragments, [self._cache.get_from_cache(fragment, product, self.version, prefer_cache=True, **kwargs)
                        for fragment in fragments])
        return waited, group_fragments_if(
            [_Fetch(fragment, None) for fragment in taken_over],
            lambda previous, current: (previous.fragment + fragment_duration * 1.01) > current.fragment)

    @staticmethod
    def _get_data_without_cache(self, get_data, wrapped_self, product, start_time, stop_time, **kwargs):
        product = product_name(product)
        return get_data(wrapped_self, product=product, start_time=start_time, stop_time=stop_time, **kwargs)

    def _get_data_with_cache(self, get_data, wrapped_self, product, start_time, stop_time, **kwargs):
        product = product_name(product)
        dt_range = DateTimeRange(start_time, stop_time)
        prefer_cache = kwargs.pop("prefer_cache", False)
        force_refresh = _pop_force_refresh(kwargs)
        fragment_duration, fragments = self._cache.fragment_list(product, dt_range)
        with self._cache.releasing_locks_on_failure(fragments, product, **kwargs):
            data_chunks, fetch_groups, waiting = self.split_fragments(fragments, product, fragment_duration,
                                                                      prefer_cache=prefer_cache,
                                                                      force_refresh=force_refresh, **kwargs)
            data_chunks += self._fetch_groups(get_data, wrapped_self, product, fetch_groups, fragment_duration,
                                              force_refresh, **kwargs)
            waited, taken_over = self._wait_for_others(waiting, product, fragment_duration, **kwargs)
            data_chunks += waited
            data_chunks += self._fetch_groups(get_data, wrapped_self, product, taken_over, fragment_duration,
                                              force_refresh, **kwargs)
        return merge_variables(_hand_over_trimmed(data_chunks, dt_range))

    def _fetch_groups(self, get_data, wrapped_self, product, groups: List[List[_Fetch]], fragment_duration,
                      force_refresh, **kwargs) -> List[SpeasyVariable]:
        chunks = []
        try:
            for group in progress_bar(leave=False, desc="Downloading missing or outdated fragments", **kwargs)(groups):
                chunks += self._fetch_group(get_data, wrapped_self, product, group, fragment_duration, force_refresh,
                                            **kwargs)
        except BaseException:
            for group in groups:  # puts the outdated entries back, those of the groups not fetched yet included
                self._release(group, product, **kwargs)
            raise
        return chunks

    def __call__(self, get_data):
        @wraps(get_data)
        def wrapped(wrapped_self, product, start_time, stop_time, disable_cache=False, **kwargs):
            if disable_cache or self._disable_cache:
                return self._get_data_without_cache(self, get_data, wrapped_self, product, start_time, stop_time,
                                                    **kwargs)
            else:
                return self._get_data_with_cache(get_data, wrapped_self, product, start_time, stop_time, **kwargs)

        if self._cache.leak_cache:
            wrapped.cache = self._cache.cache
        return wrapped
