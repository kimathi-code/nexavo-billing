from datetime import timedelta
from decimal import Decimal
from unittest.mock import Mock, patch

from django.test import TestCase
from django.utils import timezone

from clients.models import (
    Client,
    ExtensionLog,
    MikroTikLog,
    Package,
    Subscription,
)

from services.subscription_service import (
    activate_subscription_connection,
    extend_subscription,
    renew_subscription,
)


class ActivateSubscriptionConnectionTests(TestCase):

    def setUp(self):
        self.client = Client.objects.create(
            name="Test Client",
            phone="+254700000001",
            email="test@example.com",
            account_number="NXV000001",
            wallet_balance=0,
            location="Test Location",
            pppoe_username="test-user",
        )

    @patch("services.subscription_service.get_mikrotik_api")
    def test_activation_returns_false_without_pppoe_username(
        self,
        mock_get_api,
    ):
        self.client.pppoe_username = None
        self.client.save()

        result = activate_subscription_connection(self.client)

        self.assertFalse(result)
        mock_get_api.assert_not_called()

    @patch("services.subscription_service.disconnect_active_session")
    @patch("services.subscription_service.enable_ppp_secret")
    @patch("services.subscription_service.get_mikrotik_api")
    def test_successful_activation(
        self,
        mock_get_api,
        mock_enable,
        mock_disconnect,
    ):
        api = Mock()
        connection = Mock()

        mock_get_api.return_value = (api, connection)
        mock_enable.return_value = True

        result = activate_subscription_connection(self.client)

        self.assertTrue(result)

        mock_enable.assert_called_once_with(
            "test-user",
            api,
        )

        mock_disconnect.assert_called_once_with(
            "test-user",
            api,
        )

        connection.disconnect.assert_called_once()

        log = MikroTikLog.objects.get(client=self.client)

        self.assertEqual(log.pppoe_username, "test-user")
        self.assertEqual(log.action, "activated")

    @patch("services.subscription_service.disconnect_active_session")
    @patch("services.subscription_service.enable_ppp_secret")
    @patch("services.subscription_service.get_mikrotik_api")
    def test_activation_fails_when_ppp_secret_cannot_be_enabled(
        self,
        mock_get_api,
        mock_enable,
        mock_disconnect,
    ):
        api = Mock()
        connection = Mock()

        mock_get_api.return_value = (api, connection)
        mock_enable.return_value = False

        result = activate_subscription_connection(self.client)

        self.assertFalse(result)

        mock_enable.assert_called_once_with(
            "test-user",
            api,
        )

        mock_disconnect.assert_not_called()

        self.assertFalse(
            MikroTikLog.objects.filter(
                client=self.client,
                action="activated",
            ).exists()
        )

        connection.disconnect.assert_called_once()

    @patch("services.subscription_service.get_mikrotik_api")
    def test_activation_logs_error_when_mikrotik_raises_exception(
        self,
        mock_get_api,
    ):
        mock_get_api.side_effect = Exception("MikroTik unavailable")

        result = activate_subscription_connection(self.client)

        self.assertFalse(result)

        log = MikroTikLog.objects.get(client=self.client)

        self.assertEqual(log.pppoe_username, "test-user")
        self.assertEqual(log.action, "error")
        self.assertIn("MikroTik unavailable", log.message)

