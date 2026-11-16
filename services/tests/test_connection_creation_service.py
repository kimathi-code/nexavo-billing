from django.test import TestCase
from django.db import IntegrityError
from unittest.mock import patch

from clients.models import (
    Client,
    Connection,
    ConnectionConfiguration,
    ConnectionIdentity,
    ConnectionIdentityType,
    ConnectionMode,
    ConnectionProvisioningStatus,
    NetworkDevice,
    NetworkDeviceType,
    Package,
    Subscription,
    NetworkDeviceVendor
)

from services.connection_service import (
    ensure_connection,
    create_subscription_with_connection,
)


class EnsureConnectionTests(TestCase):

    def setUp(self):
        self.client = Client.objects.create(
            name="Test Client",
            phone="+254700000001",
            email="test@example.com",
        )

        self.package = Package.objects.create(
            name="Test Package",
            speed="10M",
            price=1000,
            duration_days=30,
        )

    def create_subscription(self, mode=ConnectionMode.PPPOE):
        return Subscription.objects.create(
            client=self.client,
            package=self.package,
            connection_mode=mode,
        )

    def test_creates_connection_for_subscription(self):
        subscription = self.create_subscription()

        connection = ensure_connection(subscription)

        self.assertIsNotNone(connection)
        self.assertEqual(connection.subscription, subscription)
        self.assertEqual(
            connection.provisioning_status,
            ConnectionProvisioningStatus.PENDING,
        )

    def test_existing_connection_is_returned(self):
        subscription = self.create_subscription()

        first = ensure_connection(subscription)
        second = ensure_connection(subscription)

        self.assertEqual(first.pk, second.pk)
        self.assertEqual(
            Connection.objects.filter(subscription=subscription).count(),
            1,
        )

    def test_pppoe_creates_pppoe_identity(self):
        self.client.pppoe_username = "test_pppoe"
        self.client.save(update_fields=["pppoe_username"])

        subscription = self.create_subscription(ConnectionMode.PPPOE)

        connection = ensure_connection(subscription)

        identity = connection.identity

        self.assertEqual(
            identity.identity_type,
            ConnectionIdentityType.PPPOE_USERNAME,
        )
        self.assertEqual(identity.username, "test_pppoe")

    def test_ipoe_creates_mac_identity_type(self):
        subscription = self.create_subscription(ConnectionMode.IPOE)

        connection = ensure_connection(subscription)

        identity = connection.identity

        self.assertEqual(
            identity.identity_type,
            ConnectionIdentityType.MAC_ADDRESS,
        )
        self.assertEqual(identity.mac_address, "")

    def test_static_creates_static_ip_identity_type(self):
        subscription = self.create_subscription(ConnectionMode.STATIC)

        connection = ensure_connection(subscription)

        identity = connection.identity

        self.assertEqual(
            identity.identity_type,
            ConnectionIdentityType.STATIC_IP,
        )
        self.assertIsNone(identity.ip_address)

    def test_creates_configuration_when_network_device_is_supplied(self):
        device = NetworkDevice.objects.create(
            identifier="test-router",
            name="Test Router",
            device_type=NetworkDeviceType.ROUTER,
            vendor=NetworkDeviceVendor.MIKROTIK,
        )

        subscription = self.create_subscription()

        connection = ensure_connection(
            subscription,
            network_device=device,
        )

        configuration = connection.configuration

        self.assertEqual(
            configuration.network_device,
            device,
        )
        self.assertEqual(
            ConnectionConfiguration.objects.filter(
                connection=connection
            ).count(),
            1,
        )

    def test_does_not_create_configuration_without_network_device(self):
        subscription = self.create_subscription()

        connection = ensure_connection(subscription)

        self.assertFalse(
            ConnectionConfiguration.objects.filter(
                connection=connection
            ).exists()
        )

    @patch(
        "services.connection_service.ensure_connection",
        side_effect=Exception("Connection creation failed"),
    )
    def test_subscription_creation_rolls_back_when_connection_creation_fails(
        self,
        mock_ensure_connection,
    ):
        subscription = Subscription(
            client=self.client,
            package=self.package,
            connection_mode=ConnectionMode.PPPOE,
        )

        with self.assertRaises(Exception):
            create_subscription_with_connection(subscription)

        self.assertFalse(
            Subscription.objects.filter(
                client=self.client,
                package=self.package,
            ).exists()
        )

        mock_ensure_connection.assert_called_once()

    def test_subscription_creation_creates_connection(self):
        subscription = Subscription(
            client=self.client,
            package=self.package,
            connection_mode=ConnectionMode.PPPOE,
        )

        created_subscription = create_subscription_with_connection(
            subscription
        )

        self.assertIsNotNone(created_subscription.pk)

        self.assertTrue(
            Connection.objects.filter(
                subscription=created_subscription
            ).exists()
        )
