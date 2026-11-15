
import logging

import routeros_api

from clients.models import (
    CredentialType,
    ManagementProtocol,
    NetworkDeviceManagement,
)

from scripts.mikrotik.mikrotik_services import (
    disable_ppp_secret,
    disconnect_active_session,
    enable_ppp_secret,
)

from services.adapters.base import NetworkDeviceAdapter


logger = logging.getLogger(__name__)


class NetworkDeviceConnectionError(Exception):
    """Raised when a network device connection cannot be established."""


class MikroTikAdapter(NetworkDeviceAdapter):
    """
    MikroTik implementation of the network device adapter.

    Resolves management endpoints and credentials from the database
    and manages the RouterOS API connection lifecycle.
    """

    DEFAULT_API_PORT = 8728

    def __init__(self, network_device):
        self.network_device = network_device
        self.api = None
        self.api_connection = None

        self._connect()

    def _connect(self):
        if not self.network_device.active:
            raise NetworkDeviceConnectionError(
                "Network device is inactive."
            )

        endpoints = NetworkDeviceManagement.objects.filter(
            network_device=self.network_device,
            protocol=ManagementProtocol.ROUTEROS_API,
            active=True,
        ).order_by("priority", "id")

        if not endpoints.exists():
            raise NetworkDeviceConnectionError(
                "No active RouterOS API management endpoint found."
            )

        errors = []

        for endpoint in endpoints:
            assignments = (
                endpoint.credential_assignments
                .filter(
                    active=True,
                    credential__active=True,
                    credential__credential_type=(
                        CredentialType.USERNAME_PASSWORD
                    ),
                )
                .select_related("credential")
                .order_by("priority", "id")
            )

            for assignment in assignments:
                credential = assignment.credential
                pool = None

                try:
                    pool = routeros_api.RouterOsApiPool(
                        endpoint.host,
                        username=credential.username,
                        password=credential.get_secret(),
                        port=(
                            endpoint.port or self.DEFAULT_API_PORT
                        ),
                        plaintext_login=True,
                    )

                    api = pool.get_api()

                    self.api = api
                    self.api_connection = pool

                    logger.info(
                        "Connected to MikroTik device %s "
                        "using endpoint %s.",
                        self.network_device.identifier,
                        endpoint.host,
                    )

                    return

                except Exception as exc:
                    logger.warning(
                        "MikroTik connection attempt failed for "
                        "device %s at endpoint %s: %s",
                        self.network_device.identifier,
                        endpoint.host,
                        exc,
                    )

                    errors.append(str(exc))

                    if pool is not None:
                        try:
                            pool.disconnect()
                        except Exception:
                            logger.exception(
                                "Failed to close unsuccessful "
                                "MikroTik API connection."
                            )

        raise NetworkDeviceConnectionError(
            "Unable to connect to MikroTik device. "
            + "; ".join(errors)
        )

    def enable_pppoe_secret(self, username: str) -> bool:
        return enable_ppp_secret(username, self.api)

    def disable_pppoe_secret(self, username: str) -> bool:
        return disable_ppp_secret(username, self.api)

    def disconnect_pppoe_session(self, username: str) -> bool:
        return disconnect_active_session(username, self.api)

    def provision_ipoe(self, identity, configuration) -> bool:
        raise NotImplementedError(
            "MikroTik IPoE provisioning is not implemented yet."
        )

    def deprovision_ipoe(self, identity, configuration) -> bool:
        raise NotImplementedError(
            "MikroTik IPoE deprovisioning is not implemented yet."
        )

    def provision_static(self, configuration) -> bool:
        raise NotImplementedError(
            "MikroTik static IP provisioning is not implemented yet."
        )

    def deprovision_static(self, configuration) -> bool:
        raise NotImplementedError(
            "MikroTik static IP deprovisioning is not implemented yet."
        )

    def close(self) -> None:
        if self.api_connection is not None:
            try:
                self.api_connection.disconnect()
            finally:
                self.api_connection = None
                self.api = None
