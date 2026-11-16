
from unittest.mock import MagicMock, patch, call

from cryptography.fernet import Fernet

from django.test import TestCase, override_settings

from clients.models import (
    CredentialType,
    ManagementProtocol,
    NetworkCredential,
    NetworkDevice,
    NetworkDeviceManagement,
    NetworkDeviceManagementCredential,
    NetworkDeviceType,
    NetworkDeviceVendor
)

from services.adapters.mikrotik import (
    MikroTikAdapter,
    NetworkDeviceConnectionError,
)


TEST_ENCRYPTION_KEY = Fernet.generate_key().decode("utf-8")


@override_settings(
    NETWORK_CREDENTIAL_ENCRYPTION_KEYS=TEST_ENCRYPTION_KEY
)
class MikroTikAdapterConnectionTests(TestCase):

    def setUp(self):
        self.router = NetworkDevice.objects.create(
            identifier="NEXAVO-ROUTER-01",
            name="Nexavo Core Router",
            device_type=NetworkDeviceType.ROUTER,
            vendor=NetworkDeviceVendor.MIKROTIK,
        )

        self.endpoint = NetworkDeviceManagement.objects.create(
            network_device=self.router,
            host="192.168.88.1",
            port=8728,
            protocol=ManagementProtocol.ROUTEROS_API,
            priority=10,
        )

        self.credential = self.create_credential(
            name="Primary Router Credential",
            username="admin",
            secret="router-password",
        )

        self.assign_credential(
            self.endpoint,
            self.credential,
            priority=10,
        )

    def create_credential(
        self,
        name,
        username,
        secret,
        credential_type=CredentialType.USERNAME_PASSWORD,
    ):
        credential = NetworkCredential.objects.create(
            name=name,
            credential_type=credential_type,
            username=username,
        )

        credential.set_secret(secret)
        credential.save(
            update_fields=["encrypted_secret", "updated_at"]
        )

        return credential

    def assign_credential(
        self,
        endpoint,
        credential,
        priority=100,
        active=True,
    ):
        return NetworkDeviceManagementCredential.objects.create(
            management_endpoint=endpoint,
            credential=credential,
            priority=priority,
            active=active,
        )

    @patch("services.adapters.mikrotik.routeros_api.RouterOsApiPool")
    def test_establishes_routeros_api_connection(
        self,
        mock_pool_class,
    ):
        mock_pool = MagicMock()
        mock_api = MagicMock()

        mock_pool.get_api.return_value = mock_api
        mock_pool_class.return_value = mock_pool

        adapter = MikroTikAdapter(self.router)

        mock_pool_class.assert_called_once_with(
            "192.168.88.1",
            username="admin",
            password="router-password",
            port=8728,
            plaintext_login=True,
        )

        self.assertIs(adapter.api, mock_api)
        self.assertIs(adapter.api_connection, mock_pool)

    @patch("services.adapters.mikrotik.routeros_api.RouterOsApiPool")
    def test_uses_default_routeros_api_port_when_port_is_missing(
        self,
        mock_pool_class,
    ):
        self.endpoint.port = None
        self.endpoint.save(update_fields=["port"])

        mock_pool = MagicMock()
        mock_pool.get_api.return_value = MagicMock()
        mock_pool_class.return_value = mock_pool

        MikroTikAdapter(self.router)

        self.assertEqual(
            mock_pool_class.call_args.kwargs["port"],
            8728,
        )

    @patch("services.adapters.mikrotik.routeros_api.RouterOsApiPool")
    def test_uses_highest_priority_credential_first(
        self,
        mock_pool_class,
    ):
        secondary = self.create_credential(
            name="Secondary Credential",
            username="backup",
            secret="backup-password",
        )

        self.assign_credential(
            self.endpoint,
            secondary,
            priority=200,
        )

        mock_pool = MagicMock()
        mock_pool.get_api.return_value = MagicMock()
        mock_pool_class.return_value = mock_pool

        MikroTikAdapter(self.router)

        self.assertEqual(
            mock_pool_class.call_args.kwargs["username"],
            "admin",
        )

    @patch("services.adapters.mikrotik.routeros_api.RouterOsApiPool")
    def test_skips_inactive_credential_assignment(
        self,
        mock_pool_class,
    ):
        self.credential_assignments = (
            NetworkDeviceManagementCredential.objects.get(
                management_endpoint=self.endpoint,
                credential=self.credential,
            )
        )

        self.credential_assignments.active = False
        self.credential_assignments.save(update_fields=["active"])

        with self.assertRaises(NetworkDeviceConnectionError):
            MikroTikAdapter(self.router)

        mock_pool_class.assert_not_called()

    @patch("services.adapters.mikrotik.routeros_api.RouterOsApiPool")
    def test_rejects_unsupported_credential_type(
        self,
        mock_pool_class,
    ):
        self.credential.credential_type = CredentialType.API_TOKEN
        self.credential.save(update_fields=["credential_type"])

        with self.assertRaises(NetworkDeviceConnectionError):
            MikroTikAdapter(self.router)

        mock_pool_class.assert_not_called()

    @patch("services.adapters.mikrotik.routeros_api.RouterOsApiPool")
    def test_rejects_inactive_network_device(
        self,
        mock_pool_class,
    ):
        self.router.active = False
        self.router.save(update_fields=["active"])

        with self.assertRaises(NetworkDeviceConnectionError):
            MikroTikAdapter(self.router)

        mock_pool_class.assert_not_called()

    @patch("services.adapters.mikrotik.routeros_api.RouterOsApiPool")
    def test_rejects_device_without_active_management_endpoint(
        self,
        mock_pool_class,
    ):
        self.endpoint.active = False
        self.endpoint.save(update_fields=["active"])

        with self.assertRaises(NetworkDeviceConnectionError):
            MikroTikAdapter(self.router)

        mock_pool_class.assert_not_called()

    @patch("services.adapters.mikrotik.routeros_api.RouterOsApiPool")
    def test_rejects_device_without_assigned_credentials(
        self,
        mock_pool_class,
    ):
        NetworkDeviceManagementCredential.objects.all().delete()

        with self.assertRaises(NetworkDeviceConnectionError):
            MikroTikAdapter(self.router)

        mock_pool_class.assert_not_called()

    @patch("services.adapters.mikrotik.routeros_api.RouterOsApiPool")
    def test_closes_api_connection(
        self,
        mock_pool_class,
    ):
        mock_pool = MagicMock()
        mock_pool.get_api.return_value = MagicMock()
        mock_pool_class.return_value = mock_pool

        adapter = MikroTikAdapter(self.router)

        adapter.close()

        mock_pool.disconnect.assert_called_once_with()

    @patch("services.adapters.mikrotik.routeros_api.RouterOsApiPool")
    def test_connection_failure_raises_adapter_exception(
        self,
        mock_pool_class,
    ):
        mock_pool_class.side_effect = ConnectionError(
            "Router unavailable"
        )

        with self.assertRaises(NetworkDeviceConnectionError):
            MikroTikAdapter(self.router)


    @patch("services.adapters.mikrotik.routeros_api.RouterOsApiPool")
    def test_fails_over_to_next_credential_when_primary_fails(
        self,
        mock_pool_class,
    ):
        secondary = self.create_credential(
            name="Secondary Credential",
            username="backup",
            secret="backup-password",
        )

        self.assign_credential(
            self.endpoint,
            secondary,
            priority=200,
        )

        failed_pool = MagicMock()
        failed_pool.get_api.side_effect = ConnectionError(
            "Primary credential failed"
        )

        successful_pool = MagicMock()
        successful_pool.get_api.return_value = MagicMock()

        mock_pool_class.side_effect = [
            failed_pool,
            successful_pool,
        ]

        adapter = MikroTikAdapter(self.router)

        self.assertIs(
            adapter.api_connection,
            successful_pool,
        )

        failed_pool.disconnect.assert_called_once()

        self.assertEqual(
            mock_pool_class.call_args_list[1].kwargs["username"],
            "backup",
        )

    @patch("services.adapters.mikrotik.routeros_api.RouterOsApiPool")
    def test_fails_over_to_next_management_endpoint(
        self,
        mock_pool_class,
    ):
        secondary_endpoint = NetworkDeviceManagement.objects.create(
            network_device=self.router,
            host="192.168.89.1",
            port=8728,
            protocol=ManagementProtocol.ROUTEROS_API,
            priority=200,
        )

        secondary_credential = self.create_credential(
            name="Secondary Endpoint Credential",
            username="backup",
            secret="backup-password",
        )

        self.assign_credential(
            secondary_endpoint,
            secondary_credential,
        )

        failed_pool = MagicMock()
        failed_pool.get_api.side_effect = ConnectionError(
            "Primary endpoint unavailable"
        )

        successful_pool = MagicMock()
        successful_pool.get_api.return_value = MagicMock()

        mock_pool_class.side_effect = [
            failed_pool,
            successful_pool,
        ]

        adapter = MikroTikAdapter(self.router)

        self.assertIs(
            adapter.api_connection,
            successful_pool,
        )

        self.assertEqual(
            mock_pool_class.call_args_list[0].args[0],
            "192.168.88.1",
        )

        self.assertEqual(
            mock_pool_class.call_args_list[1].args[0],
            "192.168.89.1",
        )

        failed_pool.disconnect.assert_called_once()

    @patch("services.adapters.mikrotik.routeros_api.RouterOsApiPool")
    def test_disconnects_pool_when_get_api_fails(
        self,
        mock_pool_class,
    ):
        failed_pool = MagicMock()
        failed_pool.get_api.side_effect = ConnectionError(
            "API unavailable"
        )

        mock_pool_class.return_value = failed_pool

        with self.assertRaises(NetworkDeviceConnectionError):
            MikroTikAdapter(self.router)

        failed_pool.disconnect.assert_called_once()



