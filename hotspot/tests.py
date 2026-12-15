import json
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from datetime import timedelta
from unittest.mock import patch
from django.urls import reverse
from django.test import TestCase, override_settings
from django.utils import timezone
from io import StringIO
from django.core.management import call_command
from services.payment_matching_service import match_payment_reference
from clients.models import (
    Client,
    Payment,
    MpesaTransaction,
    StkPushRequest,
    NetworkDevice,
    NetworkDeviceType,
    NetworkDeviceVendor,
)

from hotspot.models import (
    HotspotLocation,
    HotspotNetworkDevice,
    HotspotDeviceHandoff,
    HotspotPlan,
    HotspotPurchase,
    HotspotSession,
    HotspotVoucher,
    HotspotNotificationLog,
)

from hotspot.services.voucher_service import (
    VoucherActivationError,
    VoucherAccessError,
    generate_voucher,
    activate_voucher,
    validate_voucher_access,
    expire_voucher_if_needed,
    disable_voucher,
)

from hotspot.services.purchase_service import (
    PurchaseValidationError,
    DuplicateHotspotPaymentError,
    create_hotspot_purchase,
    confirm_hotspot_purchase,
)

from hotspot.services.redemption_service import (
    VoucherRedemptionError,
    redeem_voucher,
)

from hotspot.services.session_service import (
    SessionStartError,
    SessionUpdateError,
    start_session,
    record_session_usage,
    end_session,
)

from hotspot.services.hotspot_notification_service import (
    HotspotNotificationValidationError,
    send_hotspot_voucher_sms,
)

from hotspot.services.network_device_service import (
    authenticate_network_device,
    create_network_device,
    generate_network_device_secret,
    record_network_device_seen,
    NetworkDeviceServiceError,
)

from hotspot.services.network_device_provisioning_service import (
    NetworkDeviceProvisioningError,
    NetworkDeviceAlreadyProvisionedError,
    NetworkDeviceInactiveError,
    NetworkDeviceProvisioningConflictError,
    provision_hotspot_network_device,
)

from hotspot.services.device_handoff_service import (
    create_device_handoff_token,
)

from services.mpesa_service import (
    process_payment_transaction,
    extract_mpesa_data,
)

from hotspot.services.network_device_monitoring_service import (
    get_network_device_status,
)

class HotspotVoucherServiceTests(TestCase):
    def setUp(self):
        self.plan = HotspotPlan.objects.create(
            name="Test 2 Hours",
            price=10,
            duration_minutes=120,
            download_speed_kbps=5000,
            upload_speed_kbps=2000,
            simultaneous_devices=1,
        )

    def test_generate_voucher(self):
        voucher = generate_voucher(self.plan)

        self.assertIsInstance(voucher, HotspotVoucher)
        self.assertTrue(voucher.code.startswith("NXV-HS-"))
        self.assertEqual(voucher.status, "generated")
        self.assertIsNone(voucher.activated_at)
        self.assertIsNone(voucher.expires_at)
        self.assertIsNone(voucher.bound_mac)
        self.assertEqual(voucher.plan, self.plan)

    def test_generate_voucher_creates_unique_codes(self):
        voucher_one = generate_voucher(self.plan)
        voucher_two = generate_voucher(self.plan)

        self.assertNotEqual(
            voucher_one.code,
            voucher_two.code,
        )

    def test_activate_voucher(self):
        voucher = generate_voucher(self.plan)

        activated = activate_voucher(
            voucher,
            "aa-bb-cc-dd-ee-ff",
        )

        self.assertEqual(activated.status, "active")
        self.assertEqual(
            activated.bound_mac,
            "AA:BB:CC:DD:EE:FF",
        )
        self.assertIsNotNone(activated.activated_at)
        self.assertIsNotNone(activated.expires_at)

        duration = (
            activated.expires_at
            - activated.activated_at
        )

        self.assertEqual(
            duration,
            timedelta(minutes=120),
        )

    def test_second_activation_is_rejected(self):
        voucher = generate_voucher(self.plan)

        activated = activate_voucher(
            voucher,
            "AA:BB:CC:DD:EE:FF",
        )

        with self.assertRaises(VoucherActivationError):
            activate_voucher(
                activated,
                "11:22:33:44:55:66",
            )

    def test_correct_mac_is_allowed(self):
        voucher = generate_voucher(self.plan)

        activated = activate_voucher(
            voucher,
            "AA:BB:CC:DD:EE:FF",
        )

        result = validate_voucher_access(
            activated,
            "AA:BB:CC:DD:EE:FF",
        )

        self.assertEqual(result.pk, voucher.pk)
        self.assertEqual(result.status, "active")

    def test_different_mac_is_rejected(self):
        voucher = generate_voucher(self.plan)

        activated = activate_voucher(
            voucher,
            "AA:BB:CC:DD:EE:FF",
        )

        with self.assertRaises(VoucherAccessError):
            validate_voucher_access(
                activated,
                "11:22:33:44:55:66",
            )

    def test_equivalent_mac_format_is_allowed(self):
        voucher = generate_voucher(self.plan)

        activated = activate_voucher(
            voucher,
            "AA:BB:CC:DD:EE:FF",
        )

        result = validate_voucher_access(
            activated,
            "aa-bb-cc-dd-ee-ff",
        )

        self.assertEqual(result.pk, voucher.pk)
        self.assertEqual(result.status, "active")


    def test_bound_mac_cannot_be_changed(self):
        voucher = generate_voucher(self.plan)

        activated = activate_voucher(
            voucher,
            "AA:BB:CC:DD:EE:FF",
        )

        activated.bound_mac = "11:22:33:44:55:66"

        with self.assertRaises(ValidationError):
            activated.save()

    def test_bound_mac_cannot_be_cleared(self):
        voucher = generate_voucher(self.plan)

        activated = activate_voucher(
            voucher,
            "AA:BB:CC:DD:EE:FF",
        )

        activated.bound_mac = None

        with self.assertRaises(ValidationError):
            activated.save()

    def test_expired_voucher_mac_cannot_be_changed(self):
        voucher = generate_voucher(self.plan)

        activated = activate_voucher(
            voucher,
            "AA:BB:CC:DD:EE:FF",
        )

        activated.expires_at = timezone.now() - timedelta(
            minutes=1
        )
        activated.save(
            update_fields=["expires_at", "updated_at"]
        )

        expire_voucher_if_needed(activated)

        activated.refresh_from_db()
        activated.bound_mac = "11:22:33:44:55:66"

        with self.assertRaises(ValidationError):
            activated.save()

    def test_disabled_voucher_retains_bound_mac(self):
        voucher = generate_voucher(self.plan)

        activated = activate_voucher(
            voucher,
            "AA:BB:CC:DD:EE:FF",
        )

        disabled = disable_voucher(activated)

        self.assertEqual(disabled.status, "disabled")
        self.assertEqual(
            disabled.bound_mac,
            "AA:BB:CC:DD:EE:FF",
        )


    def test_generated_voucher_is_rejected(self):
        voucher = generate_voucher(self.plan)

        with self.assertRaises(VoucherAccessError):
            validate_voucher_access(
                voucher,
                "AA:BB:CC:DD:EE:FF",
            )

    def test_disabled_voucher_is_rejected(self):
        voucher = generate_voucher(self.plan)

        disabled = disable_voucher(voucher)

        self.assertEqual(
            disabled.status,
            "disabled",
        )

        with self.assertRaises(VoucherAccessError):
            validate_voucher_access(
                disabled,
                "AA:BB:CC:DD:EE:FF",
            )

    def test_expired_voucher_is_rejected(self):
        voucher = generate_voucher(self.plan)

        activated = activate_voucher(
            voucher,
            "AA:BB:CC:DD:EE:FF",
        )

        activated.expires_at = timezone.now() - timedelta(
            minutes=1
        )
        activated.save(
            update_fields=[
                "expires_at",
                "updated_at",
            ]
        )

        with self.assertRaises(VoucherAccessError):
            validate_voucher_access(
                activated,
                "AA:BB:CC:DD:EE:FF",
            )

        activated.refresh_from_db()

        self.assertEqual(
            activated.status,
            "expired",
        )

    def test_expire_voucher_if_needed(self):
        voucher = generate_voucher(self.plan)

        activated = activate_voucher(
            voucher,
            "AA:BB:CC:DD:EE:FF",
        )

        activated.expires_at = timezone.now() - timedelta(
            minutes=1
        )
        activated.save(
            update_fields=[
                "expires_at",
                "updated_at",
            ]
        )

        expired = expire_voucher_if_needed(activated)

        self.assertEqual(
            expired.status,
            "expired",
        )

        expired.refresh_from_db()

        self.assertEqual(
            expired.status,
            "expired",
        )

    def test_same_mac_can_activate_new_voucher_after_previous_expires(self):
        mac_address = "AA:BB:CC:DD:EE:FF"

        # Activate the first voucher.
        first_voucher = generate_voucher(self.plan)
        first_voucher = activate_voucher(first_voucher, mac_address)

        # Expire the first voucher.
        first_voucher.expires_at = timezone.now() - timedelta(minutes=1)
        first_voucher.save(update_fields=["expires_at", "updated_at"])

        expire_voucher_if_needed(first_voucher)
        first_voucher.refresh_from_db()

        self.assertEqual(first_voucher.status, "expired")
        self.assertEqual(first_voucher.bound_mac, mac_address)

        # Generate and activate a completely new voucher using the same MAC.
        second_voucher = generate_voucher(self.plan)
        second_voucher = activate_voucher(second_voucher, mac_address)

        self.assertEqual(second_voucher.status, "active")
        self.assertEqual(second_voucher.bound_mac, mac_address)

class HotspotVoucherExpiryCommandTests(TestCase):

    def setUp(self):
        self.plan = HotspotPlan.objects.create(
            name="Expiry Test Plan",
            price=10,
            duration_minutes=120,
            download_speed_kbps=5000,
            upload_speed_kbps=2000,
            simultaneous_devices=1,
        )

    def test_command_expires_due_vouchers(self):
        voucher = generate_voucher(self.plan)

        activated = activate_voucher(
            voucher,
            "AA:BB:CC:DD:EE:FF",
        )

        activated.expires_at = timezone.now() - timedelta(
            minutes=1
        )
        activated.save(
            update_fields=[
                "expires_at",
                "updated_at",
            ]
        )

        output = StringIO()

        call_command(
            "expire_hotspot_vouchers",
            stdout=output,
        )

        activated.refresh_from_db()

        self.assertEqual(
            activated.status,
            "expired",
        )

        self.assertIn(
            "Expired 1 hotspot voucher(s).",
            output.getvalue(),
        )

    def test_command_does_not_expire_future_vouchers(self):
        voucher = generate_voucher(self.plan)

        activated = activate_voucher(
            voucher,
            "AA:BB:CC:DD:EE:FF",
        )

        output = StringIO()

        call_command(
            "expire_hotspot_vouchers",
            stdout=output,
        )

        activated.refresh_from_db()

        self.assertEqual(
            activated.status,
            "active",
        )

        self.assertIn(
            "No expired hotspot vouchers found.",
            output.getvalue(),
        )

