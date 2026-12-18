import os
import tempfile
import unittest
from unittest import mock
from datetime import datetime, timezone
from multiprocessing import Pool
from ddt import ddt, data, unpack
import numpy as np

import speasy as spz
from speasy.core import make_utc_datetime
from speasy.core.cdf.inventory_extractor import extract_parameters
from speasy.core.direct_archive_downloader import get_product
import speasy.core.direct_archive_downloader.direct_archive_downloader as dad
from speasy.products import DataContainer, SpeasyVariable, VariableTimeAxis

__HERE__ = os.path.dirname(os.path.abspath(__file__))


class _LocalHttpArchive:
    """Serves a directory tree over HTTP, so remote file listing and its cache are really exercised.

    Its URL starts with a random folder: listings are cached by URL in the real cache, and a port an earlier test
    (or test run) used would otherwise hand this server that test's cached listing."""

    def __init__(self, root: str):
        import functools
        import threading
        import uuid
        from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

        prefix = f"/{uuid.uuid4().hex}"

        class _QuietHandler(SimpleHTTPRequestHandler):
            def translate_path(self, path):
                return super().translate_path(path.removeprefix(prefix))

            def log_message(self, *args):
                pass

        self._server = ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(_QuietHandler, directory=root))
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}{prefix}"

    def close(self):
        self._server.shutdown()
        self._server.server_close()


def _custom_cdf_loader(url, variable, *args, **kwargs):
    v = dad._read_cdf(url, variable, *args, **kwargs)
    v.meta["_custom_cdf_loader"] = True
    return v


