from django.utils import timezone

from hotspot.models import HotspotNotificationLog, HotspotPurchase
from services.sms_service import send_sms


class HotspotNotificationError(Exception):
    """Base exception for Hotspot notification errors."""


class HotspotNotificationValidationError(HotspotNotificationError):
    """Raised when a Hotspot notification cannot be sent."""


def _build_voucher_sms(purchase):
    """
    Build the SMS message sent to a Hotspot customer after payment.
    """

    return (
        f"Nexavo Hotspot: Payment received for {purchase.plan.name}. "
        f"Voucher: {purchase.voucher.code}. "
        "Your voucher starts when first activated. Enjoy Nexavo!"
    )


def send_hotspot_voucher_sms(purchase):
    """
    Send the Hotspot voucher to the customer's phone by SMS.

    Successful notifications are idempotent:
    if a voucher SMS has already been sent successfully for the
    purchase, no additional SMS is sent.

    Failed notifications can be retried.
    """

    if not isinstance(purchase, HotspotPurchase):
        raise TypeError(
            "purchase must be a HotspotPurchase instance."
        )

    if purchase.status != "paid":
        raise HotspotNotificationValidationError(
            "Hotspot purchase must be paid before sending the voucher SMS."
        )

    if not purchase.voucher:
        raise HotspotNotificationValidationError(
            "Hotspot purchase has no voucher."
        )

    if not purchase.phone_number:
        raise HotspotNotificationValidationError(
            "Hotspot purchase has no phone number."
        )

    existing_log = (
        HotspotNotificationLog.objects
        .filter(
            purchase=purchase,
            notification_type="voucher_sms",
        )
        .first()
    )

    if existing_log and existing_log.delivery_status == "sent":
        return {
            "success": True,
            "sent": False,
            "skipped": True,
            "message": "Voucher SMS has already been sent.",
            "notification_log": existing_log,
        }

    message = _build_voucher_sms(purchase)

    sms_result = send_sms(
        phone_number=purchase.phone_number,
        message=message,
        sender_id="NEXAVO",
    )

    delivery_status = (
        "sent"
        if sms_result.get("success")
        else "failed"
    )

    if existing_log:
        notification_log = existing_log
        notification_log.message = message
        notification_log.phone_number = purchase.phone_number
        notification_log.delivery_status = delivery_status
        notification_log.gateway_message_id = sms_result.get(
            "message_id"
        )
        notification_log.gateway_response = str(
            sms_result.get("response")
            or sms_result.get("error")
            or sms_result
        )

        if delivery_status == "sent":
            notification_log.sent_at = timezone.now()
        else:
            notification_log.sent_at = None

        notification_log.save()
    else:
        notification_log = HotspotNotificationLog.objects.create(
            purchase=purchase,
            notification_type="voucher_sms",
            message=message,
            phone_number=purchase.phone_number,
            delivery_status=delivery_status,
            gateway_message_id=sms_result.get("message_id"),
            gateway_response=str(
                sms_result.get("response")
                or sms_result.get("error")
                or sms_result
            ),
            sent_at=(
                timezone.now()
                if delivery_status == "sent"
                else None
            ),
        )

    if delivery_status == "sent":
        return {
            "success": True,
            "sent": True,
            "skipped": False,
            "message": "Voucher SMS sent successfully.",
            "notification_log": notification_log,
        }

    return {
        "success": False,
        "sent": False,
        "skipped": False,
        "message": "Voucher SMS could not be sent.",
        "notification_log": notification_log,
    }
