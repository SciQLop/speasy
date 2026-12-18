import io
import logging
import os
import re
from datetime import timedelta, datetime
from typing import List, Tuple
from speasy.core.cache import CacheCall
from speasy.core.cache import get_item, add_item, CacheItem, request_locker
from . import ftp, http
from .url_utils import is_local_file, extract_path, to_local_path

log = logging.getLogger(__name__)
_HREF_REGEX = re.compile('''href=['"]([A-Za-z0-9-_./]+)['"]>''')


class AnyFile(io.IOBase):
    def __init__(self, url, file_impl: io.IOBase, status=200):
        self._url = url
        self._file_impl = file_impl
        self._status = status

    @property
    def url(self):
        return self._url

    def read(self, *args, **kwargs):
        return self._file_impl.read(*args, **kwargs)

    def readline(self, *args, **kwargs):
        return self._file_impl.readline(*args, **kwargs)

    def seek(self, *args, **kwargs):
        return self._file_impl.seek(*args, **kwargs)

    def close(self):
        return self._file_impl.close()

    @property
    def ok(self):
        return (self._status in (200, 304)) and self._file_impl.readable()

    @property
    def status_code(self):
        return self._status

    def __del__(self):
        if not self._file_impl.closed:
            self.close()

    def __getattr__(self, item):
        return getattr(self._file_impl, item)


def _download(url, timeout: int, headers: dict) -> Tuple[bytes, str]:
    """Returns the remote file content and its last-modified version."""
    if ftp.is_ftp(url):
        return ftp.get(url, timeout=timeout)
    resp = http.urlopen(url=url, headers=headers, timeout=timeout)
    if resp.status != 200:
        # Never cache error responses: a transient 502 page stored as
        # the file content poisons the cache until manually purged.
        raise IOError(f"Could not open remote file {url}: HTTP {resp.status}")
    return resp.bytes, resp.headers.get('last-modified', str(datetime.now()))


def _last_modified(url) -> str:
    if ftp.is_ftp(url):
        return ftp.last_modified(url, timeout=http.DEFAULT_TIMEOUT)
    return http.head(url).headers.get('last-modified', str(datetime.now()))


def _as_file_content(data: bytes, mode: str) -> bytes | str:
    return data if 'b' in mode else data.decode()


def _make_file(url: str, content: bytes | str, mode: str) -> AnyFile:
    return AnyFile(url, io.BytesIO(content) if 'b' in mode else io.StringIO(content))


def _remote_open(url, timeout: int = http.DEFAULT_TIMEOUT, headers: dict = None, mode='rb'):
    data, _ = _download(url, timeout, headers)
    return _make_file(url, _as_file_content(data, mode), mode)


def _is_outdated(entry: CacheItem, url: str) -> bool:
    try:
        return _last_modified(url) != entry.version
    except Exception as e:
        log.warning(f"Could not check if remote file {url} is outdated: {e}")
        return False

def _fetch_remote_cache_item(url, timeout: int, headers: dict, mode: str,
                             max_age: timedelta | None) -> CacheItem:
    data, last_modified = _download(url, timeout, headers)
    return CacheItem(data=_as_file_content(data, mode), version=last_modified, lifetime=max_age)


def _cached_get_remote_file(url, timeout: int = http.DEFAULT_TIMEOUT, headers: dict = None, mode='rb',
                            prefer_cache=False, max_age: timedelta | None = None) -> AnyFile:

    with request_locker(url):
        entry = get_item(url)
        # Within max_age, trust the cache silently: no HEAD, no GET. Past it,
        # fall back to the usual last-modified revalidation below, which -
        # on the reset branch - resets this window instead of checking again
        # on every single call (see `entry.bump_creation_time()`).
        entry_within_ttl = (isinstance(entry, CacheItem) and max_age is not None
                            and entry.lifetime is not None and not entry.is_expired())

        if not isinstance(entry, CacheItem) or (
                not (prefer_cache or entry_within_ttl) and _is_outdated(entry, url)):
            entry = _fetch_remote_cache_item(url, timeout, headers, mode, max_age)
            add_item(key=url, item=entry)
        elif max_age is not None and not entry_within_ttl:
            entry.lifetime = max_age
            add_item(key=url, item=entry.bump_creation_time())
        return _make_file(url, entry.data, mode)


