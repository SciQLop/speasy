History

1.12.0 (2026-12-26)
-------------------

New features:

* The inventory can be held by a native store instead of Python objects (#433). It is off by default: set
  ``inventories.backend`` (or ``SPEASY_INVENTORIES_BACKEND``) to ``native``, after
  ``pip install "speasy[native-inventory]"``. Providers then build their tree straight in the store, so Speasy starts
  faster and takes less memory. Inventory nodes behave the same, writes included, and virtual products are in the store
  too.

Improvements:

* ``import speasy`` is about 4 times faster and takes 58 MB instead of 147 MB: matplotlib, pandas, astropy and netCDF4
  are now loaded on first use only.
* ``speasy.virtual_products.resample`` and ``interpolate`` accept a single product, e.g. ``resample(B, "1s")``, and then
  return a single expression with all its components. Before, it was split without a word into one expression per
  component; ``resample(list(B), "1s")`` still does that.
* Virtual products: a constant given to ``resample`` or ``interpolate``, an operation without any product, and a path or
  a ``meta`` key that is already taken or reserved now fail at once, with an error that says what to change (#468).

Bug fixes:

* Virtual products: registering ``virtual/x`` after ``virtual/x/y``, or registering it again, no longer removes
  ``virtual/x/y`` from the inventory tree (#468).
* CDAWeb: about 550 products were missing, e.g. ``cda/WI_ELSP_3DP/FLUX`` (Wind), ``cda/AC_K0_MFI/BGSEc`` (ACE), GOES
  ephemeris and Polar PWI, and 60 others had the description or units of another variable. Their CDF files hold two
  kinds of variables, whose attributes were mixed up. Inventories loaded from the proxy are fixed once the proxy is
  updated.
* A variable with an attribute pointing to a variable that its file doesn't have, e.g.
  ``cda/PSP_ISOIS-EPILO_L2-PE/Electron_Counts_ChanE``, can be saved to CDF (#334).
* Listing the products of a very deep inventory tree, or of one with a cycle, no longer fails.
* Reading cached data no longer takes the cache's write lock, which all processes share. One slow reader, e.g. on a
  saturated disk, could block every other process until their requests failed with "database is locked". Only the
  fragments to download are now locked, in one short transaction.
* A failed or interrupted (Ctrl-C) request releases all its cache locks. Before, those of the other pieces it had to
  download stayed, and other requests for the same data waited up to 10 minutes.
* A request waiting for data that another one fails to download now downloads it itself. Before, it got no data, or
  incomplete data, without any error.
* A request so slow that another one took over no longer deletes or replaces the other one's lock or data.
* Two processes can't get the same cache lock any more: when the previous one was released at the wrong moment, or when
  they ran in different containers with the same thread id. The data was then downloaded twice.
* An interrupted CDAWeb inventory build is done again at the next start. Before, the old inventory stayed until CDAWeb
  published a new one.
* Several processes building the CDAWeb inventory at the same time no longer delete each other's files, which could
  save an inventory with missing products for all of them. One downloads and builds, the others wait and load the
  result. The first build after the update downloads the CDAWeb master files again (about 560 MB). It doesn't
  concern inventories loaded from the proxy.
* Going back to a Speasy version older than 1.8 and forward again no longer breaks ``import speasy``.
* A remote file cached in text mode can be opened in binary mode, and the other way round.
* Threads using a provider (e.g. ``spz.cda``) for the first time at the same moment no longer get ``None``, nor an
  empty or partial inventory: they wait until it has started. Refreshing an inventory no longer empties it meanwhile, and
  two refreshes can't run at the same time.
* Several processes can start on the same cache folder at the same time. One of them could delete a healthy cache that
  the others were using, or empty a new one they had just written to; on Windows it could fail with an access error.
  Speasy no longer deletes a cache it can't open: it runs without it, and a warning says how to fix it.

Dependencies:

* pysciqlop-cache 0.5.1 or later: it fixes data loss, deadlocks and long waits when several processes share the cache,
  and a damaged cache starts again empty without disturbing the processes that use it. Its write-ahead log stays small
  when several processes write nonstop.
* pycdfpp 0.21.0 or later: it reads the attributes of the CDAWeb products above right, and a damaged CDF file gives an
  error instead of wrong values or a crash.

1.11.0 (2026-12-21)
-------------------

New features:

* Jupyter shows a summary card for variables, datasets, catalogs, time tables and inventory nodes, with metadata and
  long lists in collapsible sections (#8). Time series get a small line preview, spectrograms a small heatmap.
  Displaying an inventory node never triggers a lazy HAPI load.
* ``spz.config``, a section such as ``spz.config.amda``, and a single entry display as tables in Jupyter: value,
  where it comes from, environment variable and description.
* 3DView: rotation matrices between frames, one product per source frame under ``Transforms/<frame>``, the target
  frame given by ``coordinate_frame``, as for trajectories:
  ``spz.get_data("cdpp3dview/Transforms/GSE", start, stop, coordinate_frame="GSM")``. The result has shape
  ``(n, 3, 3)``, with ``COORDINATE_SYSTEM`` the source frame and ``TARGET_SYSTEM`` the target one
  (``v_target = M @ v_source``, the Cluster CAA convention). Trajectories carry ``COORDINATE_SYSTEM`` too.
* A host that doesn't answer (connection refused, unknown name, timeout) is skipped for 5 minutes: requests to it
  raise ``HostDown``, a ``ConnectionError``, at once, instead of each waiting for its own timeout and retries. A
  down server no longer slows every call that touches it, start-up included. The first request after the delay
  tries again. ``core.host_down_retry_delay`` sets the delay, in seconds. HTTP error statuses don't count.
* REIMEI: ESA and ISA ``flux`` in cm^-2 s^-1 sr^-1 eV^-1, computed from each file header's calibration (NaN for the
  channels without G-factor and the ramping steps). Two new archive datasets from the same DARTS Level-2 folder:
  ``orbit`` (position, velocity, footprint, invariant latitude, MLT) and ``gas_l2`` (magnetic field in nT, in the
  satellite axes).

Bug fixes:

* Printing ``spz.config`` or its AMDA section showed the AMDA password in clear, so it ended up in saved notebook
  outputs. Every display now masks it.
* Generic archive: a random-split dataset whose file names hold only a start time lost the data between the start
  of each period and its first file, which sits in the previous period's folder. That folder is now listed too.
  A missing local folder lists as empty, like a remote 404.
* 3DView: the stop time is left out of each answer, as the cache already did: a cached request gave one point less
  than the same request with ``disable_cache``.
* ISTP: a variable with more than two dimensions and a grid of labels (one per matrix element) failed to load.
  Only a flat list of labels becomes column names now.
* A cache lookup right after a fetch lock expired (a lock left by a process that was killed) crashed with
  ``'NoneType' object has no attribute 'is_expired'``: for about a second the cache backend reports the expired entry
  as missing but refuses to replace it. The dead entry is now deleted and the lock taken.
* A fetch lock left by a killed process made other requests for the same data wait 10 minutes, then return no data.
  A waiter now takes the lock over and fetches the data itself: at once when the owner process is gone (Linux), after
  the timeout otherwise. Only one waiter fetches; a lock released because there was no data is not fetched again.
* HAPI spectra (a 1-D array with bins, such as the das2 Cassini RPWS and LISIRD spectra) and REIMEI ``total`` and
  ``gomi`` counts carry ``DISPLAY_TYPE`` spectrogram, on the inventory node and the data. SciQLop drew them as one
  line per bin.
* AMDA: when the list of the user's time tables, catalogs, derived or private parameters can't be downloaded, only
  that folder is missing, with a warning saying to retry with ``spz.update_inventories()``. It raised an
  ``AttributeError``, which disabled AMDA when it started.

Dependencies:

* pysciqlop-cache 0.4.4 or later: it treats an expired entry as absent when adding one, which removes the cause of
  the cache crash above (same on-disk layout, no migration).

1.10.0 (2026-11-26)
-------------------

New features:

* numpy reductions on a ``SpeasyVariable`` take negative axes and tuples of axes, refuse ``keepdims=True`` with a clear
  message, and keep the column names when dimension 1 stays.
* Indexing works along any dimension: ``var[:, :, 3]`` drops the axis, ``var[:, :, 1:3]`` keeps part of it, with the
  axis values and bin widths cut to match (record-varying axes per record). A variable without column names, such as
  what ``sel`` and ``integrate`` return, takes positions and numpy's ``column_i`` names: ``var[:, 0]``.
* ``speasy.signal.reduction`` adds what numpy can't do along an axis: ``dimension`` (find an axis by name, or part of
  one), ``sel`` (select by value, as in xarray, open-ended ranges included) and ``integrate`` (value times bin width)
  (docs: "Selecting and reducing axes").
* ``speasy quicklook`` applies a product's ``reduce`` key from the SciQLop template before plotting: a list of
  operations (``isel``, ``sel``, ``sum``, ``mean``, ``integrate``) along named axes,
  ``[{"op": "mean", "axis": "phi"}, ...]``, so a 3D particle distribution can be drawn as an energy spectrogram.
  The key is checked when the template is loaded. ``speasy.plotting.sciqlop_template.apply_operations`` and
  ``OPERATIONS`` are public, for SciQLop.
* ISTP axes keep their bin widths: ``VariableAxis.delta_plus`` / ``delta_minus`` come from the axis' DELTA_PLUS_VAR /
  DELTA_MINUS_VAR, or from DELTA_PLUS / DELTA_MINUS holding the values (Cluster). A side the file doesn't give stays
  None, and ``integrate`` then asks for edges, as ISTP defines the two only as a pair. Data cached before has none, and
  ``integrate`` then takes the widths from the midpoints between the axis values.
* The time axis keeps the Epoch's measurement periods too: ``VariableTimeAxis.delta_plus`` / ``delta_minus`` are
  durations (timedelta64[ns], one per record), read in the delta's own UNITS, else in the Epoch's unit. MMS FPI fast
  gives +4.5 s / -0 s, Cluster CIS 3D distributions +duration / -0 s.
* ``speasy.core.exceptions`` holds Speasy's public exceptions, all derived from ``SpeasyError``. An unknown product
  id now raises ``UnknownProduct`` (or ``UnknownProvider``, ``UnknownDataset``, ``UnknownParameter``,
  ``UnknownVirtualProduct``), still a ``ValueError``, from every provider. The existing exceptions keep their old
  import paths and built-in bases. An unknown CSA dataset used to raise a bare ``KeyError``.
* A CEF (Cluster Exchange Format) codec, built on `CEFast <https://github.com/SciQLop/CEFast>`_:
  ``get_codec("cef")`` reads CEF 2.0 files, with their support axes (``DEPEND_i``), column names (``LABEL_i`` or
  ``REPRESENTATION_i``), units and fill values. CEF attributes are also given their ISTP names (``DISPLAY_TYPE``,
  ``VAR_TYPE``, ``SI_conversion``), so plots work as for CDF files.
* CSA: the 1081 datasets the archive only serves as CEF are now listed and readable (auxiliary data, magnetic
  footprints, L-star, MAARBLE wave products…).
* CSA: data is downloaded as CEF by default, about twice as fast as CDF, which CSA converts on each request.
  ``spz.config.csa.output_format`` or ``output_format="CDF_ISTP"`` on a request switches back to CDF for the datasets
  CSA serves as CDF. Each format keeps its own cache entries: data cached from CDF before is downloaded again as CEF.
  CSA requests skip proxies older than 0.27.0, whose speasy can't take the format.
* ``get_data(..., force_refresh=True)`` downloads the data again even when the cache is up to date,
  and stores the result in the cache. It works with every provider, and always bypasses the proxy
  server.
* ``speasy.DataIndex(path)``, a persistent data index (#122): a folder that keeps exactly the data a
  study used, never expires, and works offline. ``DataIndex.get_data`` downloads only what the index
  doesn't hold yet; ``refresh=True`` and ``update_all_data()`` download it again on request.
  ``export_data`` and ``import_data`` hand an index to someone else as a single tar. It stores whatever
  ``speasy.get_data`` gives (time series, datasets, timetables, catalogs), and ``DataIndex.get_data``
  takes the same arguments. Inside a ``with spz.DataIndex(path):`` block, plain ``spz.get_data`` goes through the index,
  so existing code becomes reproducible unchanged; it is back to normal when the block ends. The ``speasy index``
  command fills (``fill``, with the same ranges as ``cache warm``), inspects, exports and imports one.
* ``numcodecs`` is now a dependency (except under Pyodide), so data from the community cache server
  always comes ``blosc`` compressed. The ``blosc`` extra is kept, empty, so ``speasy[blosc]`` still
  installs. ``speasy.core.proxy.blosc_arrays`` encodes numpy arrays in that same format, the inverse of
  ``unblosc_arrays``.
* CDAWeb parameters in the inventory carry their ``DEPEND_0``, the name of their time variable, so
  parameters sharing a time axis can be told apart from the inventory alone.
* Direct archives (and ``speasy.core.any_files``) can read files from FTP servers: use an ``ftp://``
  URL in ``url_pattern`` or ``master_file``. Folder listing (``use_file_list``, ``random`` splits) and
  the file cache work as for HTTP.
* ``DataProvider.request_options(**kwargs)``, a classmethod, gives the ``get_data`` options that change
  the returned data, with their defaults filled in: the coordinate system for SSCWeb, the frame and
  sampling for CDPP 3DView, and the output format, restricted period and template inputs for AMDA. It
  works without starting the provider. ``speasy.core.dataprovider.provider_class(name)`` gives the
  class registered under a provider name or alias.
* CDAWeb waveform datasets stored as buckets (PSP FIELDS burst, SolO RPW TDS and LFR, Van Allen Probes
  EMFISIS, TRACERS TS1/TS2 MSC, Voyager PWS) are served as flat time series with one timestamp per sample.
  SolO RPW LFR variables are split per sampling rate (``<variable>_F0``, ``_F1``, ``_F2``), and the SolO RPW
  waveform datasets missing from CDAWeb's inventory are added to it.
* Virtual products: ``speasy.virtual_products.register_virtual_product("virtual/<path>", function)``, or used as a
  decorator, serves a local function as a product, through ``spz.get_data`` and the inventory tree, with optional
  ``meta`` and ``labels`` (docs: "Virtual products"). Packages ship them through a ``speasy.virtual_products`` entry
  point; ``.py`` files in the user's ``virtual_products`` folder, and in ``core.user_vp_extra_dirs``, are loaded by
  ``import speasy``, a broken one is skipped with a warning naming the file. A product that requests itself, at any
  time range, is refused.
* Virtual expressions: Python operators on inventory products (``+ - * / **``, negation, ``abs``) build an expression,
  such as ``10 * B / N``, without downloading anything. It is computed by calling it with a time range, or registered
  as a virtual product. Products on different time axes raise ``TimeAxisMismatch`` unless aligned with
  ``speasy.virtual_products.resample`` (one regular grid) or ``interpolate`` (the time axis of a reference product).
  Fill values and values outside VALIDMIN/VALIDMAX become NaN first, and UNITS are kept when the operation preserves
  them (docs: "Virtual expressions").
* A ``speasy`` command, runnable with ``uvx speasy``: ``get`` (to a ``.cdf``, ``.csv`` or ``.nc`` file),
  ``config show/set/reset/add/remove`` (with the source of each value, passwords masked, bad values refused),
  ``providers list/enable/disable``, ``archive validate/dirs``, ``cache info``, ``cache warm`` (prefetch products on
  time ranges given on the command line, in a file, or by the events of a timetable or catalog), ``index`` (see
  ``DataIndex`` above) and ``quicklook`` (one image per day, month or year from a SciQLop plot template) (docs:
  "Command line"). The config helpers it uses are in ``speasy.config`` for Python use.
* ``speasy.data_providers.generic_archive.validate_inventory_file(file, start_time, stop_time)`` checks a direct-archive
  YAML file: unknown keys (with a "did you mean"), missing or invalid values, and optionally one fetch per dataset.
  A broken file or dataset no longer shows up as an empty folder, or disables the whole archive provider: it costs only
  itself, with a warning saying why.
* A ``hapi`` provider serves every server of the official HAPI registry (the 15 servers of
  https://github.com/hapi-server/servers): ``spz.get_data("hapi/<server>/<dataset>/<parameter>", start, stop)`` and
  ``spz.inventories.tree.hapi.<server>``. A server's catalog and each dataset's details load on first access, the
  path shown by the tree works as a product string, and requests are split on each server's maximum duration. The
  ``[HAPI]`` config section disables servers (CDAWeb, AMDA, CSA and SSCWeb are always left to their native providers)
  and adds others. With speasy-proxy 0.27.0 or later, the tree and the data come through the proxy (docs: "HAPI
  servers").
* ``SpeasyVariable.to_dataarray()`` / ``SpeasyVariable.from_dataarray()`` and ``Dataset.from_xarray()`` convert to and
  from xarray: dims and coords are named after the axes, record-varying axes become time-dependent coords, columns a
  coordinate, and ISTP UNITS, FILLVAL, VALIDMIN, VALIDMAX the CF attributes. xarray is the optional ``speasy[xarray]``
  extra.
* ``SpeasyVariable.with_labels()`` and ``with_meta()`` give a new variable sharing the data, with other column names or
  metadata. ``from_dataframe`` accepts any ``DatetimeIndex``, timezone-aware or not, and pandas 3's microsecond ones.
* ``var[rows, columns]`` selects both at once, columns by name, position, slice or list. ``//``, ``%`` and ``divmod``
  work on variables like numpy's ``floor_divide`` and ``mod``; ``-v``, ``+v`` and ``abs(v)`` work too, and so does
  ``variable + datetime.timedelta``. ``"2018-01-02" in event`` checks a single time. ``interpolate(ref, [a, None])``
  keeps the ``None`` that ``get_data`` gives for a failed product. ``get_data`` warns when a product's time axis is not
  sorted.
* CDAWeb: the virtual variables ``arr_slice``, ``alternate_view`` (and its ``flip_vert`` variant) and ``clone`` are
  computed from the data files, as CDAWeb computes them, checked against its web service on every dataset using them.
  Those products (FAST ESA energy spectra, IMAGE EUV, RBSP REPT...) no longer go to the web service. FAST files named
  with their orbit number (``%q``) are found in the archive.
* REIMEI ESA and ISA Level-2 counts from JAXA DARTS, under ``archive/darts/REIMEI``, read with a new ``reimei/l2``
  codec. Direct archives get ``list_next_folder`` for archives that file data in the next period's folder.
* ``speasy.core.codecs.has_codec(name)`` tells whether a codec is available.

Behavior changes:

* CDAWeb data read from the archive takes its UNITS, SI_CONVERSION, FILLVAL, VALIDMIN and VALIDMAX from the data file
  that holds the values, through pyistp 0.9.3; the master CDF still gives the other attributes. Where the two disagree,
  these attributes change: MMS FPI fast ``Epoch_plus_var`` used to read as 4.5 ms, it is 4.5 s.
* ``get_codec`` raises a ``ValueError`` listing the registered codecs for an unknown name, instead of returning
  ``None``.
* ``merge()`` refuses variables whose samples differ in shape; it used to broadcast a 1-column variable into every
  column. numpy's joining functions (``np.concatenate``, ``vstack``, ``hstack``...) on variables raise a ``TypeError``
  pointing to ``merge()``.
* SSCWeb raises with SSCWeb's reason when it rejects a request (a bad ``coordinate_system``), instead of returning
  ``None`` after three retries.
* CSA: a range without data gives ``None``; other HTTP errors raise an ``IOError`` that points at an outage.
* AMDA: rejected credentials raise ``InvalidCredentials``, saying how to fix them, instead of disabling the whole
  provider; public products keep working.
* A request whose start is after its stop says to swap them, from ``spz.get_data`` and from every provider.
* A bad value in the config file or the environment falls back to the default with a warning saying how to fix it, and
  ``speasy config set`` refuses one. Boolean entries take only true or false (``maybe`` used to mean false). A cache or
  index folder that can't be created disables it with a warning instead of failing ``import speasy``.
* A direct-archive split rule Speasy doesn't know raises instead of returning ``None``.

Bug fixes:

* CDAWeb patched datasets (PSP FIELDS TDS waveforms among them) no longer crash on a file holding more time records
  than data records, or the reverse: the records present in both are kept, with a warning naming the file.
* Picking columns of a spectrogram whose axis varies with time, such as ``var[:, 1:3]``, cut the axis' records instead
  of its columns and failed.
* The name of a numpy result showed ``<built-in function input>`` for each plain argument:
  ``np.power(b, 2)`` was named ``power(b, <built-in function input>)``. It is now ``power(b, 2)``.
* Slicing a variable by time:

  * ``var["2016-06-03":"2016-06-04"]`` silently returned the whole variable; strings now work, like in ``get_data``;
  * a naive ``datetime`` was read in the computer's local time zone, so in Paris ``var[datetime(2016, 6, 3):]``
    started at 22:00 the day before. Naive datetimes are UTC, like everywhere else in Speasy;
  * any other kind of bound raises ``TypeError`` instead of being ignored.
* CDPP 3DView: when its list of coordinate frames could not be fetched, ``get_data`` silently replaced
  the requested frame by ``J2000``. With 3DView down but the proxy or the local cache still serving
  data, a ``GSE`` request could return ``J2000`` positions. The requested frame is now always kept.
* The HAPI writers (``hapi/csv``, ``hapi/binary``) write headers that validate against the HAPI 3.2 schema:

  * a fill value is written as one number (``"-1e+31"``, ``"NaN"``), not as an array (``"[-1e+31]"``);
    a fill value no double can hold is dropped instead of aborting the write;
  * ``startDate``/``stopDate`` are always written. They default to the span of the records, and new
    ``start_date``/``stop_date`` arguments to ``save_variables`` set the dataset's full range;
  * an empty variable is written as a "no data" (1201) response, which needs ``start_date``/``stop_date``
    (or ``with_headers=False``), instead of raising ``IndexError``;
  * timestamps keep their microseconds or nanoseconds instead of being cut to milliseconds;
  * 64-bit integers too large for HAPI's 32-bit integers are written as doubles instead of wrapping around;
  * ``hapi/csv`` writes missing values as ``NaN`` instead of an empty field;
  * single-column variables are written as scalars, without the ambiguous ``"size": [1]``;
  * empty units become ``null``, bin units default to ``"dimensionless"``, and blank labels are left out;
    per-element units are written as one string when they all agree, as an array when they match a
    1-D size, and are dropped otherwise, instead of crashing;
  * ``vectorComponents`` are only written in a shape HAPI accepts for the parameter;
  * dimensions bins can't describe get ``"centers": null``: ISTP vector components (text labels), so
    CDAWeb vectors can be written at all, and coordinate grids spanning several dimensions;
  * a time-varying axis spanning several dimensions is written with its full ``size`` instead of a
    header that disagrees with its data;
  * bins follow the order of the array's dimensions, and the reader keeps a dimension without
    centers as an index axis so the following axes stay on their own dimension;
  * ``hapi/csv`` can write arrays with more than one dimension besides time;
  * ``hapi/csv`` can read back a header-only "no data" file;
  * bin centers containing NaN or infinity are written as ``null`` instead of invalid JSON;
  * the HAPI readers accept bins given only by their ``ranges``, centered on each range.
* CDAWeb with the default ``BEST`` (or ``FILE``) access method passed on no cache option:
  ``prefer_cache``, ``disable_cache`` and ``disable_proxy`` were ignored, whether the data came from
  the archive or from the web service fallback. ``prefer_cache=True`` now reaches the archive.
* Direct archives (CDAWeb's archive path included) honour ``prefer_cache`` for their folder listings
  too: once the 12 h listing cache had expired, every request listed the folders again, which fails
  offline. With an expired cache, a cached CDAWeb request now makes no network request at all, where
  it made one listing plus a ``HEAD`` request per file.
* CSA works behind an HTTP proxy (``HTTP_PROXY``). It used to be disabled there because of an astroquery
  bug (astropy/astroquery#3228). Its inventory is now fetched with speasy's own small TAP client
  (``speasy.core.tap``), so ``astroquery`` is no longer a dependency, along with the 14 packages only it
  pulled in. In the CSA inventory, empty fields are now ``None`` instead of ``''``.
* CDAWeb: cached data reaching past the end of a dataset's coverage was kept for 7 days, hiding data appended since.
  It is now kept for one hour, as AMDA's already was. Concurrent requests for the same uncached range of CDAWeb or
  CDPP 3DView are downloaded once instead of once per caller (#371).
* An empty fetch kept its cache locks, so any other thread or process asking for the same range waited 10 minutes.
* A failed cache write (a full disk) threw away the data just downloaded; it now warns and returns it.
* CDAWeb datasets whose master drops DEPEND_0 on record-varying support data (SOLO_L2_SWA-EAS-PAD-DEF) failed their
  shape check; such axes are time dependent (#399).
* CDAWeb: variables a master lists but a data file lacks (MMS EPD-EIS) load as no data instead of raising
  ``KeyError``. Axes that don't fit the data (GOES12_EPHEMERIS_SSC, RBSPICE TOFXEH) are dropped, as CDAWeb does, instead
  of failing the request.
* The archive no longer lists the variables CDAWeb masters declare virtual and only its web service computes: about 40
  CDAWeb products that always returned ``None``. A file whose name holds no valid date (Voyager 2 on May 32nd 1984) is
  skipped with a warning instead of failing the request.
* netCDF files: numeric attributes stay numbers, so FILLVAL masking works and ``clamp_with_nan`` no longer crashes on
  VALIDMIN / VALIDMAX.
* AMDA: ``get_data`` works on parameter components such as ``amda/imf(1)``, listed in the tree but refused as unknown.
  The user's timetables, catalogs, derived and private parameters are cached per user: after switching accounts, the
  previous user's lists were served for up to 15 minutes. A request AMDA reports as done but whose result file is
  missing says it is a server-side problem, and failed requests log their reason as warnings.
* CDPP 3DView errors quote the server's answer, not only the HTTP status.
* CSA: a wrong product id gives a clear error instead of a bare ``assert``.
* A proxy answer other than 200 (unknown product, server errors) looked like "no data", so the source was never asked.
  It now falls back to the source with one warning. A failing proxy request no longer prints the raw exception.
* uiowaephtool: Hyperion trajectories returned ``None`` (the server's code is ``hype``); rows past a body's ephemeris
  coverage held 1970 timestamps and junk values, they are dropped; Methone, Anthe, Pallene, Telesto and Helene end in
  2050, not 2094.
* User codec files failed with ``NameError`` when a function used a name defined in the same file.
* The cache is closed at interpreter exit, so an embedding host (Julia's PythonCall) no longer leaks its database.
* ``SpeasyVariable``:

  * ``v[0]`` and ``v[-1]`` select one row, as documented; an unknown column raises a ``KeyError`` listing the columns;
  * numpy functions taking lists of variables recursed forever;
  * ``np.add(v, 1, out=w)`` returns ``w``, ``np.add(v, 1, where=mask)`` no longer crashes, and ``np.cumsum``,
    ``np.sort`` and ``np.gradient`` along time keep the time axis;
  * ``np.asarray(v)`` gives the values;
  * ``to_dataframe()`` / ``from_dataframe()`` keep the name and metadata;
  * ``unit_applied()`` on a variable without UNITS gives dimensionless values instead of raising;
  * ``replace_fillval_by_nan()`` and ``clamp_with_nan()`` on integer data say to pass ``convert_to_float=True``
    instead of numpy's "cannot convert float NaN to integer";
  * ``repr()`` and ``str()`` are readable outside IPython.
* ``resample``, ``interpolate`` and the filters give an empty result for an empty variable, and refuse values with 3 or
  more dimensions with a clear error.
* Plotting: spectrograms without DISPLAY_TYPE (CSA) are drawn as colormaps instead of lines, and values with 3 or more
  dimensions say how to reduce them. ``plot.colormap()`` on a vector points to ``plot.line()``, and plotting a
  spectrogram on a given Axes no longer leaks a pyplot figure.
* ``Catalog.append()`` names the item it refuses and its type.
* Codecs:

  * ``hapi/csv`` keeps the full float64 precision (it wrote 7 digits);
  * the HAPI readers take the bytes ``save_variables`` returns, and read labels back as column names;
  * the CDF and netCDF writers keep column names and default VAR_TYPE to ``data``, so a round trip gives the variable
    back; they no longer add DEPEND_* entries to the variable's own metadata;
  * two variables whose time axes share a name but not their values are saved, where the CDF writer raised and the
    netCDF writer gave the second one the first one's timestamps.

Dependencies:

* pyistp 0.9.3 or later (see Behavior changes), pycdfpp 0.17.0 or later (CDAWeb virtual variables), pysciqlop-cache
  0.4.2 (same on-disk layout, no migration).
* New: cefast 0.2.2 or later (the CEF codec), cyclopts (the ``speasy`` command), msgspec (the data index), and
  numcodecs, until now the ``blosc`` extra (except under Pyodide).
* astroquery and the 14 packages only it pulled in are gone. xarray is the optional ``xarray`` extra.

1.9.1 (2026-10-06)
------------------

Bug fixes:

* ``SpeasyVariable.clamp_with_nan()`` works on multi-component variables (e.g. ``amda/imf``) instead of
  raising ``IndexError``, and clamps each value on its own. A per-component ``VALIDMIN``/``VALIDMAX`` is
  applied per column, and an explicit ``valid_min=0`` or ``valid_max=0`` is no longer ignored.
* ``SpeasyVariable.sanitized()`` no longer ignores an explicit ``valid_min=0`` or ``valid_max=0``, accepts
  per-component bounds as arrays, and filters with a single bound when only ``VALIDMIN`` or ``VALIDMAX`` is set.

* A zero-lifetime cache entry is expired immediately by @jeandet in https://github.com/SciQLop/speasy/pull/397
* Fix clamp_with_nan on multi-component variables by @Beforerr in https://github.com/SciQLop/speasy/pull/396

1.9.0 (2026-10-03)
------------------

Bug fixes:

* New data appended to an AMDA dataset (e.g. ACE) now shows up. Before, a request reaching past the end of
  a dataset cached the missing part as empty, for good, because AMDA does not change a dataset's version
  when it only appends data. Fragments past the end of a dataset's coverage are now kept for one hour only.
  Empty AMDA fragments cached by Speasy 1.8.6 or older are fetched again once.

New features:

* Data providers register themselves: a provider declares ``NAME`` / ``ALIASES`` on
  its class and decorates it with ``@register_provider``. Adding one no longer means editing Speasy's
  core. Packages can ship providers through a ``speasy.providers`` entry point.
* ``dir()`` on ``speasy`` and on the inventories lists every enabled provider, started or not.

Behavior changes:

* ``file`` is now a full alias of the ``archive`` provider: ``get_data("file/...")`` works,
  ``list_providers()`` includes it, and ``disabled_providers = file`` disables the archive.
* ``speasy.amda`` and the other provider attributes are no longer copied into the module namespace at
  import. They always reflect the current provider, including after a successful
  ``update_inventories()`` retry. ``vars(speasy)`` no longer lists them.
* Providers start on first use. ``import speasy`` no longer contacts any web service or builds any
  inventory. The first ``get_data()``, ``speasy.amda`` or ``speasy.inventories.tree.cda`` access
  starts that provider, so it takes longer. ``SPEASY_SKIP_INIT_PROVIDERS`` now has no effect, and
  ``update_inventories()`` still starts every enabled provider.
* ``list_providers()`` lists the enabled providers, started or not. A provider whose web service is
  down is still listed. Using it raises an error that says it failed to start and how to retry.
* Code that walks ``speasy.inventories.tree.__dict__`` (or ``vars()``) only sees providers that have
  started. Use attribute access or ``dir()``, which start providers as needed.

* Initialize providers on first use when SPEASY_SKIP_INIT_PROVIDERS is set by @Beforerr in https://github.com/SciQLop/speasy/pull/389
* Self-registering data providers and a speasy.providers entry point by @jeandet in https://github.com/SciQLop/speasy/pull/391
* Start providers on first use by default by @jeandet in https://github.com/SciQLop/speasy/pull/393

1.8.6 (2026-10-01)
------------------

Bug fixes:

* 3DView's frame and body lists are now fetched with retries, like the rest of Speasy's requests. A
  transient 502 from 3DView no longer breaks the inventory with a ``JSONDecodeError``, and a lasting
  HTTP error is reported as ``Cdpp3dViewWebException``.

Performance:

* Reading data from the cache needs much less memory. A cached read used to peak at about 2.5x the
  size of the returned data; it now peaks at about 1.5x. Cached reads are also faster, because each
  fragment is copied fewer times.
* ``speasy.products.variable.merge`` accepts any iterable of variables, and frees each one once it
  is copied into the result.

* Retry transient errors when fetching 3DView frames and bodies by @jeandet in https://github.com/SciQLop/speasy/pull/386
* Cut the memory peak of cached reads from 2.5x to 1.5x by @jeandet in https://github.com/SciQLop/speasy/pull/387

1.8.5 (2026-09-28)
------------------

Behavior changes:

* Speasy now requires ``pysciqlop-cache`` 0.3 and ``pycdfpp`` 0.15. ``pycdfpp`` was only pulled in
  through ``pyistp`` before, which accepted any version from 0.6.
* The data cache now stores values with ``pysciqlop-cache``'s pickle-oob serializer. Existing caches
  switch over in place, nothing is cleared. Going back to ``pysciqlop-cache`` 0.2 afterwards is not
  supported: it can't open such a cache, and Speasy then starts a fresh one.
* On WebAssembly, Speasy needs Pyodide 314 or later: micropip then installs ``pycdfpp`` 0.15's wasm
  wheel from PyPI. Pyodide 0.29 and older can't install that wheel.

Performance:

* Numpy arrays in cached variables are stored outside the pickle stream, copied without holding the
  GIL, and time axes are compressed: several threads reading or writing the cache no longer block
  each other, and the cache takes less disk.

* Store variables with pysciqlop-cache's pickle-oob serializer by @jeandet in https://github.com/SciQLop/speasy/pull/380
* Parse CDAWeb master CDFs sequentially again by @jeandet in https://github.com/SciQLop/speasy/pull/382

1.8.4 (2026-09-25)
------------------

Bug fixes:

* Inventory entries whose name contains ``#`` (e.g. AMDA's "Earth flyby #2") got an invalid attribute
  name and could not be reached through ``spz.inventories.tree``. ``#`` is now replaced by ``_``.

* Fix '#' symbol in inventory by @brenard-irap in https://github.com/SciQLop/speasy/pull/378

1.8.3 (2026-09-24)
------------------

Behavior changes:

* Speasy now requires ``pysciqlop-cache`` 0.2.2. Existing caches are kept as they are; nothing is
  migrated. 0.2.2 raises ``OSError`` when a cache value can't be written (full disk, quota), instead
  of silently dropping it.

New features:

* AMDA private parameters: once your AMDA credentials are configured, parameters you can access
  through an AMDA private group appear under ``spz.inventories.tree.amda.PrivateParameters``.
  They are cached like public data but never go through the proxy server.
  (https://github.com/SciQLop/speasy/pull/372)

Performance:

* Data from the proxy server can now be sent with blosc (byte-shuffle + zstd per array) instead of
  zstd over the whole response: about half the size on float time series, and faster to decode.
  Install the new ``speasy[blosc]`` extra (numcodecs) to use it. Speasy now decodes proxy responses
  according to their ``Content-Type``, so any client/server version combination works.
  (https://github.com/SciQLop/speasy/issues/373)

* Amda private products by @brenard-irap in https://github.com/SciQLop/speasy/pull/372
* Migrate to pysciqlop-cache 0.2 by @jeandet in https://github.com/SciQLop/speasy/pull/374
* Proxy client: accept blosc-compressed responses by @jeandet in https://github.com/SciQLop/speasy/pull/375

1.8.2 (2026-09-18)
------------------

Behavior changes:

* An AMDA request longer than ``max_chunk_size_days`` is downloaded in several chunks. If one chunk
  failed quietly, the other chunks were returned as if complete and the hole was cached as empty
  fragments, served empty forever. Such a request now raises ``FailedChunkedRequest`` and nothing
  is cached.
* Empty cache fragments written before 1.8.2 (previously: before 1.8.1) are no longer trusted and
  are refetched on read, since 1.8.1 could still write the empty fragments described above.
  Genuine empty ranges written by 1.8.2+ are kept.
* ``pysciqlop-cache`` is now capped below 0.2 until Speasy has been verified against it.

Bug fixes:

* ``speasy.cda.get_data(..., method='BEST')`` no longer crashes with
  ``AttributeError: 'DatasetIndex' object has no attribute 'filenaming'`` on datasets CDAWeb does not
  serve as a file archive (e.g. ``VOYAGER1_HELIO1HR_POSITION``, the ``..._LinkTo_..._sscweb`` ephemeris
  entries). These now fall back to the web service, as ``BEST`` is meant to.

Performance:

* ``datetime64_to_epoch`` no longer makes two redundant copies of the time axis.

* perf(time): drop the redundant double-copy in datetime64_to_epoch by @jeandet in https://github.com/SciQLop/speasy/pull/361
* chore: pin pysciqlop-cache below 0.2 until verified by @jeandet in https://github.com/SciQLop/speasy/pull/365
* fix(cda): stop crashing on datasets CDAWeb can't serve as a file archive by @jeandet in https://github.com/SciQLop/speasy/pull/366
* fix(impex): fail a chunked request when a single chunk fails by @jeandet in https://github.com/SciQLop/speasy/pull/367

1.8.1 (2026-09-02)
------------------

Behavior changes:

* Empty cache fragments (zero rows, or all-NaN/inf) written before 1.8.1 are no longer trusted:
  they are treated as a cache miss and refetched on read, then rewritten so they are trusted
  afterwards. This heals fragments that older Speasy cached empty -- during upstream backfill
  latency, or from a request that ran past a product's coverage -- and then served empty
  indefinitely. Genuine empty ranges written by 1.8.1+ are kept. (https://github.com/SciQLop/speasy/pull/360)
* AMDA/CSA requests no longer crash the whole call when the server is unreachable; the failure is
  now reported per-request instead. (https://github.com/SciQLop/speasy/pull/359)
* Raised the minimum ``pysciqlop-cache`` version to 0.1.11. Below that version, running under a
  forked worker pool (e.g. gunicorn ``--preload``) could make two different cache keys collide on
  the same file-backed blob path, since forked workers inherited the same Mersenne Twister RNG
  state used to generate those paths -- the last writer would silently win, and a read could get
  back another product's bytes. This only affects deployments that fork a shared cache after
  creating it; a normal single-process Speasy install was not exposed.

* Don't crash when AMDA/CSA server is unreachable by @jeandet in https://github.com/SciQLop/speasy/pull/359
* Self-heal empty cache fossils via a per-entry epoch by @jeandet in https://github.com/SciQLop/speasy/pull/360

Dependency updates (dependabot):

* github/codeql-action: 4.37.8 → 4.37.9 in https://github.com/SciQLop/speasy/pull/358

1.8.0 (2026-08-31)
------------------

Behavior changes:

* SSCWeb and UiowaEphTool now return exactly the requested ``[start, stop)`` range. They used to
  return up to ~24 h of extra data for requests shorter than a day, since the one-day padding they
  send to the server was not trimmed back. A range containing no sample now returns an empty
  variable instead of the following day's data.
* ``get_data()`` accepts ``numpy.datetime64`` of any unit (not only ``datetime64[ns]``), and
  timezone-aware datetimes and strings with a UTC offset are now converted to UTC instead of having
  their offset dropped. Naive inputs are still assumed to be UTC.
* Dates outside the ``datetime64[ns]`` range (roughly before 1678 or after 2262) now raise
  ``ValueError`` instead of silently wrapping around to a wrong date.
* The ``cdpp3dview`` (3DView) provider is now enabled by default. It previously shipped disabled
  while its web service had known issues; those are now mostly resolved. Disable it again via
  ``disabled_providers`` if you hit problems, see :ref:`disabling_providers`.
  (https://github.com/SciQLop/speasy/pull/349)
* The one-time diskcache -> sciqlop-cache migration now moves legacy entries by default
  (``migrate_by_moving`` is now ``True``) instead of copying them, avoiding a silent doubling of
  disk usage for large caches. Set ``SPEASY_CACHE_MIGRATE_BY_MOVING=false`` to restore the old
  copy-with-rollback-backup behaviour. Separately, if the cache or inventory index database is
  ever found corrupted on open, it is now deleted and a fresh one is started automatically
  instead of Speasy crashing on import. (https://github.com/SciQLop/speasy/pull/353)
* Cache entries written by pre-1.7.0 Speasy are no longer trusted. They used an incompatible
  format, and a "bump creation time on a 304" path kept them alive forever instead of refreshing
  them, so a single old cache directory could serve stale or empty data indefinitely. Upgrading
  now refreshes those entries instead. (https://github.com/SciQLop/speasy/pull/356)
* ``cdpp3dview`` (3DView) ``get_frames()`` no longer returns an empty list when its inventory came
  from a proxy instead of being built locally. (https://github.com/SciQLop/speasy/pull/357)

* Ensures SSCWeb variables have a name by @jeandet in https://github.com/SciQLop/speasy/pull/266
* Fix CI break by @jeandet in https://github.com/SciQLop/speasy/pull/269
* Cdpp3dview provider by @RichardHitier in https://github.com/SciQLop/speasy/pull/268
* Fix broken tests with new ERG datasets version by @jeandet in https://github.com/SciQLop/speasy/pull/276
* Add project review and backlog by @jeandet in https://github.com/SciQLop/speasy/pull/280
* Hapi csv codec by @RichardHitier in https://github.com/SciQLop/speasy/pull/277
* Hapi binary codec by @RichardHitier in https://github.com/SciQLop/speasy/pull/283
* Hapi REST provider by @RichardHitier in https://github.com/SciQLop/speasy/pull/285
* Docs/improve user documentation by @jeandet in https://github.com/SciQLop/speasy/pull/281
* 3DView provider: Use spz_uid to call get_trajectory by @brenard-irap in https://github.com/SciQLop/speasy/pull/309
* Don't cache HTTP error responses in the remote file cache by @jeandet in https://github.com/SciQLop/speasy/pull/310
* Add new net_cdf4 codec by @RichardHitier in https://github.com/SciQLop/speasy/pull/288
* Migrate cache backend from diskcache to pysciqlop-cache by @jeandet in https://github.com/SciQLop/speasy/pull/289
* Fix Windows + stale-data CI failures by @jeandet in https://github.com/SciQLop/speasy/pull/312
* Direct archive inventory code by @RichardHitier in https://github.com/SciQLop/speasy/pull/308
* Add in-process dedup to CacheCall by @jeandet in https://github.com/SciQLop/speasy/pull/315
* Fix generic_archive follow-ups from #308, and let YAML meta patch get_data() results by @jeandet in https://github.com/SciQLop/speasy/pull/316
* Normalize CDF attribute values before storing them in the inventory by @jeandet in https://github.com/SciQLop/speasy/pull/317
* Give the rapid-loop unversioned-cache test its own retention margin by @jeandet in https://github.com/SciQLop/speasy/pull/320
* Avoid re-HEAD-checking CDF master files on every daily file by @jeandet in https://github.com/SciQLop/speasy/pull/321
* Foundation: Python ≥3.10 + UV + dependency-groups by @jeandet in https://github.com/SciQLop/speasy/pull/290
* User documentation review + get_data time-range handling fixes by @jeandet in https://github.com/SciQLop/speasy/pull/341
* Serve CDAWeb NetCDF datasets by direct file access, behind a lazy cached probe by @jeandet in https://github.com/SciQLop/speasy/pull/333
* Fix seven bugs found auditing the 1.8.0 release surface by @jeandet in https://github.com/SciQLop/speasy/pull/337
* Discover codecs through PEP 621 entry points by @jeandet in https://github.com/SciQLop/speasy/pull/338
* Derive the version from git so unreleased installs report a dev version by @jeandet in https://github.com/SciQLop/speasy/pull/345
* Harden SSC trajectory XML parsing against malformed responses, with one retry by @jeandet in https://github.com/SciQLop/speasy/pull/348
* Enable the cdpp3dview (3DView) provider by default by @jeandet in https://github.com/SciQLop/speasy/pull/349
* Retry providers that failed to initialize, and isolate per-provider inventory refresh failures by @jeandet in https://github.com/SciQLop/speasy/pull/350
* Preserve axis metadata when writing ISTP CDF files by @jeandet in https://github.com/SciQLop/speasy/pull/352
* Default cache migration to move-mode, and recover from a corrupted cache/index by @jeandet in https://github.com/SciQLop/speasy/pull/353
* Fix documentation accuracy, config coverage, accessibility, and example gaps by @jeandet in https://github.com/SciQLop/speasy/pull/325
* Import each module one way in the touched tests by @jeandet in https://github.com/SciQLop/speasy/pull/340
* Fix WASM CI: install stable Chrome instead of a Chromium snapshot by @jeandet in https://github.com/SciQLop/speasy/pull/343
* Give Windows CI the same TCP connect patience as Linux by @jeandet in https://github.com/SciQLop/speasy/pull/344
* Stop the file-access dedup test from hanging CI forever by @jeandet in https://github.com/SciQLop/speasy/pull/346
* Bump GitHub Actions and uv.lock dependencies to latest by @jeandet in https://github.com/SciQLop/speasy/pull/347
* Add upgrade-path CI test (sequential + direct-jump across versions) by @jeandet in https://github.com/SciQLop/speasy/pull/354
* Stop trusting immortal cache entries written by older speasy by @jeandet in https://github.com/SciQLop/speasy/pull/356
* Fetch cdpp3dview frames lazily when the inventory comes from the proxy by @jeandet in https://github.com/SciQLop/speasy/pull/357

Dependency updates (dependabot):

* actions/setup-node: 4 → 7 in https://github.com/SciQLop/speasy/pull/263, https://github.com/SciQLop/speasy/pull/318
* actions/cache: 4 → 6 in https://github.com/SciQLop/speasy/pull/264, https://github.com/SciQLop/speasy/pull/313
* codecov/codecov-action: 5 → 7 in https://github.com/SciQLop/speasy/pull/286, https://github.com/SciQLop/speasy/pull/307
* actions/checkout: 6 → 7 in https://github.com/SciQLop/speasy/pull/311
* actions/setup-python: 6 → 7 in https://github.com/SciQLop/speasy/pull/319
* actions/download-artifact: 7 → 8 in https://github.com/SciQLop/speasy/pull/278
* actions/upload-artifact: 6 → 7 in https://github.com/SciQLop/speasy/pull/279
* extractions/netrc: 2 → 3 in https://github.com/SciQLop/speasy/pull/284
* pyodide/pyodide-actions bump in https://github.com/SciQLop/speasy/pull/267
* github/codeql-action: 4.37.4 → 4.37.8 in https://github.com/SciQLop/speasy/pull/336, https://github.com/SciQLop/speasy/pull/351
* astral-sh/setup-uv: 6.8.0 → 9.0.0 in https://github.com/SciQLop/speasy/pull/326

New contributor: @RichardHitier (first contribution in https://github.com/SciQLop/speasy/pull/268)

1.7.1 (2025-12-25)
------------------
* Bump actions/checkout from 5 to 6 by @dependabot[bot] in https://github.com/SciQLop/speasy/pull/251
* Bump github/codeql-action from 2 to 4 by @dependabot[bot] in https://github.com/SciQLop/speasy/pull/252
* Bump codecov/codecov-action from 4 to 5 by @dependabot[bot] in https://github.com/SciQLop/speasy/pull/253
* Lazily use threading.get_native_id by @martinRenou in https://github.com/SciQLop/speasy/pull/255
* Use HTTPS everywhere possible (HTTP is rejected within WASM) by @jeandet in https://github.com/SciQLop/speasy/pull/256
* Adds a function to drop all cache entries for a specific cached function by @jeandet in https://github.com/SciQLop/speasy/pull/257
* Make Speasy init a bit more robust by @jeandet in https://github.com/SciQLop/speasy/pull/259
* Is server up wasm  by @jeandet in https://github.com/SciQLop/speasy/pull/258
* Replace deprecated datetime utcxxx functions by xxx(tz=utc) by @jeandet in https://github.com/SciQLop/speasy/pull/261
* Fix Speasy crash when provider is disabled on the proxy by @jeandet in https://github.com/SciQLop/speasy/pull/262


1.7.0 (2025-11-25)
------------------
* More cache control by @jeandet in https://github.com/SciQLop/speasy/pull/238
* Disable CDPP Themis archive since the connection is not that reliable by @jeandet in https://github.com/SciQLop/speasy/pull/239
* Increase proxy request timeout from 1 minute (default) to 5 minutes by @jeandet in https://github.com/SciQLop/speasy/pull/240
* Ensure identical requests deduplication on AMDA by @jeandet in https://github.com/SciQLop/speasy/pull/241
* Cache file timerange maping for direct archive modules by @jeandet in https://github.com/SciQLop/speasy/pull/243
* Fixes broken doctests (repr) by @jeandet in https://github.com/SciQLop/speasy/pull/242
* Actions update by @jeandet in https://github.com/SciQLop/speasy/pull/244
* Update contributing guidelines by @jeandet in https://github.com/SciQLop/speasy/pull/249
* Cleanup and coverage by @jeandet in https://github.com/SciQLop/speasy/pull/245
* add support for http proxies by @jeandet in https://github.com/SciQLop/speasy/pull/247
* Unlike the documentation says socks does not only return ProxyError by @jeandet in https://github.com/SciQLop/speasy/pull/250

1.6.1 (2025-09-05)
------------------
* [UiowaEphTool] Remove coordinate_system kwarg for proxy (leftover from sscweb copy) by @jeandet in https://github.com/SciQLop/speasy/pull/234

1.6.0 (2025-09-05)
------------------
* Add user agent config bit and set it for GH actions by @jeandet in https://github.com/SciQLop/speasy/pull/221
* Slicing a variable by columns did break with secondary axis by @jeandet in https://github.com/SciQLop/speasy/pull/222
* Bump PyISTP to cover cases where axis data is in master CDF by @jeandet in https://github.com/SciQLop/speasy/pull/224
* Fix #225 by @jeandet in https://github.com/SciQLop/speasy/pull/226
* Add uiowa eph tool by @jeandet in https://github.com/SciQLop/speasy/pull/227
* Always use certifi provided certificates bundle by @jeandet in https://github.com/SciQLop/speasy/pull/231
* Is VIRTUAL any product that is VIRTUAL or has a VIRTUAL support data axis by @jeandet in https://github.com/SciQLop/speasy/pull/232
* [UiowaEphTool] products are registered with UiowaEphTool as provider by @jeandet in https://github.com/SciQLop/speasy/pull/233

1.5.2 (2025-06-03)
------------------
* Handles corner cases with Cluster CDF files by @jeandet in https://github.com/SciQLop/speasy/pull/202
* Always reduce to 1D boolean mask array in sanitize method by @jeandet in https://github.com/SciQLop/speasy/pull/207
* CDAWeb inventory product node names were not cleanned by @jeandet in https://github.com/SciQLop/speasy/pull/212
* Fixes CI issues on #215 and #216 by @jeandet in https://github.com/SciQLop/speasy/pull/217
* Propagate AMDA identification information when the get data request is chunked by @brenard-irap in https://github.com/SciQLop/speasy/pull/216
* Fixes #214 by @jeandet in https://github.com/SciQLop/speasy/pull/215
* Add HTTP basic auth support using netrc file by @jeandet in https://github.com/SciQLop/speasy/pull/218
* Skip auth http test also if there is no netrc file and bi-weekly CI run by @jeandet in https://github.com/SciQLop/speasy/pull/219
* Allow float conversion in clamp and replace fill values by NaN functions by @jeandet in https://github.com/SciQLop/speasy/pull/220

1.5.1 (2025-02-25)
------------------

* Quick fix for leftover additional_argument instead of product_inputs by @jeandet in https://github.com/SciQLop/speasy/pull/201

1.5.0 (2025-02-25)
------------------

* Fix typo in datetime64_to_epoch and add some tests by @jeandet in https://github.com/SciQLop/speasy/pull/148
* Allows to overrides all parameters of Speasy plot functions by @jeandet in https://github.com/SciQLop/speasy/pull/152
* Adds codec interface + registry and migrate existing code by @jeandet in https://github.com/SciQLop/speasy/pull/154
* Switch to MIT license and drop last python 3.8 references by @jeandet in https://github.com/SciQLop/speasy/pull/157
* remove last python 3.8 reference by @jeandet in https://github.com/SciQLop/speasy/pull/158
* fix: allow mkdir work in multi threads in python by @Beforerr in https://github.com/SciQLop/speasy/pull/160
* Definition of a common dataprovider for all IMPEX webservices by @brenard-irap in https://github.com/SciQLop/speasy/pull/159
* Fix regex used to detect an attribute that must be convert to a variable by @brenard-irap in https://github.com/SciQLop/speasy/pull/166
* Basic HAPI CSV codec  by @jeandet in https://github.com/SciQLop/speasy/pull/167
* Retry is server up by @jeandet in https://github.com/SciQLop/speasy/pull/173
* Ensure we close the open socket while checking if a server is up by @jeandet in https://github.com/SciQLop/speasy/pull/171
* Amda last modification date by @brenard-irap in https://github.com/SciQLop/speasy/pull/177
* Add CSA GRMB parameters by @jeandet in https://github.com/SciQLop/speasy/pull/172
* allow to list remote files with absolute path by @jeandet in https://github.com/SciQLop/speasy/pull/174
* Fixes most doc issues by @jeandet in https://github.com/SciQLop/speasy/pull/175
* Extract more information from CDF while building the inventory by @jeandet in https://github.com/SciQLop/speasy/pull/176
* Fixes #169, and adds functions to drop cache entries matching regex. by @jeandet in https://github.com/SciQLop/speasy/pull/170
* Valid min and valid max by @jeandet in https://github.com/SciQLop/speasy/pull/168
* Force init by @Beforerr in https://github.com/SciQLop/speasy/pull/194
* feat:  access VariableTimeAxis and VariableAxis meta by @Beforerr in https://github.com/SciQLop/speasy/pull/195
* Support amda template params by @brenard-irap in https://github.com/SciQLop/speasy/pull/192
* docs: mention julia wrapper by @Beforerr in https://github.com/SciQLop/speasy/pull/199
* Documentation improvements, Numpy support improvement and batch renaming by @jeandet in https://github.com/SciQLop/speasy/pull/189
* Introduce a new inventory JSON/dict format that preserves more primitive types by @jeandet in https://github.com/SciQLop/speasy/pull/200


1.4.0 (2024-07-04)
------------------

* Allows to pass a custom file reader to the archive module by @jeandet in https://github.com/SciQLop/speasy/pull/144
* Adds request deduplication for cached remote file access by @jeandet in https://github.com/SciQLop/speasy/pull/145
* Allow to configure urlib3 http pool manager by @jeandet in https://github.com/SciQLop/speasy/pull/146
* Preserves SpeasyVariable values dtype across dictionary serialization by @jeandet in https://github.com/SciQLop/speasy/pull/147


1.3.2 (2024-06-18)
------------------

* Switch to pyzstd since it is more maintained by @jeandet in https://github.com/SciQLop/speasy/pull/140
* Fixes bug when using CDA  REST API, if_newer_than kw arg was given twice by @jeandet in https://github.com/SciQLop/speasy/pull/141
* If SPEASY_SKIP_INIT_PROVIDERS env var if defined Speasy will skip inventories load by @jeandet in https://github.com/SciQLop/speasy/pull/142
* Reduces axes count according to numpy reduction by @jeandet in https://github.com/SciQLop/speasy/pull/143

1.3.1 (2024-06-07)
------------------

* Using SciQLop proxy for CDA direct files access makes no sense by @jeandet in https://github.com/SciQLop/speasy/pull/138

1.3.0 (2024-06-26)
------------------

* Switch sscweb to xml format by @jeandet in https://github.com/SciQLop/speasy/pull/128
* Adds basic resampling features and filtering by @jeandet in https://github.com/SciQLop/speasy/pull/129
* inventory to inventories by @nicolasaunai in https://github.com/SciQLop/speasy/pull/133
* CDA direct file access by @jeandet in https://github.com/SciQLop/speasy/pull/134
* New basic rewrite rule for http module, mostly for internal uses by @jeandet in https://github.com/SciQLop/speasy/pull/135
* Quick fix for url_rewrite test by @jeandet in https://github.com/SciQLop/speasy/pull/136
* Readme update and proxy fix by @jeandet in https://github.com/SciQLop/speasy/pull/137

1.2.7 (2024-04-17)
------------------

* Always check if a cache entry is None before slicing it by @jeandet in https://github.com/SciQLop/speasy/pull/127

1.2.6 (2024-04-17)
------------------

* Emergency release because sscweb Json schema has changed by @jeandet

1.2.5 (2024-04-17)
------------------

* Add python3.12 on ci by @jeandet in https://github.com/SciQLop/speasy/pull/126
* If last cache fragment is None then don't slice it by @jeandet in https://github.com/SciQLop/speasy/pull/125

1.2.4 (2024-03-12)
------------------

* [AMDA]Handles cases where timeRestriction is after stop_date by @jeandet in https://github.com/SciQLop/speasy/pull/124

1.2.3 (2024-02-22)
------------------

* Fixes https://github.com/SciQLop/speasy/issues/119 by @jeandet in https://github.com/SciQLop/speasy/pull/120
* Add support for AMDA restricted products by @jeandet in https://github.com/SciQLop/speasy/pull/118
* Automatically disable web services if they are not available by @jeandet in https://github.com/SciQLop/speasy/pull/112

1.2.2 (2023-11-28)
------------------

* Fixes https://github.com/SciQLop/speasy/issues/110, returns None instead of crash when there is no file on server by @jeandet in https://github.com/SciQLop/speasy/pull/111

1.2.1 (2023-11-07)
------------------

* Fixes non ISTP compliant files axis merging by @jeandet in https://github.com/SciQLop/speasy/pull/109

1.2.0 (2023-10-31)
------------------

* Fix old version code example in README.md by @jgieseler in https://github.com/SciQLop/speasy/pull/93
* Cdaweb and others archives direct file access by @jeandet in https://github.com/SciQLop/speasy/pull/89
* Drops Python 3.7 support and adds Python 3.11 by @jeandet in https://github.com/SciQLop/speasy/pull/97
* Switch to PyCDFpp 0.6+ by @jeandet in https://github.com/SciQLop/speasy/pull/100
* [AMDA] Uses CDF_ISTP as default by @jeandet in https://github.com/SciQLop/speasy/pull/101
* [Cache] Always use with transact(): statement with by @jeandet in https://github.com/SciQLop/speasy/pull/102
* Increase tests code coverage by @jeandet in https://github.com/SciQLop/speasy/pull/103
* Make more obvious to user that Speasy doesn't support downloading a whole dataset at once with some WS by @jeandet in https://github.com/SciQLop/speasy/pull/106
* [AMDA] Switch to https by @jeandet in https://github.com/SciQLop/speasy/pull/108
* Readme improvments by @jeandet in https://github.com/SciQLop/speasy/pull/104

1.1.2 (2023-06-01)
------------------

* New Speasy logo! by @jeandet in https://github.com/SciQLop/speasy/pull/84
* Switches readme to Markdown and removes lgtm badges (deprecated) by @jeandet in https://github.com/SciQLop/speasy/pull/85
* Reduces requests size for MMS big burst products on CDAWeb by @jeandet in https://github.com/SciQLop/speasy/pull/86
* Handles cases where labels are missing in CDAWeb generated files by @jeandet in https://github.com/SciQLop/speasy/pull/88
* Fixes AMDA CSV parser where derived parameters attributes gets overwritten by base param by @jeandet in https://github.com/SciQLop/speasy/pull/87
* Fixes #90: Uses output format value from config as fallback when requesting data from proxy for AMDA by @jeandet in https://github.com/SciQLop/speasy/pull/91

1.1.1 (2023-04-06)
------------------

* Fixes bug in v1.1.0 where AMDA CDF requests were not correctly written in cache.


1.1.0 (2023-04-06)
------------------

* Adds badges and links to Google Colab by @jeandet in https://github.com/SciQLop/speasy/pull/82
* better figure by @nicolasaunai in https://github.com/SciQLop/speasy/pull/83
* Adds bits for CDF support with AMDA server by @jeandet in https://github.com/SciQLop/speasy/pull/77

1.0.5 (2022-12-22)
------------------

* Drop LegacyVersion usage, fixes #78 by @jeandet in https://github.com/SciQLop/speasy/pull/79
* Replaces np.float by np.float64 since it was removed in numpy 1.24 by @jeandet in https://github.com/SciQLop/speasy/pull/81

1.0.4 (2022-12-05)
------------------

* [AMDA] Fix broken user product detection
* [AMDA] Add WS entry point in config
* Add tolerance for network failures
* Add option to disable webservices
* Fix cache issue with some CDF files

1.0.3 (2022-10-18)
------------------

* correct typo in README.rst
* uses cache setting also when loading inventory from proxy
* Matplotlib was accidentally working with DataContainer instead of Numpy array
* Amda csv read hardening
* also replace comma in dynamic inventory names


1.0.2 (2022-10-07)
------------------

* fixes regression on CSA inventory
* fixes rare issue on variable merge

1.0.1 (2022-10-06)
------------------

* several documentation improvements
* SpeasyVaraible can be sliced with numpy.datetime64
* comparing SpeasyVaraible with NaNs works as expected now (ignore NaNs)
* fixes cda inventory issue where some datasets were missing
* speasy loading time reduction by only downloading inventory from proxy if it has changed

1.0.0 (2022-09-25)
------------------

This is the first stable release of Speasy, this means that some part of the API won't change until next major release, they will only get bug fixes or backward compatible enhancements.
Since last release, a lot of new features has landed:

* now Speasy fully support AMDA, CDAWeb, SSCWeb and CSA web-services which represent around 55000 products.
* for CSA and CDAWeb uses CDF file format thanks to pycdfpp and PyISTP speeds up download and allow 2D+ data handling
* for each web-service Speasy provides an inventory of available products
* for each web-service except SSCWeb, Speasy automatically discard outdated data from local cache
* get_data function has evolved to accept many complex combination of products and time intervals
* get_data function is now part of the stable API of Speasy
* on disk cache loading algorithm has been improved and is now at least 10x faster
* (unstable) plotting API is under heavy rework and will continue to evolve in next releases but already support spectrogram plots and handles as much as possible information such as axes label or units
* by default Speasy proxy is enabled (for new fresh installs)
* SpeasyVariable object has been rewritten to better handle ND data and provide nice slicing features

From now upcoming releases will mostly fix bugs, extend plotting API and follow web-services evolution.

0.10.0 (2022-02-03)
-------------------

* Adds support for all AMDA products, even private ones
* Adds support for AMDA credentials
* Adds dynamic inventory for AMDA and SSC
* Adds possibility to set config values from ENV
* Drops Python 3.6 support and adds 3.10
* New API documentation using numpydoc
* New user documentation using numpydoc
* Most code examples are tested with doctest
* Renames SSCWeb module get_orbit to get_trajectory

0.9.1 (2021-11-25)
------------------

* Fix AMDA module bug `#24 downloading multidimensional data fails <https://github.com/SciQLop/speasy/issues/24>`_

0.9.0 (2021-07-29)
------------------

* Adds SPWC migration tool
* Rename SpwcVariable to SpeasyVariable

0.8.3 (2021-07-28)
------------------

* Package renamed from SPWC to SPEASY
* Some doc and CI improvements

0.8.2 (2021-04-20)
------------------

* sscweb trajectories are always in km

0.8.1 (2021-04-18)
------------------

* Fixes minimum request duration for sscweb

0.8.0 (2021-04-18)
------------------

* Full support for trajectories and 0.2 proxy version

0.7.2 (2020-11-13)
------------------

* ccsweb/proxy: Fix missing coordinate system parameter

0.7.1 (2020-11-13)
------------------

* Fix project URL on PyPi

0.7.0 (2020-11-13)
------------------

* SSCWEB support to get satellites trajectories.
* Few bug fixes.
* Totally disabled cdf support for now.

0.1.0 (2019-12-07)
------------------

* First release on PyPI.
