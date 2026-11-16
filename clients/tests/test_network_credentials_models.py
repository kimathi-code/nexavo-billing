
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.test import TestCase

from cryptography.fernet import Fernet

from django.core.exceptions import ImproperlyConfigured
from django.test import TestCase, override_settings

from services.credential_encryption import CredentialDecryptionError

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


TEST_ENCRYPTION_KEY = Fernet.generate_key().decode("utf-8")

@override_settings(
    NETWORK_CREDENTIAL_ENCRYPTION_KEYS=TEST_ENCRYPTION_KEY
)

class NetworkCredentialModelTests(TestCase):

    def setUp(self):
        self.router = NetworkDevice.objects.create(
            identifier="NEXAVO-ROUTER-01",
            name="Core Router",
            device_type=NetworkDeviceType.ROUTER,
            vendor=NetworkDeviceVendor.MIKROTIK,
        )

        self.backup_router = NetworkDevice.objects.create(
            identifier="NEXAVO-ROUTER-02",
            name="Backup Router",
            device_type=NetworkDeviceType.ROUTER,
            vendor=NetworkDeviceVendor.MIKROTIK,
        )

        self.endpoint = NetworkDeviceManagement.objects.create(
            network_device=self.router,
            host="192.168.88.1",
            port=8728,
            protocol=ManagementProtocol.ROUTEROS_API,
        )

        self.backup_endpoint = NetworkDeviceManagement.objects.create(
            network_device=self.backup_router,
            host="192.168.89.1",
            port=8728,
            protocol=ManagementProtocol.ROUTEROS_API,
        )


    def create_credential(
        self,
        name="Nexavo Router Admin",
        credential_type=CredentialType.USERNAME_PASSWORD,
        username="admin",
        secret="development-secret",
    ):
        credential = NetworkCredential.objects.create(
            name=name,
            credential_type=credential_type,
            username=username,
        )

        credential.set_secret(secret)
        credential.save(update_fields=["encrypted_secret", "updated_at"])

        return credential


    def test_create_username_password_credential(self):
        credential = self.create_credential()

        self.assertEqual(credential.name, "Nexavo Router Admin")
        self.assertEqual(
            credential.credential_type,
            CredentialType.USERNAME_PASSWORD,
        )
        self.assertEqual(credential.username, "admin")
        self.assertTrue(credential.active)

    def test_create_api_token_credential(self):
        credential = self.create_credential(
            name="Router API Token",
            credential_type=CredentialType.API_TOKEN,
            username="",
            secret="development-token",
        )

        self.assertEqual(
            credential.credential_type,
            CredentialType.API_TOKEN,
        )

    def test_create_ssh_key_credential(self):
        credential = self.create_credential(
            name="Router SSH Key",
            credential_type=CredentialType.SSH_KEY,
            username="admin",
            secret="development-private-key",
        )

        self.assertEqual(
            credential.credential_type,
            CredentialType.SSH_KEY,
        )

    def test_create_snmp_community_credential(self):
        credential = self.create_credential(
            name="Router SNMP Community",
            credential_type=CredentialType.SNMP_COMMUNITY,
            username="",
            secret="development-community",
        )

        self.assertEqual(
            credential.credential_type,
            CredentialType.SNMP_COMMUNITY,
        )

    def test_credential_can_be_reused_across_endpoints(self):
        credential = self.create_credential()

        first_assignment = NetworkDeviceManagementCredential.objects.create(
            management_endpoint=self.endpoint,
            credential=credential,
        )

        second_assignment = NetworkDeviceManagementCredential.objects.create(
            management_endpoint=self.backup_endpoint,
            credential=credential,
        )

        self.assertEqual(
            credential.management_assignments.count(),
            2,
        )
        self.assertEqual(
            first_assignment.credential,
            second_assignment.credential,
        )

    def test_endpoint_can_have_multiple_credentials(self):
        first = self.create_credential(name="Primary Router Credential")

        second = self.create_credential(
            name="Backup Router Credential",
            username="readonly",
            secret="another-development-secret",
        )

        NetworkDeviceManagementCredential.objects.create(
            management_endpoint=self.endpoint,
            credential=first,
        )

        NetworkDeviceManagementCredential.objects.create(
            management_endpoint=self.endpoint,
            credential=second,
        )

        self.assertEqual(
            self.endpoint.credential_assignments.count(),
            2,
        )

    def test_credential_assignments_are_ordered_by_priority(self):
        primary = self.create_credential(name="Primary Credential")
        secondary = self.create_credential(name="Secondary Credential")

        NetworkDeviceManagementCredential.objects.create(
            management_endpoint=self.endpoint,
            credential=secondary,
            priority=200,
        )

        NetworkDeviceManagementCredential.objects.create(
            management_endpoint=self.endpoint,
            credential=primary,
            priority=100,
        )

        assignments = list(self.endpoint.credential_assignments.all())

        self.assertEqual(assignments[0].credential, primary)
        self.assertEqual(assignments[1].credential, secondary)

    def test_credential_assignment_can_be_disabled(self):
        credential = self.create_credential()

        assignment = NetworkDeviceManagementCredential.objects.create(
            management_endpoint=self.endpoint,
            credential=credential,
            active=False,
        )

        self.assertFalse(assignment.active)

    def test_duplicate_endpoint_credential_assignment_is_rejected(self):
        credential = self.create_credential()

        NetworkDeviceManagementCredential.objects.create(
            management_endpoint=self.endpoint,
            credential=credential,
        )

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                NetworkDeviceManagementCredential.objects.create(
                    management_endpoint=self.endpoint,
                    credential=credential,
                )

    def test_assigned_credential_cannot_be_deleted(self):
        credential = self.create_credential()

        NetworkDeviceManagementCredential.objects.create(
            management_endpoint=self.endpoint,
            credential=credential,
        )

        with self.assertRaises(ProtectedError):
            credential.delete()

    def test_deleting_endpoint_deletes_its_credential_assignments(self):
        credential = self.create_credential()

        NetworkDeviceManagementCredential.objects.create(
            management_endpoint=self.endpoint,
            credential=credential,
        )

        self.endpoint.delete()

        self.assertEqual(
            NetworkDeviceManagementCredential.objects.filter(
                credential=credential
            ).count(),
            0,
        )

    def test_secret_is_encrypted_in_database(self):
        credential = self.create_credential(
            secret="my-router-password"
        )

        credential.refresh_from_db()

        self.assertNotEqual(
            credential.encrypted_secret,
            "my-router-password",
        )

    def test_secret_can_be_decrypted(self):
        credential = self.create_credential(
            secret="my-router-password"
        )

        self.assertEqual(
            credential.get_secret(),
            "my-router-password",
        )

    def test_secret_is_not_exposed_in_string_representation(self):
        credential = self.create_credential(
            secret="my-router-password"
        )

        self.assertNotIn(
            "my-router-password",
            str(credential),
        )

    def test_missing_encryption_key_raises_configuration_error(self):
        credential = self.create_credential()

        with self.settings(
            NETWORK_CREDENTIAL_ENCRYPTION_KEYS=""
        ):
            with self.assertRaises(ImproperlyConfigured):
                credential.get_secret()

    def test_invalid_encryption_key_raises_configuration_error(self):
        credential = self.create_credential()

        with self.settings(
            NETWORK_CREDENTIAL_ENCRYPTION_KEYS="invalid-key"
        ):
            with self.assertRaises(ImproperlyConfigured):
                credential.get_secret()

    def test_tampered_ciphertext_raises_decryption_error(self):
        credential = self.create_credential(
            secret="my-router-password"
        )

        ciphertext = credential.encrypted_secret

        # Modify one character in the encrypted value.
        replacement = "A" if ciphertext[10] != "A" else "B"

        credential.encrypted_secret = (
            ciphertext[:10] + replacement + ciphertext[11:]
        )

        credential.save(update_fields=["encrypted_secret"])

        with self.assertRaises(CredentialDecryptionError):
            credential.get_secret()

    def test_empty_secret_clears_encrypted_secret(self):
        credential = self.create_credential(
            secret="my-router-password"
        )

        credential.set_secret("")
        credential.save(update_fields=["encrypted_secret"])

        credential.refresh_from_db()

        self.assertEqual(credential.encrypted_secret, "")
        self.assertEqual(credential.get_secret(), "")