class HotspotPurchaseServiceTests(TestCase):

    def setUp(self):
        self.plan = HotspotPlan.objects.create(
            name="Test 2 Hours",
            price=10,
            duration_minutes=120,
            download_speed_kbps=5000,
            upload_speed_kbps=2000,
            simultaneous_devices=1,
        )

    def test_create_hotspot_purchase(self):
        purchase = create_hotspot_purchase(
            plan=self.plan,
            payment_method="mpesa",
            phone_number="+254712345678",
        )

        self.assertEqual(purchase.plan, self.plan)
        self.assertEqual(purchase.amount, self.plan.price)
        self.assertEqual(purchase.payment_method, "mpesa")
        self.assertEqual(
            purchase.phone_number,
            "+254712345678",
        )
        self.assertEqual(purchase.status, "pending")
        self.assertIsNone(purchase.voucher)
        self.assertIsNone(purchase.transaction_reference)
        self.assertIsNone(purchase.paid_at)

    def test_pending_purchase_has_no_voucher(self):
        purchase = create_hotspot_purchase(
            plan=self.plan,
            payment_method="mpesa",
            phone_number="+254712345678",
        )

        self.assertIsNone(purchase.voucher)

    def test_confirm_purchase_issues_voucher(self):
        purchase = create_hotspot_purchase(
            plan=self.plan,
            payment_method="mpesa",
            phone_number="+254712345678",
        )

        confirmed = confirm_hotspot_purchase(
            purchase,
            "TEST-MPESA-001",
        )

        confirmed.refresh_from_db()

        self.assertEqual(confirmed.status, "paid")
        self.assertEqual(
            confirmed.transaction_reference,
            "TEST-MPESA-001",
        )
        self.assertIsNotNone(confirmed.paid_at)
        self.assertIsNotNone(confirmed.voucher)

        self.assertEqual(
            confirmed.voucher.plan,
            self.plan,
        )

        self.assertEqual(
            confirmed.voucher.status,
            "generated",
        )

    def test_confirm_purchase_is_idempotent(self):
        purchase = create_hotspot_purchase(
            plan=self.plan,
            payment_method="mpesa",
            phone_number="+254712345678",
        )

        first = confirm_hotspot_purchase(
            purchase,
            "TEST-MPESA-002",
        )

        voucher_id = first.voucher_id

        second = confirm_hotspot_purchase(
            purchase,
            "TEST-MPESA-002",
        )

        self.assertEqual(
            second.voucher_id,
            voucher_id,
        )

        self.assertEqual(
            HotspotVoucher.objects.count(),
            1,
        )

    def test_different_receipt_cannot_confirm_paid_purchase(self):
        purchase = create_hotspot_purchase(
            plan=self.plan,
            payment_method="mpesa",
            phone_number="+254712345678",
        )

        first = confirm_hotspot_purchase(
            purchase,
            "TEST-MPESA-ORIGINAL",
        )

        original_voucher_id = first.voucher_id

        with self.assertRaises(DuplicateHotspotPaymentError):
            confirm_hotspot_purchase(
                purchase,
                "TEST-MPESA-ADDITIONAL",
            )

        purchase.refresh_from_db()

        self.assertEqual(purchase.status, "paid")
        self.assertEqual(
            purchase.transaction_reference,
            "TEST-MPESA-ORIGINAL",
        )
        self.assertEqual(
            purchase.voucher_id,
            original_voucher_id,
        )
        self.assertEqual(HotspotVoucher.objects.count(), 1)

    def test_inactive_plan_cannot_create_purchase(self):
        self.plan.active = False
        self.plan.save(update_fields=["active"])

        with self.assertRaises(PurchaseValidationError):
            create_hotspot_purchase(
                plan=self.plan,
                payment_method="mpesa",
                phone_number="+254712345678",
            )

    def test_mpesa_purchase_requires_phone_number(self):
        with self.assertRaises(PurchaseValidationError):
            create_hotspot_purchase(
                plan=self.plan,
                payment_method="mpesa",
            )

    def test_invalid_payment_method_is_rejected(self):
        with self.assertRaises(PurchaseValidationError):
            create_hotspot_purchase(
                plan=self.plan,
                payment_method="bank",
                phone_number="+254712345678",
            )

    def test_payment_reference_is_generated(self):
        purchase = create_hotspot_purchase(
            plan=self.plan,
            payment_method="mpesa",
            phone_number="+254700000000",
        )

    def test_payment_reference_collision_is_retried(self):
        purchase = create_hotspot_purchase(
            plan=self.plan,
            payment_method="mpesa",
            phone_number="+254700000005",
        )

        existing_reference = purchase.payment_reference

        references = iter([
            existing_reference,
            "HS-IJKLMNOP",
        ])

        with patch.object(
            HotspotPurchase,
            "generate_payment_reference",
            side_effect=lambda: next(references),
        ):
            second_purchase = HotspotPurchase(
                plan=self.plan,
                amount=self.plan.price,
                payment_method="mpesa",
                phone_number="+254700000006",
            )
            second_purchase.save()

        self.assertEqual(
            second_purchase.payment_reference,
            "HS-IJKLMNOP",
        )

        self.assertNotEqual(
            second_purchase.payment_reference,
            existing_reference,
        )

    def test_payment_references_are_unique(self):
        purchase_one = create_hotspot_purchase(
            plan=self.plan,
            payment_method="mpesa",
            phone_number="+254700000001",
        )

        purchase_two = create_hotspot_purchase(
            plan=self.plan,
            payment_method="mpesa",
            phone_number="+254700000002",
        )

        self.assertNotEqual(
            purchase_one.payment_reference,
            purchase_two.payment_reference,
        )

    def test_payment_reference_does_not_change_when_purchase_is_saved(self):
        purchase = create_hotspot_purchase(
            plan=self.plan,
            payment_method="mpesa",
            phone_number="+254700000003",
        )

        original_reference = purchase.payment_reference

        purchase.phone_number = "+254711111111"
        purchase.save()

        purchase.refresh_from_db()

        self.assertEqual(
            purchase.payment_reference,
            original_reference,
        )

    def test_transaction_reference_is_independent_of_payment_reference(self):
        purchase = create_hotspot_purchase(
            plan=self.plan,
            payment_method="mpesa",
            phone_number="+254700000004",
        )

        payment_reference = purchase.payment_reference

        self.assertIsNone(purchase.transaction_reference)

        purchase.transaction_reference = "QABC123XYZ"
        purchase.save()

        purchase.refresh_from_db()

        self.assertEqual(
            purchase.payment_reference,
            payment_reference,
        )
        self.assertEqual(
            purchase.transaction_reference,
            "QABC123XYZ",
        )

class PaymentMatchingServiceTests(TestCase):

    def setUp(self):
        self.plan = HotspotPlan.objects.create(
            name="Test 2 Hours",
            price=10,
            duration_minutes=120,
            download_speed_kbps=5000,
            upload_speed_kbps=2000,
            simultaneous_devices=1,
        )

        self.client = Client.objects.create(
            name="Test Client",
            phone="+254712345678",
            email="testclient@example.com",
            account_number="NXV-1001",
            location="Test Location",
        )

    def test_client_payment_reference_matches_client(self):
        result = match_payment_reference("NXV-1001")

        self.assertTrue(result.matched)
        self.assertEqual(result.payment_type, "client")
        self.assertEqual(result.client, self.client)
        self.assertIsNone(result.hotspot_purchase)

    def test_hotspot_payment_reference_matches_purchase(self):
        purchase = create_hotspot_purchase(
            plan=self.plan,
            payment_method="mpesa",
            phone_number="+254712345679",
        )

        result = match_payment_reference(
            purchase.payment_reference
        )

        self.assertTrue(result.matched)
        self.assertEqual(result.payment_type, "hotspot")
        self.assertEqual(result.hotspot_purchase, purchase)
        self.assertIsNone(result.client)

    def test_unknown_payment_reference_is_unmatched(self):
        result = match_payment_reference("UNKNOWN-12345")

        self.assertFalse(result.matched)
        self.assertIsNone(result.payment_type)
        self.assertIsNone(result.client)
        self.assertIsNone(result.hotspot_purchase)

    def test_payment_reference_is_normalized(self):
        result = match_payment_reference("  nxv-1001  ")

        self.assertTrue(result.matched)
        self.assertEqual(result.payment_type, "client")
        self.assertEqual(result.client, self.client)

    def test_empty_payment_reference_is_unmatched(self):
        result = match_payment_reference("")

        self.assertFalse(result.matched)
        self.assertIsNone(result.payment_type)
        self.assertIsNone(result.client)
        self.assertIsNone(result.hotspot_purchase)


class MpesaPayloadParserTests(TestCase):

    def setUp(self):
        self.payload = {
            "TransID": "QWE123457",
            "BillRefNumber": "NXV-HS-AB12CD34",
            "MSISDN": "254700000007",
            "TransAmount": "10.00",
        }

    def test_valid_payload_returns_payment_data(self):
        result = extract_mpesa_data(self.payload)

        self.assertEqual(
            result,
            {
                "receipt_number": "QWE123457",
                "account_reference": "NXV-HS-AB12CD34",
                "phone_number": "254700000007",
                "amount": "10.00",
            },
        )

    def test_non_dictionary_payload_is_rejected(self):
        self.assertIsNone(extract_mpesa_data(None))
        self.assertIsNone(extract_mpesa_data("invalid"))

    def test_missing_required_fields_are_rejected(self):
        required_fields = [
            "TransID",
            "BillRefNumber",
            "MSISDN",
            "TransAmount",
        ]

        for field in required_fields:
            with self.subTest(field=field):
                payload = self.payload.copy()
                payload.pop(field)

                self.assertIsNone(
                    extract_mpesa_data(payload)
                )

    def test_empty_required_fields_are_rejected(self):
        required_fields = [
            "TransID",
            "BillRefNumber",
            "MSISDN",
            "TransAmount",
        ]

        for field in required_fields:
            with self.subTest(field=field):
                payload = self.payload.copy()
                payload[field] = ""

                self.assertIsNone(
                    extract_mpesa_data(payload)
                )

    def test_invalid_amount_is_rejected(self):
        invalid_amounts = [
            "invalid",
            "NaN",
            "Infinity",
            "0",
            "-10",
        ]

        for amount in invalid_amounts:
            with self.subTest(amount=amount):
                payload = self.payload.copy()
                payload["TransAmount"] = amount

                self.assertIsNone(
                    extract_mpesa_data(payload)
                )


