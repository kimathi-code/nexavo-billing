
from abc import ABC, abstractmethod


class NetworkDeviceAdapter(ABC):
    """
    Common interface for network device adapters.

    Vendor-specific implementations must provide the operations
    required to manage PPPoE, IPoE and Static subscribers.
    """

    @abstractmethod
    def enable_pppoe_secret(self, username: str) -> bool:
        """Enable a PPPoE subscriber."""
        raise NotImplementedError

    @abstractmethod
    def disable_pppoe_secret(self, username: str) -> bool:
        """Disable a PPPoE subscriber."""
        raise NotImplementedError

    @abstractmethod
    def disconnect_pppoe_session(self, username: str) -> bool:
        """Disconnect an active PPPoE session."""
        raise NotImplementedError

    @abstractmethod
    def provision_ipoe(self, identity, configuration) -> bool:
        """Provision an IPoE subscriber."""
        raise NotImplementedError

    @abstractmethod
    def deprovision_ipoe(self, identity, configuration) -> bool:
        """Deprovision an IPoE subscriber."""
        raise NotImplementedError

    @abstractmethod
    def provision_static(self, configuration) -> bool:
        """Provision a static IP subscriber."""
        raise NotImplementedError

    @abstractmethod
    def deprovision_static(self, configuration) -> bool:
        """Deprovision a static IP subscriber."""
        raise NotImplementedError

    @abstractmethod
    def close(self) -> None:
        """Release the network device connection."""
        raise NotImplementedError
