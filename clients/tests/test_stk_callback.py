from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse

from clients.models import StkPushRequest


class StkPushCallbackLoggingTests(TestCase):

    def setUp(self):
        self.callback_url = reverse("stk_push_callback")

        self.stk_request = StkPushRequest.objects.create(
            merchant_request_id="merchant-security-test",
            checkout_request_id="checkout-security-test",
            account_reference="NXV-SECURITY-TEST",
            phone_number="254700000001",
            amount=50,
            status="pending",
        )

        self.valid_payload = {
            "Body": {
                "stkCallback": {
                    "MerchantRequestID": "merchant-security-test",
                    "CheckoutRequestID": "checkout-security-test",
                    "ResultCode": 0,
                    "ResultDesc": "The service request is processed successfully",
                    "CallbackMetadata": {
                        "Item": [
                            {"Name": "Amount", "Value": 50},
                            {
                                "Name": "MpesaReceiptNumber",
                                "Value": "RECEIPT-PRIVATE-TEST",
                            },
                            {
                                "Name": "PhoneNumber",
                                "Value": 254700000001,
                            },
                        ]
                    },
                }
            }
        }

    @patch("clients.views.process_payment_transaction")
    def test_successful_callback_does_not_log_sensitive_data(
        self,
        mock_process,
    ):
        mock_process.return_value = {
            "success": True,
            "message": "STK_RESULT_PRIVATE_SENTINEL",
        }

        import json

        with self.assertLogs("mpesa", level="INFO") as captured:
            response = self.client.post(
                self.callback_url,
                data=json.dumps(self.valid_payload),
                content_type="application/json",
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["ResultCode"], 0)

        log_output = "\n".join(captured.output)

        self.assertNotIn("254700000001", log_output)
        self.assertNotIn("RECEIPT-PRIVATE-TEST", log_output)
        self.assertNotIn("merchant-security-test", log_output)
        self.assertNotIn("checkout-security-test", log_output)
        self.assertNotIn(
            "STK_RESULT_PRIVATE_SENTINEL",
            log_output,
        )

        # Preserve the existing payment-processing behaviour.
        mock_process.assert_called_once()
        self.assertEqual(
            mock_process.call_args.kwargs["payload"],
            self.valid_payload,
        )

        self.stk_request.refresh_from_db()
        self.assertEqual(
            self.stk_request.raw_response,
            self.valid_payload,
        )
        self.assertEqual(self.stk_request.status, "completed")
