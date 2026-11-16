from django.db import models
from datetime import date, timedelta
from django.utils import timezone
from django.contrib.auth.models import User
from django.conf import settings


# Client model
class Client(models.Model):

    name = models.CharField(max_length=100)

    phone = models.CharField(max_length=20)

    email = models.EmailField(unique=True)

    account_number = models.CharField(
        max_length=20,
        unique=True
    )

    wallet_balance = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0
    )

    location = models.CharField(max_length=255)

    pppoe_username = models.CharField(
        max_length=100,
        blank=True,
        null=True
    )

    created_at = models.DateTimeField(auto_now_add=True)

    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name='clients_created'
    )

    updated_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='clients_updated'
    )



    def save(self, *args, **kwargs):

        if self.phone:

            phone = self.phone.strip()

            if phone.startswith('07'):

                self.phone = (
                    '+254' + phone[1:]
                )

            elif phone.startswith('254'):

                self.phone = (
                    '+' + phone
                )
        is_new = self.pk is None
        super().save(*args, **kwargs)

        if is_new and not self.account_number:

            self.account_number = f"NXV-{1000 + self.id}"

            super().save(update_fields=['account_number'])

    def __str__(self):

        return self.name
    

#PACKAGE MODEL
class Package(models.Model):
    name = models.CharField(max_length=100)
    speed = models.CharField(max_length=50)  # e.g. 10Mbps
    price = models.DecimalField(max_digits=8, decimal_places=2)
    duration_days = models.IntegerField()  # e.g. 30 days

    def __str__(self):
        return f"{self.name} - {self.speed}"


class ConnectionMode(models.TextChoices):
    PPPOE = "pppoe", "PPPoE"
    IPOE = "ipoe", "IPoE"
    STATIC = "static", "Static"


class ConnectionProvisioningStatus(models.TextChoices):
    PENDING = "pending", "Pending"
    PROVISIONED = "provisioned", "Provisioned"
    ERROR = "error", "Error"


class ConnectionIdentityType(models.TextChoices):
    PPPOE_USERNAME = (
        "pppoe_username",
        "PPPoE Username",
    )
    MAC_ADDRESS = (
        "mac_address",
        "MAC Address",
    )
    DHCP_CLIENT_ID = (
        "dhcp_client_id",
        "DHCP Client ID",
    )
    OPTION_82 = (
        "option82",
        "DHCP Option 82",
    )
    STATIC_IP = (
        "static_ip",
        "Static IP",
    )


