
from cryptography.fernet import Fernet, MultiFernet, InvalidToken

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured


class CredentialDecryptionError(Exception):
    """Raised when a stored credential cannot be decrypted."""


def get_fernet():
    """
    Return a Fernet encryption handler.

    The first configured key encrypts new credentials.
    All configured keys can decrypt existing credentials.
    """

    configured_keys = getattr(
        settings,
        "NETWORK_CREDENTIAL_ENCRYPTION_KEYS",
        ""
    )

    if not configured_keys:
        raise ImproperlyConfigured(
            "NETWORK_CREDENTIAL_ENCRYPTION_KEYS is not configured."
        )

    keys = [
        key.strip().encode("utf-8")
        for key in configured_keys.split(",")
        if key.strip()
    ]

    if not keys:
        raise ImproperlyConfigured(
            "No valid network credential encryption keys were configured."
        )

    try:
        return MultiFernet([Fernet(key) for key in keys])

    except (ValueError, TypeError) as exc:
        raise ImproperlyConfigured(
            "Invalid network credential encryption key configuration."
        ) from exc


def encrypt_secret(plaintext):
    """Encrypt a plaintext network credential."""

    if not isinstance(plaintext, str):
        raise TypeError("Credential must be a string.")

    return get_fernet().encrypt(
        plaintext.encode("utf-8")
    ).decode("utf-8")


def decrypt_secret(ciphertext):
    """Decrypt a stored network credential."""

    if not isinstance(ciphertext, str):
        raise TypeError("Encrypted credential must be a string.")

    try:
        return get_fernet().decrypt(
            ciphertext.encode("utf-8")
        ).decode("utf-8")

    except InvalidToken as exc:
        raise CredentialDecryptionError(
            "Credential decryption failed. Check the encryption key "
            "or the integrity of the stored credential."
        ) from exc