class MpesaPaymentProcessingTests(TestCase):

    def setUp(self):
        self.plan = HotspotPlan.objects.create(
            name="Test 2 Hours",
            price=10,
            duration_minutes=120,
            download_speed_kbps=5000,
            upload_speed_kbps=2000,
            simultaneous_devices=1,
        )

        self.client = Client.objects.create(
            name="Test Client",
            phone="+254712345678",
            email="mpesatest@example.com",
            account_number="NXV-2001",
            location="Test Location",
        )

    def test_client_payment_creates_payment(self):
        result = process_payment_transaction(
            receipt_number="QCLIENT001",
            account_reference="NXV-2001",
            phone_number="+254712345678",
            amount="100",
        )

        self.assertTrue(result["success"])
        self.assertEqual(
            result["payment_type"],
            "client",
        )

        self.assertEqual(
            Payment.objects.count(),
            1,
        )

        payment = Payment.objects.get(
            transaction_code="QCLIENT001"
        )

        self.assertEqual(
            payment.client,
            self.client,
        )

        self.assertEqual(
            payment.amount,
            100,
        )

        transaction = MpesaTransaction.objects.get(
            receipt_number="QCLIENT001"
        )

        self.assertEqual(
            transaction.processing_status,
            "processed",
        )

    def test_hotspot_payment_confirms_purchase_and_issues_voucher(self):
        purchase = create_hotspot_purchase(
            plan=self.plan,
            payment_method="mpesa",
            phone_number="+254700000001",
        )

        result = process_payment_transaction(
            receipt_number="QHOTSPOT001",
            account_reference=purchase.payment_reference,
            phone_number="+254700000001",
            amount="10",
        )

        self.assertTrue(result["success"])
        self.assertEqual(
            result["payment_type"],
            "hotspot",
        )

        purchase.refresh_from_db()

        self.assertEqual(
            purchase.status,
            "paid",
        )

        self.assertIsNotNone(
            purchase.voucher,
        )

        self.assertEqual(
            purchase.transaction_reference,
            "QHOTSPOT001",
        )

        self.assertIsNotNone(
            purchase.paid_at,
        )

        self.assertEqual(
            result["purchase_id"],
            purchase.id,
        )

        self.assertEqual(
            result["voucher_id"],
            purchase.voucher_id,
        )

        self.assertEqual(
            Payment.objects.count(),
            0,
        )

        transaction = MpesaTransaction.objects.get(
            receipt_number="QHOTSPOT001"
        )

        self.assertEqual(
            transaction.processing_status,
            "processed",
        )

    def test_hotspot_payment_fails_when_amount_does_not_match_purchase(self):
        purchase = create_hotspot_purchase(
            plan=self.plan,
            payment_method="mpesa",
            phone_number="+254700000004",
        )

        result = process_payment_transaction(
            receipt_number="QHOTSPOTMISMATCH001",
            account_reference=purchase.payment_reference,
            phone_number="+254700000004",
            amount="20",
        )

        self.assertFalse(result["success"])
        self.assertEqual(
            result["payment_type"],
            "hotspot",
        )

        purchase.refresh_from_db()

        self.assertEqual(
            purchase.status,
            "pending",
        )

        self.assertIsNone(
            purchase.voucher,
        )

        self.assertIsNone(
            purchase.transaction_reference,
        )

        transaction = MpesaTransaction.objects.get(
            receipt_number="QHOTSPOTMISMATCH001"
        )

        self.assertEqual(
            transaction.processing_status,
            "failed",
        )

        self.assertIsNotNone(
            transaction.processed_at,
        )

        self.assertEqual(
            Payment.objects.count(),
            0,
        )

    def test_hotspot_payment_fails_when_amount_is_less_than_purchase(self):
        purchase = create_hotspot_purchase(
            plan=self.plan,
            payment_method="mpesa",
            phone_number="+254700000005",
        )

        result = process_payment_transaction(
            receipt_number="QHOTSPOTMISMATCH002",
            account_reference=purchase.payment_reference,
            phone_number="+254700000005",
            amount="5",
        )

        self.assertFalse(result["success"])
        self.assertEqual(
            result["payment_type"],
            "hotspot",
        )

        purchase.refresh_from_db()

        self.assertEqual(
            purchase.status,
            "pending",
        )

        self.assertIsNone(
            purchase.voucher,
        )

        self.assertIsNone(
            purchase.transaction_reference,
        )

        transaction = MpesaTransaction.objects.get(
            receipt_number="QHOTSPOTMISMATCH002"
        )

        self.assertEqual(
            transaction.processing_status,
            "failed",
        )

        self.assertIsNotNone(
            transaction.processed_at,
        )

        self.assertEqual(
            Payment.objects.count(),
            0,
        )

    def test_hotspot_payment_confirms_selected_five_hour_plan(self):
        five_hour_plan = HotspotPlan.objects.create(
            name="Test 5 Hours",
            price=20,
            duration_minutes=300,
            download_speed_kbps=5000,
            upload_speed_kbps=2000,
            simultaneous_devices=1,
        )

        purchase = create_hotspot_purchase(
            plan=five_hour_plan,
            payment_method="mpesa",
            phone_number="+254700000006",
        )

        result = process_payment_transaction(
            receipt_number="QHOTSPOT5HR001",
            account_reference=purchase.payment_reference,
            phone_number="+254700000006",
            amount="20",
        )

        self.assertTrue(result["success"])
        self.assertEqual(
            result["payment_type"],
            "hotspot",
        )

        purchase.refresh_from_db()

        self.assertEqual(
            purchase.status,
            "paid",
        )

        self.assertIsNotNone(
            purchase.voucher,
        )

        self.assertEqual(
            purchase.voucher.plan,
            five_hour_plan,
        )

        self.assertEqual(
            purchase.voucher.plan.duration_minutes,
            300,
        )

        self.assertEqual(
            purchase.transaction_reference,
            "QHOTSPOT5HR001",
        )

        transaction = MpesaTransaction.objects.get(
            receipt_number="QHOTSPOT5HR001"
        )

        self.assertEqual(
            transaction.processing_status,
            "processed",
        )

        self.assertEqual(
            Payment.objects.count(),
            0,
        )

    def test_unknown_reference_marks_transaction_failed(self):
        result = process_payment_transaction(
            receipt_number="QUNKNOWN001",
            account_reference="UNKNOWN-999",
            phone_number="+254700000002",
            amount="50",
        )

        self.assertFalse(result["success"])

        self.assertEqual(
            MpesaTransaction.objects.count(),
            1,
        )

        transaction = MpesaTransaction.objects.get(
            receipt_number="QUNKNOWN001"
        )

        self.assertEqual(
            transaction.processing_status,
            "failed",
        )

        self.assertIsNotNone(
            transaction.processed_at,
        )

        self.assertEqual(
            Payment.objects.count(),
            0,
        )

    def test_duplicate_receipt_is_rejected(self):
        first_result = process_payment_transaction(
            receipt_number="QDUPLICATE001",
            account_reference="NXV-2001",
            phone_number="+254712345678",
            amount="100",
        )

        second_result = process_payment_transaction(
            receipt_number="QDUPLICATE001",
            account_reference="NXV-2001",
            phone_number="+254712345678",
            amount="100",
        )

        self.assertTrue(
            first_result["success"]
        )

        self.assertFalse(
            second_result["success"]
        )

        self.assertEqual(
            second_result["message"],
            "Transaction already exists",
        )

        self.assertEqual(
            MpesaTransaction.objects.count(),
            1,
        )

        self.assertEqual(
            Payment.objects.count(),
            1,
        )

    def test_hotspot_payment_fails_when_plan_becomes_inactive(self):
        purchase = create_hotspot_purchase(
            plan=self.plan,
            payment_method="mpesa",
            phone_number="+254700000003",
        )

        self.plan.active = False
        self.plan.save(
            update_fields=["active"]
        )

        result = process_payment_transaction(
            receipt_number="QHOTSPOTFAIL001",
            account_reference=purchase.payment_reference,
            phone_number="+254700000003",
            amount="10",
        )

        self.assertFalse(
            result["success"]
        )

        self.assertEqual(
            result["payment_type"],
            "hotspot",
        )

        purchase.refresh_from_db()

        self.assertEqual(
            purchase.status,
            "pending",
        )

        self.assertIsNone(
            purchase.voucher,
        )

        self.assertIsNone(
            purchase.transaction_reference,
        )

        transaction = MpesaTransaction.objects.get(
            receipt_number="QHOTSPOTFAIL001"
        )

        self.assertEqual(
            transaction.processing_status,
            "failed",
        )

        self.assertIsNotNone(
            transaction.processed_at,
        )

        self.assertEqual(
            Payment.objects.count(),
            0,
        )

    @patch(
        "services.mpesa_service.send_hotspot_voucher_sms"
    )
    def test_hotspot_payment_success_confirms_purchase_and_sends_sms(
        self,
        mock_send_hotspot_voucher_sms,
    ):
        purchase = create_hotspot_purchase(
            plan=self.plan,
            payment_method="mpesa",
            phone_number="+254700000007",
        )

        result = process_payment_transaction(
            receipt_number="QWE123457",
            account_reference=purchase.payment_reference,
            phone_number=purchase.phone_number,
            amount=purchase.amount,
            payload={
                "TransID": "QWE123457",
                "BillRefNumber": purchase.payment_reference,
                "MSISDN": purchase.phone_number,
                "TransAmount": str(purchase.amount),
            },
        )

        purchase.refresh_from_db()

        self.assertTrue(result["success"])
        self.assertEqual(result["payment_type"], "hotspot")

        self.assertEqual(
            purchase.status,
            "paid",
        )

        self.assertIsNotNone(
            purchase.voucher_id
        )

        mock_send_hotspot_voucher_sms.assert_called_once_with(
            purchase
        )

    @patch(
        "services.mpesa_service.send_hotspot_voucher_sms"
    )
    def test_hotspot_payment_wrong_amount_does_not_confirm_purchase(
        self,
        mock_send_hotspot_voucher_sms,
    ):
        purchase = create_hotspot_purchase(
            plan=self.plan,
            payment_method="mpesa",
            phone_number="+254700000008",
        )

        result = process_payment_transaction(
            receipt_number="QWE123458",
            account_reference=purchase.payment_reference,
            phone_number=purchase.phone_number,
            amount=purchase.amount + 10,
            payload={
                "TransID": "QWE123458",
                "BillRefNumber": purchase.payment_reference,
                "MSISDN": purchase.phone_number,
                "TransAmount": str(purchase.amount + 10),
            },
        )

        purchase.refresh_from_db()

        self.assertFalse(result["success"])

        self.assertEqual(
            purchase.status,
            "pending",
        )

        self.assertIsNone(
            purchase.voucher_id
        )

        mock_send_hotspot_voucher_sms.assert_not_called()


    @patch(
        "services.mpesa_service.send_hotspot_voucher_sms"
    )
    def test_hotspot_payment_remains_paid_when_sms_fails(
        self,
        mock_send_hotspot_voucher_sms,
    ):
        purchase = create_hotspot_purchase(
            plan=self.plan,
            payment_method="mpesa",
            phone_number="+254700000009",
        )

        mock_send_hotspot_voucher_sms.return_value = {
            "success": False,
            "sent": False,
            "skipped": False,
            "message": "Voucher SMS could not be sent.",
            "notification_log": None,
        }

        result = process_payment_transaction(
            receipt_number="QWE123459",
            account_reference=purchase.payment_reference,
            phone_number=purchase.phone_number,
            amount=purchase.amount,
            payload={
                "TransID": "QWE123459",
                "BillRefNumber": purchase.payment_reference,
                "MSISDN": purchase.phone_number,
                "TransAmount": str(purchase.amount),
            },
        )

        purchase.refresh_from_db()

        self.assertTrue(result["success"])

        self.assertEqual(
            result["payment_type"],
            "hotspot",
        )

        self.assertEqual(
            purchase.status,
            "paid",
        )

        self.assertIsNotNone(
            purchase.voucher_id
        )

        mock_send_hotspot_voucher_sms.assert_called_once_with(
            purchase
        )

    @patch(
        "services.mpesa_service.send_hotspot_voucher_sms"
    )
    def test_repeated_hotspot_payment_does_not_create_second_voucher(
        self,
        mock_send_hotspot_voucher_sms,
    ):
        purchase = create_hotspot_purchase(
            plan=self.plan,
            payment_method="mpesa",
            phone_number="+254700000010",
        )

        mock_send_hotspot_voucher_sms.return_value = {
            "success": True,
            "sent": True,
            "skipped": False,
            "message": "Voucher SMS sent successfully.",
            "notification_log": None,
        }

        first_result = process_payment_transaction(
            receipt_number="QWE123470",
            account_reference=purchase.payment_reference,
            phone_number=purchase.phone_number,
            amount=purchase.amount,
            payload={
                "TransID": "QWE123470",
                "BillRefNumber": purchase.payment_reference,
                "MSISDN": purchase.phone_number,
                "TransAmount": str(purchase.amount),
            },
        )

        purchase.refresh_from_db()

        first_voucher_id = purchase.voucher_id

        self.assertTrue(first_result["success"])
        self.assertIsNotNone(first_voucher_id)

        mock_send_hotspot_voucher_sms.reset_mock()

        second_result = process_payment_transaction(
            receipt_number="QWE123456",
            account_reference=purchase.payment_reference,
            phone_number=purchase.phone_number,
            amount=purchase.amount,
            payload={
                "TransID": "QWE123456",
                "BillRefNumber": purchase.payment_reference,
                "MSISDN": purchase.phone_number,
                "TransAmount": str(purchase.amount),
            },
        )

        purchase.refresh_from_db()

        self.assertFalse(second_result["success"])
        self.assertTrue(
            second_result["reconciliation_required"]
        )

        self.assertEqual(
            purchase.status,
            "paid",
        )

        self.assertEqual(
            purchase.transaction_reference,
            "QWE123470",
        )

        self.assertEqual(
            purchase.voucher_id,
            first_voucher_id,
        )

        self.assertEqual(
            HotspotVoucher.objects.count(),
            1,
        )

        second_transaction = MpesaTransaction.objects.get(
            receipt_number="QWE123456"
        )

        self.assertEqual(
            second_transaction.processing_status,
            "reconciliation",
        )

        self.assertIsNotNone(
            second_transaction.processed_at,
        )

        mock_send_hotspot_voucher_sms.assert_not_called()


    def test_invalid_payment_inputs_do_not_create_transaction(self):
        invalid_cases = [
            {
                "receipt_number": "",
                "account_reference": "NXV-TEST-001",
                "phone_number": "254700000007",
                "amount": "10.00",
            },
            {
                "receipt_number": "INVALIDREF001",
                "account_reference": "",
                "phone_number": "254700000007",
                "amount": "10.00",
            },
            {
                "receipt_number": "INVALIDPHONE001",
                "account_reference": "NXV-TEST-001",
                "phone_number": "",
                "amount": "10.00",
            },
            {
                "receipt_number": "INVALIDAMOUNT1",
                "account_reference": "NXV-TEST-001",
                "phone_number": "254700000007",
                "amount": "invalid",
            },
            {
                "receipt_number": "INVALIDAMOUNT2",
                "account_reference": "NXV-TEST-001",
                "phone_number": "254700000007",
                "amount": "0",
            },
            {
                "receipt_number": "INVALIDAMOUNT3",
                "account_reference": "NXV-TEST-001",
                "phone_number": "254700000007",
                "amount": "-10",
            },
        ]

        for payment_data in invalid_cases:
            with self.subTest(payment_data=payment_data):
                result = process_payment_transaction(
                    **payment_data
                )

                self.assertFalse(result["success"])

        self.assertEqual(
            MpesaTransaction.objects.count(),
            0,
        )

class HotspotVoucherRedemptionTests(TestCase):

    def setUp(self):
        self.plan = HotspotPlan.objects.create(
            name="Test 2 Hours",
            price=10,
            duration_minutes=120,
            download_speed_kbps=5000,
            upload_speed_kbps=2000,
            simultaneous_devices=1,
        )

    def test_redeem_generated_voucher(self):
        voucher = generate_voucher(self.plan)

        redeemed = redeem_voucher(
            voucher.code,
            "AA:BB:CC:DD:EE:FF",
        )

        self.assertEqual(
            redeemed.pk,
            voucher.pk,
        )
        self.assertEqual(
            redeemed.status,
            "active",
        )
        self.assertEqual(
            redeemed.bound_mac,
            "AA:BB:CC:DD:EE:FF",
        )
        self.assertIsNotNone(
            redeemed.activated_at,
        )
        self.assertIsNotNone(
            redeemed.expires_at,
        )

    def test_redeem_unknown_voucher(self):
        with self.assertRaises(VoucherRedemptionError):
            redeem_voucher(
                "NXV-HS-NOTFOUND",
                "AA:BB:CC:DD:EE:FF",
            )

    def test_redeem_active_voucher_again_is_rejected(self):
        voucher = generate_voucher(self.plan)

        redeem_voucher(
            voucher.code,
            "AA:BB:CC:DD:EE:FF",
        )

        with self.assertRaises(VoucherRedemptionError):
            redeem_voucher(
                voucher.code,
                "AA:BB:CC:DD:EE:FF",
            )

    def test_redeem_voucher_with_invalid_mac(self):
        voucher = generate_voucher(self.plan)

        with self.assertRaises(VoucherRedemptionError):
            redeem_voucher(
                voucher.code,
                "INVALID-MAC",
            )

    def test_redeem_voucher_binds_first_device(self):
        voucher = generate_voucher(self.plan)

        redeemed = redeem_voucher(
            voucher.code,
            "AA:BB:CC:DD:EE:FF",
        )

        self.assertEqual(
            redeemed.bound_mac,
            "AA:BB:CC:DD:EE:FF",
        )

        redeemed.refresh_from_db()

        self.assertEqual(
            redeemed.bound_mac,
            "AA:BB:CC:DD:EE:FF",
        )


