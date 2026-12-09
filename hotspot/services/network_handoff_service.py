from django.db import transaction
from django.utils import timezone

from hotspot.models import (
    HotspotDeviceHandoff,
    HotspotPurchase,
)
from hotspot.services.device_handoff_service import (
    DeviceHandoffError,
    verify_device_handoff_token,
)
from hotspot.services.network_device_service import (
    authenticate_network_device,
    record_network_device_seen,
)
from hotspot.services.redemption_service import redeem_voucher

from hotspot.services.session_service import start_session


class NetworkHandoffError(Exception):
    """Base exception for Hotspot network handoff errors."""


class NetworkHandoffAuthenticationError(NetworkHandoffError):
    """Raised when the network device cannot be authenticated."""


class NetworkHandoffValidationError(NetworkHandoffError):
    """Raised when a handoff request is invalid."""


def _extract_bearer_credential(authorization_header):
    """
    Extract a network-device bearer credential from an
    Authorization header.

    Expected format:

        Authorization: Bearer nxd_...
    """

    if not authorization_header:
        return None

    parts = authorization_header.strip().split(None, 1)

    if len(parts) != 2:
        return None

    scheme, credential = parts

    if scheme.lower() != "bearer":
        return None

    credential = credential.strip()

    if not credential:
        return None

    return credential


def authenticate_network_handoff_request(
    authorization_header,
):
    """
    Authenticate the MikroTik/network device represented by
    an HTTP Authorization header.

    Returns:
        HotspotNetworkDevice

    Raises:
        NetworkHandoffAuthenticationError
    """

    credential = _extract_bearer_credential(
        authorization_header
    )

    if not credential:
        raise NetworkHandoffAuthenticationError(
            "Network device authorization is required."
        )

    device = authenticate_network_device(
        credential
    )

    if device is None:
        raise NetworkHandoffAuthenticationError(
            "Invalid network device credentials."
        )

    return device


def process_network_handoff(
    *,
    authorization_header,
    handoff_token,
    mac_address,
    ip_address=None,
    hotspot_server="",
    interface_name="",
    vlan_id="",
    username=None,
):
    """
    Process a trusted MikroTik Hotspot device handoff.

    The network device is authenticated from the Authorization
    header. The customer's purchase is identified by the signed
    handoff token. The MAC address is supplied by the trusted
    network device.

    A successful request:
        - redeems the voucher,
        - starts a Hotspot session,
        - records network context,
        - consumes the handoff.

    All business-changing operations occur inside one outer
    transaction.
    """

    mac_address = mac_address.strip() if mac_address else ""

    if not mac_address:
        raise NetworkHandoffValidationError(
            "MAC address is required."
        )

    if ip_address:
        ip_address = ip_address.strip()

    network_device = authenticate_network_handoff_request(
        authorization_header
    )

    try:
        payload = verify_device_handoff_token(
            handoff_token
        )
    except DeviceHandoffError as exc:
        raise NetworkHandoffValidationError(
            str(exc)
        ) from exc

    handoff_id = payload["handoff_id"]
    purchase_id = payload["purchase_id"]

    with transaction.atomic():
        locked_handoff = (
            HotspotDeviceHandoff.objects
            .select_for_update()
            .get(
                handoff_id=handoff_id,
                purchase_id=purchase_id,
            )
        )

        if (
            locked_handoff.status
            != HotspotDeviceHandoff.STATUS_PENDING
        ):
            raise NetworkHandoffValidationError(
                "This device handoff has already been consumed."
            )

        locked_purchase = (
            HotspotPurchase.objects
            .select_for_update()
            .get(
                pk=locked_handoff.purchase_id
            )
        )

        if locked_purchase.status != "paid":
            raise NetworkHandoffValidationError(
                "This Hotspot purchase has not been paid."
            )

        voucher = locked_purchase.voucher

        if voucher is None:
            raise NetworkHandoffValidationError(
                "This Hotspot purchase does not have a voucher."
            )

        # The network device is authoritative.
        if (
            locked_handoff.network_device_id is not None
            and locked_handoff.network_device_id
            != network_device.pk
        ):
            raise NetworkHandoffValidationError(
                "This handoff belongs to a different network device."
            )

        locked_handoff.network_device = network_device
        locked_handoff.mac_address = mac_address

        if ip_address:
            locked_handoff.ip_address = ip_address

        locked_handoff.hotspot_server = (
            hotspot_server.strip()
            if hotspot_server
            else ""
        )

        locked_handoff.interface_name = (
            interface_name.strip()
            if interface_name
            else ""
        )

        locked_handoff.vlan_id = (
            vlan_id.strip()
            if vlan_id
            else ""
        )

        redeemed_voucher = redeem_voucher(
            voucher.code,
            mac_address,
        )

        session = start_session(
            redeemed_voucher,
            network_device.location,
            mac_address,
            ip_address=ip_address,
            username=username,
            network_device=network_device,
        )

        locked_handoff.status = (
            HotspotDeviceHandoff.STATUS_CONSUMED
        )
        locked_handoff.consumed_at = timezone.now()

        locked_handoff.save(
            update_fields=[
                "network_device",
                "mac_address",
                "ip_address",
                "hotspot_server",
                "interface_name",
                "vlan_id",
                "status",
                "consumed_at",
            ],
        )

    record_network_device_seen(network_device)

    return {
        "network_device": network_device,
        "handoff": locked_handoff,
        "purchase": locked_purchase,
        "voucher": redeemed_voucher,
        "session": session,
    }