class Connection(models.Model):
    subscription = models.OneToOneField(
        "Subscription",
        on_delete=models.CASCADE,
        related_name="connection",
    )

    provisioning_status = models.CharField(
        max_length=20,
        choices=ConnectionProvisioningStatus.choices,
        default=ConnectionProvisioningStatus.PENDING,
    )

    provisioning_error = models.TextField(
        blank=True,
        default="",
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    def __str__(self):
        return (
            f"{self.subscription.client.account_number} - "
            f"{self.subscription.get_connection_mode_display()}"
        )


class ConnectionIdentity(models.Model):
    connection = models.OneToOneField(
        Connection,
        on_delete=models.CASCADE,
        related_name="identity",
    )

    identity_type = models.CharField(
        max_length=30,
        choices=ConnectionIdentityType.choices,
    )

    username = models.CharField(
        max_length=100,
        blank=True,
        default="",
    )

    mac_address = models.CharField(
        max_length=17,
        blank=True,
        default="",
    )

    ip_address = models.GenericIPAddressField(
        blank=True,
        null=True,
    )

    dhcp_client_id = models.CharField(
        max_length=255,
        blank=True,
        default="",
    )

    circuit_id = models.CharField(
        max_length=255,
        blank=True,
        default="",
    )

    remote_id = models.CharField(
        max_length=255,
        blank=True,
        default="",
    )

    attributes = models.JSONField(
        default=dict,
        blank=True,
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    def clean(self):
        from django.core.exceptions import ValidationError
        import re

        errors = {}

        connection_mode = (
            self.connection.subscription.connection_mode
        )

        # -------------------------------------------------
        # Normalize and validate MAC address
        # -------------------------------------------------
        if self.mac_address:
            normalized_mac = re.sub(
                r"[^0-9A-Fa-f]",
                "",
                self.mac_address,
            )

            if len(normalized_mac) != 12:
                errors["mac_address"] = (
                    "MAC address must contain exactly 12 "
                    "hexadecimal characters."
                )
            elif not re.fullmatch(
                r"[0-9A-Fa-f]{12}",
                normalized_mac,
            ):
                errors["mac_address"] = (
                    "Invalid MAC address."
                )
            else:
                normalized_mac = normalized_mac.upper()
                self.mac_address = ":".join(
                    normalized_mac[i:i + 2]
                    for i in range(0, 12, 2)
                )

        # -------------------------------------------------
        # Validate identity against connection mode
        # -------------------------------------------------
        if connection_mode == ConnectionMode.PPPOE:
            if self.identity_type != (
                ConnectionIdentityType.PPPOE_USERNAME
            ):
                errors["identity_type"] = (
                    "PPPoE connections must use "
                    "PPPoE username identity."
                )

            if not self.username:
                errors["username"] = (
                    "PPPoE username is required."
                )

        elif connection_mode == ConnectionMode.IPOE:
            valid_types = {
                ConnectionIdentityType.MAC_ADDRESS,
                ConnectionIdentityType.DHCP_CLIENT_ID,
                ConnectionIdentityType.OPTION_82,
            }

            if self.identity_type not in valid_types:
                errors["identity_type"] = (
                    "IPoE connections must use MAC address, "
                    "DHCP Client ID, or Option 82 identity."
                )

            if (
                self.identity_type
                == ConnectionIdentityType.MAC_ADDRESS
                and not self.mac_address
            ):
                errors["mac_address"] = (
                    "MAC address is required for "
                    "MAC-based IPoE identity."
                )

            if (
                self.identity_type
                == ConnectionIdentityType.DHCP_CLIENT_ID
                and not self.dhcp_client_id
            ):
                errors["dhcp_client_id"] = (
                    "DHCP Client ID is required."
                )

            if (
                self.identity_type
                == ConnectionIdentityType.OPTION_82
                and not self.circuit_id
                and not self.remote_id
            ):
                errors["circuit_id"] = (
                    "At least a circuit ID or remote ID "
                    "is required for Option 82 identity."
                )

        elif connection_mode == ConnectionMode.STATIC:
            if self.identity_type != (
                ConnectionIdentityType.STATIC_IP
            ):
                errors["identity_type"] = (
                    "Static connections must use "
                    "static IP identity."
                )

            if not self.ip_address:
                errors["ip_address"] = (
                    "IP address is required for "
                    "static identity."
                )

        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return (
            f"{self.connection.subscription.client.account_number} - "
            f"{self.get_identity_type_display()}"
        )


class NetworkDeviceType(models.TextChoices):
    ROUTER = "router", "Router"
    OLT = "olt", "OLT"
    SWITCH = "switch", "Switch"
    ACCESS_POINT = "access_point", "Access Point"
    WIRELESS_STATION = "wireless_station", "Wireless Station / CPE"


class NetworkDeviceVendor(models.TextChoices):
    MIKROTIK = "mikrotik", "MikroTik"
    TP_LINK = "tp_link", "TP-Link"
    VSOL = "vsol", "V-SOL"
    UBIQUITI = "ubiquiti", "Ubiquiti"
    OTHER = "other", "Other"


class NetworkDevice(models.Model):
    identifier = models.CharField(
        max_length=64,
        unique=True,
    )
    name = models.CharField(
        max_length=100,
    )
    device_type = models.CharField(
        max_length=30,
        choices=NetworkDeviceType.choices,
    )
    vendor = models.CharField(
        max_length=30,
        choices=NetworkDeviceVendor.choices,
    )
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} ({self.identifier})"


class IPAllocationMode(models.TextChoices):
    DYNAMIC = "dynamic", "Dynamic"
    STATIC = "static", "Static"
    NONE = "none", "None"


class ConnectionConfiguration(models.Model):
    connection = models.OneToOneField(
        "Connection",
        on_delete=models.CASCADE,
        related_name="configuration",
    )
    network_device = models.ForeignKey(
        NetworkDevice,
        on_delete=models.PROTECT,
        related_name="connection_configurations",
    )
    service_vlan = models.PositiveIntegerField(
        null=True,
        blank=True,
    )
    ip_allocation_mode = models.CharField(
        max_length=20,
        choices=IPAllocationMode.choices,
        default=IPAllocationMode.DYNAMIC,
    )
    ip_address = models.GenericIPAddressField(
        null=True,
        blank=True,
    )
    subnet_prefix = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
    )
    gateway = models.GenericIPAddressField(
        null=True,
        blank=True,
    )
    dns_servers = models.JSONField(
        default=list,
        blank=True,
    )
    mtu = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
    )
    mss = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
    )
    routing_policy = models.CharField(
        max_length=100,
        blank=True,
        default="",
    )
    firewall_profile = models.CharField(
        max_length=100,
        blank=True,
        default="",
    )
    session_limit = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
    )
    attributes = models.JSONField(
        default=dict,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class ManagementProtocol(models.TextChoices):
    ROUTEROS_API = "routeros_api", "RouterOS API"
    SSH = "ssh", "SSH"
    SNMP = "snmp", "SNMP"
    NETCONF = "netconf", "NETCONF"
    REST_API = "rest_api", "REST API"

class CredentialType(models.TextChoices):
    USERNAME_PASSWORD = "username_password", "Username / Password"
    API_TOKEN = "api_token", "API Token"
    SSH_KEY = "ssh_key", "SSH Key"
    SNMP_COMMUNITY = "snmp_community", "SNMP Community"

class NetworkDeviceManagement(models.Model):
    network_device = models.ForeignKey(
        NetworkDevice,
        on_delete=models.CASCADE,
        related_name="management_endpoints",
    )

    host = models.CharField(
        max_length=255,
    )

    port = models.PositiveIntegerField(
        null=True,
        blank=True,
    )

    protocol = models.CharField(
        max_length=30,
        choices=ManagementProtocol.choices,
    )

    priority = models.PositiveSmallIntegerField(
        default=100,
    )

    active = models.BooleanField(
        default=True,
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )


class NetworkCredential(models.Model):
    name = models.CharField(max_length=100)

    credential_type = models.CharField(
        max_length=30,
        choices=CredentialType.choices,
    )

    username = models.CharField(
        max_length=255,
        blank=True,
        default="",
    )

    encrypted_secret = models.TextField(
        blank=True,
        default="",
    )

    active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def set_secret(self, value):
        """Encrypt a credential and assign it for database storage."""
        from services.credential_encryption import encrypt_secret

        if not isinstance(value, str):
            raise TypeError("Credential must be a string.")

        if not value:
            self.encrypted_secret = ""
            return

        self.encrypted_secret = encrypt_secret(value)

    def get_secret(self):
        """Return the decrypted credential."""
        from services.credential_encryption import decrypt_secret

        if not self.encrypted_secret:
            return ""

        return decrypt_secret(self.encrypted_secret)

    def __str__(self):
        return f"{self.name} ({self.get_credential_type_display()})"


class NetworkDeviceManagementCredential(models.Model):
    management_endpoint = models.ForeignKey(
        NetworkDeviceManagement,
        on_delete=models.CASCADE,
        related_name="credential_assignments",
    )

    credential = models.ForeignKey(
        NetworkCredential,
        on_delete=models.PROTECT,
        related_name="management_assignments",
    )

    priority = models.PositiveSmallIntegerField(default=100)

    active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["priority", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["management_endpoint", "credential"],
                name="unique_management_endpoint_credential",
            ),
        ]

    def __str__(self):
        return (
            f"{self.management_endpoint} - "
            f"{self.credential.name}"
        )


