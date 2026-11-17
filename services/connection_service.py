import logging

from django.db import transaction

from django.core.exceptions import ObjectDoesNotExist

from clients.models import (
    ConnectionIdentityType,
    ConnectionMode,
    ConnectionProvisioningStatus,
    Connection,
    ConnectionIdentity,
    ConnectionConfiguration,
)

from services.adapters.factory import get_network_device_adapter

logger = logging.getLogger(__name__)

def ensure_connection(subscription, network_device=None):
    """
    Ensure that a Subscription has its persistent technical Connection.

    This function creates the Connection and its ConnectionIdentity when
    they do not already exist.

    A ConnectionConfiguration is created only when a NetworkDevice is
    explicitly supplied.

    Actual network provisioning is deliberately left to
    reconcile_connection().
    """
    try:
        connection = subscription.connection
    except Connection.DoesNotExist:
        connection = Connection.objects.create(
            subscription=subscription,
            provisioning_status=ConnectionProvisioningStatus.PENDING,
        )

    try:
        connection.identity
    except ConnectionIdentity.DoesNotExist:
        connection_mode = subscription.connection_mode

        if connection_mode == ConnectionMode.PPPOE:
            identity_type = ConnectionIdentityType.PPPOE_USERNAME

            # Temporary migration compatibility:
            # existing PPPoE usernames still live on Client.
            username = subscription.client.pppoe_username or ""

            ConnectionIdentity.objects.create(
                connection=connection,
                identity_type=identity_type,
                username=username,
            )

        elif connection_mode == ConnectionMode.IPOE:
            ConnectionIdentity.objects.create(
                connection=connection,
                identity_type=ConnectionIdentityType.MAC_ADDRESS,
            )

        elif connection_mode == ConnectionMode.STATIC:
            ConnectionIdentity.objects.create(
                connection=connection,
                identity_type=ConnectionIdentityType.STATIC_IP,
            )

        else:
            raise ValueError(
                f"Unsupported connection mode: "
                f"{subscription.connection_mode}"
            )

    if network_device is not None:
        try:
            connection.configuration
        except ConnectionConfiguration.DoesNotExist:
            ConnectionConfiguration.objects.create(
                connection=connection,
                network_device=network_device,
            )

    return connection

@transaction.atomic
def create_subscription_with_connection(subscription):
    """
    Create a Subscription and guarantee that its technical Connection
    is created successfully before the transaction commits.

    If Connection creation fails, the Subscription creation is rolled back.
    """
    subscription.save()

    try:
        ensure_connection(subscription)
    except Exception:
        logger.exception(
            "Failed to create Connection for Subscription %s.",
            subscription.id,
        )
        raise

    return subscription


def reconcile_connection(connection) -> bool:
    """
    Reconcile a connection's network state with its subscription state.

    Returns:
        bool: True when the desired network state was successfully applied.
        False otherwise.
    """
    try:
        subscription = connection.subscription

        handler = _get_reconciliation_handler(
            subscription.connection_mode
        )

        return handler(connection)

    except Exception as exc:
        logger.exception(
            "Connection reconciliation failed for connection %s.",
            connection.id,
        )
        _mark_error(connection, str(exc))
        return False


def _get_reconciliation_handler(connection_mode):
    """
    Return the reconciliation handler for a connection mode.

    Only PPPoE is currently implemented. IPoE and Static will be
    added in later phases.
    """
    if connection_mode == ConnectionMode.PPPOE:
        return _reconcile_pppoe

    raise ValueError(
        f"Unsupported connection mode: {connection_mode}"
    )


def _reconcile_pppoe(connection) -> bool:
    """
    Reconcile a PPPoE connection using its ConnectionIdentity
    and assigned NetworkDevice adapter.
    """
    try:
        identity = connection.identity
    except ObjectDoesNotExist:
        _mark_error(
            connection,
            "PPPoE connection has no connection identity.",
        )
        return False

    if identity.identity_type != ConnectionIdentityType.PPPOE_USERNAME:
        _mark_error(
            connection,
            "PPPoE connection must use PPPoE username identity.",
        )
        return False

    if not identity.username:
        _mark_error(
            connection,
            "PPPoE connection identity has no username.",
        )
        return False

    username = identity.username
    subscription = connection.subscription

    # A PPPoE connection must have an explicitly assigned device.
    try:
        configuration = connection.configuration
    except ObjectDoesNotExist:
        _mark_error(
            connection,
            "PPPoE connection has no device configuration.",
        )
        return False

    network_device = configuration.network_device

    adapter = None

    try:
        adapter = get_network_device_adapter(network_device)

        if subscription.status == "active":
            enabled = adapter.enable_pppoe_secret(username)

            if enabled is False:
                _mark_error(
                    connection,
                    f"Failed to enable PPP secret for '{username}'.",
                )
                return False

            adapter.disconnect_pppoe_session(username)

        else:
            disabled = adapter.disable_pppoe_secret(username)

            if disabled is False:
                _mark_error(
                    connection,
                    f"Failed to disable PPP secret for '{username}'.",
                )
                return False

        connection.provisioning_status = (
            ConnectionProvisioningStatus.PROVISIONED
        )
        connection.provisioning_error = ""
        connection.save(
            update_fields=[
                "provisioning_status",
                "provisioning_error",
                "updated_at",
            ]
        )

        return True

    except Exception as exc:
        logger.exception(
            "PPPoE reconciliation failed for username '%s'.",
            username,
        )
        _mark_error(connection, str(exc))
        return False

    finally:
        if adapter is not None:
            try:
                adapter.close()
            except Exception:
                logger.exception(
                    "Failed to close network device adapter "
                    "for PPPoE username '%s'.",
                    username,
                )


def _mark_error(connection, message: str) -> None:
    """
    Mark a connection as being in an error state.
    """
    connection.provisioning_status = ConnectionProvisioningStatus.ERROR
    connection.provisioning_error = message[:255]

    connection.save(
        update_fields=[
            "provisioning_status",
            "provisioning_error",
            "updated_at",
        ]
    )

