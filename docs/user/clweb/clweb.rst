CLWeb
=====

.. toctree::
   :maxdepth: 1

`CLWeb <https://clweb.irap.omp.eu/>`_ is a web service of the IRAP (Toulouse) giving access to data from many
missions (Cluster, Interball, Wind, ACE, Mars Express, …). It speaks the same Impex protocol as AMDA, so Speasy serves it
through the ``clweb`` provider, with the same kinds of products: parameters, their components, datasets and shared time
tables.

Basics: browsing and getting data
---------------------------------

Browse ``spz.inventories.tree.clweb`` with your python terminal completion, then pass the product you found to
:func:`speasy.get_data`. Here, the Interball-Tail position in GSM, a parameter with 3 columns:

    >>> import speasy as spz
    >>> orbit = spz.get_data("clweb/IT_EPHEMERIS_ORBIT_FM3I(1,2,3)", "1995-08-18", "1995-08-19")
    >>> orbit.columns
    ['X_gsm_Rt', 'Y_gsm_Rt', 'Z_gsm_Rt']
    >>> orbit.values.shape
    (144, 3)

In the tree, a parameter is found under its CLWeb id, with the characters Python does not accept in a name
removed or replaced: ``IT_EPHEMERIS_ORBIT_FM3I(1,2,3)`` is ``IT_EPHEMERIS_ORBIT_FM3I1_2_3``. The node can be passed to
:func:`speasy.get_data` instead of the id:

    >>> orbit_node = spz.inventories.tree.clweb.Parameters.INTERBALL_TAIL.ephemeris.orbit_from_FM3I.IT_EPHEMERIS_ORBIT_FM3I1_2_3
    >>> spz.get_data(orbit_node, "1995-08-18", "1995-08-19").values.shape
    (144, 3)

Each node of the tree also carries the attributes CLWeb gives in its inventory, such as ``units``, ``desc`` or ``var``:

    >>> orbit_node.units, orbit_node.var
    ('Rt', 'X_gsm_Rt.Y_gsm_Rt.Z_gsm_Rt')

A component is a single column of a parameter, it has its own id and its own node in the tree:

    >>> x = spz.get_data("clweb/IT_EPHEMERIS_ORBIT_FM3I(1)", "1995-08-18", "1995-08-19")
    >>> x.columns
    ['X_gsm_Rt']
    >>> spz.get_data(orbit_node.x, "1995-08-18", "1995-08-19").columns
    ['X_gsm_Rt']

A dataset gives all its parameters at once, as a :class:`~speasy.products.dataset.Dataset` whose variables are named
after the parameters names:

    >>> ds = spz.get_data("clweb/INTERBALL-TAIL:EPHEMERIS:ORBIT_FM3I", "1995-08-18", "1995-08-19")
    >>> list(ds)
    ['position in GSM']
    >>> ds["position in GSM"].values.shape
    (144, 3)

Each dataset only covers a finite time range, ``parameter_range()`` and ``dataset_range()`` tell you what it is:

    >>> spz.clweb.dataset_range("INTERBALL-TAIL:EPHEMERIS:ORBIT_FM3I")
    <DateTimeRange: 1995-08-05T00:00:00+00:00 -> 2000-10-16T00:00:00+00:00>
    >>> spz.clweb.parameter_range("IT_EPHEMERIS_ORBIT_FM3I(1,2,3)")
    <DateTimeRange: 1995-08-05T00:00:00+00:00 -> 2000-10-16T00:00:00+00:00>

A request entirely outside of this range returns ``None`` with a warning, without contacting CLWeb:

    >>> spz.get_data("clweb/IT_EPHEMERIS_ORBIT_FM3I(1,2,3)", "1990-01-01", "1990-01-02") is None
    True

Time tables
-----------

CLWeb shared time tables are listed under ``spz.inventories.tree.clweb.TimeTables.SharedTimeTables`` and are
downloaded as a :class:`~speasy.products.timetable.TimeTable`, a list of time intervals:

    >>> tt = spz.get_data("clweb/test1.xml")
    >>> len(tt)
    2
    >>> tt[0].start_time, tt[0].stop_time
    (datetime.datetime(2001, 2, 4, 19, 35, 37, tzinfo=datetime.timezone.utc), datetime.datetime(2001, 2, 4, 20, 39, 22, tzinfo=datetime.timezone.utc))
    >>> len(spz.get_data(spz.inventories.tree.clweb.TimeTables.SharedTimeTables.test1_xml))
    2

What gets downloaded, and when
------------------------------

Speasy keeps CLWeb answers in its disk cache, so the same request does not reach the server twice:

- **data**: CLWeb gives no version for its products, so downloaded data is kept for 7 days, then downloaded again
  on the next request. Pass ``disable_cache=True`` to :func:`speasy.get_data` to skip the cache for one request;
- **inventory**: the CLWeb product tree is downloaded when the ``clweb`` provider starts and kept for 24 hours;
- **time tables** and their list: kept for 15 minutes by default, so a time table changed on CLWeb shows up quickly.

This last duration comes from the ``user_cache_retention`` entry of the ``[CLWEB]`` section of the configuration
(see :doc:`../configuration`), in seconds:

.. code-block:: python

    from speasy import config
    # keep CLWeb time tables for one hour
    config.clweb.user_cache_retention.set(3600)

.. note::
    This value is only read once, when Speasy imports the CLWeb provider, so changing it takes effect
    starting with your *next* Python session.

To turn CLWeb off entirely, add ``clweb`` to ``disabled_providers`` (see :ref:`disabling_providers`).