#SUBSCRIPTION MODEL
class Subscription(models.Model):
    client = models.ForeignKey(Client, on_delete=models.CASCADE)

    package = models.ForeignKey(
        Package,
        on_delete=models.CASCADE,
        null=True,
        blank=True
    )

    connection_mode = models.CharField(
        max_length=20,
        choices=ConnectionMode.choices,
        default=ConnectionMode.PPPOE,
    )

    amount = models.DecimalField(max_digits=8, decimal_places=2)

    start_date = models.DateField(auto_now_add=True)

    end_date = models.DateField(blank=True, null=True)

    status = models.CharField(
        max_length=20,
        choices=[
            ('active', 'Active'),
            ('expired', 'Expired'),
            ('suspended', 'Suspended'),
            ('inactive', 'Inactive')
        ],
        default='active'
    )

    def save(self, *args, **kwargs):

        if self.package:
            self.amount = self.package.price

            if not self.end_date:
                self.end_date = date.today() + timedelta(
                    days=self.package.duration_days
                )

        super().save(*args, **kwargs)

    def is_active(self):

        return (
            self.end_date
            and self.end_date >= date.today()
            and self.status == 'active'
        )

    def __str__(self):

        if self.package:
            return f"{self.client.name} - {self.package.name}"

        return f"{self.client.name} - No Package"


