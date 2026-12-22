import os
from contextlib import contextmanager
from datetime import datetime, timezone
from time import sleep
from typing import Optional

from ._instance import _cache
from .cache import add_or_get
from ..platform import is_running_on_wasm

if is_running_on_wasm():
    get_native_id = lambda: 0
else:
    from threading import get_native_id


PENDING_REQUEST_TAG = "pending_request"

# The backend drops a lock only after twice its timeout. A waiter therefore always sees a dead lock as a timed-out
# PendingRequest, which it takes over, and a missing lock always means its owner released it: the data is written,
# or there was none, and fetching again would only repeat the owner's request.
LOCK_EXPIRY_FACTOR = 2


# Long enough for every waiter to see that the owner gave up.
_ABANDONED_LOCK_EXPIRY = 60


def lock_expiry(timeout: int) -> int:
    return timeout * LOCK_EXPIRY_FACTOR


def _this_host() -> Optional[tuple]:
    """What a thread id is relative to: one kernel boot and one pid namespace. None where /proc can't tell whether a
    thread exists (not Linux, wasm): there a lock only dies by timing out."""
    if is_running_on_wasm():
        return None
    try:
        with open("/proc/sys/kernel/random/boot_id") as boot_id:
            return boot_id.read().strip(), os.stat("/proc/self/ns/pid").st_ino
    except OSError:
        return None


_HOST = _this_host()


class PendingRequest:
    def __init__(self):
        self._start_time = datetime.now(tz=timezone.utc)
        self._pid = get_native_id()
        self._owner_host = _HOST

    @classmethod
    def abandoned(cls):
        """What an owner that failed leaves: a lock that has already timed out. A waiter takes it over and does the
        work, where a missing lock would mean that there is no data."""
        lock = cls()
        lock._start_time = datetime.fromtimestamp(0, tz=timezone.utc)
        return lock

    @property
    def elapsed_time(self):
        return datetime.now(tz=timezone.utc) - self._start_time

    def has_timed_out(self, timeout: int) -> bool:
        return int(self.elapsed_time.total_seconds()) >= timeout

    def owner_is_gone(self) -> bool:
        """True when the owner thread can be checked from here (same boot, same pid namespace) and no longer exists,
        e.g. its process was killed. A thread id reused since then reads as alive: the lock then dies by timing out,
        never too early. Locks written by older Speasy versions carry no owner host and are never judged here."""
        host = getattr(self, "_owner_host", None)
        return host is not None and host == _HOST and not os.path.exists(f"/proc/{self._pid}")

    def is_dead(self, timeout: int) -> bool:
        return self.has_timed_out(timeout) or self.owner_is_gone()

    def is_same_lock(self, other) -> bool:
        return isinstance(other, PendingRequest) and (self._pid, self._start_time) == (other._pid, other._start_time)

    @property
    def pid(self):
        return self._pid

    @property
    def is_from_current_thread(self):
        # Containers sharing a cache have their own thread ids, which overlap.
        return self._pid == get_native_id() and getattr(self, "_owner_host", None) == _HOST


def _is_mine(entry) -> bool:
    return isinstance(entry, PendingRequest) and entry.is_from_current_thread


def release_lock(cache, key: str, replace_by=None):
    """Drops this thread's lock under ``key``, or replaces it by ``replace_by``. Does nothing when the lock is gone:
    this thread took too long, and the key now holds the lock or the data of the thread that took over."""
    if not _is_mine(cache.get(key)):
        return
    with cache.transact(key):
        if _is_mine(cache.get(key)):
            if replace_by is None:
                cache.drop(key)
            else:
                cache.set(key, replace_by)


def abandon_lock(cache, key: str):
    """Leaves this thread's lock to whoever waits for it, after a failure. Like release_lock, does nothing when the
    lock is gone."""
    if not _is_mine(cache.get(key)):
        return
    with cache.transact(key):
        if _is_mine(cache.get(key)):
            cache.set(key, PendingRequest.abandoned(), expire=_ABANDONED_LOCK_EXPIRY)


def take_over(cache, key: str, dead: PendingRequest, timeout: int, tag: Optional[str] = None):
    """Replaces the dead lock under ``key`` by one of this thread's, atomically: of several waiters only the first gets
    it, the others then wait on its live lock. Returns what is under ``key`` afterwards: our lock, another waiter's, or
    what the owner left just before (its data, or None when it released the key)."""
    with cache.transact(key):
        current = cache.get(key)
        if dead.is_same_lock(current):
            current = PendingRequest()
            cache.set(key, current, expire=lock_expiry(timeout), tag=tag)
        return current


def wait_for_lock(cache, key: str, entry, timeout: int, poll: float, tag: Optional[str] = None):
    """Waits while another thread holds ``key``, taking over its lock if it dies. Returns what is under ``key`` when
    the wait ends: this thread's lock (it took over a dead one, so it must do the work), or what the owner left."""
    while isinstance(entry, PendingRequest) and not entry.is_from_current_thread:
        if entry.is_dead(timeout):
            entry = take_over(cache, key, entry, timeout, tag)
        else:
            sleep(poll)
            entry = cache.get(key)
    return entry


def _try_acquire_lock(key: str, timeout: int) -> PendingRequest:
    """Atomically claim ``key`` for the current thread, or return the existing
    pending request if another thread/process owns it.

    The ``pending_request`` tag enables bulk eviction on startup.

    ``add_or_get`` never mistakes a missing entry for the owner's: when the
    owner drops ``key`` between our failed ``add()`` and our ``get()``, or the
    lock expired but isn't reaped yet, it claims the key for real.
    """
    return add_or_get(_cache, key, PendingRequest(), expire=lock_expiry(timeout), tag=PENDING_REQUEST_TAG)


def evict_pending_requests():
    """Drop all pending-request markers — useful on proxy/server startup
    to avoid stale entries from a previous unclean shutdown.
    """
    _cache.evict_tag(PENDING_REQUEST_TAG)


@contextmanager
def request_locker(key: str, timeout: int = 30):
    """Context manager to lock a cache entry for a request.

    Ensures only one process modifies the cache entry for ``key`` at a time.
    If another process is already handling the request, this waits until that
    request finishes (the key disappears). If its owner dies or the lock times
    out, one waiter takes the lock over: the yielded lock is then its own.
    """
    key = "request_locker::" + key
    lock = _try_acquire_lock(key, timeout)
    after_wait = wait_for_lock(_cache, key, lock, timeout, poll=0.01, tag=PENDING_REQUEST_TAG)
    if isinstance(after_wait, PendingRequest):
        lock = after_wait
    try:
        yield lock
    finally:
        release_lock(_cache, key)