class HotspotSessionServiceTests(TestCase):

    def setUp(self):
        self.plan = HotspotPlan.objects.create(
            name="Test 2 Hours",
            price=10,
            duration_minutes=120,
            download_speed_kbps=5000,
            upload_speed_kbps=2000,
            simultaneous_devices=1,
        )

        self.location = HotspotLocation.objects.create(
            name="Test Hotspot",
            address="Test Address",
        )

        voucher = generate_voucher(self.plan)

        self.voucher = activate_voucher(
            voucher,
            "AA:BB:CC:DD:EE:FF",
        )

    def test_start_session(self):
        session = start_session(
            voucher=self.voucher,
            location=self.location,
            mac_address="AA:BB:CC:DD:EE:FF",
            ip_address="10.20.30.40",
            username="NXV-HS-TEST",
        )

        self.assertEqual(
            session.voucher,
            self.voucher,
        )
        self.assertEqual(
            session.location,
            self.location,
        )
        self.assertEqual(
            session.mac_address,
            "AA:BB:CC:DD:EE:FF",
        )
        self.assertEqual(
            session.ip_address,
            "10.20.30.40",
        )
        self.assertEqual(
            session.username,
            "NXV-HS-TEST",
        )
        self.assertIsNotNone(
            session.started_at,
        )
        self.assertIsNone(
            session.ended_at,
        )
        self.assertEqual(
            session.bytes_in,
            0,
        )
        self.assertEqual(
            session.bytes_out,
            0,
        )


    def test_start_session_records_network_device(self):
        network_device, _ = create_network_device(
            identifier="hs-session-01",
            name="NEXAVO-HOTSPOT-01",
            location=self.location,
        )

        session = start_session(
            voucher=self.voucher,
            location=self.location,
            mac_address="AA:BB:CC:DD:EE:FF",
            network_device=network_device,
        )

        self.assertEqual(
            session.network_device,
            network_device,
        )

    def test_start_session_rejects_network_device_from_different_location(
        self,
    ):
        another_location = HotspotLocation.objects.create(
            name="Another Hotspot",
            address="Another Address",
        )

        network_device, _ = create_network_device(
            identifier="hs-session-02",
            name="NEXAVO-HOTSPOT-02",
            location=another_location,
        )

        with self.assertRaises(SessionStartError):
            start_session(
                voucher=self.voucher,
                location=self.location,
                mac_address="AA:BB:CC:DD:EE:FF",
                network_device=network_device,
            )

        self.assertEqual(
            HotspotSession.objects.count(),
            0,
        )

    def test_session_cannot_be_reused_by_a_different_network_device(
        self,
    ):
        first_device, _ = create_network_device(
            identifier="hs-session-03",
            name="NEXAVO-HOTSPOT-03",
            location=self.location,
        )

        second_device, _ = create_network_device(
            identifier="hs-session-04",
            name="NEXAVO-HOTSPOT-04",
            location=self.location,
        )

        existing_session = start_session(
            voucher=self.voucher,
            location=self.location,
            mac_address="AA:BB:CC:DD:EE:FF",
            network_device=first_device,
        )

        with self.assertRaises(SessionStartError):
            start_session(
                voucher=self.voucher,
                location=self.location,
                mac_address="AA:BB:CC:DD:EE:FF",
                network_device=second_device,
            )

        existing_session.refresh_from_db()

        self.assertEqual(
            existing_session.network_device,
            first_device,
        )

        self.assertEqual(
            HotspotSession.objects.filter(
                voucher=self.voucher,
                ended_at__isnull=True,
            ).count(),
            1,
        )


    def test_start_session_with_wrong_mac_is_rejected(self):
        with self.assertRaises(SessionStartError):
            start_session(
                voucher=self.voucher,
                location=self.location,
                mac_address="11:22:33:44:55:66",
            )

        self.assertEqual(
            HotspotSession.objects.count(),
            0,
        )

    def test_start_session_at_inactive_location_is_rejected(self):
        self.location.active = False
        self.location.save(update_fields=["active"])

        with self.assertRaises(SessionStartError):
            start_session(
                voucher=self.voucher,
                location=self.location,
                mac_address="AA:BB:CC:DD:EE:FF",
            )

        self.assertEqual(
            HotspotSession.objects.count(),
            0,
        )

    def test_record_session_usage(self):
        session = start_session(
            voucher=self.voucher,
            location=self.location,
            mac_address="AA:BB:CC:DD:EE:FF",
        )

        updated = record_session_usage(
            session,
            bytes_in=5000,
            bytes_out=12000,
        )

        self.assertEqual(
            updated.bytes_in,
            5000,
        )
        self.assertEqual(
            updated.bytes_out,
            12000,
        )

    def test_negative_usage_is_rejected(self):
        session = start_session(
            voucher=self.voucher,
            location=self.location,
            mac_address="AA:BB:CC:DD:EE:FF",
        )

        with self.assertRaises(SessionUpdateError):
            record_session_usage(
                session,
                bytes_in=-1,
                bytes_out=100,
            )

    def test_end_session(self):
        session = start_session(
            voucher=self.voucher,
            location=self.location,
            mac_address="AA:BB:CC:DD:EE:FF",
        )

        ended = end_session(
            session,
            bytes_in=8000,
            bytes_out=16000,
        )

        self.assertIsNotNone(
            ended.ended_at,
        )
        self.assertEqual(
            ended.bytes_in,
            8000,
        )
        self.assertEqual(
            ended.bytes_out,
            16000,
        )

    def test_usage_after_session_has_ended_is_rejected(self):
        session = start_session(
            voucher=self.voucher,
            location=self.location,
            mac_address="AA:BB:CC:DD:EE:FF",
        )

        end_session(
            session,
            bytes_in=1000,
            bytes_out=2000,
        )

        with self.assertRaises(SessionUpdateError):
            record_session_usage(
                session,
                bytes_in=5000,
                bytes_out=6000,
            )

    def test_session_cannot_be_ended_twice(self):
        session = start_session(
            voucher=self.voucher,
            location=self.location,
            mac_address="AA:BB:CC:DD:EE:FF",
        )

        end_session(session)

        with self.assertRaises(SessionUpdateError):
            end_session(session)

    def test_expired_voucher_is_marked_expired_when_session_start_is_attempted(self):
        voucher = self.voucher

        voucher.expires_at = timezone.now() - timedelta(minutes=1)
        voucher.save(
            update_fields=[
                "expires_at",
                "updated_at",
            ]
        )

        with self.assertRaises(SessionStartError):
            start_session(
                voucher=voucher,
                location=self.location,
                mac_address="AA:BB:CC:DD:EE:FF",
            )

        voucher.refresh_from_db()

        self.assertEqual(
            voucher.status,
            "expired",
        )

        self.assertEqual(
            HotspotSession.objects.count(),
            0,
        )

    def test_generated_voucher_cannot_start_session(self):
        voucher = generate_voucher(self.plan)

        with self.assertRaises(SessionStartError):
            start_session(
                voucher=voucher,
                location=self.location,
                mac_address="AA:BB:CC:DD:EE:FF",
            )

        self.assertEqual(HotspotSession.objects.count(), 0)

    def test_disabled_voucher_cannot_start_session(self):
        self.voucher.status = "disabled"
        self.voucher.save(update_fields=["status", "updated_at"])

        with self.assertRaises(SessionStartError):
            start_session(
                voucher=self.voucher,
                location=self.location,
                mac_address="AA:BB:CC:DD:EE:FF",
            )

        self.assertEqual(HotspotSession.objects.count(), 0)

    def test_invalid_mac_cannot_start_session(self):
        with self.assertRaises(SessionStartError):
            start_session(
                voucher=self.voucher,
                location=self.location,
                mac_address="INVALID-MAC",
            )

        self.assertEqual(HotspotSession.objects.count(), 0)

    def test_negative_final_usage_is_rejected(self):
        session = start_session(
            voucher=self.voucher,
            location=self.location,
            mac_address="AA:BB:CC:DD:EE:FF",
        )

        with self.assertRaises(SessionUpdateError):
            end_session(
                session,
                bytes_in=-1,
                bytes_out=1000,
            )

        session.refresh_from_db()

        self.assertIsNone(session.ended_at)
        self.assertEqual(session.bytes_in, 0)
        self.assertEqual(session.bytes_out, 0)


    def test_start_session_reuses_existing_active_session(self):
        existing = start_session(
            voucher=self.voucher,
            location=self.location,
            mac_address="AA:BB:CC:DD:EE:FF",
            ip_address="10.20.30.40",
            username="NXV-HS-TEST",
        )

        reused = start_session(
            voucher=self.voucher,
            location=self.location,
            mac_address="AA:BB:CC:DD:EE:FF",
            ip_address="10.20.30.40",
            username="NXV-HS-TEST",
        )

        self.assertEqual(reused.pk, existing.pk)
        self.assertEqual(
            HotspotSession.objects.filter(
                voucher=self.voucher,
                ended_at__isnull=True,
            ).count(),
            1,
        )

    def test_stale_session_is_closed_before_new_session_starts(self):
        old_session = start_session(
            voucher=self.voucher,
            location=self.location,
            mac_address="AA:BB:CC:DD:EE:FF",
        )

        old_session.last_seen = timezone.now() - timedelta(minutes=10)
        old_session.bytes_in = 50000
        old_session.bytes_out = 100000
        old_session.save(
            update_fields=["last_seen", "bytes_in", "bytes_out"]
        )

        new_session = start_session(
            voucher=self.voucher,
            location=self.location,
            mac_address="AA:BB:CC:DD:EE:FF",
        )

        old_session.refresh_from_db()

        self.assertIsNotNone(old_session.ended_at)
        self.assertNotEqual(new_session.pk, old_session.pk)
        self.assertEqual(old_session.bytes_in, 50000)
        self.assertEqual(old_session.bytes_out, 100000)

        self.assertEqual(
            HotspotSession.objects.filter(
                voucher=self.voucher,
                ended_at__isnull=True,
            ).count(),
            1,
        )

    def test_database_rejects_second_active_session_for_voucher(self):
        start_session(
            voucher=self.voucher,
            location=self.location,
            mac_address="AA:BB:CC:DD:EE:FF",
        )

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                HotspotSession.objects.create(
                    voucher=self.voucher,
                    location=self.location,
                    mac_address="AA:BB:CC:DD:EE:FF",
                    started_at=timezone.now(),
                )


    def test_activated_voucher_can_start_session_when_plan_is_inactive(self):
        self.plan.active = False
        self.plan.save(update_fields=["active"])

        session = start_session(
            voucher=self.voucher,
            location=self.location,
            mac_address="AA:BB:CC:DD:EE:FF",
        )

        self.assertIsNotNone(session.pk)
        self.assertIsNone(session.ended_at)


    def test_new_session_initializes_last_seen(self):
        session = start_session(
            voucher=self.voucher,
            location=self.location,
            mac_address="AA:BB:CC:DD:EE:FF",
        )

        self.assertIsNotNone(session.last_seen)
        self.assertEqual(session.last_seen, session.started_at)

    def test_reusing_session_updates_last_seen(self):
        existing = start_session(
            voucher=self.voucher,
            location=self.location,
            mac_address="AA:BB:CC:DD:EE:FF",
        )

        previous_seen = timezone.now() - timedelta(minutes=2)

        HotspotSession.objects.filter(pk=existing.pk).update(
            last_seen=previous_seen
        )

        reused = start_session(
            voucher=self.voucher,
            location=self.location,
            mac_address="AA:BB:CC:DD:EE:FF",
        )

        self.assertEqual(reused.pk, existing.pk)
        self.assertGreater(reused.last_seen, previous_seen)

    def test_record_session_usage_updates_last_seen(self):
        session = start_session(
            voucher=self.voucher,
            location=self.location,
            mac_address="AA:BB:CC:DD:EE:FF",
        )

        previous_seen = timezone.now() - timedelta(minutes=2)

        HotspotSession.objects.filter(pk=session.pk).update(
            last_seen=previous_seen
        )

        updated = record_session_usage(
            session,
            bytes_in=5000,
            bytes_out=12000,
        )

        self.assertGreater(updated.last_seen, previous_seen)

    def test_recent_legacy_session_without_last_seen_is_reused(self):
        session = start_session(
            voucher=self.voucher,
            location=self.location,
            mac_address="AA:BB:CC:DD:EE:FF",
        )

        HotspotSession.objects.filter(pk=session.pk).update(
            last_seen=None,
            started_at=timezone.now() - timedelta(minutes=2),
        )

        reused = start_session(
            voucher=self.voucher,
            location=self.location,
            mac_address="AA:BB:CC:DD:EE:FF",
        )

        self.assertEqual(reused.pk, session.pk)
        self.assertIsNotNone(reused.last_seen)

    @override_settings(HOTSPOT_SESSION_STALE_TIMEOUT=120)
    def test_session_staleness_uses_configured_timeout(self):
        session = start_session(
            voucher=self.voucher,
            location=self.location,
            mac_address="AA:BB:CC:DD:EE:FF",
        )

        HotspotSession.objects.filter(pk=session.pk).update(
            last_seen=timezone.now() - timedelta(seconds=180)
        )

        new_session = start_session(
            voucher=self.voucher,
            location=self.location,
            mac_address="AA:BB:CC:DD:EE:FF",
        )

        session.refresh_from_db()

        self.assertIsNotNone(session.ended_at)
        self.assertNotEqual(session.pk, new_session.pk)

    def test_legacy_session_uses_started_at_for_staleness(self):
        session = start_session(
            voucher=self.voucher,
            location=self.location,
            mac_address="AA:BB:CC:DD:EE:FF",
        )

        HotspotSession.objects.filter(pk=session.pk).update(
            last_seen=None,
            started_at=timezone.now() - timedelta(minutes=10),
        )

        new_session = start_session(
            voucher=self.voucher,
            location=self.location,
            mac_address="AA:BB:CC:DD:EE:FF",
        )

        session.refresh_from_db()

        self.assertIsNotNone(session.ended_at)
        self.assertNotEqual(session.pk, new_session.pk)


