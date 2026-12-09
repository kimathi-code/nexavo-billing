
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from hotspot.models import (
    HotspotLocation,
    HotspotNetworkDevice,
    HotspotSession,
    HotspotVoucher,
)


class SessionServiceError(Exception):
    """Base exception for Hotspot session service errors."""


class SessionStartError(SessionServiceError):
    """Raised when a Hotspot session cannot be started."""


class SessionUpdateError(SessionServiceError):
    """Raised when a Hotspot session cannot be updated."""



def start_session(
    voucher: HotspotVoucher,
    location: HotspotLocation,
    mac_address: str,
    ip_address: str | None = None,
    username: str | None = None,
    network_device: HotspotNetworkDevice | None = None,
) -> HotspotSession:
    """
    Start or reuse a Hotspot session for an active voucher.

    The supplied MAC address must match the MAC bound to the voucher.
    A recent active session is reused only by the same network device.
    A stale session is closed before a replacement session is created.
    """

    if not isinstance(voucher, HotspotVoucher):
        raise TypeError(
            "voucher must be a HotspotVoucher instance."
        )

    if not isinstance(location, HotspotLocation):
        raise TypeError(
            "location must be a HotspotLocation instance."
        )

    if network_device is not None:
        if not isinstance(network_device, HotspotNetworkDevice):
            raise TypeError(
                "network_device must be a HotspotNetworkDevice instance."
            )

        if not network_device.active:
            raise SessionStartError(
                f"Network device '{network_device.identifier}' is inactive."
            )

        if network_device.location_id != location.pk:
            raise SessionStartError(
                "Network device location does not match "
                "the supplied Hotspot location."
            )

    if not location.active:
        raise SessionStartError(
            f"Hotspot location '{location.name}' is inactive."
        )

    try:
        normalized_mac = HotspotVoucher.normalize_mac(mac_address)
    except ValueError as exc:
        raise SessionStartError(str(exc)) from exc

    expired = False
    expired_code = None

    with transaction.atomic():
        locked_voucher = (
            HotspotVoucher.objects
            .select_for_update()
            .get(pk=voucher.pk)
        )

        if locked_voucher.status != "active":
            raise SessionStartError(
                f"Voucher {locked_voucher.code} cannot start a "
                f"session because its status is "
                f"'{locked_voucher.status}'."
            )

        if locked_voucher.expires_at is None:
            raise SessionStartError(
                f"Voucher {locked_voucher.code} has no expiry time."
            )

        now = timezone.now()

        if now >= locked_voucher.expires_at:
            locked_voucher.status = "expired"

            locked_voucher.save(
                update_fields=[
                    "status",
                    "updated_at",
                ]
            )

            expired = True
            expired_code = locked_voucher.code

        elif locked_voucher.bound_mac != normalized_mac:
            raise SessionStartError(
                "Device MAC does not match the MAC bound "
                f"to voucher {locked_voucher.code}."
            )

        else:
            stale_timeout = timedelta(
                seconds=settings.HOTSPOT_SESSION_STALE_TIMEOUT
            )

            active_session = (
                HotspotSession.objects
                .select_for_update()
                .filter(
                    voucher=locked_voucher,
                    ended_at__isnull=True,
                )
                .first()
            )

            if active_session is not None:
                if active_session.mac_address != normalized_mac:
                    raise SessionStartError(
                        "An active session exists for this voucher "
                        "with a different MAC address."
                    )

                # A router cannot reuse a session owned by another
                # router, and cannot claim an unassigned legacy session.
                if active_session.network_device_id != (
                    network_device.pk if network_device is not None else None
                ):
                    raise SessionStartError(
                        "An active session exists for this voucher "
                        "and belongs to a different network device."
                    )

                last_activity = (
                    active_session.last_seen
                    or active_session.started_at
                )

                if now - last_activity <= stale_timeout:
                    active_session.last_seen = now

                    active_session.save(
                        update_fields=["last_seen"]
                    )

                    return active_session

                # Close the stale session while preserving its counters.
                active_session.ended_at = now

                active_session.save(
                    update_fields=["ended_at"]
                )

            # No active session exists, or the previous one was stale.
            return HotspotSession.objects.create(
                voucher=locked_voucher,
                location=location,
                network_device=network_device,
                username=username,
                mac_address=normalized_mac,
                ip_address=ip_address,
                started_at=now,
                last_seen=now,
            )

    if expired:
        raise SessionStartError(
            f"Voucher {expired_code} has expired."
        )


def record_session_usage(
    session: HotspotSession,
    bytes_in: int,
    bytes_out: int,
) -> HotspotSession:
    """
    Record cumulative network usage for a Hotspot session.

    bytes_in and bytes_out represent the current cumulative
    counters reported by the network device.
    """

    if not isinstance(session, HotspotSession):
        raise TypeError(
            "session must be a HotspotSession instance."
        )

    if bytes_in < 0 or bytes_out < 0:
        raise SessionUpdateError(
            "Usage counters cannot be negative."
        )

    if session.ended_at is not None:
        raise SessionUpdateError(
            f"Session {session.pk} has already ended."
        )

    with transaction.atomic():
        locked_session = (
            HotspotSession.objects
            .select_for_update()
            .get(pk=session.pk)
        )

        if locked_session.ended_at is not None:
            raise SessionUpdateError(
                f"Session {locked_session.pk} has already ended."
            )

        locked_session.bytes_in = bytes_in
        locked_session.bytes_out = bytes_out
        locked_session.last_seen = timezone.now()

        locked_session.save(
            update_fields=[
                "bytes_in",
                "bytes_out",
                "last_seen",
            ]
        )

    return locked_session


def end_session(
    session: HotspotSession,
    bytes_in: int | None = None,
    bytes_out: int | None = None,
) -> HotspotSession:
    """
    End an active Hotspot session.

    Optional final byte counters can be supplied when the network
    device sends its final accounting update.
    """

    if not isinstance(session, HotspotSession):
        raise TypeError(
            "session must be a HotspotSession instance."
        )

    if bytes_in is not None and bytes_in < 0:
        raise SessionUpdateError(
            "bytes_in cannot be negative."
        )

    if bytes_out is not None and bytes_out < 0:
        raise SessionUpdateError(
            "bytes_out cannot be negative."
        )

    with transaction.atomic():
        locked_session = (
            HotspotSession.objects
            .select_for_update()
            .get(pk=session.pk)
        )

        if locked_session.ended_at is not None:
            raise SessionUpdateError(
                f"Session {locked_session.pk} has already ended."
            )

        if bytes_in is not None:
            locked_session.bytes_in = bytes_in

        if bytes_out is not None:
            locked_session.bytes_out = bytes_out

        now = timezone.now()
        locked_session.ended_at = now
        locked_session.last_seen = now

        locked_session.save(
            update_fields=[
                "bytes_in",
                "bytes_out",
                "last_seen",
                "ended_at",
            ]
        )

    return locked_session
