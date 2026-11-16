from django.test import TestCase

from clients.models import (
    ManagementProtocol,
    NetworkDevice,
    NetworkDeviceManagement,
    NetworkDeviceType,
    NetworkDeviceVendor
)


class NetworkDeviceManagementModelTests(TestCase):
    def setUp(self):
        self.network_device = NetworkDevice.objects.create(
            identifier="NEXAVO-TEST-CCR",
            name="Core Router",
            device_type=NetworkDeviceType.ROUTER,
            vendor=NetworkDeviceVendor.MIKROTIK,
        )

    def test_management_endpoint_can_be_created(self):
        management = NetworkDeviceManagement.objects.create(
            network_device=self.network_device,
            host="ccr-core.nexavo.local",
            port=8728,
            protocol=ManagementProtocol.ROUTEROS_API,
        )

        self.assertEqual(management.network_device, self.network_device)
        self.assertEqual(management.host, "ccr-core.nexavo.local")
        self.assertEqual(management.port, 8728)
        self.assertEqual(management.protocol, ManagementProtocol.ROUTEROS_API)

    def test_management_endpoint_accepts_ip_address(self):
        management = NetworkDeviceManagement.objects.create(
            network_device=self.network_device,
            host="10.10.10.1",
            protocol=ManagementProtocol.ROUTEROS_API,
        )

        self.assertEqual(management.host, "10.10.10.1")

    def test_network_device_can_have_multiple_management_endpoints(self):
        NetworkDeviceManagement.objects.create(
            network_device=self.network_device,
            host="10.10.10.1",
            protocol=ManagementProtocol.ROUTEROS_API,
            priority=10,
        )
        NetworkDeviceManagement.objects.create(
            network_device=self.network_device,
            host="192.168.100.10",
            protocol=ManagementProtocol.SSH,
            priority=20,
        )

        endpoints = NetworkDeviceManagement.objects.filter(
            network_device=self.network_device
        )
        self.assertEqual(endpoints.count(), 2)

    def test_management_endpoint_priority_is_stored(self):
        management = NetworkDeviceManagement.objects.create(
            network_device=self.network_device,
            host="10.10.10.1",
            protocol=ManagementProtocol.ROUTEROS_API,
            priority=10,
        )

        self.assertEqual(management.priority, 10)

    def test_management_endpoint_can_be_disabled(self):
        management = NetworkDeviceManagement.objects.create(
            network_device=self.network_device,
            host="10.10.10.1",
            protocol=ManagementProtocol.ROUTEROS_API,
            active=False,
        )

        self.assertFalse(management.active)

    def test_management_endpoints_are_available_from_network_device(self):
        NetworkDeviceManagement.objects.create(
            network_device=self.network_device,
            host="10.10.10.1",
            protocol=ManagementProtocol.ROUTEROS_API,
        )
        NetworkDeviceManagement.objects.create(
            network_device=self.network_device,
            host="192.168.1.1",
            protocol=ManagementProtocol.SSH,
        )

        self.assertEqual(self.network_device.management_endpoints.count(), 2)