# SUBSCRIPTION EXTENSION LOG
class ExtensionLog(models.Model):

    subscription = models.ForeignKey(
        Subscription,
        on_delete=models.CASCADE,
        related_name='extension_logs'
    )

    client = models.ForeignKey(
        Client,
        on_delete=models.CASCADE,
        related_name='extension_logs'
    )

    days_added = models.PositiveIntegerField(
        help_text="Number of days added to the subscription."
    )

    previous_end_date = models.DateField(
        null=True,
        blank=True,
        help_text="Expiry date before the extension was applied."
    )

    new_end_date = models.DateField(
        help_text="New expiry date after the extension was applied."
    )

    reason = models.TextField(
        blank=True,
        null=True,
        help_text="Reason for the extension."
    )

    performed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='performed_extensions',
        help_text="Admin user who performed the extension."
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    class Meta:

        ordering = [
            "-created_at"
        ]

        verbose_name = "Extension Log"

        verbose_name_plural = "Extension Logs"

    def __str__(self):

        return (
            f"{self.client.name} - "
            f"{self.days_added} day extension - "
            f"{self.created_at}"
        )

  
#MIKROTIK LOG MODEL
class MikroTikLog(models.Model):

    ACTION_CHOICES = [
        ('activated', 'Activated'),
        ('disconnected', 'Disconnected'),
        ('error', 'Error'),
    ]

    client = models.ForeignKey(
        Client,
        on_delete=models.CASCADE
    )

    pppoe_username = models.CharField(max_length=100)

    action = models.CharField(
        max_length=20,
        choices=ACTION_CHOICES
    )

    message = models.TextField()

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):

        return (
            f"{self.client.name} - "
            f"{self.action} - "
            f"{self.created_at}"
        )


#NotificationLog model
class NotificationLog(models.Model):

    NOTIFICATION_TYPES = [
        ('expiring', 'Expiring'),
        ('expired', 'Expired'),
        ('suspended', 'Suspended'),
        ('payment_confirmation', 'Payment Confirmation'),
    ]

    client = models.ForeignKey(
        Client,
        on_delete=models.CASCADE
    )

    notification_type = models.CharField(
        max_length=20,
        choices=NOTIFICATION_TYPES
    )

    message = models.TextField()

    phone_number = models.CharField(
        max_length=20,
        blank=True,
        null=True
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )
    delivery_status = models.CharField(
        max_length=50,
        blank=True,
        null=True
    )

    gateway_message_id = models.CharField(
        max_length=255,
        blank=True,
        null=True
    )

    gateway_response = models.TextField(
        blank=True,
        null=True
    )

    def __str__(self):

        return (
            f"{self.client.name} - "
            f"{self.notification_type} - "
            f"{self.created_at}"
        )


#payment transaction model
class Payment(models.Model):

    PAYMENT_METHODS = [
        ('mpesa', 'M-Pesa'),
        ('cash', 'Cash'),
        ('bank', 'Bank'),
    ]

    client = models.ForeignKey(
        Client,
        on_delete=models.CASCADE
    )

    amount = models.DecimalField(
        max_digits=10,
        decimal_places=2
    )

    transaction_code = models.CharField(
        max_length=100,
        unique=True
    )

    account_reference = models.CharField(
        max_length=50,
        blank=True,
        null=True
    )

    payment_method = models.CharField(
        max_length=20,
        choices=PAYMENT_METHODS,
        default='mpesa'
    )

    created_at = models.DateTimeField(auto_now_add=True)

    status = models.CharField(
        max_length=20,
        choices=[
            ('pending', 'Pending'),
            ('completed', 'Completed'),
            ('underpaid', 'Underpaid'),
            ('credit', 'Credit'),
        ],
        default='pending'
    )

    
    def __str__(self):

        return (
            f"{self.client.name} - "
            f"{self.amount} - "
            f"{self.transaction_code}"
        )