def any_loc_open(url, timeout: int = http.DEFAULT_TIMEOUT, headers: dict | None = None, mode='rb',
                 cache_remote_files=False, prefer_cache=False, max_age: timedelta | None = None) -> AnyFile:
    """Opens a file at the specified URL, whether local or remote.

    Parameters
    ----------
    url : str
        The file URL, formatted as either a local path or a standard URL (https://en.wikipedia.org/wiki/URL).
        Remote files can be served over HTTP(S) or FTP.
    timeout : int
        The timeout duration in seconds for remote files (default: 60 seconds).
    headers : dict | None
        Optional HTTP headers to include when requesting remote files.
    mode : str
        The file open mode. Only 'r' or 'rb' are supported.
    cache_remote_files : bool
        Determines whether remote files are stored in the Speasy cache for future requests. Files are only downloaded
        if they have changed (based on the 'last-modified' header field).
    prefer_cache : bool
        If True, the cache is used even if the remote file has changed. This can be useful to avoid repeated downloads of
        frequently changing files or when working offline.
    max_age : timedelta | None
        If set, the cached copy is trusted as-is (no HEAD revalidation) for this long after it was stored. Once it
        elapses, the usual last-modified check runs once and, if the file is unchanged, this window resets. Useful
        for files that are fetched repeatedly but rarely change (e.g. CDF master/skeleton files).

    Returns
    -------
    AnyFile
        The opened file object.

    """
    if is_local_file(url):
        return AnyFile(url, open(to_local_path(url), mode=mode))
    else:
        if cache_remote_files:
            return _cached_get_remote_file(url, timeout=timeout, headers=headers, mode=mode,
                                           prefer_cache=prefer_cache, max_age=max_age)
        else:
            return _remote_open(url, timeout=timeout, headers=headers, mode=mode)


def _list_local_files(path: str) -> List[str]:
    # a missing folder lists as empty, like a remote one answering 404
    return os.listdir(path) if os.path.isdir(path) else []


def _make_remote_files_relative(ref_path: str, path: str):
    if path.startswith('/') and len(ref_path) > 1:
        return path.removeprefix(ref_path)
    return path


@CacheCall(cache_retention=timedelta(hours=12), is_pure=True)
def _list_remote_files(url: str) -> List[str]:
    if ftp.is_ftp(url):
        return ftp.list_dir(url, timeout=http.DEFAULT_TIMEOUT)
    if not url.endswith('/'):
        url += '/'
    response = http.get(url)
    if response.ok:
        path = extract_path(url)
        return list(map(lambda f: _make_remote_files_relative(path, f), _HREF_REGEX.findall(response.text)))
    return []


def list_files(url: str, file_regex: re.Pattern | str, disable_cache=False, force_refresh=False,
               prefer_cache=False) -> List[str]:
    """Lists files that match the specified regex pattern either from a web page generated by Apache mod_dir or
    equivalent, from an FTP folder, or from a local directory.

    Parameters
    ----------
    url : str
        The URL or local path to scan.
    file_regex : re.Pattern or str
        The regular expression pattern used to filter files.
    disable_cache : bool
        Determines whether the cache is disabled for remote file listings.
    force_refresh : bool
        Forces a refresh of the cache for remote file listings.
    prefer_cache : bool
        Uses a cached remote file listing even once it has expired, e.g. to work offline.

    Returns
    -------
    List[str]
        A list of files that match the specified regex pattern, either from a remote source or a local directory.
    """
    if type(file_regex) is str:
        file_regex = re.compile(file_regex)
    if is_local_file(url):
        files = _list_local_files(url.replace('file://', ''))
    else:
        files = _list_remote_files(url, disable_cache=disable_cache, force_refresh=force_refresh,
                                   prefer_cache=prefer_cache)
    return list(filter(file_regex.match, files))