class RenewSubscriptionTests(TestCase):

    def setUp(self):
        self.client = Client.objects.create(
            name="Renewal Client",
            phone="+254700000002",
            email="renewal@example.com",
            account_number="NXV000002",
            wallet_balance=0,
            location="Test Location",
            pppoe_username="renewal-user",
        )

        self.package = Package.objects.create(
            name="Home Basic",
            speed="10Mbps",
            price=Decimal("1000.00"),
            duration_days=30,
        )

    @patch("services.subscription_service.activate_subscription_connection")
    def test_renew_active_subscription_extends_existing_expiry(
        self,
        mock_activate,
    ):
        today = timezone.now().date()

        subscription = Subscription.objects.create(
            client=self.client,
            package=self.package,
            amount=Decimal("1000.00"),
            end_date=today + timedelta(days=10),
            status="active",
        )

        with self.captureOnCommitCallbacks(execute=True):
            result = renew_subscription(
                subscription,
                Decimal("1000.00"),
            )

        subscription.refresh_from_db()

        self.assertEqual(
            subscription.end_date,
            today + timedelta(days=40),
        )
        self.assertEqual(subscription.status, "active")
        self.assertEqual(subscription.amount, Decimal("1000.00"))

        mock_activate.assert_called_once_with(self.client)

        self.assertEqual(result.pk, subscription.pk)

    @patch("services.subscription_service.activate_subscription_connection")
    def test_renew_expired_subscription_starts_from_today(
        self,
        mock_activate,
    ):
        today = timezone.now().date()

        subscription = Subscription.objects.create(
            client=self.client,
            package=self.package,
            amount=Decimal("1000.00"),
            end_date=today - timedelta(days=1),
            status="expired",
        )

        with self.captureOnCommitCallbacks(execute=True):
            result = renew_subscription(
                subscription,
                Decimal("1000.00"),
            )

        subscription.refresh_from_db()

        self.assertEqual(
            subscription.start_date,
            today,
        )
        self.assertEqual(
            subscription.end_date,
            today + timedelta(days=30),
        )
        self.assertEqual(subscription.status, "active")

        mock_activate.assert_called_once_with(self.client)

        self.assertEqual(result.pk, subscription.pk)

    def test_renew_subscription_requires_package(self):
        subscription = Subscription.objects.create(
            client=self.client,
            package=None,
            amount=Decimal("1000.00"),
            end_date=None,
            status="inactive",
        )

        with self.assertRaisesMessage(
            ValueError,
            "Subscription has no package.",
        ):
            renew_subscription(
                subscription,
                Decimal("1000.00"),
            )

class ExtendSubscriptionTests(TestCase):

    def setUp(self):
        self.client = Client.objects.create(
            name="Extension Client",
            phone="+254700000003",
            email="extension@example.com",
            account_number="NXV000003",
            wallet_balance=0,
            location="Test Location",
            pppoe_username="extension-user",
        )

    @patch("services.subscription_service.activate_subscription_connection")
    def test_extend_active_subscription(
        self,
        mock_activate,
    ):
        today = timezone.now().date()

        subscription = Subscription.objects.create(
            client=self.client,
            amount=Decimal("1000.00"),
            end_date=today + timedelta(days=10),
            status="active",
        )

        result = extend_subscription(
            subscription,
            days=15,
            reason="Customer service extension",
        )

        subscription.refresh_from_db()

        self.assertEqual(
            subscription.end_date,
            today + timedelta(days=25),
        )
        self.assertEqual(subscription.status, "active")

        mock_activate.assert_called_once_with(self.client)

        self.assertEqual(result.pk, subscription.pk)

        self.assertTrue(
            ExtensionLog.objects.filter(
                client=self.client,
            ).exists()
        )

    @patch("services.subscription_service.activate_subscription_connection")
    def test_extend_expired_subscription_starts_from_today(
        self,
        mock_activate,
    ):
        today = timezone.now().date()

        subscription = Subscription.objects.create(
            client=self.client,
            amount=Decimal("1000.00"),
            end_date=today - timedelta(days=1),
            status="expired",
        )

        result = extend_subscription(
            subscription,
            days=30,
            reason="Restoration",
        )

        subscription.refresh_from_db()

        self.assertEqual(
            subscription.start_date,
            today,
        )
        self.assertEqual(
            subscription.end_date,
            today + timedelta(days=30),
        )
        self.assertEqual(subscription.status, "active")

        mock_activate.assert_called_once_with(self.client)

        self.assertEqual(result.pk, subscription.pk)

        self.assertTrue(
            ExtensionLog.objects.filter(
                client=self.client,
            ).exists()
        )

    def test_extend_subscription_rejects_zero_days(self):
        subscription = Subscription.objects.create(
            client=self.client,
            amount=Decimal("1000.00"),
            end_date=timezone.now().date(),
            status="active",
        )

        with self.assertRaisesMessage(
            ValueError,
            "Extension days must be greater than zero.",
        ):
            extend_subscription(
                subscription,
                days=0,
            )

    def test_extend_subscription_rejects_negative_days(self):
        subscription = Subscription.objects.create(
            client=self.client,
            amount=Decimal("1000.00"),
            end_date=timezone.now().date(),
            status="active",
        )

        with self.assertRaisesMessage(
            ValueError,
            "Extension days must be greater than zero.",
        ):
            extend_subscription(
                subscription,
                days=-5,
            )
