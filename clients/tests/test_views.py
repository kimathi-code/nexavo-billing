from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from clients.models import (
    Client,
    Connection,
    ConnectionIdentity,
    ConnectionIdentityType,
    ConnectionMode,
    Package,
    Subscription,
)


class CreateSubscriptionViewTests(TestCase):

    def setUp(self):
        User = get_user_model()

        self.staff_user = User.objects.create_user(
            username="staff_test",
            password="test-password",
            is_staff=True,
        )

        self.client_record = Client.objects.create(
            name="View Test Client",
            phone="+254700000020",
            email="view@example.com",
            account_number="NXV-VIEW-001",
            wallet_balance=0,
            location="Test Location",
            pppoe_username="view-test-user",
        )

        self.package = Package.objects.create(
            name="View Test 10M",
            speed="10Mbps",
            price=1000,
            duration_days=30,
        )

    def test_staff_can_create_subscription_with_connection(self):
        self.client.force_login(self.staff_user)

        response = self.client.post(
            reverse("create_subscription"),
            {
                "client": self.client_record.pk,
                "package": self.package.pk,
                "connection_mode": ConnectionMode.PPPOE,
                "end_date": "2026-11-29",
            },
        )

        self.assertRedirects(
            response,
            reverse("client_list"),
        )

        subscription = Subscription.objects.get(
            client=self.client_record,
            package=self.package,
        )

        connection = Connection.objects.get(
            subscription=subscription,
        )

        identity = ConnectionIdentity.objects.get(
            connection=connection,
        )

        self.assertEqual(
            identity.identity_type,
            ConnectionIdentityType.PPPOE_USERNAME,
        )

        self.assertEqual(
            identity.username,
            "view-test-user",
        )
