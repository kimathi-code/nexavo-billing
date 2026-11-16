
from unittest.mock import patch

from django.test import TestCase

from clients.models import (
    NetworkDevice,
    NetworkDeviceType,
    NetworkDeviceVendor,
)

from services.adapters.factory import (
    ADAPTER_REGISTRY,
    get_network_device_adapter,
    UnsupportedNetworkDeviceAdapterError,

)

from services.adapters.mikrotik import (
    NetworkDeviceConnectionError,
)


class NetworkDeviceAdapterFactoryTests(TestCase):

    def create_device(self, vendor, device_type, identifier):
        return NetworkDevice.objects.create(
            identifier=identifier,
            name=f"Test Device {identifier}",
            vendor=vendor,
            device_type=device_type,
        )


    def test_returns_mikrotik_adapter_for_mikrotik_router(self):
        from unittest.mock import MagicMock

        router = self.create_device(
            vendor=NetworkDeviceVendor.MIKROTIK,
            device_type=NetworkDeviceType.ROUTER,
            identifier="FACTORY-MT-01",
        )

        mock_adapter_class = MagicMock()
        expected_adapter = mock_adapter_class.return_value

        registry_key = (
            NetworkDeviceVendor.MIKROTIK,
            NetworkDeviceType.ROUTER,
        )

        with patch.dict(
            ADAPTER_REGISTRY,
            {registry_key: mock_adapter_class},
        ):
            result = get_network_device_adapter(router)

        mock_adapter_class.assert_called_once_with(router)
        self.assertIs(result, expected_adapter)

    def test_rejects_unsupported_vendor_and_device_combinations(self):
        unsupported_devices = [
            (
                NetworkDeviceVendor.TP_LINK,
                NetworkDeviceType.SWITCH,
            ),
            (
                NetworkDeviceVendor.VSOL,
                NetworkDeviceType.OLT,
            ),
            (
                NetworkDeviceVendor.MIKROTIK,
                NetworkDeviceType.SWITCH,
            ),
            (
                NetworkDeviceVendor.UBIQUITI,
                NetworkDeviceType.ACCESS_POINT,
            ),
            (
                NetworkDeviceVendor.OTHER,
                NetworkDeviceType.ROUTER,
            ),
            (
                NetworkDeviceVendor.MIKROTIK,
                NetworkDeviceType.WIRELESS_STATION,
            ),
        ]

        for index, (vendor, device_type) in enumerate(
            unsupported_devices,
            start=1,
        ):
            with self.subTest(
                vendor=vendor,
                device_type=device_type,
            ):
                device = self.create_device(
                    vendor=vendor,
                    device_type=device_type,
                    identifier=f"FACTORY-UNSUPPORTED-{index}",
                )

                with self.assertRaises(
                    UnsupportedNetworkDeviceAdapterError
                ):
                    get_network_device_adapter(device)

    def test_unsupported_error_identifies_vendor_and_device_type(self):
        switch = self.create_device(
            vendor=NetworkDeviceVendor.TP_LINK,
            device_type=NetworkDeviceType.SWITCH,
            identifier="FACTORY-TP-01",
        )

        with self.assertRaises(
            UnsupportedNetworkDeviceAdapterError
        ) as context:
            get_network_device_adapter(switch)

        self.assertIn(NetworkDeviceVendor.TP_LINK, str(context.exception))
        self.assertIn(NetworkDeviceType.SWITCH, str(context.exception))

    def test_inactive_mikrotik_router_is_rejected(self):
        router = self.create_device(
            vendor=NetworkDeviceVendor.MIKROTIK,
            device_type=NetworkDeviceType.ROUTER,
            identifier="FACTORY-MT-02",
        )

        router.active = False
        router.save(update_fields=["active"])

        with self.assertRaises(NetworkDeviceConnectionError):
            get_network_device_adapter(router)
