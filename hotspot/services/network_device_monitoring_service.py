
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from hotspot.models import HotspotNetworkDevice


def get_network_device_status(
    device: HotspotNetworkDevice,
) -> str:
    """
    Determine the current availability status of a Hotspot network device.

    Returns:
        disabled: Device is administratively inactive.
        never_connected: Device has never sent a successful heartbeat.
        online: Last heartbeat is within the configured threshold.
        offline: Last heartbeat exceeds the configured threshold.
    """

    if not isinstance(device, HotspotNetworkDevice):
        raise TypeError(
            "device must be a HotspotNetworkDevice instance."
        )

    if not device.active:
        return "disabled"

    if device.last_seen_at is None:
        return "never_connected"

    offline_threshold = getattr(
        settings,
        "HOTSPOT_NETWORK_DEVICE_OFFLINE_THRESHOLD",
        180,
    )

    if (
        isinstance(offline_threshold, bool)
        or not isinstance(offline_threshold, int)
        or offline_threshold <= 0
    ):
        raise ValueError(
            "HOTSPOT_NETWORK_DEVICE_OFFLINE_THRESHOLD "
            "must be a positive integer."
        )

    offline_deadline = (
        timezone.now() - timedelta(seconds=offline_threshold)
    )

    if device.last_seen_at >= offline_deadline:
        return "online"

    return "offline"