#MPESA_TRANSACTION MODEL
class MpesaTransaction(models.Model):

    receipt_number = models.CharField(
        max_length=50,
        unique=True
    )

    account_reference = models.CharField(
        max_length=50
    )

    phone_number = models.CharField(
        max_length=20
    )

    amount = models.DecimalField(
        max_digits=10,
        decimal_places=2
    )

    raw_payload = models.JSONField(
        null=True,
        blank=True
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    callback_processed = models.BooleanField(
        default=False
    )

    processed_at = models.DateTimeField(
        null=True,
        blank=True
    )

    processing_status = models.CharField(
        max_length=20,
        default='pending'
    )

    def __str__(self):

        return (
            f"{self.receipt_number} - "
            f"{self.account_reference}"
        )


#STK PUSH TRANSACTION MODEL
class StkPushRequest(models.Model):

    merchant_request_id = models.CharField(
        max_length=255,
        unique=True
    )

    checkout_request_id = models.CharField(
        max_length=255,
        unique=True
    )

    account_reference = models.CharField(
        max_length=20,
        db_index=True
    )

    phone_number = models.CharField(
        max_length=20,
        db_index=True
    )

    amount = models.DecimalField(
        max_digits=10,
        decimal_places=2
    )

    status = models.CharField(
        max_length=20,
        choices=[
            ("pending", "Pending"),
            ("completed", "Completed"),
            ("failed", "Failed"),
            ("cancelled", "Cancelled"),
        ],
        default="pending",
        db_index=True
    )

    response_code = models.CharField(
        max_length=10,
        blank=True,
        null=True
    )

    response_description = models.TextField(
        blank=True,
        null=True
    )

    raw_response = models.JSONField(
        blank=True,
        null=True
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    updated_at = models.DateTimeField(
        auto_now=True
    )

    class Meta:

        ordering = ['-created_at']

        verbose_name = "STK Push Request"

        verbose_name_plural = "STK Push Requests"

    def __str__(self):

        return (
            f"{self.account_reference} | "
            f"KES {self.amount} | "
            f"{self.status}"
        )


#invoice model
class Invoice(models.Model):

    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('paid', 'Paid'),
        ('overdue', 'Overdue'),
    ]

    INVOICE_TYPES = [
        ('subscription', 'Subscription'),
        ('equipment', 'Equipment'),
        ('service', 'Service'),
        ('other', 'Other'),
    ]

    invoice_number = models.CharField(
        max_length=30,
        unique=True,
        blank=True
    )

    invoice_type = models.CharField(
        max_length=20,
        choices=INVOICE_TYPES,
        default='subscription'
    )

    client = models.ForeignKey(
        Client,
        on_delete=models.CASCADE
    )

    subscription = models.ForeignKey(
        Subscription,
        on_delete=models.CASCADE,
        null=True,
        blank=True
    )

    amount = models.DecimalField(
        max_digits=10,
        decimal_places=2
    )

    balance_due = models.DecimalField(
        max_digits=10,
        decimal_places=2
    )

    due_date = models.DateField()

    billing_period_start = models.DateField(
        null=True,
        blank=True
    )

    billing_period_end = models.DateField(
        null=True,
        blank=True
    )

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='pending'
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )
    amount_paid = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0
    )

    renewal_processed_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Timestamp when this subscription invoice triggered a renewal."
    )

    def save(self, *args, **kwargs):

        is_new = self.pk is None

        super().save(*args, **kwargs)

        if is_new and not self.invoice_number:

            self.invoice_number = (
                f"INV-{1000 + self.id}"
            )

            super().save(
                update_fields=['invoice_number']
            )

    def update_payment_status(self):

        self.balance_due = (
            self.amount - self.amount_paid
        )

        if self.balance_due <= 0:

            self.balance_due = 0

            self.status = 'paid'

        elif self.due_date < timezone.now().date():

            self.status = 'overdue'

        else:

            self.status = 'pending'

        self.save(
            update_fields=[
                'amount_paid',
                'balance_due',
                'status'
            ]
        )

    def __str__(self):

        return (
            f"{self.invoice_number} - "
            f"{self.client.name}"
        )


