from unittest.mock import MagicMock, patch

from django.test import TestCase

from clients.models import (
    Client,
    Connection,
    ConnectionIdentity,
    ConnectionIdentityType,
    ConnectionMode,
    ConnectionProvisioningStatus,
    Package,
    Subscription,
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

        self.identity = ConnectionIdentity.objects.create(
            connection=self.connection,
            identity_type=ConnectionIdentityType.PPPOE_USERNAME,
            username="test-pppoe-user",
        )

    @patch("services.connection_service.disconnect_active_session")
    @patch("services.connection_service.enable_ppp_secret")
    @patch("services.connection_service.get_mikrotik_api")
    def test_active_pppoe_connection_enables_ppp_secret(
        self,
        mock_get_api,
        mock_enable,
        mock_disconnect,
    ):
        api = MagicMock()
        api_connection = MagicMock()

        mock_get_api.return_value = (api, api_connection)
        mock_enable.return_value = True

        result = reconcile_connection(self.connection)

        self.assertTrue(result)
        mock_enable.assert_called_once_with(
            "test-pppoe-user",
            api,
        )
        mock_disconnect.assert_called_once_with(
            "test-pppoe-user",
            api,
        )

        self.connection.refresh_from_db()

        self.assertEqual(
            self.connection.provisioning_status,
            ConnectionProvisioningStatus.PROVISIONED,
        )
        self.assertEqual(
            self.connection.provisioning_error,
            "",
        )

    @patch("services.connection_service.disconnect_active_session")
    @patch("services.connection_service.enable_ppp_secret")
    @patch("services.connection_service.get_mikrotik_api")
    def test_active_pppoe_connection_disconnects_existing_session(
        self,
        mock_get_api,
        mock_enable,
        mock_disconnect,
    ):
        api = MagicMock()
        api_connection = MagicMock()

        mock_get_api.return_value = (api, api_connection)
        mock_enable.return_value = True

        result = reconcile_connection(self.connection)

        self.assertTrue(result)

        mock_disconnect.assert_called_once_with(
            "test-pppoe-user",
            api,
        )

    @patch("services.connection_service.disable_ppp_secret")
    @patch("services.connection_service.get_mikrotik_api")
    def test_inactive_pppoe_connection_disables_ppp_secret(
        self,
        mock_get_api,
        mock_disable,
    ):
        self.subscription.status = "expired"
        self.subscription.save(update_fields=["status"])

        api = MagicMock()
        api_connection = MagicMock()

        mock_get_api.return_value = (api, api_connection)
        mock_disable.return_value = True

        result = reconcile_connection(self.connection)

        self.assertTrue(result)

        mock_disable.assert_called_once_with(
            "test-pppoe-user",
            api,
        )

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

    @patch("services.connection_service.enable_ppp_secret")
    @patch("services.connection_service.get_mikrotik_api")
    def test_mikrotik_failure_sets_connection_error(
        self,
        mock_get_api,
        mock_enable,
    ):
        api = MagicMock()
        api_connection = MagicMock()

        mock_get_api.return_value = (api, api_connection)
        mock_enable.return_value = False

        result = reconcile_connection(self.connection)

        self.assertFalse(result)

        self.connection.refresh_from_db()

        self.assertEqual(
            self.connection.provisioning_status,
            ConnectionProvisioningStatus.ERROR,
        )

        self.assertIn(
            "failed to enable ppp secret",
            self.connection.provisioning_error.lower(),
        )

    @patch("services.connection_service.disconnect_active_session")
    @patch("services.connection_service.enable_ppp_secret")
    @patch("services.connection_service.get_mikrotik_api")
    def test_successful_reconciliation_sets_provisioned_status(
        self,
        mock_get_api,
        mock_enable,
        mock_disconnect,
    ):
        api = MagicMock()
        api_connection = MagicMock()

        mock_get_api.return_value = (api, api_connection)
        mock_enable.return_value = True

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

        self.connection.refresh_from_db()

        self.assertEqual(
            self.connection.provisioning_status,
            ConnectionProvisioningStatus.PROVISIONED,
        )
        self.assertEqual(
            self.connection.provisioning_error,
            "",
        )

    @patch("services.connection_service.disconnect_active_session")
    @patch("services.connection_service.enable_ppp_secret")
    @patch("services.connection_service.get_mikrotik_api")
    def test_reconciliation_does_not_change_subscription_status(
        self,
        mock_get_api,
        mock_enable,
        mock_disconnect,
    ):
        api = MagicMock()
        api_connection = MagicMock()

        mock_get_api.return_value = (api, api_connection)
        mock_enable.return_value = True

        original_status = self.subscription.status

        result = reconcile_connection(self.connection)

        self.assertTrue(result)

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
