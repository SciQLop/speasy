"""Tests for the CLWeb provider."""
import unittest


class ClwebImport(unittest.TestCase):
    def test_provider_class_can_be_imported(self):
        from speasy.data_providers.clweb import ClwebWebservice  # noqa: F401
