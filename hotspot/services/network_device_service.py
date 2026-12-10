import secrets

from django.contrib.auth.hashers import check_password, make_password
from django.utils import timezone

from hotspot.models import HotspotLocation, HotspotNetworkDevice


DEVICE_CREDENTIAL_PREFIX = "nxd_"
DEVICE_SECRET_BYTES = 32


class NetworkDeviceServiceError(Exception):
    """Base exception for Hotspot network device errors."""


class NetworkDeviceCredentialError(NetworkDeviceServiceError):
    """Raised when a network device credential is invalid."""


def generate_network_device_secret(
    identifier: str,
) -> str:
    """
    Generate a new plaintext credential for a Hotspot network device.

    The returned value must be shown/stored securely by the caller.
    Django stores only a hash of the secret.
    """

    if not identifier:
        raise NetworkDeviceCredentialError(
            "Network device identifier is required."
        )

    identifier = identifier.strip().lower()

    if not identifier:
        raise NetworkDeviceCredentialError(
            "Network device identifier is required."
        )

    secret = secrets.token_urlsafe(DEVICE_SECRET_BYTES)

    return (
        f"{DEVICE_CREDENTIAL_PREFIX}"
        f"{identifier}."
        f"{secret}"
    )


def create_network_device(
    *,
    identifier: str,
    name: str,
    location: HotspotLocation,
) -> tuple[HotspotNetworkDevice, str]:
    """
    Create a trusted Hotspot network device.

    Returns:
        (network_device, plaintext_credential)

    The plaintext credential is returned exactly once to the caller.
    Only its hash is persisted.
    """

    if not isinstance(location, HotspotLocation):
        raise TypeError(
            "location must be a HotspotLocation instance."
        )

    normalized_identifier = identifier.strip().lower()

    if not normalized_identifier:
        raise NetworkDeviceCredentialError(
            "Network device identifier is required."
        )

    if not name or not name.strip():
        raise NetworkDeviceCredentialError(
            "Network device name is required."
        )

    credential = generate_network_device_secret(
        normalized_identifier
    )

    secret = credential.split(".", 1)[1]

    device = HotspotNetworkDevice.objects.create(
        identifier=normalized_identifier,
        name=name.strip(),
        location=location,
        secret_hash=make_password(secret),
    )

    return device, credential


def authenticate_network_device(
    credential: str,
) -> HotspotNetworkDevice | None:
    """
    Authenticate a network device using its bearer credential.

    Returns:
        HotspotNetworkDevice when authentication succeeds.
        None when the credential is invalid or the device is inactive.
    """

    if not credential:
        return None

    credential = credential.strip()

    if not credential.startswith(DEVICE_CREDENTIAL_PREFIX):
        return None

    credential_body = credential[
        len(DEVICE_CREDENTIAL_PREFIX):
    ]

    if "." not in credential_body:
        return None

    identifier, secret = credential_body.split(
        ".",
        1,
    )

    identifier = identifier.strip().lower()

    if not identifier or not secret:
        return None

    try:
        device = HotspotNetworkDevice.objects.select_related(
            "location"
        ).get(
            identifier=identifier,
            active=True,
        )
    except HotspotNetworkDevice.DoesNotExist:
        return None

    if not check_password(
        secret,
        device.secret_hash,
    ):
        return None

    return device


def record_network_device_seen(
    device: HotspotNetworkDevice,
) -> HotspotNetworkDevice:
    """
    Record the most recent successful authentication.
    """

    if not isinstance(device, HotspotNetworkDevice):
        raise TypeError(
            "device must be a HotspotNetworkDevice instance."
        )

    device.last_seen_at = timezone.now()

    device.save(
        update_fields=[
            "last_seen_at",
            "updated_at",
        ]
    )

    return device


def authenticate_network_device_from_header(authorization_header):
    """
    Authenticate a network device from an HTTP Bearer header.

    Returns:
        HotspotNetworkDevice if authentication succeeds, otherwise None.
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

    return authenticate_network_device(credential)