# invoice item model
class InvoiceItem(models.Model):
    ITEM_TYPES = [
        ("equipment", "Equipment"),
        ("service", "Service"),
        ("subscription", "Subscription"),
        ("other", "Other"),
    ]

    invoice = models.ForeignKey(
        Invoice,
        on_delete=models.CASCADE,
        related_name="items",
    )

    description = models.CharField(
        max_length=255
    )

    quantity = models.PositiveIntegerField(
        default=1
    )

    unit_price = models.DecimalField(
        max_digits=10,
        decimal_places=2
    )

    total = models.DecimalField(
        max_digits=10,
        decimal_places=2
    )

    item_type = models.CharField(
        max_length=20,
        choices=ITEM_TYPES,
        default="other",
    )

    def __str__(self):
        return (
            f"{self.description} - "
            f"{self.quantity} × {self.unit_price} = {self.total}"
        )


# PAYMENT ALLOCATION MODEL
class PaymentAllocation(models.Model):
    payment = models.ForeignKey(
        'Payment',
        on_delete=models.CASCADE,
        related_name="allocations"
    )
    invoice = models.ForeignKey(
        'Invoice',
        on_delete=models.CASCADE,
        related_name="payment_allocations"
    )
    amount = models.DecimalField(
        max_digits=10,
        decimal_places=2
    )
    allocated_at = models.DateTimeField(
        auto_now_add=True
    )
    # NEW: Reversal tracking fields
    is_reversed = models.BooleanField(
        default=False,
        db_index=True,
        help_text="Flag indicating if this allocation was reversed/unallocated."
    )
    reversed_at = models.DateTimeField(
        null=True,
        blank=True
    )
    reversal_reason = models.TextField(
        blank=True,
        null=True,
        help_text="Reason for unallocation or payment refund."
    )

    class Meta:
        ordering = ["-allocated_at"]
        verbose_name = "Payment Allocation"
        verbose_name_plural = "Payment Allocations"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(amount__gt=0),
                name="payment_allocation_amount_positive"
            )
        ]

    def __str__(self):
        status = " [REVERSED]" if self.is_reversed else ""
        return (
            f"{self.payment.transaction_code} -> "
            f"{self.invoice.invoice_number} - "
            f"KES {self.amount}{status}"
        )


# Wallet allocation model
class WalletAllocation(models.Model):

    client = models.ForeignKey(
        Client,
        on_delete=models.CASCADE,
        related_name="wallet_allocations"
    )

    invoice = models.ForeignKey(
        Invoice,
        on_delete=models.CASCADE,
        related_name="wallet_allocations"
    )

    amount = models.DecimalField(
        max_digits=10,
        decimal_places=2
    )

    allocated_at = models.DateTimeField(
        auto_now_add=True
    )

    # Reversal tracking
    is_reversed = models.BooleanField(
        default=False,
        db_index=True,
        help_text=(
            "Flag indicating whether this wallet allocation "
            "was reversed."
        )
    )

    reversed_at = models.DateTimeField(
        null=True,
        blank=True
    )

    reversal_reason = models.TextField(
        blank=True,
        null=True,
        help_text=(
            "Reason for reversing this wallet allocation."
        )
    )

    class Meta:

        ordering = ["-allocated_at"]

        verbose_name = "Wallet Allocation"
        verbose_name_plural = "Wallet Allocations"

        constraints = [
            models.CheckConstraint(
                condition=models.Q(amount__gt=0),
                name="wallet_allocation_amount_positive"
            )
        ]

    def __str__(self):

        status = (
            " [REVERSED]"
            if self.is_reversed
            else ""
        )

        return (
            f"{self.client.account_number} -> "
            f"{self.invoice.invoice_number} - "
            f"KES {self.amount}{status}"
        )
