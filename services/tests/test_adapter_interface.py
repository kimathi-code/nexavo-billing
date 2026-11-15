
import unittest
from abc import ABC

from services.adapters.base import NetworkDeviceAdapter


class NetworkDeviceAdapterInterfaceTests(unittest.TestCase):

    def test_adapter_is_an_abstract_base_class(self):
        self.assertTrue(
            issubclass(NetworkDeviceAdapter, ABC)
        )

    def test_adapter_cannot_be_instantiated_directly(self):
        with self.assertRaises(TypeError):
            NetworkDeviceAdapter()

    def test_concrete_adapter_must_implement_all_methods(self):

        class IncompleteAdapter(NetworkDeviceAdapter):

            def enable_pppoe_secret(self, username):
                return True

        with self.assertRaises(TypeError):
            IncompleteAdapter()
