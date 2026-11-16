from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase

from clients.models import (
    Client,
    Connection,
    ConnectionConfiguration,
    ConnectionProvisioningStatus,
    IPAllocationMode,
    NetworkDevice,
    NetworkDeviceType,
    NetworkDeviceVendor,
    Package,
    Subscription,
)


class NetworkDeviceModelTests(TestCase):
    def test_network_device_can_be_created(self):
        device = NetworkDevice.objects.create(
            identifier="CCR2004-MAIN",
            name="NEXAVO CCR2004",
            device_type=NetworkDeviceType.ROUTER,
            vendor=NetworkDeviceVendor.MIKROTIK,
        )

        self.assertEqual(device.identifier, "CCR2004-MAIN")
        self.assertEqual(device.name, "NEXAVO CCR2004")
        self.assertEqual(device.device_type, NetworkDeviceType.ROUTER)
        self.assertEqual(device.vendor, NetworkDeviceVendor.MIKROTIK)
        self.assertTrue(device.active)

    def test_network_device_identifier_is_unique(self):
        NetworkDevice.objects.create(
            identifier="CCR2004-MAIN",
            name="NEXAVO CCR2004",
            device_type=NetworkDeviceType.ROUTER,
            vendor=NetworkDeviceVendor.MIKROTIK,
        )

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                NetworkDevice.objects.create(
                    identifier="CCR2004-MAIN",
                    name="Another Device",
                    device_type=NetworkDeviceType.ROUTER,
                    vendor=NetworkDeviceVendor.MIKROTIK,
                )

    def test_network_device_supports_all_defined_vendors(self):
        vendors = [
            NetworkDeviceVendor.MIKROTIK,
            NetworkDeviceVendor.TP_LINK,
            NetworkDeviceVendor.VSOL,
            NetworkDeviceVendor.UBIQUITI,
            NetworkDeviceVendor.OTHER,
        ]

        for index, vendor in enumerate(vendors):
            device = NetworkDevice.objects.create(
                identifier=f"VENDOR-DEVICE-{index}",
                name=f"Vendor Device {index}",
                device_type=NetworkDeviceType.ROUTER,
                vendor=vendor,
            )

            self.assertEqual(device.vendor, vendor)

    def test_network_device_stores_mikrotik_vendor(self):
        device = NetworkDevice.objects.create(
            identifier="CCR2004-MAIN",
            name="NEXAVO CCR2004",
            device_type=NetworkDeviceType.ROUTER,
            vendor=NetworkDeviceVendor.MIKROTIK,
        )

        self.assertEqual(
            device.vendor,
            NetworkDeviceVendor.MIKROTIK,
        )

    def test_network_device_supports_all_defined_vendors(self):
        vendors = [
            NetworkDeviceVendor.MIKROTIK,
            NetworkDeviceVendor.TP_LINK,
            NetworkDeviceVendor.VSOL,
            NetworkDeviceVendor.UBIQUITI,
            NetworkDeviceVendor.OTHER,
        ]

        for index, vendor in enumerate(vendors):
            device = NetworkDevice.objects.create(
                identifier=f"VENDOR-DEVICE-{index}",
                name=f"Vendor Device {index}",
                device_type=NetworkDeviceType.ROUTER,
                vendor=vendor,
            )

            self.assertEqual(device.vendor, vendor)
            self.assertEqual(device.vendor, vendor)

    def test_vendor_is_independent_of_device_type(self):
        switch = NetworkDevice.objects.create(
            identifier="ES205GP-01",
            name="Apartment Managed Switch",
            device_type=NetworkDeviceType.SWITCH,
            vendor=NetworkDeviceVendor.TP_LINK,
        )

        olt = NetworkDevice.objects.create(
            identifier="VSOL-OLT-01",
            name="Nexavo EPON OLT",
            device_type=NetworkDeviceType.OLT,
            vendor=NetworkDeviceVendor.VSOL,
        )

        self.assertEqual(switch.vendor, NetworkDeviceVendor.TP_LINK)
        self.assertEqual(switch.device_type, NetworkDeviceType.SWITCH)

        self.assertEqual(olt.vendor, NetworkDeviceVendor.VSOL)
        self.assertEqual(olt.device_type, NetworkDeviceType.OLT)

    def test_network_device_rejects_invalid_vendor(self):
        device = NetworkDevice(
            identifier="INVALID-DEVICE",
            name="Invalid Device",
            device_type=NetworkDeviceType.ROUTER,
            vendor="unknown_vendor",
        )

        with self.assertRaises(ValidationError):
            device.full_clean()