class MikroTikAdapterOperationTests(TestCase):

    def setUp(self):
        self.adapter = MikroTikAdapter.__new__(MikroTikAdapter)
        self.adapter.api = MagicMock()
        self.adapter.api_connection = MagicMock()

    @patch("services.adapters.mikrotik.enable_ppp_secret")
    def test_enable_pppoe_secret_delegates_to_existing_service(
        self,
        mock_enable,
    ):
        mock_enable.return_value = True

        result = self.adapter.enable_pppoe_secret("subscriber01")

        self.assertTrue(result)

        mock_enable.assert_called_once_with(
            "subscriber01",
            self.adapter.api,
        )

    @patch("services.adapters.mikrotik.disable_ppp_secret")
    def test_disable_pppoe_secret_delegates_to_existing_service(
        self,
        mock_disable,
    ):
        mock_disable.return_value = True

        result = self.adapter.disable_pppoe_secret("subscriber01")

        self.assertTrue(result)

        mock_disable.assert_called_once_with(
            "subscriber01",
            self.adapter.api,
        )

    @patch("services.adapters.mikrotik.disconnect_active_session")
    def test_disconnect_pppoe_session_delegates_to_existing_service(
        self,
        mock_disconnect,
    ):
        mock_disconnect.return_value = True

        result = self.adapter.disconnect_pppoe_session(
            "subscriber01"
        )

        self.assertTrue(result)

        mock_disconnect.assert_called_once_with(
            "subscriber01",
            self.adapter.api,
        )

    def test_close_clears_references_when_disconnect_fails(self):
        self.adapter.api_connection.disconnect.side_effect = (
            RuntimeError("Disconnect failed")
        )

        with self.assertRaises(RuntimeError):
            self.adapter.close()

        self.assertIsNone(self.adapter.api_connection)
        self.assertIsNone(self.adapter.api)