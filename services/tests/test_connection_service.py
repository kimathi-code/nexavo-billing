from unittest.mock import MagicMock, patch

from django.test import TestCase
from services.adapters.mikrotik import NetworkDeviceConnectionError

from clients.models import (
    Client,
    Connection,
    ConnectionIdentity,
    ConnectionIdentityType,
    ConnectionMode,
    ConnectionProvisioningStatus,
    Package,
    Subscription,
    ConnectionConfiguration,
    NetworkDevice,
    NetworkDeviceType,
    NetworkDeviceVendor,
)

from services.connection_service import (
    _get_reconciliation_handler,
    _reconcile_pppoe,
    reconcile_connection,
)


class ConnectionReconciliationTests(TestCase):
    def setUp(self):
        self.client = Client.objects.create(
            name="Test Client",
            phone="+254700000001",
            email="connection-test@example.com",
            location="Nairobi",
            pppoe_username="legacy-test-user",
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
            connection_mode=ConnectionMode.PPPOE,
            status="active",
        )

        self.connection = Connection.objects.create(
            subscription=self.subscription,
        )

        self.network_device = NetworkDevice.objects.create(
            identifier="TEST-ROUTER-01",
            name="Test MikroTik Router",
            device_type=NetworkDeviceType.ROUTER,
            vendor=NetworkDeviceVendor.MIKROTIK,
        )

        self.configuration = ConnectionConfiguration.objects.create(
            connection=self.connection,
            network_device=self.network_device,
        )

        self.identity = ConnectionIdentity.objects.create(
            connection=self.connection,
            identity_type=ConnectionIdentityType.PPPOE_USERNAME,
            username="test-pppoe-user",
        )

    def create_mock_adapter(self, mock_factory):
        adapter = MagicMock()
        mock_factory.return_value = adapter
        return adapter

    @patch("services.connection_service.get_network_device_adapter")
    def test_active_pppoe_connection_enables_ppp_secret(
        self,
        mock_get_adapter,
    ):
        adapter = self.create_mock_adapter(mock_get_adapter)
        adapter.enable_pppoe_secret.return_value = True

        result = reconcile_connection(self.connection)

        self.assertTrue(result)

        mock_get_adapter.assert_called_once_with(self.network_device)

        adapter.enable_pppoe_secret.assert_called_once_with(
            "test-pppoe-user",
        )
        adapter.disconnect_pppoe_session.assert_called_once_with(
            "test-pppoe-user",
        )
        adapter.close.assert_called_once()

        self.connection.refresh_from_db()

        self.assertEqual(
            self.connection.provisioning_status,
            ConnectionProvisioningStatus.PROVISIONED,
        )
        self.assertEqual(self.connection.provisioning_error, "")

    @patch("services.connection_service.get_network_device_adapter")
    def test_active_pppoe_connection_disconnects_existing_session(
        self,
        mock_get_adapter,
    ):
        adapter = self.create_mock_adapter(mock_get_adapter)
        adapter.enable_pppoe_secret.return_value = True

        result = reconcile_connection(self.connection)

        self.assertTrue(result)

        adapter.disconnect_pppoe_session.assert_called_once_with(
            "test-pppoe-user",
        )
        adapter.close.assert_called_once()

    @patch("services.connection_service.get_network_device_adapter")
    def test_inactive_pppoe_connection_disables_ppp_secret(
        self,
        mock_get_adapter,
    ):
        self.subscription.status = "expired"
        self.subscription.save(update_fields=["status"])

        adapter = self.create_mock_adapter(mock_get_adapter)
        adapter.disable_pppoe_secret.return_value = True

        result = reconcile_connection(self.connection)

        self.assertTrue(result)

        adapter.disable_pppoe_secret.assert_called_once_with(
            "test-pppoe-user",
        )
        adapter.close.assert_called_once()

        self.connection.refresh_from_db()

        self.assertEqual(
            self.connection.provisioning_status,
            ConnectionProvisioningStatus.PROVISIONED,
        )

    def test_missing_connection_returns_false(self):
        result = reconcile_connection(
            MagicMock(
                subscription=None,
            )
        )

        self.assertFalse(result)

    def test_missing_pppoe_identity_returns_false(self):
        self.identity.delete()

        connection = Connection.objects.get(
            pk=self.connection.pk,
        )

        result = reconcile_connection(connection)

        self.assertFalse(result)

        connection.refresh_from_db()

        self.assertEqual(
            connection.provisioning_status,
            ConnectionProvisioningStatus.ERROR,
        )

        self.assertIn(
            "no connection identity",
            connection.provisioning_error.lower(),
        )

    def test_invalid_pppoe_identity_type_returns_false(self):
        self.identity.identity_type = ConnectionIdentityType.MAC_ADDRESS
        self.identity.mac_address = "AA:BB:CC:DD:EE:FF"
        self.identity.save(
            update_fields=[
                "identity_type",
                "mac_address",
            ]
        )

        result = reconcile_connection(self.connection)

        self.assertFalse(result)

        self.connection.refresh_from_db()

        self.assertEqual(
            self.connection.provisioning_status,
            ConnectionProvisioningStatus.ERROR,
        )

        self.assertIn(
            "pppoe username identity",
            self.connection.provisioning_error.lower(),
        )

    def test_unsupported_connection_mode_returns_false(self):
        self.subscription.connection_mode = ConnectionMode.IPOE
        self.subscription.save(update_fields=["connection_mode"])

        result = reconcile_connection(self.connection)

        self.assertFalse(result)

        self.connection.refresh_from_db()

        self.assertEqual(
            self.connection.provisioning_status,
            ConnectionProvisioningStatus.ERROR,
        )

        self.assertIn(
            "unsupported connection mode",
            self.connection.provisioning_error.lower(),
        )

    @patch("services.connection_service.get_network_device_adapter")
    def test_mikrotik_failure_sets_connection_error(
        self,
        mock_get_adapter,
    ):
        adapter = self.create_mock_adapter(mock_get_adapter)
        adapter.enable_pppoe_secret.return_value = False

        result = reconcile_connection(self.connection)

        self.assertFalse(result)

        adapter.enable_pppoe_secret.assert_called_once_with(
            "test-pppoe-user",
        )
        adapter.close.assert_called_once()

        self.connection.refresh_from_db()

        self.assertEqual(
            self.connection.provisioning_status,
            ConnectionProvisioningStatus.ERROR,
        )

        self.assertIn(
            "failed to enable ppp secret",
            self.connection.provisioning_error.lower(),
        )

    @patch("services.connection_service.get_network_device_adapter")
    def test_successful_reconciliation_sets_provisioned_status(
        self,
        mock_get_adapter,
    ):
        adapter = self.create_mock_adapter(mock_get_adapter)
        adapter.enable_pppoe_secret.return_value = True

        self.connection.provisioning_status = (
            ConnectionProvisioningStatus.ERROR
        )
        self.connection.provisioning_error = "Previous error"
        self.connection.save(
            update_fields=[
                "provisioning_status",
                "provisioning_error",
            ]
        )

        result = reconcile_connection(self.connection)

        self.assertTrue(result)

        adapter.close.assert_called_once()

        self.connection.refresh_from_db()

        self.assertEqual(
            self.connection.provisioning_status,
            ConnectionProvisioningStatus.PROVISIONED,
        )
        self.assertEqual(
            self.connection.provisioning_error,
            "",
        )

    @patch("services.connection_service.get_network_device_adapter")
    def test_reconciliation_does_not_change_subscription_status(
        self,
        mock_get_adapter,
    ):
        adapter = self.create_mock_adapter(mock_get_adapter)
        adapter.enable_pppoe_secret.return_value = True

        original_status = self.subscription.status

        result = reconcile_connection(self.connection)

        self.assertTrue(result)

        adapter.close.assert_called_once()

        self.subscription.refresh_from_db()

        self.assertEqual(
            self.subscription.status,
            original_status,
        )

    def test_pppoe_mode_returns_pppoe_reconciliation_handler(self):
        handler = _get_reconciliation_handler(
            ConnectionMode.PPPOE
        )

        self.assertIs(
            handler,
            _reconcile_pppoe,
        )

    def test_unsupported_mode_raises_value_error(self):
        with self.assertRaises(ValueError) as context:
            _get_reconciliation_handler(
                ConnectionMode.IPOE
            )

        self.assertIn(
            "Unsupported connection mode",
            str(context.exception),
        )

    @patch("services.connection_service.get_network_device_adapter")
    def test_missing_device_configuration_sets_error(
        self,
        mock_get_adapter,
    ):
        self.configuration.delete()
        self.connection.refresh_from_db()

        result = reconcile_connection(self.connection)

        self.assertFalse(result)
        mock_get_adapter.assert_not_called()

        self.connection.refresh_from_db()

        self.assertEqual(
            self.connection.provisioning_status,
            ConnectionProvisioningStatus.ERROR,
        )

    @patch("services.connection_service.get_network_device_adapter")
    def test_adapter_operation_exception_sets_error_and_closes_adapter(
        self,
        mock_get_adapter,
    ):
        adapter = self.create_mock_adapter(mock_get_adapter)

        adapter.enable_pppoe_secret.side_effect = Exception(
            "Simulated RouterOS failure"
        )

        result = reconcile_connection(self.connection)

        self.assertFalse(result)
        adapter.close.assert_called_once()

        self.connection.refresh_from_db()

        self.assertEqual(
            self.connection.provisioning_status,
            ConnectionProvisioningStatus.ERROR,
        )
        self.assertIn(
            "Simulated RouterOS failure",
            self.connection.provisioning_error,
        )

    @patch("services.connection_service.get_network_device_adapter")
    def test_adapter_connection_failure_sets_connection_error(
        self,
        mock_get_adapter,
    ):
        mock_get_adapter.side_effect = NetworkDeviceConnectionError(
            "Unable to connect to MikroTik device."
        )

        result = reconcile_connection(self.connection)

        self.assertFalse(result)

        mock_get_adapter.assert_called_once_with(
            self.network_device,
        )

        self.connection.refresh_from_db()

        self.assertEqual(
            self.connection.provisioning_status,
            ConnectionProvisioningStatus.ERROR,
        )

        self.assertIn(
            "unable to connect",
            self.connection.provisioning_error.lower(),
        )
