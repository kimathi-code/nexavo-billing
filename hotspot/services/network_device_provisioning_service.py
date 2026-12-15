
from django.db import IntegrityError, transaction

from clients.models import NetworkDevice
from hotspot.models import HotspotLocation, HotspotNetworkDevice
from hotspot.services.network_device_service import (
    NetworkDeviceServiceError,
    create_network_device,
)


class NetworkDeviceProvisioningError(Exception):
    """Base exception for Hotspot network-device provisioning."""


class NetworkDeviceAlreadyProvisionedError(
    NetworkDeviceProvisioningError
):
    """Raised when a general network device is already linked."""


class NetworkDeviceInactiveError(NetworkDeviceProvisioningError):
    """Raised when attempting to provision an inactive device."""


class NetworkDeviceProvisioningConflictError(
    NetworkDeviceProvisioningError
):
    """Raised when provisioning conflicts with existing records."""


def provision_hotspot_network_device(
    *,
    network_device: NetworkDevice,
    identifier: str,
    name: str,
    location: HotspotLocation,
) -> tuple[HotspotNetworkDevice, str]:
    """
    Provision an existing general network device for Hotspot use.

    Creates a HotspotNetworkDevice linked to the supplied
    NetworkDevice and returns its plaintext credential once.

    Only the credential hash is stored in the database.
    """

    if not isinstance(network_device, NetworkDevice):
        raise TypeError(
            "network_device must be a NetworkDevice instance."
        )

    if network_device.pk is None:
        raise NetworkDeviceProvisioningError(
            "NetworkDevice must be saved before provisioning."
        )

    if not isinstance(location, HotspotLocation):
        raise TypeError(
            "location must be a HotspotLocation instance."
        )

    if location.pk is None:
        raise NetworkDeviceProvisioningError(
            "HotspotLocation must be saved before provisioning."
        )

    if not identifier or not identifier.strip():
        raise NetworkDeviceServiceError(
            "Network device identifier is required."
        )

    if not name or not name.strip():
        raise NetworkDeviceServiceError(
            "Network device name is required."
        )

    try:
        with transaction.atomic():
            locked_device = (
                NetworkDevice.objects.select_for_update()
                .get(pk=network_device.pk)
            )

            if not locked_device.active:
                raise NetworkDeviceInactiveError(
                    "Inactive network devices cannot be provisioned."
                )

            if HotspotNetworkDevice.objects.filter(
                network_device=locked_device
            ).exists():
                raise NetworkDeviceAlreadyProvisionedError(
                    "This network device is already linked to "
                    "a Hotspot network device."
                )

            normalized_identifier = identifier.strip().lower()

            if HotspotNetworkDevice.objects.filter(
                identifier=normalized_identifier
            ).exists():
                raise NetworkDeviceProvisioningConflictError(
                    "A Hotspot network device with this identifier "
                    "already exists."
                )

            hotspot_device, credential = create_network_device(
                identifier=normalized_identifier,
                name=name,
                location=location,
            )

            hotspot_device.network_device = locked_device
            hotspot_device.save(
                update_fields=[
                    "network_device",
                    "updated_at",
                ]
            )

            return hotspot_device, credential

    except IntegrityError as exc:
        raise NetworkDeviceProvisioningConflictError(
            "Provisioning failed because the device is already "
            "linked or an identifier conflicts with an existing "
            "Hotspot network device."
        ) from exc
