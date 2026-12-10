import os
import xml.etree.ElementTree as Et
from datetime import timedelta, datetime
from types import SimpleNamespace

from ...config import clweb as clweb_cfg
from ...core.cache import CACHE_ALLOWED_KWARGS, CacheCall, UnversionedProviderCache
from ...core.http import is_server_up
from ...core.any_files import any_loc_open
from ...core.datetime_range import DateTimeRange
from ...core.dataprovider import GET_DATA_ALLOWED_KWARGS, ParameterRangeCheck, register_provider
from ...core.impex import ImpexEndpoint, ImpexProvider
from ...core.impex.parser import to_xmlid
from ...core.inventory.indexes import ComponentIndex, SpeasyIndex, TimetableIndex
from ...core.proxy import PROXY_ALLOWED_KWARGS, GetProduct, Proxyfiable, Version
from ...core import AllowedKwargs, EnsureUTCDateTime
from typing import Dict, Optional
from ...products.variable import SpeasyVariable
from ...products.timetable import TimeTable

clweb_provider_name = "clweb"

clweb_capabilities = [ImpexEndpoint.OBSTREE, ImpexEndpoint.GETPARAM, ImpexEndpoint.LISTTT, ImpexEndpoint.GETTT]

clweb_name_mapping = {
    "parameterGroup": "name",
    "parameter": "xmlid",
}

CLWEB_MIN_PROXY_VERSION = Version("0.29.0")

def clweb_load_timetable(filename: str) -> TimeTable:
    # CLWeb declares its time FIELDs as char without arraysize, so astropy (used by impex load_timetable)
    # reads one character per cell, e.g. '2'. Read the <TD> cells of each <TR> row directly instead.
    with any_loc_open(filename) as votable:
        root = Et.fromstring(votable.read())
    rows = [[td.text for td in tr if td.tag.endswith('TD')] for tr in root.iter() if tr.tag.endswith('TR')]
    return TimeTable(name=os.path.basename(filename), meta={},
                     dt_ranges=[DateTimeRange(start, stop) for start, stop in rows])

def _clweb_get_proxy_parameter_args(start_time: datetime, stop_time: datetime, product: str, **kwargs) -> Dict:
    proxy_args = {'path': f"{clweb_provider_name}/{to_xmlid(product)}", 'start_time': f'{start_time.isoformat()}',
                  'stop_time': f'{stop_time.isoformat()}',
                  'output_format': kwargs.get('output_format', "CDF")}
    return proxy_args

@register_provider
class ClwebWebservice(ImpexProvider):
    """Data provider for the CLWeb webservice, built on the Impex protocol shared with AMDA."""
    NAME = clweb_provider_name

    def __init__(self):
        ImpexProvider.__init__(self, provider_name=self.NAME, server_url=clweb_cfg.entry_point(),
                               capabilities=clweb_capabilities, name_mapping=clweb_name_mapping,
                               min_proxy_version=CLWEB_MIN_PROXY_VERSION)
    @staticmethod
    def is_server_up():
        try:
            return is_server_up(url=clweb_cfg.entry_point())
        except (Exception,):
            pass
        return False


    @AllowedKwargs(PROXY_ALLOWED_KWARGS + CACHE_ALLOWED_KWARGS + GET_DATA_ALLOWED_KWARGS +
                   ['output_format', 'restricted_period'])
    @EnsureUTCDateTime()
    @ParameterRangeCheck()
    @UnversionedProviderCache(prefix=clweb_provider_name, fragment_hours=lambda product: 12, cache_retention=timedelta(days=7))
    @Proxyfiable(GetProduct, _clweb_get_proxy_parameter_args, min_version=CLWEB_MIN_PROXY_VERSION)
    def _get_parameter(self, product, start_time, stop_time,
                       extra_http_headers: Dict or None = None, output_format: str or None = None,
                       restricted_period=False, **kwargs) -> \
        Optional[
            SpeasyVariable]:
        
        return super()._get_parameter(to_xmlid(product), start_time, stop_time, extra_http_headers=extra_http_headers,
                                      output_format=output_format, restricted_period=restricted_period, **kwargs)

    def _get_product_variables(self, product_id: str or SpeasyIndex, **kwargs):
        # CLWeb names the CDF variables after the inventory 'var' attribute, e.g. 'X_gsm_Rt.Y_gsm_Rt.Z_gsm_Rt'
        return self.flat_inventory.parameters[to_xmlid(product_id)].var.split('.')

    @CacheCall(cache_retention=24 * 60 * 60, is_pure=True)
    def _get_obs_data_tree(self) -> str or None:
        return super()._get_obs_data_tree()

    @CacheCall(cache_retention=clweb_cfg.user_cache_retention(), is_pure=True)
    def _get_timetables_tree(self) -> str or None:
        return super()._get_timetables_tree()

    def get_component(self, component_id: str or ComponentIndex, start_time, stop_time,
                      **kwargs) -> Optional[SpeasyVariable]:
        # CLWeb components have no index1: their 'var' attribute is the name of a column of the parent parameter
        component = self.to_index(to_xmlid(component_id))
        var = self.get_data(component.parameter, start_time, stop_time, **kwargs)
        if var is None:
            return None
        return var.filter_columns([component.var])

    @CacheCall(cache_retention=clweb_cfg.user_cache_retention(), is_pure=True)
    def get_timetable(self, timetable_id: str or TimetableIndex, **kwargs) -> Optional[TimeTable]:
        return super().get_timetable(timetable_id, **kwargs)

    def _dl_timetable(self, timetable_id: str, use_credentials=False, **kwargs):
        # Same as ImpexProvider._dl_timetable, but reads the VOTable with clweb_load_timetable
        url = self.client.get_timetable(timetable_id, use_credentials=use_credentials, **kwargs)
        if url is None:
            return None
        timetable = clweb_load_timetable(url)
        timetable.meta.update(self.flat_inventory.timetables.get(timetable_id, SimpleNamespace()).__dict__)
        return timetable