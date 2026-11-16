
from clients.models import NetworkDeviceVendor, NetworkDeviceType

from services.adapters.mikrotik import MikroTikAdapter


class UnsupportedNetworkDeviceAdapterError(Exception):
    """Raised when no adapter supports a device's vendor and type."""


ADAPTER_REGISTRY = {
    (
        NetworkDeviceVendor.MIKROTIK,
        NetworkDeviceType.ROUTER,
    ): MikroTikAdapter,
}


def get_network_device_adapter(network_device):
    """
    Return the appropriate adapter for a network device.

    Adapter selection is based on both vendor and device type.
    Unsupported combinations raise an explicit exception.
    """

    adapter_class = ADAPTER_REGISTRY.get(
        (
            network_device.vendor,
            network_device.device_type,
        )
    )

    if adapter_class is None:
        raise UnsupportedNetworkDeviceAdapterError(
            "No adapter registered for "
            f"vendor='{network_device.vendor}', "
            f"device_type='{network_device.device_type}'."
        )

    return adapter_class(network_device)
