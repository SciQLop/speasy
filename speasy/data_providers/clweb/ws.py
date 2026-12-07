from ...config import clweb as clweb_cfg
from ...core.dataprovider import register_provider
from ...core.impex import ImpexEndpoint, ImpexProvider
from ...core.impex.parser import to_xmlid
from ...core.inventory.indexes import SpeasyIndex
from ...core import EnsureUTCDateTime
from typing import Dict, Optional
from ...products.variable import SpeasyVariable

clweb_capabilities = [ImpexEndpoint.OBSTREE, ImpexEndpoint.GETPARAM, ImpexEndpoint.LISTTT, ImpexEndpoint.GETTT]

clweb_name_mapping = {
    "parameterGroup": "name",
    "parameter": "xmlid",
}


@register_provider
class ClwebWebservice(ImpexProvider):
    """Data provider for the CLWeb webservice, built on the Impex protocol shared with AMDA."""
    NAME = 'clweb'

    def __init__(self):
        ImpexProvider.__init__(self, provider_name=self.NAME, server_url=clweb_cfg.entry_point(),
                               capabilities=clweb_capabilities, name_mapping=clweb_name_mapping)

    @EnsureUTCDateTime()
    def _get_parameter(self, product, start_time, stop_time,
                       extra_http_headers: Dict or None = None, output_format: str or None = None,
                       restricted_period=False, **kwargs) -> \
        Optional[
            SpeasyVariable]:
        return super()._get_parameter(product, start_time, stop_time, extra_http_headers=extra_http_headers,
                                      output_format=output_format, restricted_period=restricted_period, **kwargs)

    def _get_product_variables(self, product_id: str or SpeasyIndex, **kwargs):
        # CLWeb names the CDF variables after the inventory 'var' attribute, e.g. 'X_gsm_Rt.Y_gsm_Rt.Z_gsm_Rt'
        return self.flat_inventory.parameters[to_xmlid(product_id)].var.split('.')