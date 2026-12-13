from decimal import Decimal
from unittest.mock import patch
import requests
from django.test import TestCase

from clients.models import StkPushRequest
from services.mpesa_service import MpesaService


class MpesaServiceStkPushTests(TestCase):

    @patch("services.mpesa_service.requests.post")
    @patch.object(MpesaService, "get_access_token")
    def test_successful_stk_push_creates_pending_request(
        self,
        mock_get_access_token,
        mock_post,
    ):
        mock_get_access_token.return_value = "test-access-token"

        mock_response = mock_post.return_value
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = {
            "ResponseCode": "0",
            "ResponseDescription": "Success. Request accepted for processing",
            "MerchantRequestID": "merchant-123",
            "CheckoutRequestID": "checkout-123",
        }

        service = MpesaService()

        result = service.initiate_stk_push(
            amount=50,
            phone_number="0712345678",
            account_reference="NXV-TEST001",
            transaction_description="Internet Subscription",
        )

        self.assertTrue(result["success"])

        stk_request = StkPushRequest.objects.get(
            checkout_request_id="checkout-123"
        )

        self.assertEqual(stk_request.account_reference, "NXV-TEST001")
        self.assertEqual(stk_request.phone_number, "254712345678")
        self.assertEqual(stk_request.amount, Decimal("50"))
        self.assertEqual(stk_request.status, "pending")

        payload = mock_post.call_args.kwargs["json"]

        self.assertEqual(payload["Amount"], 50)
        self.assertEqual(payload["PartyA"], "254712345678")
        self.assertEqual(payload["PhoneNumber"], "254712345678")
        self.assertEqual(payload["AccountReference"], "NXV-TEST001")
        self.assertEqual(
            payload["TransactionDesc"],
            "Internet Subscription",
        )

    @patch("services.mpesa_service.requests.post")
    @patch.object(MpesaService, "get_access_token")
    def test_hotspot_reference_and_description_are_supported(
        self,
        mock_get_access_token,
        mock_post,
    ):
        mock_get_access_token.return_value = "test-access-token"

        mock_response = mock_post.return_value
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = {
            "ResponseCode": "0",
            "ResponseDescription": "Success",
            "MerchantRequestID": "merchant-hotspot",
            "CheckoutRequestID": "checkout-hotspot",
        }

        service = MpesaService()

        result = service.initiate_stk_push(
            amount=20,
            phone_number="0712345678",
            account_reference="HS-ABC12345",
            transaction_description="Nexavo Hotspot",
        )

        self.assertTrue(result["success"])

        stk_request = StkPushRequest.objects.get(
            checkout_request_id="checkout-hotspot"
        )

        self.assertEqual(
            stk_request.account_reference,
            "HS-ABC12345",
        )
        self.assertEqual(
            stk_request.phone_number,
            "254712345678",
        )
        self.assertEqual(
            stk_request.amount,
            Decimal("20"),
        )

        payload = mock_post.call_args.kwargs["json"]

        self.assertEqual(
            payload["AccountReference"],
            "HS-ABC12345",
        )
        self.assertEqual(
            payload["TransactionDesc"],
            "Nexavo Hotspot",
        )

    @patch("services.mpesa_service.requests.post")
    @patch.object(MpesaService, "get_access_token")
    def test_failed_stk_push_creates_failed_request(
        self,
        mock_get_access_token,
        mock_post,
    ):
        mock_get_access_token.return_value = "test-access-token"

        mock_response = mock_post.return_value
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = {
            "ResponseCode": "1",
            "ResponseDescription": "Rejected",
            "MerchantRequestID": "merchant-failed",
            "CheckoutRequestID": "checkout-failed",
        }

        service = MpesaService()

        result = service.initiate_stk_push(
            amount=50,
            phone_number="0712345678",
            account_reference="NXV-TEST001",
            transaction_description="Internet Subscription",
        )

        self.assertFalse(result["success"])

        stk_request = StkPushRequest.objects.get(
            checkout_request_id="checkout-failed"
        )

        self.assertEqual(stk_request.status, "failed")
        self.assertEqual(stk_request.response_code, "1")
        self.assertEqual(
            stk_request.response_description,
            "Rejected",
        )

    @patch("services.mpesa_service.requests.post")
    @patch.object(MpesaService, "get_access_token")
    def test_stk_push_http_failure_returns_failure(
        self,
        mock_get_access_token,
        mock_post,
    ):
        mock_get_access_token.return_value = "test-access-token"

        mock_post.side_effect = requests.RequestException(
            "Connection failed"
        )

        service = MpesaService()

        result = service.initiate_stk_push(
            amount=50,
            phone_number="0712345678",
            account_reference="NXV-TEST001",
            transaction_description="Internet Subscription",
        )

        self.assertFalse(result["success"])

    @patch("services.mpesa_service.requests.post")
    @patch.object(MpesaService, "get_access_token")
    def test_stk_push_does_not_log_sensitive_data(
        self,
        mock_get_access_token,
        mock_post,
    ):
        mock_get_access_token.return_value = "test-access-token"

        mock_response = mock_post.return_value
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = {
            "ResponseCode": "0",
            "ResponseDescription": "Success",
            "MerchantRequestID": "merchant-private-test",
            "CheckoutRequestID": "checkout-private-test",
            "DebugMarker": "DARAJA_RESPONSE_PRIVATE_SENTINEL",
        }

        service = MpesaService()

        with self.assertLogs("mpesa", level="INFO") as captured:
            result = service.initiate_stk_push(
                amount=50,
                phone_number="0712345678",
                account_reference="NXV-PRIVATE-TEST",
                transaction_description="Security logging test",
            )

        self.assertTrue(result["success"])

        log_output = "\n".join(captured.output)

        self.assertNotIn("254712345678", log_output)
        self.assertNotIn("NXV-PRIVATE-TEST", log_output)
        self.assertNotIn("Password", log_output)
        self.assertNotIn(
            "DARAJA_RESPONSE_PRIVATE_SENTINEL",
            log_output,
        )
