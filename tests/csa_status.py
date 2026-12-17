"""Skips the tests that need ESA's Cluster Science Archive while it is down.

During a planned downtime the archive still answers, with HTTP 200 and an HTML "downtime" page, so a socket
check (http.is_server_up) says it is up. The TAP availability endpoint answers XML when the archive works.
"""
import functools

from speasy.core import http

CSA_TAP = "https://csa.esac.esa.int/csa-sl-tap/tap/"


@functools.cache
def csa_is_down() -> bool:
    try:
        response = http.get(f"{CSA_TAP}availability", timeout=10)
    except Exception:  # any network failure means the archive can't be tested
        return True
    return not response.ok or response.text.lstrip().lower().startswith("<html")


def skip_if_csa_down(test):
    if csa_is_down():
        test.skipTest("ESA's Cluster Science Archive is down")


class NeedsCSA:
    """Mixin for TestCase classes whose tests all need the live archive."""

    def setUp(self):
        skip_if_csa_down(self)
        super().setUp()
