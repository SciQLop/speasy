from ...config import clweb as clweb_cfg
from ...core.dataprovider import register_provider
from ...core.impex import ImpexEndpoint, ImpexProvider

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