class ConnectionConfigurationModelTests(TestCase):
    def setUp(self):
        self.client = Client.objects.create(
            name="Test Client",
            phone="+254700000001",
            email="test@example.com",
            account_number="NXV000001",
            location="Nairobi",
        )

        self.package = Package.objects.create(
            name="Test Package",
            speed="10M",
            price=1000,
            duration_days=30,
        )

        self.subscription = Subscription.objects.create(
            client=self.client,
            package=self.package,
            connection_mode="pppoe",
        )

        self.connection = Connection.objects.create(
            subscription=self.subscription,
            provisioning_status=ConnectionProvisioningStatus.PENDING,
        )

        self.device = NetworkDevice.objects.create(
            identifier="CCR2004-MAIN",
            name="NEXAVO CCR2004",
            device_type=NetworkDeviceType.ROUTER,
            vendor=NetworkDeviceVendor.MIKROTIK,
        )

    def test_connection_configuration_can_be_created(self):
        configuration = ConnectionConfiguration.objects.create(
            connection=self.connection,
            network_device=self.device,
        )

        self.assertEqual(configuration.connection, self.connection)
        self.assertEqual(configuration.network_device, self.device)
        self.assertEqual(
            configuration.ip_allocation_mode,
            IPAllocationMode.DYNAMIC,
        )

    def test_connection_has_one_configuration(self):
        ConnectionConfiguration.objects.create(
            connection=self.connection,
            network_device=self.device,
        )

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                ConnectionConfiguration.objects.create(
                    connection=self.connection,
                    network_device=self.device,
                )

    def test_network_device_can_have_multiple_configurations(self):
        second_client = Client.objects.create(
            name="Second Client",
            phone="+254700000002",
            email="second@example.com",
            account_number="NXV000002",
            location="Nairobi",
        )

        second_subscription = Subscription.objects.create(
            client=second_client,
            package=self.package,
            connection_mode="pppoe",
        )

        second_connection = Connection.objects.create(
            subscription=second_subscription,
            provisioning_status=ConnectionProvisioningStatus.PENDING,
        )

        ConnectionConfiguration.objects.create(
            connection=self.connection,
            network_device=self.device,
        )

        ConnectionConfiguration.objects.create(
            connection=second_connection,
            network_device=self.device,
        )

        self.assertEqual(
            self.device.connection_configurations.count(),
            2,
        )

    def test_network_device_deletion_is_protected(self):
        ConnectionConfiguration.objects.create(
            connection=self.connection,
            network_device=self.device,
        )

        with self.assertRaises(Exception):
            with transaction.atomic():
                self.device.delete()

        self.assertTrue(
            NetworkDevice.objects.filter(pk=self.device.pk).exists()
        )

    def test_dynamic_ip_allocation(self):
        configuration = ConnectionConfiguration.objects.create(
            connection=self.connection,
            network_device=self.device,
            ip_allocation_mode=IPAllocationMode.DYNAMIC,
        )

        self.assertEqual(
            configuration.ip_allocation_mode,
            IPAllocationMode.DYNAMIC,
        )

    def test_static_ip_allocation(self):
        configuration = ConnectionConfiguration.objects.create(
            connection=self.connection,
            network_device=self.device,
            ip_allocation_mode=IPAllocationMode.STATIC,
            ip_address="10.60.0.10",
            subnet_prefix=24,
            gateway="10.60.0.1",
        )

        self.assertEqual(configuration.ip_address, "10.60.0.10")
        self.assertEqual(configuration.subnet_prefix, 24)
        self.assertEqual(configuration.gateway, "10.60.0.1")

    def test_none_ip_allocation(self):
        configuration = ConnectionConfiguration.objects.create(
            connection=self.connection,
            network_device=self.device,
            ip_allocation_mode=IPAllocationMode.NONE,
        )

        self.assertEqual(
            configuration.ip_allocation_mode,
            IPAllocationMode.NONE,
        )

    def test_configuration_can_store_network_parameters(self):
        configuration = ConnectionConfiguration.objects.create(
            connection=self.connection,
            network_device=self.device,
            service_vlan=50,
            mtu=1500,
            mss=1460,
            routing_policy="standard",
            firewall_profile="subscriber-default",
            session_limit=1,
        )

        self.assertEqual(configuration.service_vlan, 50)
        self.assertEqual(configuration.mtu, 1500)
        self.assertEqual(configuration.mss, 1460)
        self.assertEqual(configuration.routing_policy, "standard")
        self.assertEqual(configuration.firewall_profile, "subscriber-default")
        self.assertEqual(configuration.session_limit, 1)

    def test_configuration_supports_attributes_json(self):
        configuration = ConnectionConfiguration.objects.create(
            connection=self.connection,
            network_device=self.device,
            attributes={
                "olt_port": "1/1/1",
                "onu_id": 12,
                "service_profile": "internet",
            },
        )

        configuration.refresh_from_db()

        self.assertEqual(
            configuration.attributes["olt_port"],
            "1/1/1",
        )
        self.assertEqual(
            configuration.attributes["onu_id"],
            12,
        )
        self.assertEqual(
            configuration.attributes["service_profile"],
            "internet",
        )

    def test_configuration_survives_subscription_expiry(self):
        configuration = ConnectionConfiguration.objects.create(
            connection=self.connection,
            network_device=self.device,
            service_vlan=50,
        )

        self.subscription.status = "expired"
        self.subscription.save(update_fields=["status"])

        configuration.refresh_from_db()

        self.assertEqual(configuration.service_vlan, 50)
        self.assertEqual(configuration.connection, self.connection)

    def test_configuration_does_not_contain_billing_state(self):
        ConnectionConfiguration.objects.create(
            connection=self.connection,
            network_device=self.device,
        )

        configuration_fields = {
            field.name
            for field in ConnectionConfiguration._meta.get_fields()
        }

        self.assertNotIn("status", configuration_fields)
        self.assertNotIn("amount", configuration_fields)
        self.assertNotIn("price", configuration_fields)
        self.assertNotIn("wallet_balance", configuration_fields)
