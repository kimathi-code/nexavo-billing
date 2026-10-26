from django.core.exceptions import ValidationError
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

class ConnectionModelTests(TestCase):

    def setUp(self):
        self.client = Client.objects.create(
            name="Connection Test Client",
            phone="+254700000010",
            email="connection@example.com",
            account_number="NXV-CONN-001",
            wallet_balance=0,
            location="Test Location",
            pppoe_username="legacy-test-user",
        )

        self.package = Package.objects.create(
            name="Test 10M",
            speed="10Mbps",
            price=1000,
            duration_days=30,
        )

    def create_subscription(self, mode):
        return Subscription.objects.create(
            client=self.client,
            package=self.package,
            connection_mode=mode,
        )

    def test_connection_is_one_to_one_with_subscription(self):
        subscription = self.create_subscription(
            ConnectionMode.PPPOE
        )

        connection = Connection.objects.create(
            subscription=subscription
        )

        self.assertEqual(
            subscription.connection,
            connection,
        )

        self.assertEqual(
            connection.provisioning_status,
            ConnectionProvisioningStatus.PENDING,
        )

    def test_connection_identity_is_one_to_one_with_connection(self):
        subscription = self.create_subscription(
            ConnectionMode.PPPOE
        )

        connection = Connection.objects.create(
            subscription=subscription
        )

        identity = ConnectionIdentity.objects.create(
            connection=connection,
            identity_type=(
                ConnectionIdentityType.PPPOE_USERNAME
            ),
            username="nxv-test-001",
        )

        self.assertEqual(
            connection.identity,
            identity,
        )

class PPPoEIdentityTests(ConnectionModelTests):

    def test_valid_pppoe_identity(self):
        subscription = self.create_subscription(
            ConnectionMode.PPPOE
        )

        connection = Connection.objects.create(
            subscription=subscription
        )

        identity = ConnectionIdentity(
            connection=connection,
            identity_type=(
                ConnectionIdentityType.PPPOE_USERNAME
            ),
            username="nxv-test-001",
        )

        identity.full_clean()

    def test_pppoe_requires_username(self):
        subscription = self.create_subscription(
            ConnectionMode.PPPOE
        )

        connection = Connection.objects.create(
            subscription=subscription
        )

        identity = ConnectionIdentity(
            connection=connection,
            identity_type=(
                ConnectionIdentityType.PPPOE_USERNAME
            ),
        )

        with self.assertRaises(ValidationError):
            identity.full_clean()

    def test_pppoe_rejects_mac_identity(self):
        subscription = self.create_subscription(
            ConnectionMode.PPPOE
        )

        connection = Connection.objects.create(
            subscription=subscription
        )

        identity = ConnectionIdentity(
            connection=connection,
            identity_type=(
                ConnectionIdentityType.MAC_ADDRESS
            ),
            mac_address="68:89:C1:37:C6:39",
        )

        with self.assertRaises(ValidationError):
            identity.full_clean()

class IPoEIdentityTests(ConnectionModelTests):

    def test_valid_mac_identity(self):
        subscription = self.create_subscription(
            ConnectionMode.IPOE
        )

        connection = Connection.objects.create(
            subscription=subscription
        )

        identity = ConnectionIdentity(
            connection=connection,
            identity_type=(
                ConnectionIdentityType.MAC_ADDRESS
            ),
            mac_address="68:89:C1:37:C6:39",
        )

        identity.full_clean()

    def test_mac_address_is_normalized(self):
        subscription = self.create_subscription(
            ConnectionMode.IPOE
        )

        connection = Connection.objects.create(
            subscription=subscription
        )

        identity = ConnectionIdentity(
            connection=connection,
            identity_type=(
                ConnectionIdentityType.MAC_ADDRESS
            ),
            mac_address="6889c137c639",
        )

        identity.full_clean()

        self.assertEqual(
            identity.mac_address,
            "68:89:C1:37:C6:39",
        )

    def test_invalid_mac_address_fails(self):
        subscription = self.create_subscription(
            ConnectionMode.IPOE
        )

        connection = Connection.objects.create(
            subscription=subscription
        )

        identity = ConnectionIdentity(
            connection=connection,
            identity_type=(
                ConnectionIdentityType.MAC_ADDRESS
            ),
            mac_address="invalid-mac",
        )

        with self.assertRaises(ValidationError):
            identity.full_clean()

    def test_valid_dhcp_client_id(self):
        subscription = self.create_subscription(
            ConnectionMode.IPOE
        )

        connection = Connection.objects.create(
            subscription=subscription
        )

        identity = ConnectionIdentity(
            connection=connection,
            identity_type=(
                ConnectionIdentityType.DHCP_CLIENT_ID
            ),
            dhcp_client_id="client-12345",
        )

        identity.full_clean()

    def test_valid_option82_identity(self):
        subscription = self.create_subscription(
            ConnectionMode.IPOE
        )

        connection = Connection.objects.create(
            subscription=subscription
        )

        identity = ConnectionIdentity(
            connection=connection,
            identity_type=(
                ConnectionIdentityType.OPTION_82
            ),
            circuit_id="OLT1/1/8/ONU12",
            remote_id="NEXAVO-OLT-01",
        )

        identity.full_clean()

    def test_ipoe_rejects_pppoe_identity(self):
        subscription = self.create_subscription(
            ConnectionMode.IPOE
        )

        connection = Connection.objects.create(
            subscription=subscription
        )

        identity = ConnectionIdentity(
            connection=connection,
            identity_type=(
                ConnectionIdentityType.PPPOE_USERNAME
            ),
            username="nxv-test-001",
        )

        with self.assertRaises(ValidationError):
            identity.full_clean()