@ddt
class DirectArchiveDownloader(unittest.TestCase):
    def setUp(self):
        pass

    def test_fills_the_two_digit_year_placeholder(self):
        # CDAWeb spells two-digit years as %y, which becomes a {y:02d} field in the URL pattern.
        self.assertEqual(dad.apply_date_format('{y:02d}{j:03d}', datetime(1986, 1, 3, tzinfo=timezone.utc)),
                         '86003')
        self.assertEqual(dad.apply_date_format('{y:02d}', datetime(2009, 1, 1, tzinfo=timezone.utc)), '09')

    def test_split_rules(self):
        self.assertListEqual(dad.spilt_range(split_frequency='daily', start_time='2010-01-01', stop_time='2010-01-01'),
                             [make_utc_datetime('2010-01-01')]
                             )
        self.assertListEqual(dad.spilt_range(split_frequency='monthly', start_time='2010-01-01', stop_time='2010-01-01'),
                             [make_utc_datetime('2010-01-01')]
                             )
        self.assertListEqual(dad.spilt_range(split_frequency='yearly', start_time='2010-01-01', stop_time='2010-01-01'),
                             [make_utc_datetime('2010-01-01')]
                             )

        self.assertListEqual(dad.spilt_range(split_frequency='daily', start_time='2010-01-01', stop_time='2010-01-02'),
                             [make_utc_datetime('2010-01-01'), make_utc_datetime('2010-01-02')]
                             )
        self.assertListEqual(dad.spilt_range(split_frequency='monthly', start_time='2010-01-01', stop_time='2010-02-01'),
                             [make_utc_datetime('2010-01-01'), make_utc_datetime('2010-02-01')]
                             )
        self.assertListEqual(dad.spilt_range(split_frequency='yearly', start_time='2010-01-01', stop_time='2011-01-01'),
                             [make_utc_datetime('2010-01-01'), make_utc_datetime('2011-01-01')]
                             )

        self.assertListEqual(dad.spilt_range(split_frequency='daily', start_time='2010-01-01', stop_time='2010-01-02T01'),
                             [make_utc_datetime('2010-01-01'), make_utc_datetime('2010-01-02')]
                             )
        self.assertListEqual(dad.spilt_range(split_frequency='monthly', start_time='2010-01-01', stop_time='2010-02-01T01'),
                             [make_utc_datetime('2010-01-01'), make_utc_datetime('2010-02-01')]
                             )
        self.assertListEqual(dad.spilt_range(split_frequency='yearly', start_time='2010-01-01', stop_time='2011-01-01T01'),
                             [make_utc_datetime('2010-01-01'), make_utc_datetime('2011-01-01')]
                             )

    def test_unknown_split_rules_raises(self):
        with self.assertRaises(ValueError):
            dad.spilt_range(split_frequency='unknown', start_time='2010-01-01', stop_time='2011-01-01')

    def test_monthly_split_spans_whole_years(self):
        # relativedelta(stop, start).months is the *residual* months after whole years, so a range
        # longer than a year used to yield only its residual months (14 months -> 3 fragments).
        self.assertListEqual(
            dad.spilt_range(split_frequency='monthly', start_time='2018-01-01', stop_time='2019-03-05'),
            [make_utc_datetime(f'2018-{month:02d}-01') for month in range(1, 13)] +
            [make_utc_datetime(f'2019-{month:02d}-01') for month in range(1, 4)]
        )

    def _resolve_from_local_folder(self, file_names):
        """Runs use_file_list against a real folder and returns the file name it settled on."""
        resolved = []

        def record_url(url, variable, **kwargs):
            resolved.append(url.rsplit('/', 1)[-1])
            return None

        with tempfile.TemporaryDirectory() as archive:
            os.makedirs(os.path.join(archive, '2018'))
            for name in file_names:
                open(os.path.join(archive, '2018', name), 'w').close()
            get_product(url_pattern=archive + r"/{Y}/data_{Y}{M:02d}{D:02d}_v[\d.]+\.cdf",
                        split_rule='regular', variable='B',
                        start_time='2018-01-01', stop_time='2018-01-01',
                        use_file_list=True, file_reader=record_url)
        return resolved

    def test_use_file_list_picks_the_highest_version_number(self):
        # plain sorted() compares digit by digit, so "_v9" landed after "_v10" and a folder that
        # reached double digit versions kept serving its last single digit one.
        self.assertListEqual(
            self._resolve_from_local_folder([f"data_20180101_v{version}.cdf" for version in (8, 9, 10, 11)]),
            ['data_20180101_v11.cdf'])

    def test_use_file_list_compares_dotted_versions_component_wise(self):
        # CDAWeb style versions, e.g. mms1_fgm_srvy_l2_20180101_v5.87.0.cdf
        self.assertListEqual(
            self._resolve_from_local_folder([f"data_20180101_v{version}.cdf"
                                             for version in ('5.9.0', '5.10.0', '5.9.1')]),
            ['data_20180101_v5.10.0.cdf'])

    def test_force_refresh_refreshes_the_file_listing_of_a_regular_split_dataset(self):
        # force_refresh only reached the file *reader*'s cache, never list_files(), so a dataset
        # using use_file_list kept resolving to the file version listed up to 12h earlier.
        with tempfile.TemporaryDirectory() as archive:
            os.makedirs(os.path.join(archive, '2018'))
            open(os.path.join(archive, '2018', 'data_20180101_v01.cdf'), 'w').close()
            server = _LocalHttpArchive(archive)
            self.addCleanup(server.close)

            resolved = []

            def record_url(url, variable, **kwargs):
                resolved.append(url.rsplit('/', 1)[-1])
                return None

            request = dict(url_pattern=server.url + r"/{Y}/data_{Y}{M:02d}{D:02d}_v\d+\.cdf",
                           split_rule='regular', variable='B',
                           start_time='2018-01-01', stop_time='2018-01-01',
                           use_file_list=True, file_reader=record_url)

            get_product(**request)
            open(os.path.join(archive, '2018', 'data_20180101_v02.cdf'), 'w').close()
            get_product(**request)
            get_product(**request, force_refresh=True)

        self.assertListEqual(resolved, ['data_20180101_v01.cdf',   # only version published yet
                                        'data_20180101_v01.cdf',   # v02 exists but listing is cached
                                        'data_20180101_v02.cdf'])  # force_refresh re-lists

    def _resolve_offline_with_an_expired_cache(self, make_request):
        """Lists the archive once, then asks again with every cache entry expired and the server gone."""
        from unittest import mock
        from speasy.core.cache import CacheItem

        with tempfile.TemporaryDirectory() as archive:
            os.makedirs(os.path.join(archive, '2018'))
            open(os.path.join(archive, '2018', 'data_20180101_v01.cdf'), 'w').close()
            server = _LocalHttpArchive(archive)
            resolved = []

            def record_url(url, variable, **kwargs):
                resolved.append(url.rsplit('/', 1)[-1])
                return None

            request = make_request(server, record_url)
            get_product(**request)
            server.close()
            with mock.patch.object(CacheItem, 'is_expired', return_value=True):
                get_product(**request, prefer_cache=True)
        return resolved

    def test_prefer_cache_reuses_the_file_listing_of_a_regular_split_dataset(self):
        # prefer_cache only reached the file reader's cache: once the 12h listing expired, the
        # folder was listed again, which fails offline
        self.assertListEqual(
            self._resolve_offline_with_an_expired_cache(
                lambda server, reader: dict(url_pattern=server.url + r"/{Y}/data_{Y}{M:02d}{D:02d}_v\d+\.cdf",
                                            split_rule='regular', variable='B', start_time='2018-01-01',
                                            stop_time='2018-01-01', use_file_list=True, file_reader=reader)),
            ['data_20180101_v01.cdf', 'data_20180101_v01.cdf'])

    def test_prefer_cache_reuses_the_file_listing_of_a_randomly_split_dataset(self):
        self.assertListEqual(
            self._resolve_offline_with_an_expired_cache(self._randomly_split_request),
            ['data_20180101_v01.cdf', 'data_20180101_v01.cdf'])

    def _randomly_split_request(self, server, file_reader):
        return dict(url_pattern=server.url + r"/{Y}/data_\d+_v\d+\.cdf",
                    split_rule='random', split_frequency='yearly', variable='B',
                    start_time='2018-01-01', stop_time='2018-01-02',
                    fname_regex=r"data_(?P<start>\d+)_v(?P<version>\d+)\.cdf",
                    date_format="%Y%m%d", file_reader=file_reader)

    def test_force_refresh_refreshes_the_file_listing_of_a_randomly_split_dataset(self):
        # force_refresh re-ran map_ranges but not the file listing it is built from, so the retry
        # a 404 triggers -- there to pick up files renamed by a fresh release -- kept resolving
        # the names listed up to 12h earlier.
        with tempfile.TemporaryDirectory() as archive:
            os.makedirs(os.path.join(archive, '2018'))
            open(os.path.join(archive, '2018', 'data_20180101_v01.cdf'), 'w').close()
            server = _LocalHttpArchive(archive)
            self.addCleanup(server.close)

            resolved = []

            def record_url(url, variable, **kwargs):
                resolved.append(url.rsplit('/', 1)[-1])
                return None

            request = self._randomly_split_request(server, record_url)
            get_product(**request)
            open(os.path.join(archive, '2018', 'data_20180101_v02.cdf'), 'w').close()
            get_product(**request)
            get_product(**request, force_refresh=True)

        self.assertListEqual(resolved, ['data_20180101_v01.cdf',   # only version published yet
                                        'data_20180101_v01.cdf',   # v02 exists but listing is cached
                                        'data_20180101_v02.cdf'])  # force_refresh re-lists

    def test_force_refresh_reaches_the_file_reader_of_a_randomly_split_dataset(self):
        # the file reader caches what it decodes too, so it has to be told to refresh as well.
        with tempfile.TemporaryDirectory() as archive:
            os.makedirs(os.path.join(archive, '2018'))
            open(os.path.join(archive, '2018', 'data_20180101_v01.cdf'), 'w').close()
            server = _LocalHttpArchive(archive)
            self.addCleanup(server.close)

            seen = []

            def record_kwargs(url, variable, **kwargs):
                seen.append(kwargs.get('force_refresh', False))
                return None

            get_product(**self._randomly_split_request(server, record_kwargs), force_refresh=True)

        self.assertListEqual(seen, [True])

    def _burst_folder_values(self, file_names, fname_regex, values_per_file):
        """Serves a burst folder and returns the values get_product() settled on."""

        def read_one(url, variable, **kwargs):
            name = url.rsplit('/', 1)[-1]
            values = np.array(values_per_file[name], dtype=float)
            time = np.arange('2018-01-01T12:00', len(values), dtype='datetime64[m]').astype('datetime64[ns]')
            return SpeasyVariable(axes=[VariableTimeAxis(values=time)], values=DataContainer(values=values))

        with tempfile.TemporaryDirectory() as archive:
            os.makedirs(os.path.join(archive, '2018', '01'))
            for name in file_names:
                open(os.path.join(archive, '2018', '01', name), 'w').close()
            server = _LocalHttpArchive(archive)
            self.addCleanup(server.close)

            product = get_product(url_pattern=server.url + r"/{Y}/{M:02d}/brst_\d+_v[\d.]+\.cdf",
                                  split_rule='random', split_frequency='monthly', variable='B',
                                  start_time='2018-01-01', stop_time='2018-01-02',
                                  fname_regex=fname_regex, file_reader=read_one)
        return [] if product is None else list(product.values.flatten())

    def test_reprocessed_version_of_an_interval_supersedes_the_older_one(self):
        # every version covering one interval was fetched and handed to merge(), which keeps
        # whichever holds the most records -- so an archive publishing a corrected v2 next to its
        # v1 silently served the superseded v1 whenever v2 wasn't strictly longer.
        self.assertListEqual(
            self._burst_folder_values(
                ['brst_20180101120000_v1.0.0.cdf', 'brst_20180101120000_v2.0.0.cdf'],
                r"brst_(?P<start>\d+)_v(?P<version>[\d.]+)\.cdf",
                {'brst_20180101120000_v1.0.0.cdf': [1., 1., 1.],
                 'brst_20180101120000_v2.0.0.cdf': [2., 2., 2.]}),
            [2., 2., 2.])

    def test_the_declared_version_decides_not_the_listing_order(self):
        # v02 is listed first (alphabetically) and is the one merge() used to keep, but v10 is the
        # newer file
        self.assertListEqual(
            self._burst_folder_values(
                ['brst_20180101120000_v02.0.0.cdf', 'brst_20180101120000_v10.0.0.cdf'],
                r"brst_(?P<start>\d+)_v(?P<version>[\d.]+)\.cdf",
                {'brst_20180101120000_v02.0.0.cdf': [2., 2., 2.],
                 'brst_20180101120000_v10.0.0.cdf': [10., 10., 10.]}),
            [10., 10., 10.])

    def test_without_a_version_group_every_overlapping_file_is_still_merged(self):
        # nothing declares which file supersedes which, so the merge() behaviour is left alone
        self.assertListEqual(
            self._burst_folder_values(
                ['brst_20180101120000_v1.0.0.cdf', 'brst_20180101120000_v2.0.0.cdf'],
                r"brst_(?P<start>\d+)_v[\d.]+\.cdf",
                {'brst_20180101120000_v1.0.0.cdf': [1., 1., 1.],
                 'brst_20180101120000_v2.0.0.cdf': [2., 2., 2., 2.]}),
            [2., 2., 2., 2.])

    def test_duplicate_intervals_without_a_version_group_are_reported(self):
        # silently picking one of them is the worst outcome: say so, and say what would fix it
        with self.assertLogs(dad.__name__, level='WARNING') as logged:
            self._burst_folder_values(
                ['brst_20180101120000_v1.0.0.cdf', 'brst_20180101120000_v2.0.0.cdf'],
                r"brst_(?P<start>\d+)_v[\d.]+\.cdf",
                {'brst_20180101120000_v1.0.0.cdf': [1., 1., 1.],
                 'brst_20180101120000_v2.0.0.cdf': [2., 2., 2.]})
        self.assertTrue(any('(?P<version>' in line and '20180101120000' in line for line in logged.output),
                        f"expected an actionable warning, got {logged.output}")

    def test_no_warning_when_intervals_are_distinct_or_versions_declared(self):
        with self.assertNoLogs(dad.__name__, level='WARNING'):
            self._burst_folder_values(   # same interval, but the version group resolves it
                ['brst_20180101120000_v1.0.0.cdf', 'brst_20180101120000_v2.0.0.cdf'],
                r"brst_(?P<start>\d+)_v(?P<version>[\d.]+)\.cdf",
                {'brst_20180101120000_v1.0.0.cdf': [1., 1., 1.],
                 'brst_20180101120000_v2.0.0.cdf': [2., 2., 2.]})

    def test_random_split_pairs_files_chronologically_not_in_listing_order(self):
        # without an explicit stop group, a file is assumed to end where the next one starts, which
        # only holds if the files are in chronological order. Listings are alphabetical, so a name
        # carrying its version before its timestamp yielded a range ending before it started, and
        # filter_ranges rejected it with "You must provide a Span like object".
        with tempfile.TemporaryDirectory() as archive:
            os.makedirs(os.path.join(archive, '2018', '01'))
            for name in ('brst_v1_20180101120000.cdf', 'brst_v2_20180101100000.cdf'):
                open(os.path.join(archive, '2018', '01', name), 'w').close()
            server = _LocalHttpArchive(archive)
            self.addCleanup(server.close)

            found = dad.RandomSplitDirectDownload.list_files(
                split_frequency='monthly',
                url_pattern=server.url + r"/{Y}/{M:02d}/brst_v\d+_\d+\.cdf",
                start_time='2018-01-01', stop_time='2018-01-02',
                fname_regex=r"brst_v(?P<version>\d+)_(?P<start>\d+)\.cdf")

        self.assertListEqual([url.rsplit('/', 1)[-1] for url in found],
                             ['brst_v2_20180101100000.cdf',    # 10:00
                              'brst_v1_20180101120000.cdf'])   # 12:00

    def test_a_file_name_with_an_impossible_date_is_skipped_with_a_warning(self):
        # CDAWeb lists voyager2_48s_mag_19840532_v02.cdf (May 32nd): its strptime error made every 1984 request of
        # VOYAGER2_48S_MAG fail, for all products
        with tempfile.TemporaryDirectory() as archive:
            os.makedirs(f"{archive}/1984")
            for day in ('19840530', '19840532', '19840601'):
                open(f"{archive}/1984/mag_{day}_v02.cdf", 'w').close()
            with self.assertLogs(dad.log, level='WARNING') as logs:
                found = dad.RandomSplitDirectDownload.list_files(
                    split_frequency='yearly', url_pattern=archive + r"/{Y}/mag_\d+_v\d+\.cdf",
                    start_time='1984-05-30', stop_time='1984-06-02',
                    fname_regex=r"mag_(?P<start>\d+)_v(?P<version>\d+)\.cdf", date_format='%Y%m%d')
        self.assertListEqual([url.rsplit('/', 1)[-1] for url in found], ['mag_19840530_v02.cdf', 'mag_19840601_v02.cdf'])
        self.assertRegex(logs.output[0], r"mag_19840532_v02\.cdf.*date")

    def test_random_split_scans_every_month_folder_of_a_multi_year_range(self):
        # End to end consequence of the above: a monthly-foldered random-split dataset silently
        # returned only the files of its first months, the rest were never even listed.
        with tempfile.TemporaryDirectory() as archive:
            expected = []
            for year, first, last in ((2018, 1, 12), (2019, 1, 3)):
                for month in range(first, last + 1):
                    # forward slashes, like the url_pattern below and like every documented
                    # pattern: os.path.join would build the expectation with backslashes on
                    # Windows while the code under test expands the pattern verbatim
                    folder = f"{archive}/{year}/{month:02d}"
                    os.makedirs(folder)
                    open(f"{folder}/data_{year}{month:02d}01.cdf", 'w').close()
                    expected.append(f"{folder}/data_{year}{month:02d}01.cdf")

            found = dad.RandomSplitDirectDownload.list_files(
                split_frequency='monthly',
                url_pattern=archive + r"/{Y}/{M:02d}/data_\d+\.cdf",
                start_time='2018-01-01', stop_time='2019-03-05',
                fname_regex=r"data_(?P<start>\d+)\.cdf")

        self.assertListEqual(sorted(found), sorted(expected))

    def _reimei_like_archive(self, archive):
        # JAXA DARTS files REIMEI passes from the last day(s) of a month in the next month's folder:
        # 2008/03 holds RE_ESA_20080229111427.L2
        layout = {'2008/02': ['RE_ESA_20080228000000.L2'],
                  '2008/03': ['RE_ESA_20080229111427.L2', 'RE_ESA_20080301000154.L2']}
        for folder, names in layout.items():
            os.makedirs(f"{archive}/{folder}")
            for name in names:
                open(f"{archive}/{folder}/{name}", 'w').close()
        return dict(split_frequency='monthly', url_pattern=archive + r"/{Y}/{M:02d}/RE_ESA_\d+\.L2",
                    start_time='2008-02-29T11:15', stop_time='2008-02-29T11:20',
                    fname_regex=r"RE_ESA_(?P<start>\d+)\.L2", date_format='%Y%m%d%H%M%S')

    def test_random_split_lists_only_the_folders_of_the_requested_periods_by_default(self):
        with tempfile.TemporaryDirectory() as archive:
            found = dad.RandomSplitDirectDownload.list_files(**self._reimei_like_archive(archive))
        self.assertListEqual([url.rsplit('/', 1)[-1] for url in found], ['RE_ESA_20080228000000.L2'])

    def test_list_next_folder_finds_files_filed_in_the_next_period_folder(self):
        with tempfile.TemporaryDirectory() as archive:
            found = dad.RandomSplitDirectDownload.list_files(**self._reimei_like_archive(archive),
                                                             list_next_folder=True)
        self.assertIn('RE_ESA_20080229111427.L2', [url.rsplit('/', 1)[-1] for url in found])

    def _orbit_like_archive(self, archive):
        # REIMEI orbit files hold 3 to 4 days from the time in their name: the one of 2006-02-27 covers 2006-03-01
        layout = {'2006/02': ['RE_orbit_200602240000.L2', 'RE_orbit_200602270000.L2'],
                  '2006/03': ['RE_orbit_200603030000.L2', 'RE_orbit_200603060000.L2']}
        for folder, names in layout.items():
            os.makedirs(f"{archive}/{folder}")
            for name in names:
                open(f"{archive}/{folder}/{name}", 'w').close()
        return dict(split_frequency='monthly', url_pattern=archive + r"/{Y}/{M:02d}/RE_orbit_\d+\.L2",
                    fname_regex=r"RE_orbit_(?P<start>\d+)\.L2", date_format='%Y%m%d%H%M')

    def _orbit_files(self, start, stop):
        with tempfile.TemporaryDirectory() as archive:
            found = dad.RandomSplitDirectDownload.list_files(**self._orbit_like_archive(archive),
                                                             start_time=start, stop_time=stop)
        return [url.rsplit('/', 1)[-1] for url in found]

    def test_the_start_of_a_period_is_read_from_the_last_file_of_the_previous_folder(self):
        self.assertListEqual(self._orbit_files('2006-03-01', '2006-03-02'), ['RE_orbit_200602270000.L2'])

    def test_the_last_file_of_a_folder_ends_where_the_next_folder_starts(self):
        # it would be downloaded for every request of the month otherwise
        self.assertListEqual(self._orbit_files('2006-03-07', '2006-03-08'), ['RE_orbit_200603060000.L2'])

    def test_a_range_across_two_folders_reads_each_file_once(self):
        self.assertListEqual(self._orbit_files('2006-02-28', '2006-03-04'),
                             ['RE_orbit_200602270000.L2', 'RE_orbit_200603030000.L2'])

    def test_a_missing_previous_folder_is_not_an_error(self):
        # the month before the first file of a dataset has no folder
        self.assertListEqual(self._orbit_files('2006-02-25', '2006-02-26'), ['RE_orbit_200602240000.L2'])

    def test_files_named_with_their_stop_do_not_list_the_previous_folder(self):
        with tempfile.TemporaryDirectory() as archive:
            for folder, name in (('2006/02', 'f_20060227_20060303.cdf'), ('2006/03', 'f_20060303_20060306.cdf')):
                os.makedirs(f"{archive}/{folder}")
                open(f"{archive}/{folder}/{name}", 'w').close()
            with mock.patch.object(dad, 'map_ranges', wraps=dad.map_ranges) as map_ranges:
                dad.RandomSplitDirectDownload.list_files(
                    split_frequency='monthly', url_pattern=archive + r"/{Y}/{M:02d}/f_\d+_\d+\.cdf",
                    fname_regex=r"f_(?P<start>\d+)_(?P<stop>\d+)\.cdf", start_time='2006-03-04',
                    stop_time='2006-03-05')
        self.assertEqual([call.args[0].split('/')[-2] for call in map_ranges.call_args_list], ['03'])

    def test_list_next_folder_reaches_the_listing_not_the_file_reader(self):
        read = []
        with tempfile.TemporaryDirectory() as archive:
            params = self._reimei_like_archive(archive)
            get_product(split_rule='random', variable='counts', list_next_folder=True,
                        file_reader=lambda url, variable, **kwargs: read.append((url, kwargs)), **params)
        self.assertIn('RE_ESA_20080229111427.L2', [url.rsplit('/', 1)[-1] for url, _ in read])
        self.assertTrue(all('list_next_folder' not in kwargs for _, kwargs in read))

    @data(
        (
                "https://cdaweb.gsfc.nasa.gov/pub/data/arase/pwe/hfa/l3/1min/{Y}/erg_pwe_hfa_l3_1min_{Y}{M:02d}{D:02d}_v05_11.cdf",
                "regular", "ne_mgf", "2018-02-01", "2018-02-02"),
        (
                "http://themis.ssl.berkeley.edu/data/themis/thb/l2/scm/{Y}/thb_l2_scm_{Y}{M:02d}{D:02d}_v01.cdf",
                "regular", "thb_scf_gse", "2008-07-23T10", "2008-07-23T15"),
        (
                r"https://cdaweb.gsfc.nasa.gov/pub/data/solar-orbiter/rpw/low_latency/ll02/sbm1/{Y}/solo_ll02_rpw-sbm1_{Y}{M:02d}{D:02d}t\d+-\d+t\d+_v\d+u.cdf",
                "random", "DT1_SBM1", "2021-07-23T10", "2021-07-25T23",
                {'fname_regex': r'solo_ll02_rpw-sbm1_(?P<start>\d+t\d+)-(?P<stop>\d+t\d+)_v(?P<version>\d+)u\.cdf'}),
    )
    @unpack
    def test_download_existing_data(self, url_pattern, split_rule, variable, start_time, stop_time, kwargs=None):
        kwargs = kwargs or {}
        data = get_product(
            url_pattern=url_pattern,
            split_rule=split_rule,
            variable=variable, start_time=start_time, stop_time=stop_time, **kwargs)
        self.assertIsNotNone(data)

    def test_get_product_codec_override_reads_local_file(self):
        # get_product(codec=not_None) overrides the default codec with codec.load_variable.
        #
        #  the file_reader expects url-first arguments,
        #  but codec.load_variable expects variable-first arguments.
        #
        # This test fails before the fix in 2024-06-05,
        common = {"url_pattern": f"{__HERE__}/resources/ac_h2s_mfi_cdaweb.nc",
                  "split_rule": "regular", "variable": "Magnitude",
                  "start_time": "2009-06-01", "stop_time": "2009-06-03"}
        via_codec_file_loader = get_product(**common, codec="application/x-netcdf")
        self.assertIsNotNone(via_codec_file_loader)
        self.assertGreater(len(via_codec_file_loader), 0)

    def test_get_data_honors_declared_codec(self):
        # _get_data must forward the inventory 'codec' key to get_product,
        #
        # But a wrong pop of the codec key would cause default to be used.
        # This test fails before the fix
        from unittest.mock import patch
        from speasy.core.inventory.indexes import ParameterIndex
        from speasy.data_providers.generic_archive import GenericArchive

        nc = f"{__HERE__}/resources/ac_h2s_mfi_cdaweb.nc"
        cfg = {'inventory_path': 'archive/test/DS', 'master_cdf': nc,
               'url_pattern': nc, 'split_rule': 'regular',
               'codec': 'application/x-netcdf'}
        param = ParameterIndex(name='Magnitude', provider='archive',
                               uid='archive/test/DS/Magnitude',
                               meta={'spz_ga_cfg': dict(cfg)})
        provider = object.__new__(GenericArchive)
        with patch.object(dad, 'get_codec', wraps=dad.get_codec) as get_codec_spy:
            v = provider._get_data(product=param, start_time='2009-06-01', stop_time='2009-06-03')
        resolved = [c.args[0] for c in get_codec_spy.call_args_list if c.args]
        self.assertIsNotNone(v)
        self.assertGreater(len(v), 0)
        self.assertIn('application/x-netcdf', resolved)   # declared codec drove the read

    def test_get_data_does_not_mutate_inventory_config(self):
        # _get_data reads and pops product.spz_ga_cfg 
        # but this in place popping corrupts the inventory for later usages
        #
        # This test fails before the fix 
        from unittest.mock import patch
        from speasy.core.inventory.indexes import ParameterIndex
        from speasy.data_providers.generic_archive import GenericArchive

        cfg = {'inventory_path': 'archive/test/DS', 'master_cdf': 'https://x/master.cdf',
               'url_pattern': 'https://x/file.cdf', 'split_rule': 'regular'}
        param = ParameterIndex(name='X', provider='archive',
                               uid='archive/test/DS/X', meta={'spz_ga_cfg': cfg})
        provider = object.__new__(GenericArchive)
        with patch('speasy.data_providers.generic_archive.get_product', return_value=None):
            provider._get_data(product=param, start_time='2009-06-01', stop_time='2009-06-02')
        self.assertIn('inventory_path', param.spz_ga_cfg)   # must survive the previous _get_data call
        self.assertIn('master_cdf', param.spz_ga_cfg)

    def test_get_data_end_to_end_master_nc_values(self):
        # End-to-end through a NetCDF master: inventory build (ISTP path via
        # extract_from_master) + data retrieval, asserting values == native pyistp read.
        #
        # codec 'nc' plays a double role: it selects the ISTP build path in
        # _dataset_from_master AND resolves to the netcdf codec for get_product.
        import tempfile
        import yaml
        import pyistp
        from speasy.core.inventory.indexes import SpeasyIndex
        from speasy.data_providers.generic_archive import load_inventory_file, GenericArchive

        nc = f"{__HERE__}/resources/ac_h2s_mfi_cdaweb.nc"
        entry = {
            "DS_nc_master": {
                "inventory_path": "archive/test",
                "master_file": nc,
                "url_pattern": nc,
                "split_rule": "regular",
                "codec": "nc",
            }
        }
        with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as f:
            yaml.safe_dump(entry, f)
            yaml_path = f.name
        try:
            root = SpeasyIndex(name="root", provider="archive", uid="root")
            load_inventory_file(yaml_path, root)

            # Navigate the built tree to the Magnitude parameter (proves extract_from_master ran)
            dataset = root.archive.test.DS_nc_master
            param = dataset.Magnitude

            provider = object.__new__(GenericArchive)
            result = provider._get_data(product=param,
                                        start_time="2009-06-01", stop_time="2009-06-04")
        finally:
            os.unlink(yaml_path)

        oracle = pyistp.load(file=nc).data_variable("Magnitude").values

        self.assertIsNotNone(result)
        self.assertEqual(len(result), len(oracle))              # 49 points, nothing lost
        np.testing.assert_array_equal(result.values.ravel(), oracle.ravel())

    def test_get_data_end_to_end_inline_variables_values(self):
        # End-to-end through the inline 'variables:' format (metadata comes from the YAML
        # itself, no master file): inventory build + data retrieval, asserting values match
        # a native pyistp read of the same file.
        #
        # 'meta' and 'variables' are archive-config-only keys with no place in get_product()'s
        # signature; spz_ga_cfg carries the whole YAML entry unfiltered, so both leak all the
        # way to _read_cdf(url, variable, master_cdf_url=None) which has no **kwargs to absorb
        # them, raising TypeError. This test fails before the fix.
        import tempfile
        import yaml
        import pyistp
        from speasy.core.inventory.indexes import SpeasyIndex
        from speasy.data_providers.generic_archive import load_inventory_file, GenericArchive

        cdf = f"{__HERE__}/resources/ac_k2_mfi_20220101_v03.cdf"
        entry = {
            "DS_inline": {
                "inventory_path": "archive/test",
                "meta": {"Mission_group": "ACE"},
                "variables": {"Magnitude": {"meta": {"UNITS": "nT"}}},
                "url_pattern": cdf,
                "split_rule": "regular",
            }
        }
        with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as f:
            yaml.safe_dump(entry, f)
            yaml_path = f.name
        try:
            root = SpeasyIndex(name="root", provider="archive", uid="root")
            load_inventory_file(yaml_path, root)

            dataset = root.archive.test.DS_inline
            param = dataset.Magnitude

            provider = object.__new__(GenericArchive)
            # url_pattern has no {Y}/{M}/{D} placeholders, so it resolves to the same fixed
            # file regardless of date; keep the range inside a single default "daily" split
            # period so file_reader is only called once (a second, identical fetch would
            # only be pruned by merge()'s "covered by previous" dedup, which isn't what this
            # test is about).
            result = provider._get_data(product=param,
                                        start_time="2022-01-01", stop_time="2022-01-01T23:59")
        finally:
            os.unlink(yaml_path)

        oracle = pyistp.load(file=cdf).data_variable("Magnitude").values

        self.assertIsNotNone(result)
        self.assertEqual(len(result), len(oracle))
        np.testing.assert_array_equal(result.values.ravel(), oracle.ravel())

    def _get_data_for_patch_meta_test(self, extra_entry_keys=None):
        # Shared setup for the meta-patching tests below: an inline 'variables:' dataset whose
        # hand-typed meta both overlaps with a real file attribute (UNITS) and adds one the file
        # doesn't have (Custom_field), so we can tell file-derived and YAML-derived meta apart.
        import tempfile
        import yaml
        from speasy.core.inventory.indexes import SpeasyIndex
        from speasy.data_providers.generic_archive import load_inventory_file, GenericArchive

        cdf = f"{__HERE__}/resources/ac_k2_mfi_20220101_v03.cdf"
        entry = {
            "DS_patch": {
                "inventory_path": "archive/test",
                "meta": {"Mission_group": "ACE"},
                "variables": {"Magnitude": {"meta": {"UNITS": "made_up_unit", "Custom_field": "custom_value"}}},
                "url_pattern": cdf,
                "split_rule": "regular",
                **(extra_entry_keys or {}),
            }
        }
        with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as f:
            yaml.safe_dump(entry, f)
            yaml_path = f.name
        try:
            root = SpeasyIndex(name="root", provider="archive", uid="root")
            load_inventory_file(yaml_path, root)
            param = root.archive.test.DS_patch.Magnitude
            provider = object.__new__(GenericArchive)
            return provider._get_data(product=param, start_time="2022-01-01", stop_time="2022-01-01T23:59")
        finally:
            os.unlink(yaml_path)

    def test_get_data_patches_meta_missing_from_file_by_default(self):
        # By default (no 'meta_priority' key), YAML-only fields not present in the real file
        # (Custom_field) should still reach the returned SpeasyVariable -- but fields the file
        # already provides (UNITS) keep the file's own value. This test fails before the fix:
        # today _get_data() never looks at the inventory's own meta at all.
        result = self._get_data_for_patch_meta_test()
        self.assertEqual(result.meta.get("Custom_field"), "custom_value")
        self.assertEqual(result.meta.get("UNITS"), "nT")  # the file's real value, not the YAML one

    def test_get_data_meta_priority_yaml_overrides_file(self):
        # 'meta_priority: yaml' makes YAML-declared fields win over the file's own attributes.
        result = self._get_data_for_patch_meta_test(extra_entry_keys={"meta_priority": "yaml"})
        self.assertEqual(result.meta.get("Custom_field"), "custom_value")
        self.assertEqual(result.meta.get("UNITS"), "made_up_unit")

    def test_get_product_with_custom_loader(self):
        v = get_product(
            url_pattern="https://cdaweb.gsfc.nasa.gov/pub/data/arase/pwe/hfa/l3/1min/{Y}/erg_pwe_hfa_l3_1min_{Y}{M:02d}{D:02d}_v05_11.cdf",
            split_rule="regular",
            variable="ne_mgf", start_time="2018-02-01", stop_time="2018-02-02",
            file_reader=_custom_cdf_loader)
        self.assertIsNotNone(v)
        self.assertTrue(v.meta.get("_custom_cdf_loader"))

    @data(
        "https://cdaweb.gsfc.nasa.gov/pub/data/arase/pwe/hfa/l3/1min/2018/erg_pwe_hfa_l3_1min_20180102_v05_11.cdf",
        "http://themis.ssl.berkeley.edu/data/themis/thb/l2/gmom/0000/thb_l2_gmom_00000000_v01.cdf",
        "https://cdaweb.gsfc.nasa.gov/pub/software/cdawlib/0MASTERS/erg_orb_l3_t89_00000000_v01.cdf"

    )
    def test_build_inventory_from_remote_cdf(self, url):
        parameters = extract_parameters(
            url_or_istp_loader=url,
            provider="test")
        self.assertGreater(len(parameters), 0)

    def test_build_inventory_from_remote_cdf_cda_trick(self):
        parameters = extract_parameters(
            url_or_istp_loader="https://cdaweb.gsfc.nasa.gov/pub/software/cdawlib/0MASTERS/wi_sfsp_3dp_00000000_v01.cdf",
            provider="cda",
            enable_cda_trick=True
        )
        self.assertGreater(len(parameters), 0)
        for p in parameters:
            if p.spz_name() == "FLUX":
                self.assertEqual(p.VIRTUAL.lower(), "true")

    @data(
        # (spz.inventories.data_tree.archive.cda.Arase_ERG.PWE.HFA.erg_pwe_hfa_l3_1min.ne_mgf, "2018-01-06T10",
        # "2018-01-06T12"),
        ("archive/cda/Arase_ERG/PWE/HFA/erg_pwe_hfa_l3_1min/ne_mgf", "2018-01-06T10", "2018-01-06T12"),
        ("archive/cda/Arase_ERG/PWE/HFA/erg_pwe_hfa_l3_1min/ne_mgf", "2018-01-01T10", "2018-01-01T12"),
        ("archive/cda/MMS/MMS1/FPI/BURST/MOMS/mms1_fpi_brst_l2_des_moms/mms1_des_energyspectr_mz_brst", "2018-01-30T10",
         "2018-02-01T12"),
        ("archive/cda/MMS/MMS1/FPI/BURST/MOMS/mms1_fpi_brst_l2_des_moms/mms1_des_temppara_brst", "2018-02-28",
         "2018-03-02")

    )
    @unpack
    def test_get_data(self, product, start, stop):
        v = spz.get_data(product, start, stop)
        self.assertIsNotNone(v)

    @data(
        ("archive/cda/MMS/MMS1/FGM/SRVY/mms1_fgm_srvy_l2/mms1_fgm_b_bcs_srvy_l2",
         "2019-08-19",
         "2019-08-25"),
    )
    @unpack
    def test_get_data_with_no_file(self, product, start, stop):
        v = spz.get_data(product, start, stop)
        self.assertIsNone(v)

    @data(
        ("archive/cda/MMS/MMS1/FGM/SRVY/mms1_fgm_srvy_l2/mms1_fgm_b_bcs_srvy_l2",
         "2010-08-19",
         "2010-08-25"),
        ("archive/cda/MMS/MMS1/FPI/BURST/MOMS/mms1_fpi_brst_l2_des_moms/mms1_des_temppara_brst",
         "2006-02-28",
         "2006-03-02"),
        ("archive/cda/MMS/MMS1/FPI/FAST/MOMS/mms1_fpi_fast_l2_des_moms/mms1_des_energyspectr_omni_fast",
         "2010-01-30T10",
         "2010-02-01T12"),
    )
    @unpack
    def test_get_data_outside_of_range(self, product, start, stop):
        v = spz.get_data(product, start, stop)
        self.assertIsNone(v)

    def test_axes_merging_across_files(self):
        v = spz.get_data("archive/cda/MMS/MMS1/FPI/FAST/MOMS/mms1_fpi_fast_l2_des_moms/mms1_des_energyspectr_omni_fast",
                         "2018-01-05",
                         "2018-01-07")
        self.assertIsNotNone(v)
        self.assertEqual(len(v), len(v.axes[1]))

    def test_map_ranges_simple_case(self):
        ranges = dad.map_ranges(
            url="https://sciqlop.lpp.polytechnique.fr/cdaweb-data/pub/data/ace/mag/level_2_cdaweb/mfi_h0/2010/.*.cdf",
            fname_regex=r"ac_h0_mfi_(?P<start>\d+)_v(?P<version>\d+).cdf",
            date_format="%Y%m%d", force_refresh=True)
        self.assertEqual(len(ranges), 365)
        self.assertEqual(ranges[0][1], (make_utc_datetime("2010-01-01"), make_utc_datetime("2010-01-02")))
        self.assertEqual(ranges[-1][1], (make_utc_datetime("2010-12-31"), None))

    def test_map_ranges_burst_files(self):
        ranges = dad.map_ranges(
            url="https://sciqlop.lpp.polytechnique.fr/cdaweb-data/pub/data/mms/mms1/scm/brst/l2/schb/2021/07/.*.cdf",
            fname_regex=r"mms1_scm_brst_l2_schb_(?P<start>\d+)_v(?P<version>[\d\.]+).cdf",
            date_format="%Y%m%d%H%M%S", force_refresh=True)
        self.assertEqual(len(ranges), 841)
        self.assertEqual(ranges[0][1],
                         (make_utc_datetime("2021-07-01T00:03:43"), make_utc_datetime("2021-07-01T01:13:13")))
        self.assertEqual(ranges[-1][1],
                         (make_utc_datetime("2021-07-31T23:58:33"), None))

    def test_map_ranges_with_start_and_stop_in_filename(self):
        ranges = dad.map_ranges(
            url="https://sciqlop.lpp.polytechnique.fr/cdaweb-data/pub/data/solar-orbiter/swa/science/l2/eas1-tm3d-psd/2024/.*cdf",
            fname_regex=r"solo_l2_swa-eas1-tm3d-psd_(?P<start>\d+t\d+)-(?P<stop>\d+t\d+)_v(?P<version>\d+)\.cdf",
            date_format="%Y%m%dT%H%M%S",
            force_refresh=True)
        self.assertEqual(len(ranges), 256)
        self.assertEqual(ranges[0][1],
                         (make_utc_datetime("2024-01-04T05:31:42"), make_utc_datetime("2024-01-04T05:36:40")))


if __name__ == '__main__':
    unittest.main()
