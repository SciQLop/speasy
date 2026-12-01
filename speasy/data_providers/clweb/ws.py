from ...core.impex import ImpexEndpoint, ImpexProvider

clweb_capabilities = [ImpexEndpoint.OBSTREE, ImpexEndpoint.GETPARAM, ImpexEndpoint.LISTTT, ImpexEndpoint.GETTT]


class ClwebWebservice(ImpexProvider):
    """Data provider for the CLWeb webservice, built on the Impex protocol shared with AMDA."""
    NAME = 'clweb'
