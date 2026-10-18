from django.core import signing

from hotspot.models import (
    HotspotDeviceHandoff,
    HotspotPurchase,
)


class DeviceHandoffError(Exception):
    """Base exception for Hotspot device handoff errors."""


HANDOFF_SALT = "hotspot.device-use"
HANDOFF_MAX_AGE = 300  # 5 minutes


def create_device_handoff(purchase):
    """
    Create a persistent pending device handoff for a paid purchase.

    Returns:
        HotspotDeviceHandoff
    """
    if not isinstance(purchase, HotspotPurchase):
        raise TypeError(
            "purchase must be a HotspotPurchase instance."
        )

    if purchase.status != "paid":
        raise DeviceHandoffError(
            "Only paid purchases can create a device handoff."
        )

    if not purchase.voucher_id:
        raise DeviceHandoffError(
            "The purchase does not have a voucher."
        )

    return HotspotDeviceHandoff.objects.create(
        purchase=purchase,
        status=HotspotDeviceHandoff.STATUS_PENDING,
    )


def create_device_handoff_token(purchase):
    """
    Create a short-lived signed token for the
    'Use on this device' Hotspot flow.

    A persistent handoff record is created first.

    The token identifies the handoff and purchase
    but does not contain or expose the voucher code.
    """
    handoff = create_device_handoff(purchase)

    payload = {
        "handoff_id": str(handoff.handoff_id),
        "purchase_id": purchase.pk,
        "action": "use_on_device",
    }

    signer = signing.TimestampSigner(
        salt=HANDOFF_SALT
    )

    return signer.sign_object(payload)


def verify_device_handoff_token(token):
    """
    Verify and decode a short-lived device handoff token.

    Returns the signed payload when valid.
    Raises DeviceHandoffError when invalid or expired.
    """
    if not token:
        raise DeviceHandoffError(
            "Device handoff token is required."
        )

    signer = signing.TimestampSigner(
        salt=HANDOFF_SALT
    )

    try:
        payload = signer.unsign_object(
            token,
            max_age=HANDOFF_MAX_AGE,
        )
    except signing.SignatureExpired as exc:
        raise DeviceHandoffError(
            "The device handoff link has expired."
        ) from exc
    except signing.BadSignature as exc:
        raise DeviceHandoffError(
            "The device handoff link is invalid."
        ) from exc

    if payload.get("action") != "use_on_device":
        raise DeviceHandoffError(
            "Invalid device handoff action."
        )

    handoff_id = payload.get("handoff_id")
    purchase_id = payload.get("purchase_id")

    if not handoff_id:
        raise DeviceHandoffError(
            "Invalid device handoff payload."
        )

    if not purchase_id:
        raise DeviceHandoffError(
            "Invalid device handoff payload."
        )

    return payload