class HotspotPlansViewTests(TestCase):

    def setUp(self):
        self.active_plan = HotspotPlan.objects.create(
            name="2 Hours",
            price=10,
            duration_minutes=120,
            download_speed_kbps=5000,
            upload_speed_kbps=2000,
            simultaneous_devices=1,
            active=True,
        )

        self.inactive_plan = HotspotPlan.objects.create(
            name="Inactive Plan",
            price=999,
            duration_minutes=60,
            download_speed_kbps=1000,
            upload_speed_kbps=500,
            simultaneous_devices=1,
            active=False,
        )

    def test_plans_page_loads(self):
        response = self.client.get(
            reverse("hotspot:plans")
        )

        self.assertEqual(
            response.status_code,
            200,
        )

    def test_only_active_plans_are_displayed(self):
        response = self.client.get(
            reverse("hotspot:plans")
        )

        self.assertContains(
            response,
            "2 Hours",
        )

        self.assertNotContains(
            response,
            "Inactive Plan",
        )

    def test_plan_information_is_displayed(self):
        response = self.client.get(
            reverse("hotspot:plans")
        )

        self.assertContains(
            response,
            "KES",
        )

        self.assertContains(
            response,
            "10",
        )

        self.assertContains(
            response,
            "2 hours",
        )

        self.assertContains(
            response,
            "5000",
        )

        self.assertContains(
            response,
            "Kbps download",
        )

        self.assertContains(
            response,
            "2000",
        )

        self.assertContains(
            response,
            "Kbps upload",
        )

    def test_empty_plans_state(self):
        HotspotPlan.objects.all().delete()

        response = self.client.get(
            reverse("hotspot:plans")
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        self.assertContains(
            response,
            "Hotspot plans unavailable",
        )

class HotspotPurchaseViewTests(TestCase):

    def setUp(self):
        self.plan = HotspotPlan.objects.create(
            name="2 Hours",
            price=10,
            duration_minutes=120,
            download_speed_kbps=5000,
            upload_speed_kbps=2000,
            simultaneous_devices=1,
            active=True,
        )

    def test_purchase_page_loads_for_active_plan(self):
        response = self.client.get(
            reverse(
                "hotspot:purchase",
                kwargs={"plan_id": self.plan.id},
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "2 Hours")
        self.assertContains(response, "KES")
        self.assertContains(response, "10")
        self.assertContains(response, "2 hours")
        self.assertContains(response, "10")

    def test_inactive_plan_cannot_be_purchased(self):
        self.plan.active = False
        self.plan.save()

        response = self.client.get(
            reverse(
                "hotspot:purchase",
                kwargs={"plan_id": self.plan.id},
            )
        )

        self.assertEqual(response.status_code, 404)

    def test_invalid_phone_does_not_create_purchase(self):
        response = self.client.post(
            reverse(
                "hotspot:purchase",
                kwargs={"plan_id": self.plan.id},
            ),
            {
                "phone_number": "invalid",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            "Enter a valid Kenyan phone number.",
        )
        self.assertEqual(
            HotspotPurchase.objects.count(),
            0,
        )

    @patch("hotspot.views.MpesaService.initiate_stk_push")

    def test_valid_phone_creates_pending_purchase(
        self,
        mock_stk_push,
    ):
        mock_stk_push.return_value = {
            "success": True,
            "stk_request": object(),
        }

        response = self.client.post(
            reverse(
                "hotspot:purchase",
                kwargs={"plan_id": self.plan.id},
            ),
            {
                "phone_number": "0712345678",
            },
        )

        self.assertEqual(response.status_code, 200)

        purchase = HotspotPurchase.objects.get()

        self.assertEqual(
            purchase.plan,
            self.plan,
        )
        self.assertEqual(
            purchase.amount,
            self.plan.price,
        )
        self.assertEqual(
            purchase.payment_method,
            "mpesa",
        )
        self.assertEqual(
            purchase.status,
            "pending",
        )
        self.assertEqual(
            purchase.phone_number,
            "254712345678",
        )
        self.assertTrue(
            purchase.payment_reference.startswith("HS-")
        )

        self.assertContains(
            response,
            purchase.payment_reference,
        )

    def test_purchase_uses_selected_plan_price(self):
        response = self.client.post(
            reverse(
                "hotspot:purchase",
                kwargs={"plan_id": self.plan.id},
            ),
            {
                "phone_number": "0712345678",
            },
        )

        self.assertEqual(response.status_code, 200)

        purchase = HotspotPurchase.objects.get()

        self.assertEqual(
            purchase.amount,
            10,
        )

    @patch("hotspot.views.MpesaService.initiate_stk_push")

    def test_valid_purchase_initiates_stk_push(
        self,
        mock_stk_push,
    ):
        stk_request = object()

        mock_stk_push.return_value = {
            "success": True,
            "stk_request": stk_request,
        }

        response = self.client.post(
            reverse(
                "hotspot:purchase",
                kwargs={"plan_id": self.plan.id},
            ),
            {
                "phone_number": "0712345678",
            },
        )

        self.assertEqual(response.status_code, 200)

        purchase = HotspotPurchase.objects.get(
            phone_number="254712345678"
        )

        mock_stk_push.assert_called_once_with(
            amount=purchase.amount,
            phone_number=purchase.phone_number,
            account_reference=purchase.payment_reference,
            transaction_description="Nexavo Hotspot",
        )

        self.assertContains(
            response,
            "Complete Your Payment",
        )
        self.assertContains(
            response,
            "5678",
        )
        self.assertNotContains(
            response,
            "254712345678",
        )

    def test_payment_waiting_page_contains_status_endpoint(self):
        with patch("hotspot.views.MpesaService.initiate_stk_push") as mock_stk_push:
            mock_stk_push.return_value = {
                "success": True,
                "stk_request": object(),
            }

            response = self.client.post(
                reverse(
                    "hotspot:purchase",
                    kwargs={"plan_id": self.plan.id},
                ),
                {
                    "phone_number": "0712345678",
                },
            )

        purchase = HotspotPurchase.objects.get(
            phone_number="254712345678",
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            "paymentStatusUrl",
        )
        self.assertContains(
            response,
            purchase.payment_reference,
        )


    def test_payment_waiting_page_contains_polling_logic(self):
        with patch("hotspot.views.MpesaService.initiate_stk_push") as mock_stk_push:
            mock_stk_push.return_value = {
                "success": True,
                "stk_request": object(),
            }

            response = self.client.post(
                reverse(
                    "hotspot:purchase",
                    kwargs={"plan_id": self.plan.id},
                ),
                {
                    "phone_number": "0712345678",
                },
            )

        self.assertContains(response, "checkPaymentStatus")
        self.assertContains(response, "setTimeout")
        self.assertContains(response, "showPaymentComplete")
        self.assertContains(response, "showPaymentFailed")
        self.assertContains(response, "showPaymentCancelled")

class HotspotPaymentStatusViewTests(TestCase):

    def setUp(self):
        self.plan = HotspotPlan.objects.create(
            name="2 Hours",
            price=10,
            duration_minutes=120,
            download_speed_kbps=5000,
            upload_speed_kbps=2000,
            simultaneous_devices=1,
            active=True,
        )

        self.purchase = create_hotspot_purchase(
            plan=self.plan,
            payment_method="mpesa",
            phone_number="254712345678",
        )

    def test_pending_purchase_returns_pending_status(self):
        response = self.client.get(
            reverse(
                "hotspot:payment_status",
                kwargs={
                    "reference": self.purchase.payment_reference,
                },
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "status": "pending",
            },
        )

    def test_paid_purchase_returns_paid_status(self):
        confirm_hotspot_purchase(
            purchase=self.purchase,
            transaction_reference="QSTATUS001",
        )

        response = self.client.get(
            reverse(
                "hotspot:payment_status",
                kwargs={
                    "reference": self.purchase.payment_reference,
                },
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "status": "paid",
            },
        )

    def test_unknown_reference_returns_404(self):
        response = self.client.get(
            reverse(
                "hotspot:payment_status",
                kwargs={
                    "reference": "HS-UNKNOWN1",
                },
            )
        )

        self.assertEqual(response.status_code, 404)

    def test_failed_purchase_returns_failed_status(self):
        self.purchase.status = "failed"
        self.purchase.save(update_fields=["status"])

        response = self.client.get(
            reverse(
                "hotspot:payment_status",
                kwargs={
                    "reference": self.purchase.payment_reference,
                },
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["status"],
            "failed",
        )

    def test_cancelled_purchase_returns_cancelled_status(self):
        self.purchase.status = "cancelled"
        self.purchase.save(update_fields=["status"])

        response = self.client.get(
            reverse(
                "hotspot:payment_status",
                kwargs={
                    "reference": self.purchase.payment_reference,
                },
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["status"],
            "cancelled",
        )


class HotspotVoucherViewTests(TestCase):

    def setUp(self):
        self.plan = HotspotPlan.objects.create(
            name="5 Hours",
            price=20,
            duration_minutes=300,
            download_speed_kbps=5000,
            upload_speed_kbps=2000,
            simultaneous_devices=1,
            active=True,
        )

        self.purchase = create_hotspot_purchase(
            plan=self.plan,
            payment_method="mpesa",
            phone_number="254712345678",
        )

    def test_paid_purchase_displays_voucher(self):
        confirmed_purchase = confirm_hotspot_purchase(
            purchase=self.purchase,
            transaction_reference="QVOUCHER001",
        )

        response = self.client.get(
            reverse(
                "hotspot:voucher",
                kwargs={
                    "reference": confirmed_purchase.payment_reference,
                },
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            confirmed_purchase.voucher.code,
        )
        self.assertContains(
            response,
            confirmed_purchase.plan.name,
        )
        self.assertContains(
            response,
            "KES 20",
        )

    def test_pending_purchase_does_not_display_voucher(self):
        response = self.client.get(
            reverse(
                "hotspot:voucher",
                kwargs={
                    "reference": self.purchase.payment_reference,
                },
            )
        )

        self.assertEqual(response.status_code, 404)
        self.assertContains(
            response,
            "Voucher Not Available",
            status_code=404,
        )

    def test_paid_purchase_without_voucher_does_not_display_voucher(self):
        self.purchase.status = "paid"
        self.purchase.save(update_fields=["status"])

        response = self.client.get(
            reverse(
                "hotspot:voucher",
                kwargs={
                    "reference": self.purchase.payment_reference,
                },
            )
        )

        self.assertEqual(response.status_code, 404)
        self.assertContains(
            response,
            "Voucher Not Available",
            status_code=404,
        )

    def test_unknown_reference_returns_404(self):
        response = self.client.get(
            reverse(
                "hotspot:voucher",
                kwargs={
                    "reference": "HS-UNKNOWN1",
                },
            )
        )

        self.assertEqual(response.status_code, 404)

    def test_voucher_page_contains_copy_button(self):
        confirm_hotspot_purchase(
            purchase=self.purchase,
            transaction_reference="QVOUCHER002",
        )

        response = self.client.get(
            reverse(
                "hotspot:voucher",
                kwargs={
                    "reference": self.purchase.payment_reference,
                },
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            "copy-voucher-button",
        )
        self.assertContains(
            response,
            "navigator.clipboard",
        )


class HotspotNotificationLogTests(TestCase):

    def setUp(self):
        self.plan = HotspotPlan.objects.create(
            name="Test 2 Hours",
            price=10,
            duration_minutes=120,
            download_speed_kbps=5000,
            upload_speed_kbps=2000,
            simultaneous_devices=1,
        )

        self.purchase = HotspotPurchase.objects.create(
            plan=self.plan,
            phone_number="254712345678",
            amount=10,
            payment_method="mpesa",
            status="paid",
        )

    def test_notification_log_can_be_created(self):
        log = HotspotNotificationLog.objects.create(
            purchase=self.purchase,
            notification_type="voucher_sms",
            message="Your voucher is NXV-HS-TEST-1234.",
            phone_number=self.purchase.phone_number,
            delivery_status="sent",
            gateway_message_id="AT-12345",
            gateway_response="Success",
        )

        self.assertEqual(
            log.purchase,
            self.purchase,
        )

        self.assertEqual(
            log.notification_type,
            "voucher_sms",
        )

        self.assertEqual(
            log.delivery_status,
            "sent",
        )

        self.assertEqual(
            log.phone_number,
            "254712345678",
        )

    def test_notification_log_can_record_failed_delivery(self):
        log = HotspotNotificationLog.objects.create(
            purchase=self.purchase,
            notification_type="voucher_sms",
            message="Your voucher is NXV-HS-TEST-1234.",
            phone_number=self.purchase.phone_number,
            delivery_status="failed",
            gateway_response="UserInBlacklist",
        )

        self.assertEqual(
            log.delivery_status,
            "failed",
        )

        self.assertEqual(
            log.gateway_response,
            "UserInBlacklist",
        )

    def test_notification_log_is_unique_per_purchase_and_type(self):
        HotspotNotificationLog.objects.create(
            purchase=self.purchase,
            notification_type="voucher_sms",
            message="Voucher message",
            phone_number=self.purchase.phone_number,
            delivery_status="sent",
        )

        with self.assertRaises(IntegrityError):
            HotspotNotificationLog.objects.create(
                purchase=self.purchase,
                notification_type="voucher_sms",
                message="Duplicate voucher message",
                phone_number=self.purchase.phone_number,
                delivery_status="sent",
            )

    def test_purchase_can_have_notification_logs(self):
        HotspotNotificationLog.objects.create(
            purchase=self.purchase,
            notification_type="voucher_sms",
            message="Voucher message",
            phone_number=self.purchase.phone_number,
            delivery_status="sent",
        )

        self.assertEqual(
            self.purchase.notification_logs.count(),
            1,
        )

class HotspotNotificationServiceTests(TestCase):

    def setUp(self):
        self.plan = HotspotPlan.objects.create(
            name="5 Hours",
            price=20,
            duration_minutes=300,
            download_speed_kbps=5000,
            upload_speed_kbps=2000,
            active=True,
        )

        self.purchase = HotspotPurchase.objects.create(
            plan=self.plan,
            amount=self.plan.price,
            payment_method="mpesa",
            phone_number="254712345678",
            status="pending",
        )

    def _confirm_purchase(self):
        return confirm_hotspot_purchase(
            purchase=self.purchase,
            transaction_reference="QWE123456",
        )

    @patch(
        "hotspot.services.hotspot_notification_service.send_sms"
    )

    def test_paid_purchase_sends_sms(self, mock_send_sms):
        purchase = self._confirm_purchase()

        mock_send_sms.return_value = {
            "success": True,
            "status": "Success",
            "message_id": "AT123456",
            "response": {
                "SMSMessageData": {
                    "Recipients": [
                        {
                            "status": "Success",
                            "messageId": "AT123456",
                        }
                    ]
                }
            },
        }

        result = send_hotspot_voucher_sms(purchase)

        self.assertTrue(result["success"])
        self.assertTrue(result["sent"])
        self.assertFalse(result["skipped"])

        mock_send_sms.assert_called_once()

        call_kwargs = mock_send_sms.call_args.kwargs

        self.assertEqual(
            call_kwargs["phone_number"],
            "254712345678",
        )

        self.assertEqual(
            call_kwargs["sender_id"],
            "NEXAVO",
        )

        self.assertIn(
            purchase.voucher.code,
            call_kwargs["message"],
        )

    @patch(
        "hotspot.services.hotspot_notification_service.send_sms"
    )

    def test_sms_success_creates_notification_log(
        self,
        mock_send_sms,
    ):
        purchase = self._confirm_purchase()

        mock_send_sms.return_value = {
            "success": True,
            "status": "Success",
            "message_id": "AT123456",
            "response": {"status": "success"},
        }

        result = send_hotspot_voucher_sms(purchase)

        self.assertTrue(result["success"])

        notification_log = HotspotNotificationLog.objects.get(
            purchase=purchase,
            notification_type="voucher_sms",
        )

        self.assertEqual(
            notification_log.delivery_status,
            "sent",
        )

        self.assertEqual(
            notification_log.phone_number,
            purchase.phone_number,
        )

        self.assertEqual(
            notification_log.gateway_message_id,
            "AT123456",
        )

        self.assertIsNotNone(
            notification_log.sent_at
        )

        self.assertIn(
            purchase.voucher.code,
            notification_log.message,
        )

    @patch(
        "hotspot.services.hotspot_notification_service.send_sms"
    )

    def test_sms_failure_creates_failed_log(
        self,
        mock_send_sms,
    ):
        purchase = self._confirm_purchase()

        mock_send_sms.return_value = {
            "success": False,
            "status": "FAILED",
            "message_id": None,
            "error": "UserInBlacklist",
        }

        result = send_hotspot_voucher_sms(purchase)

        self.assertFalse(result["success"])
        self.assertFalse(result["sent"])
        self.assertFalse(result["skipped"])

        notification_log = HotspotNotificationLog.objects.get(
            purchase=purchase,
            notification_type="voucher_sms",
        )

        self.assertEqual(
            notification_log.delivery_status,
            "failed",
        )

        self.assertIsNone(
            notification_log.sent_at
        )

        self.assertIn(
            "UserInBlacklist",
            notification_log.gateway_response,
        )

    @patch(
        "hotspot.services.hotspot_notification_service.send_sms"
    )

    def test_failed_notification_can_be_retried(
        self,
        mock_send_sms,
    ):
        purchase = self._confirm_purchase()

        mock_send_sms.return_value = {
            "success": False,
            "status": "FAILED",
            "message_id": None,
            "error": "Temporary gateway failure",
        }

        first_result = send_hotspot_voucher_sms(
            purchase
        )

        self.assertFalse(first_result["success"])

        notification_log = HotspotNotificationLog.objects.get(
            purchase=purchase,
            notification_type="voucher_sms",
        )

        self.assertEqual(
            notification_log.delivery_status,
            "failed",
        )

        mock_send_sms.reset_mock()

        mock_send_sms.return_value = {
            "success": True,
            "status": "Success",
            "message_id": "AT789012",
            "response": {"status": "success"},
        }

        second_result = send_hotspot_voucher_sms(
            purchase
        )

        self.assertTrue(second_result["success"])
        self.assertTrue(second_result["sent"])
        self.assertFalse(second_result["skipped"])

        mock_send_sms.assert_called_once()

        notification_log.refresh_from_db()

        self.assertEqual(
            notification_log.delivery_status,
            "sent",
        )

        self.assertEqual(
            notification_log.gateway_message_id,
            "AT789012",
        )

        self.assertIsNotNone(
            notification_log.sent_at
        )

        self.assertEqual(
            HotspotNotificationLog.objects.filter(
                purchase=purchase,
                notification_type="voucher_sms",
            ).count(),
            1,
        )

    @patch(
        "hotspot.services.hotspot_notification_service.send_sms"
    )

    def test_successful_notification_is_idempotent(
        self,
        mock_send_sms,
    ):
        purchase = self._confirm_purchase()

        mock_send_sms.return_value = {
            "success": True,
            "status": "Success",
            "message_id": "AT123456",
            "response": {"status": "success"},
        }

        first_result = send_hotspot_voucher_sms(
            purchase
        )

        self.assertTrue(first_result["success"])
        self.assertTrue(first_result["sent"])

        mock_send_sms.reset_mock()

        second_result = send_hotspot_voucher_sms(
            purchase
        )

        self.assertTrue(second_result["success"])
        self.assertFalse(second_result["sent"])
        self.assertTrue(second_result["skipped"])

        mock_send_sms.assert_not_called()

        self.assertEqual(
            HotspotNotificationLog.objects.filter(
                purchase=purchase,
                notification_type="voucher_sms",
            ).count(),
            1,
        )

    def test_unpaid_purchase_rejected(self):
        with self.assertRaises(
            HotspotNotificationValidationError
        ):
            send_hotspot_voucher_sms(self.purchase)

        self.assertEqual(
            HotspotNotificationLog.objects.count(),
            0,
        )

    def test_purchase_without_voucher_rejected(self):
        self.purchase.status = "paid"
        self.purchase.voucher = None
        self.purchase.save(
            update_fields=[
                "status",
                "voucher",
            ]
        )

        with self.assertRaises(
            HotspotNotificationValidationError
        ):
            send_hotspot_voucher_sms(self.purchase)

        self.assertEqual(
            HotspotNotificationLog.objects.count(),
            0,
        )

    def test_purchase_without_phone_rejected(self):
        purchase = self._confirm_purchase()

        purchase.phone_number = None
        purchase.save(
            update_fields=["phone_number"]
        )

        with self.assertRaises(
            HotspotNotificationValidationError
        ):
            send_hotspot_voucher_sms(purchase)

        self.assertEqual(
            HotspotNotificationLog.objects.count(),
            0,
        )

class HotspotVoucherRedeemViewTests(TestCase):

    def setUp(self):
        self.plan = HotspotPlan.objects.create(
            name="Redeem Test Plan",
            price=20,
            duration_minutes=300,
            download_speed_kbps=5000,
            upload_speed_kbps=2000,
            simultaneous_devices=1,
        )

        self.voucher = generate_voucher(self.plan)

    def test_redeem_page_loads(self):
        response = self.client.get(
            reverse("hotspot:redeem")
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            "Use Your Voucher",
        )

    def test_valid_generated_voucher_is_accepted(self):
        response = self.client.post(
            reverse("hotspot:redeem"),
            {
                "voucher_code": self.voucher.code.lower(),
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            "Voucher Found",
        )

        self.voucher.refresh_from_db()

        self.assertEqual(
            self.voucher.status,
            "generated",
        )

        self.assertIsNone(
            self.voucher.bound_mac,
        )

    def test_unknown_voucher_is_rejected(self):
        response = self.client.post(
            reverse("hotspot:redeem"),
            {
                "voucher_code": "NXV-HS-NOTFOUND",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            "We could not find a voucher with that code.",
        )

    def test_expired_voucher_is_rejected(self):
        self.voucher.status = "expired"
        self.voucher.activated_at = timezone.now() - timedelta(hours=3)
        self.voucher.expires_at = timezone.now() - timedelta(hours=1)
        self.voucher.bound_mac = "AA:BB:CC:DD:EE:FF"
        self.voucher.save(
            update_fields=[
                "status",
                "activated_at",
                "expires_at",
                "bound_mac",
            ]
        )

        response = self.client.post(
            reverse("hotspot:redeem"),
            {
                "voucher_code": self.voucher.code,
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            "This voucher has expired.",
        )

    def test_redeem_does_not_activate_voucher(self):
        response = self.client.post(
            reverse("hotspot:redeem"),
            {
                "voucher_code": self.voucher.code,
            },
        )

        self.assertEqual(response.status_code, 200)

        self.voucher.refresh_from_db()

        self.assertEqual(
            self.voucher.status,
            "generated",
        )
        self.assertIsNone(
            self.voucher.activated_at,
        )
        self.assertIsNone(
            self.voucher.expires_at,
        )
        self.assertIsNone(
            self.voucher.bound_mac,
        )

class HotspotDeviceHandoffTests(TestCase):

    def setUp(self):
        self.plan = HotspotPlan.objects.create(
            name="Test 2 Hours",
            price=10,
            duration_minutes=120,
            download_speed_kbps=5000,
            upload_speed_kbps=2000,
            simultaneous_devices=1,
        )

        purchase = create_hotspot_purchase(
            plan=self.plan,
            payment_method="mpesa",
            phone_number="+254712345678",
        )

        self.purchase = confirm_hotspot_purchase(
            purchase,
            "TEST-MPESA-HANDOFF",
        )

    def test_paid_purchase_can_create_handoff_token(self):
        from hotspot.services.device_handoff_service import (
            create_device_handoff_token,
        )

        token = create_device_handoff_token(
            self.purchase
        )

        self.assertTrue(token)

    def test_handoff_view_loads_for_valid_token(self):
        from hotspot.services.device_handoff_service import (
            create_device_handoff_token,
        )

        token = create_device_handoff_token(
            self.purchase
        )

        response = self.client.get(
            reverse(
                "hotspot:device_handoff",
                kwargs={"token": token},
            )
        )

        self.assertEqual(response.status_code, 200)

        self.assertContains(
            response,
            "Connect This Device",
        )

    def test_handoff_does_not_activate_voucher(self):
        from hotspot.services.device_handoff_service import (
            create_device_handoff_token,
        )

        token = create_device_handoff_token(
            self.purchase
        )

        self.client.get(
            reverse(
                "hotspot:device_handoff",
                kwargs={"token": token},
            )
        )

        self.purchase.voucher.refresh_from_db()

        self.assertEqual(
            self.purchase.voucher.status,
            "generated",
        )

        self.assertIsNone(
            self.purchase.voucher.bound_mac,
        )

    def test_invalid_handoff_token_is_rejected(self):
        response = self.client.get(
            reverse(
                "hotspot:device_handoff",
                kwargs={"token": "invalid-token"},
            )
        )

        self.assertEqual(
            response.status_code,
            400,
        )

        self.assertContains(
            response,
            "invalid",
            status_code=400,
        )

    def test_handoff_token_does_not_expose_voucher_code(self):
        from hotspot.services.device_handoff_service import (
            create_device_handoff_token,
        )

        token = create_device_handoff_token(
            self.purchase
        )

        self.assertNotIn(
            self.purchase.voucher.code,
            token,
        )


    def test_create_device_handoff_creates_pending_record(self):
        from hotspot.services.device_handoff_service import (
            create_device_handoff,
        )

        handoff = create_device_handoff(
            self.purchase
        )

        self.assertIsInstance(
            handoff,
            HotspotDeviceHandoff,
        )

        self.assertEqual(
            handoff.purchase,
            self.purchase,
        )

        self.assertEqual(
            handoff.status,
            HotspotDeviceHandoff.STATUS_PENDING,
        )

        self.assertIsNone(
            handoff.network_device,
        )

        self.assertIsNone(
            handoff.consumed_at,
        )

    def test_create_device_handoff_token_creates_persistent_handoff(
        self,
    ):
        from hotspot.services.device_handoff_service import (
            create_device_handoff_token,
        )

        token = create_device_handoff_token(
            self.purchase
        )

        self.assertTrue(token)

        self.assertEqual(
            HotspotDeviceHandoff.objects.count(),
            1,
        )

        handoff = HotspotDeviceHandoff.objects.get(
            purchase=self.purchase
        )

        self.assertEqual(
            handoff.status,
            HotspotDeviceHandoff.STATUS_PENDING,
        )

    def test_handoff_token_contains_handoff_id(self):
        from hotspot.services.device_handoff_service import (
            create_device_handoff_token,
            verify_device_handoff_token,
        )

        token = create_device_handoff_token(
            self.purchase
        )

        payload = verify_device_handoff_token(
            token
        )

        handoff = HotspotDeviceHandoff.objects.get(
            purchase=self.purchase
        )

        self.assertEqual(
            payload["handoff_id"],
            str(handoff.handoff_id),
        )

        self.assertEqual(
            payload["purchase_id"],
            self.purchase.pk,
        )

        self.assertEqual(
            payload["action"],
            "use_on_device",
        )

    def test_handoff_can_be_associated_with_network_device(self):
        from hotspot.services.device_handoff_service import (
            create_device_handoff,
        )
        from hotspot.services.network_device_service import (
            create_network_device,
        )

        location = HotspotLocation.objects.create(
            name="Nexavo CBD Hotspot",
            description="Test Hotspot location",
            address="CBD",
        )

        network_device, credential = create_network_device(
            identifier="hs01",
            name="NEXAVO-HOTSPOT-01",
            location=location,
        )

        handoff = create_device_handoff(
            self.purchase
        )

        handoff.network_device = network_device
        handoff.mac_address = "AA:BB:CC:DD:EE:FF"
        handoff.ip_address = "10.50.255.100"
        handoff.hotspot_server = "nexavo-hotspot-1"
        handoff.interface_name = "bridge-hotspot"
        handoff.vlan_id = "50"

        handoff.save()

        handoff.refresh_from_db()

        self.assertEqual(
            handoff.network_device,
            network_device,
        )

        self.assertEqual(
            handoff.mac_address,
            "AA:BB:CC:DD:EE:FF",
        )

        self.assertEqual(
            handoff.ip_address,
            "10.50.255.100",
        )

        self.assertEqual(
            handoff.hotspot_server,
            "nexavo-hotspot-1",
        )


class HotspotNetworkDeviceRelationshipTests(TestCase):
    """
    Tests the relationship between a trusted Hotspot device
    and its corresponding managed network device.

    One HotspotNetworkDevice represents one physical router
    already registered as a NetworkDevice.
    """

    def setUp(self):
        self.location = HotspotLocation.objects.create(
            name="Nexavo Main Hotspot",
            description="Main CCR2004 Hotspot location",
            address="Nexavo Main Location",
        )

        self.router = NetworkDevice.objects.create(
            identifier="NEXAVO-CCR2004",
            name="Nexavo Core Router",
            device_type=NetworkDeviceType.ROUTER,
            vendor=NetworkDeviceVendor.MIKROTIK,
        )

    def create_hotspot_device(
        self,
        identifier="H-NXV-CCR2004",
        name="Nexavo CCR2004 Hotspot",
        network_device=None,
    ):
        return HotspotNetworkDevice.objects.create(
            identifier=identifier,
            name=name,
            location=self.location,
            secret_hash="test-secret-hash",
            network_device=network_device,
        )

    def test_hotspot_device_can_be_associated_with_network_device(self):
        hotspot_device = self.create_hotspot_device(
            network_device=self.router,
        )

        hotspot_device.refresh_from_db()

        self.assertEqual(
            hotspot_device.network_device,
            self.router,
        )

    def test_network_device_exposes_related_hotspot_device(self):
        hotspot_device = self.create_hotspot_device(
            network_device=self.router,
        )

        self.assertEqual(
            self.router.hotspot_device,
            hotspot_device,
        )

    def test_network_device_cannot_be_assigned_to_two_hotspot_devices(
        self,
    ):
        self.create_hotspot_device(
            identifier="H-NXV-CCR2004",
            network_device=self.router,
        )

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self.create_hotspot_device(
                    identifier="H-NXV-CCR2004-SECOND",
                    name="Second Hotspot Identity",
                    network_device=self.router,
                )

    def test_hotspot_device_can_exist_without_network_device(self):
        hotspot_device = self.create_hotspot_device()

        self.assertIsNone(
            hotspot_device.network_device,
        )

    def test_associated_network_device_cannot_be_deleted(self):
        self.create_hotspot_device(
            network_device=self.router,
        )

        with self.assertRaises(ProtectedError):
            self.router.delete()


class HotspotNetworkDeviceServiceTests(TestCase):
    def setUp(self):
        self.location = HotspotLocation.objects.create(
            name="Nexavo CBD Hotspot",
            description="Test Hotspot location",
            address="CBD",
        )

        self.identifier = "hs01"

        self.name = "NEXAVO-HOTSPOT-01"

    def test_generate_network_device_secret(self):
        credential = generate_network_device_secret(
            self.identifier
        )

        self.assertTrue(
            credential.startswith("nxd_hs01.")
        )

        secret = credential.split(".", 1)[1]

        self.assertTrue(secret)

        self.assertGreaterEqual(
            len(secret),
            40,
        )

    def test_generate_network_device_secret_normalizes_identifier(
        self,
    ):
        credential = generate_network_device_secret(
            "  HS01  "
        )

        self.assertTrue(
            credential.startswith("nxd_hs01.")
        )

    def test_create_network_device(self):
        device, credential = create_network_device(
            identifier=self.identifier,
            name=self.name,
            location=self.location,
        )

        self.assertIsInstance(
            device,
            HotspotNetworkDevice,
        )

        self.assertEqual(
            device.identifier,
            "hs01",
        )

        self.assertEqual(
            device.name,
            self.name,
        )

        self.assertEqual(
            device.location,
            self.location,
        )

        self.assertTrue(
            device.active,
        )

        self.assertTrue(
            device.secret_hash,
        )

        self.assertNotEqual(
            device.secret_hash,
            credential,
        )

    def test_created_device_authenticates_with_generated_credential(
        self,
    ):
        device, credential = create_network_device(
            identifier=self.identifier,
            name=self.name,
            location=self.location,
        )

        authenticated = authenticate_network_device(
            credential
        )

        self.assertIsNotNone(authenticated)

        self.assertEqual(
            authenticated.pk,
            device.pk,
        )

    def test_wrong_secret_is_rejected(self):
        device, credential = create_network_device(
            identifier=self.identifier,
            name=self.name,
            location=self.location,
        )

        wrong_credential = (
            f"nxd_{device.identifier}.wrong-secret"
        )

        authenticated = authenticate_network_device(
            wrong_credential
        )

        self.assertIsNone(authenticated)

    def test_unknown_device_identifier_is_rejected(self):
        authenticated = authenticate_network_device(
            "nxd_unknown.some-secret"
        )

        self.assertIsNone(authenticated)

    def test_malformed_credential_is_rejected(self):
        credentials = [
            "",
            "invalid",
            "nxd_",
            "nxd_hs01",
            "nxd_hs01.",
            "Bearer nxd_hs01.secret",
        ]

        for credential in credentials:
            with self.subTest(credential=credential):
                authenticated = authenticate_network_device(
                    credential
                )

                self.assertIsNone(authenticated)

    def test_inactive_device_cannot_authenticate(self):
        device, credential = create_network_device(
            identifier=self.identifier,
            name=self.name,
            location=self.location,
        )

        device.active = False
        device.save(update_fields=["active"])

        authenticated = authenticate_network_device(
            credential
        )

        self.assertIsNone(authenticated)

    def test_device_credentials_are_unique(self):
        _, credential_one = create_network_device(
            identifier="hs01",
            name="NEXAVO-HOTSPOT-01",
            location=self.location,
        )

        _, credential_two = create_network_device(
            identifier="hs02",
            name="NEXAVO-HOTSPOT-02",
            location=self.location,
        )

        self.assertNotEqual(
            credential_one,
            credential_two,
        )

    def test_record_network_device_seen(self):
        device, credential = create_network_device(
            identifier=self.identifier,
            name=self.name,
            location=self.location,
        )

        self.assertIsNone(
            device.last_seen_at,
        )

        updated = record_network_device_seen(
            device
        )

        self.assertIsNotNone(
            updated.last_seen_at,
        )

        device.refresh_from_db()

        self.assertIsNotNone(
            device.last_seen_at,
        )


class HotspotNetworkDeviceProvisioningServiceTests(TestCase):
    def setUp(self):
        self.location = HotspotLocation.objects.create(
            name="Nexavo Provisioning Test",
            description="Provisioning service test location",
            address="Gachie",
        )

        self.network_device = NetworkDevice.objects.create(
            identifier="NEXAVO-TEST-CCR",
            name="NEXAVO TEST CCR2004",
            device_type=NetworkDeviceType.ROUTER,
            vendor=NetworkDeviceVendor.MIKROTIK,
        )

    def provision(self, **overrides):
        defaults = {
            "network_device": self.network_device,
            "identifier": "H-NXV-TEST-CCR",
            "name": "NEXAVO TEST HOTSPOT CCR2004",
            "location": self.location,
        }
        defaults.update(overrides)

        return provision_hotspot_network_device(**defaults)

    def test_successful_provisioning_creates_linked_hotspot_device(self):
        hotspot_device, credential = self.provision()

        self.assertIsInstance(
            hotspot_device,
            HotspotNetworkDevice,
        )

        self.assertEqual(
            hotspot_device.network_device,
            self.network_device,
        )

        self.assertEqual(
            hotspot_device.identifier,
            "h-nxv-test-ccr",
        )

        self.assertEqual(
            hotspot_device.location,
            self.location,
        )

        self.assertTrue(hotspot_device.active)
        self.assertTrue(hotspot_device.secret_hash)
        self.assertNotEqual(hotspot_device.secret_hash, credential)

        self.assertEqual(
            HotspotNetworkDevice.objects.filter(
                network_device=self.network_device
            ).count(),
            1,
        )

    def test_generated_credential_authenticates_provisioned_device(self):
        hotspot_device, credential = self.provision()

        authenticated = authenticate_network_device(credential)

        self.assertIsNotNone(authenticated)
        self.assertEqual(authenticated.pk, hotspot_device.pk)

    def test_already_provisioned_network_device_is_rejected(self):
        self.provision()

        with self.assertRaises(
            NetworkDeviceAlreadyProvisionedError
        ):
            self.provision(identifier="H-NXV-SECOND-CCR")

        self.assertEqual(
            HotspotNetworkDevice.objects.filter(
                network_device=self.network_device
            ).count(),
            1,
        )

    def test_inactive_network_device_cannot_be_provisioned(self):
        self.network_device.active = False
        self.network_device.save(update_fields=["active"])

        with self.assertRaises(NetworkDeviceInactiveError):
            self.provision()

        self.assertFalse(
            HotspotNetworkDevice.objects.filter(
                network_device=self.network_device
            ).exists()
        )

    def test_duplicate_hotspot_identifier_is_rejected(self):
        create_network_device(
            identifier="H-NXV-TEST-CCR",
            name="Existing Hotspot Device",
            location=self.location,
        )

        with self.assertRaises(
            NetworkDeviceProvisioningConflictError
        ):
            self.provision()

        self.assertFalse(
            HotspotNetworkDevice.objects.filter(
                network_device=self.network_device
            ).exists()
        )

    def test_unsaved_network_device_is_rejected(self):
        unsaved_device = NetworkDevice(
            identifier="UNSAVED-CCR",
            name="Unsaved Router",
            device_type=NetworkDeviceType.ROUTER,
            vendor=NetworkDeviceVendor.MIKROTIK,
        )

        with self.assertRaises(NetworkDeviceProvisioningError):
            self.provision(network_device=unsaved_device)

    def test_unsaved_location_is_rejected(self):
        unsaved_location = HotspotLocation(
            name="Unsaved Location",
            address="Gachie",
        )

        with self.assertRaises(NetworkDeviceProvisioningError):
            self.provision(location=unsaved_location)

    def test_empty_identifier_is_rejected(self):
        with self.assertRaises(NetworkDeviceServiceError):
            self.provision(identifier="   ")

    def test_empty_name_is_rejected(self):
        with self.assertRaises(NetworkDeviceServiceError):
            self.provision(name="   ")

    def test_provisioning_rolls_back_if_creation_fails(self):
        def create_then_fail(**kwargs):
            create_network_device(**kwargs)
            raise RuntimeError("Simulated provisioning failure")

        with patch(
            "hotspot.services.network_device_provisioning_service.create_network_device",
            side_effect=create_then_fail,
        ):
            with self.assertRaises(RuntimeError):
                self.provision()

        self.assertFalse(
            HotspotNetworkDevice.objects.filter(
                network_device=self.network_device
            ).exists()
        )


class HotspotNetworkHandoffEndpointTests(TestCase):
    def setUp(self):
        self.plan = HotspotPlan.objects.create(
            name="Test 2 Hours",
            price=10,
            duration_minutes=120,
            download_speed_kbps=5000,
            upload_speed_kbps=2000,
            simultaneous_devices=1,
        )

        self.location = HotspotLocation.objects.create(
            name="Nexavo CBD Hotspot",
            description="Test Hotspot location",
            address="CBD",
        )

        self.network_device, self.credential = (
            create_network_device(
                identifier="hs01",
                name="NEXAVO-HOTSPOT-01",
                location=self.location,
            )
        )

        purchase = create_hotspot_purchase(
            plan=self.plan,
            payment_method="mpesa",
            phone_number="+254712345678",
        )

        self.purchase = confirm_hotspot_purchase(
            purchase,
            "TEST-MPESA-NETWORK-HANDOFF",
        )

        self.token = create_device_handoff_token(
            self.purchase
        )

        self.authorization_header = (
            f"Bearer {self.credential}"
        )

        self.url = reverse("hotspot:network_handoff")

        self.payload = {
            "handoff_token": self.token,
            "mac_address": "AA:BB:CC:DD:EE:FF",
            "ip_address": "10.50.255.100",
            "hotspot_server": "nexavo-hotspot-1",
            "interface_name": "bridge-hotspot",
            "vlan_id": "50",
            "username": "NXV-HS-TEST",
        }

    def test_successful_network_handoff_activates_voucher(
        self,
    ):
        from hotspot.services.network_handoff_service import (
            process_network_handoff,
        )

        result = process_network_handoff(
            authorization_header=self.authorization_header,
            handoff_token=self.token,
            mac_address="AA:BB:CC:DD:EE:FF",
            ip_address="10.50.255.100",
            hotspot_server="nexavo-hotspot-1",
            interface_name="bridge-hotspot",
            vlan_id="50",
        )

        self.assertEqual(
            result["voucher"].status,
            "active",
        )

        self.assertEqual(
            result["voucher"].bound_mac,
            "AA:BB:CC:DD:EE:FF",
        )

        self.assertEqual(
            result["session"].mac_address,
            "AA:BB:CC:DD:EE:FF",
        )

        self.assertEqual(
            result["session"].ip_address,
            "10.50.255.100",
        )

        self.assertEqual(
            result["session"].location,
            self.location,
        )

        self.assertEqual(
            result["session"].network_device,
            self.network_device,
        )

        handoff = HotspotDeviceHandoff.objects.get(
            pk=result["handoff"].pk
        )

        self.assertEqual(
            handoff.status,
            HotspotDeviceHandoff.STATUS_CONSUMED,
        )

        self.assertEqual(
            handoff.network_device,
            self.network_device,
        )

        self.assertEqual(
            handoff.mac_address,
            "AA:BB:CC:DD:EE:FF",
        )

        self.assertIsNotNone(
            handoff.consumed_at
        )

    def test_missing_authorization_is_rejected(self):
        response = self.client.post(
            self.url,
            data=json.dumps(self.payload),
            content_type="application/json",
        )

        self.assertEqual(
            response.status_code,
            401,
        )

        self.assertEqual(
            response.json()["error"],
            "Network device authorization is required.",
        )
    def test_invalid_network_device_credential_is_rejected(
        self,
    ):
        from hotspot.services.network_handoff_service import (
            NetworkHandoffAuthenticationError,
            process_network_handoff,
        )

        with self.assertRaises(
            NetworkHandoffAuthenticationError
        ):
            process_network_handoff(
                authorization_header="Bearer nxd_hs01.invalid",
                handoff_token=self.token,
                mac_address="AA:BB:CC:DD:EE:FF",
            )

    def test_missing_mac_is_rejected(self):
        from hotspot.services.network_handoff_service import (
            NetworkHandoffValidationError,
            process_network_handoff,
        )

        with self.assertRaises(
            NetworkHandoffValidationError
        ):
            process_network_handoff(
                authorization_header=self.authorization_header,
                handoff_token=self.token,
                mac_address=None,
            )

    def test_handoff_cannot_be_consumed_twice(self):
        from hotspot.services.network_handoff_service import (
            NetworkHandoffValidationError,
            process_network_handoff,
        )

        process_network_handoff(
            authorization_header=self.authorization_header,
            handoff_token=self.token,
            mac_address="AA:BB:CC:DD:EE:FF",
            ip_address="10.50.255.100",
        )

        with self.assertRaises(
            NetworkHandoffValidationError
        ):
            process_network_handoff(
                authorization_header=self.authorization_header,
                handoff_token=self.token,
                mac_address="AA:BB:CC:DD:EE:FF",
                ip_address="10.50.255.100",
            )

    def test_network_device_location_is_used_for_session(
        self,
    ):
        from hotspot.services.network_handoff_service import (
            process_network_handoff,
        )

        result = process_network_handoff(
            authorization_header=self.authorization_header,
            handoff_token=self.token,
            mac_address="AA:BB:CC:DD:EE:FF",
        )

        self.assertEqual(
            result["session"].location_id,
            self.network_device.location_id,
        )

    def test_invalid_handoff_token_does_not_activate_voucher(
        self,
    ):
        from hotspot.services.network_handoff_service import (
            NetworkHandoffValidationError,
            process_network_handoff,
        )

        with self.assertRaises(
            NetworkHandoffValidationError
        ):
            process_network_handoff(
                authorization_header=self.authorization_header,
                handoff_token="invalid-token",
                mac_address="AA:BB:CC:DD:EE:FF",
            )

        self.purchase.voucher.refresh_from_db()

        self.assertEqual(
            self.purchase.voucher.status,
            "generated",
        )

        self.assertIsNone(
            self.purchase.voucher.bound_mac,
        )



class HotspotNetworkHeartbeatEndpointTests(TestCase):
    def setUp(self):
        self.location = HotspotLocation.objects.create(
            name="Nexavo Heartbeat Test Location",
            description="Heartbeat endpoint test",
            address="CBD",
        )

        self.network_device, self.credential = (
            create_network_device(
                identifier="hs-heartbeat-01",
                name="NEXAVO-HEARTBEAT-01",
                location=self.location,
            )
        )

        self.url = reverse("hotspot:network_heartbeat")
        self.authorization_header = (
            f"Bearer {self.credential}"
        )

    def test_authenticated_device_heartbeat_updates_last_seen(self):
        self.assertIsNone(self.network_device.last_seen_at)

        response = self.client.post(
            self.url,
            HTTP_AUTHORIZATION=self.authorization_header,
        )

        self.assertEqual(response.status_code, 200)

        self.network_device.refresh_from_db()

        self.assertIsNotNone(self.network_device.last_seen_at)

        response_data = response.json()

        self.assertTrue(response_data["success"])
        self.assertEqual(response_data["status"], "online")
        self.assertEqual(
            response_data["device"],
            self.network_device.identifier,
        )
        self.assertEqual(
            response_data["last_seen_at"],
            self.network_device.last_seen_at.isoformat(),
        )

        # A router heartbeat must not create subscriber sessions.
        self.assertEqual(
            HotspotSession.objects.filter(
                network_device=self.network_device
            ).count(),
            0,
        )

    def test_heartbeat_without_authorization_returns_401(self):
        response = self.client.post(self.url)

        self.assertEqual(response.status_code, 401)

    def test_heartbeat_with_invalid_credentials_returns_401(self):
        response = self.client.post(
            self.url,
            HTTP_AUTHORIZATION="Bearer nxd_invalid.invalid",
        )

        self.assertEqual(response.status_code, 401)

    def test_inactive_network_device_cannot_send_heartbeat(self):
        self.network_device.active = False
        self.network_device.save(update_fields=["active"])

        response = self.client.post(
            self.url,
            HTTP_AUTHORIZATION=self.authorization_header,
        )

        self.assertEqual(response.status_code, 401)

    def test_get_request_is_not_allowed(self):
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 405)


class HotspotNetworkDeviceMonitoringTests(TestCase):

    def setUp(self):
        self.location = HotspotLocation.objects.create(
            name="Monitoring Test Location A",
            address="Kiambu",
        )

        self.device, self.credential = create_network_device(
            identifier="monitor-router-01",
            name="MONITOR-ROUTER-01",
            location=self.location,
        )

    def test_inactive_device_returns_disabled(self):
        self.device.active = False

        self.assertEqual(
            get_network_device_status(self.device),
            "disabled",
        )

    def test_device_without_heartbeat_returns_never_connected(self):
        self.assertIsNone(self.device.last_seen_at)

        self.assertEqual(
            get_network_device_status(self.device),
            "never_connected",
        )

    def test_recent_heartbeat_returns_online(self):
        self.device.last_seen_at = timezone.now()

        self.assertEqual(
            get_network_device_status(self.device),
            "online",
        )

    @override_settings(
        HOTSPOT_NETWORK_DEVICE_OFFLINE_THRESHOLD=180
    )
    def test_device_exactly_at_threshold_is_online(self):
        reference_time = timezone.now()

        self.device.last_seen_at = (
            reference_time - timedelta(seconds=180)
        )

        with patch(
            "hotspot.services.network_device_monitoring_service.timezone.now",
            return_value=reference_time,
        ):
            self.assertEqual(
                get_network_device_status(self.device),
                "online",
            )

    @override_settings(
        HOTSPOT_NETWORK_DEVICE_OFFLINE_THRESHOLD=180
    )
    def test_device_beyond_threshold_is_offline(self):
        self.device.last_seen_at = (
            timezone.now() - timedelta(seconds=181)
        )

        self.assertEqual(
            get_network_device_status(self.device),
            "offline",
        )

    def test_routers_at_different_locations_have_independent_status(self):
        second_location = HotspotLocation.objects.create(
            name="Monitoring Test Location B",
            address="Nairobi",
        )

        second_device, _ = create_network_device(
            identifier="monitor-router-02",
            name="MONITOR-ROUTER-02",
            location=second_location,
        )

        self.device.last_seen_at = timezone.now()

        second_device.last_seen_at = (
            timezone.now() - timedelta(seconds=181)
        )

        self.assertEqual(
            get_network_device_status(self.device),
            "online",
        )

        self.assertEqual(
            get_network_device_status(second_device),
            "offline",
        )

        self.assertNotEqual(
            self.device.location,
            second_device.location,
        )

    def test_invalid_device_input_raises_type_error(self):
        with self.assertRaises(TypeError):
            get_network_device_status(None)

    @override_settings(
        HOTSPOT_NETWORK_DEVICE_OFFLINE_THRESHOLD=0
    )
    def test_invalid_offline_threshold_raises_value_error(self):
        self.device.last_seen_at = timezone.now()

        with self.assertRaises(ValueError):
            get_network_device_status(self.device)

    @override_settings(
        HOTSPOT_NETWORK_DEVICE_OFFLINE_THRESHOLD="180"
    )
    def test_non_integer_offline_threshold_raises_value_error(self):
        self.device.last_seen_at = timezone.now()

        with self.assertRaises(ValueError):
            get_network_device_status(self.device)