class StaticIdentityTests(ConnectionModelTests):

    def test_valid_static_identity(self):
        subscription = self.create_subscription(
            ConnectionMode.STATIC
        )

        connection = Connection.objects.create(
            subscription=subscription
        )

        identity = ConnectionIdentity(
            connection=connection,
            identity_type=(
                ConnectionIdentityType.STATIC_IP
            ),
            ip_address="10.60.10.25",
        )

        identity.full_clean()

    def test_static_identity_can_include_mac(self):
        subscription = self.create_subscription(
            ConnectionMode.STATIC
        )

        connection = Connection.objects.create(
            subscription=subscription
        )

        identity = ConnectionIdentity(
            connection=connection,
            identity_type=(
                ConnectionIdentityType.STATIC_IP
            ),
            ip_address="10.60.10.25",
            mac_address="68:89:C1:37:C6:39",
        )

        identity.full_clean()

    def test_static_requires_ip_address(self):
        subscription = self.create_subscription(
            ConnectionMode.STATIC
        )

        connection = Connection.objects.create(
            subscription=subscription
        )

        identity = ConnectionIdentity(
            connection=connection,
            identity_type=(
                ConnectionIdentityType.STATIC_IP
            ),
        )

        with self.assertRaises(ValidationError):
            identity.full_clean()

    def test_static_rejects_pppoe_identity(self):
        subscription = self.create_subscription(
            ConnectionMode.STATIC
        )

        connection = Connection.objects.create(
            subscription=subscription
        )

        identity = ConnectionIdentity(
            connection=connection,
            identity_type=(
                ConnectionIdentityType.PPPOE_USERNAME
            ),
            username="nxv-test-001",
        )

        with self.assertRaises(ValidationError):
            identity.full_clean()

class ConnectionIdentityAttributeTests(
    ConnectionModelTests
):

    def test_identity_supports_extended_attributes(self):
        subscription = self.create_subscription(
            ConnectionMode.IPOE
        )

        connection = Connection.objects.create(
            subscription=subscription
        )

        identity = ConnectionIdentity(
            connection=connection,
            identity_type=(
                ConnectionIdentityType.MAC_ADDRESS
            ),
            mac_address="68:89:C1:37:C6:39",
            attributes={
                "onu_id": "12",
                "olt_port": "1/1/8",
                "vendor": "V-SOL",
            },
        )

        identity.full_clean()
        identity.save()

        identity.refresh_from_db()

        self.assertEqual(
            identity.attributes["onu_id"],
            "12",
        )

class ConnectionProvisioningTests(
    ConnectionModelTests
):

    def test_connection_can_record_provisioning_error(self):
        subscription = self.create_subscription(
            ConnectionMode.PPPOE
        )

        connection = Connection.objects.create(
            subscription=subscription,
            provisioning_status=(
                ConnectionProvisioningStatus.ERROR
            ),
            provisioning_error=(
                "MikroTik provisioning failed."
            ),
        )

        self.assertEqual(
            connection.provisioning_status,
            ConnectionProvisioningStatus.ERROR,
        )

        self.assertEqual(
            connection.provisioning_error,
            "MikroTik provisioning failed.",
        )
