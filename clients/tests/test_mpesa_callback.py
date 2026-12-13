
import json
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse


class MpesaCallbackViewTests(TestCase):

    def setUp(self):
        self.callback_url = reverse("mpesa_callback")

        self.valid_payload = {
            "TransID": "QAB1234567",
            "BillRefNumber": "NXV-TEST-001",
            "MSISDN": "254700000001",
            "TransAmount": "1000.00",
        }

    def post_payload(self, payload):
        return self.client.post(
            self.callback_url,
            data=json.dumps(payload),
            content_type="application/json",
        )

    def test_get_request_is_rejected(self):
        response = self.client.get(self.callback_url)

        self.assertEqual(response.status_code, 405)
        self.assertEqual(response.json()["ResultCode"], 1)

    def test_malformed_json_returns_error_response(self):
        response = self.client.post(
            self.callback_url,
            data='{"TransID": ',
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["ResultCode"], 1)
        self.assertEqual(response.json()["ResultDesc"], "Error")

    def test_invalid_payload_is_rejected(self):
        payload = {
            "TransID": "QAB1234567",
            "BillRefNumber": "",
            "MSISDN": "254700000001",
            "TransAmount": "1000.00",
        }

        with patch(
            "clients.views.process_payment_transaction"
        ) as mock_process:

            response = self.post_payload(payload)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["ResultCode"], 1)
        self.assertEqual(
            response.json()["ResultDesc"],
            "Invalid Payload",
        )

        mock_process.assert_not_called()

    def test_non_dictionary_json_payload_is_rejected(self):
        response = self.post_payload([])

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["ResultCode"], 1)
        self.assertEqual(
            response.json()["ResultDesc"],
            "Invalid Payload",
        )

    @patch("clients.views.process_payment_transaction")
    def test_valid_payment_is_forwarded_to_payment_service(
        self,
        mock_process,
    ):
        mock_process.return_value = {
            "success": True,
            "message": "Payment processed",
        }

        response = self.post_payload(self.valid_payload)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["ResultCode"], 0)
        self.assertEqual(
            response.json()["ResultDesc"],
            "Accepted",
        )

        mock_process.assert_called_once()

        call_kwargs = mock_process.call_args.kwargs

        self.assertEqual(
            call_kwargs["receipt_number"],
            "QAB1234567",
        )
        self.assertEqual(
            call_kwargs["account_reference"],
            "NXV-TEST-001",
        )
        self.assertEqual(
            call_kwargs["phone_number"],
            "254700000001",
        )
        self.assertEqual(
            call_kwargs["amount"],
            "1000.00",
        )
        self.assertEqual(
            call_kwargs["payload"],
            self.valid_payload,
        )

    @patch("clients.views.process_payment_transaction")
    def test_unsuccessful_processing_result_is_still_acknowledged(
        self,
        mock_process,
    ):
        mock_process.return_value = {
            "success": False,
            "message": "Payment requires reconciliation",
            "reconciliation_required": True,
        }

        response = self.post_payload(self.valid_payload)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["ResultCode"], 0)
        self.assertEqual(
            response.json()["ResultDesc"],
            "Accepted",
        )

        mock_process.assert_called_once()

    @patch("clients.views.process_payment_transaction")
    def test_unexpected_processing_exception_returns_error(
        self,
        mock_process,
    ):
        mock_process.side_effect = Exception(
            "Simulated payment processing error"
        )

        response = self.post_payload(self.valid_payload)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["ResultCode"], 1)
        self.assertEqual(
            response.json()["ResultDesc"],
            "Error",
        )

        mock_process.assert_called_once()

    @patch("clients.views.process_payment_transaction")
    def test_callback_does_not_log_sensitive_data(
        self,
        mock_process,
    ):
        mock_process.return_value = {
            "success": True,
            "message": "CALLBACK_RESULT_PRIVATE_SENTINEL",
        }

        with self.assertLogs("mpesa", level="INFO") as captured:
            response = self.post_payload(self.valid_payload)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["ResultCode"], 0)

        log_output = "\n".join(captured.output)

        self.assertNotIn("254700000001", log_output)
        self.assertNotIn("QAB1234567", log_output)
        self.assertNotIn("NXV-TEST-001", log_output)
        self.assertNotIn(
            "CALLBACK_RESULT_PRIVATE_SENTINEL",
            log_output,
        )

        # Payment processing must still receive the original payload.
        self.assertEqual(
            mock_process.call_args.kwargs["payload"],
            self.valid_payload,
        )
