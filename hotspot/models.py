import re
import uuid
import secrets
import string
from django.core.exceptions import ValidationError

from django.db import (
    IntegrityError,
    models,
    transaction,
)


# Hotspot location model

# A voucher will not belong permanently to a location.
class HotspotLocation(models.Model):
    name = models.CharField(max_length=150)
    description = models.TextField(blank=True)
    address = models.CharField(max_length=255, blank=True)
    active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "Hotspot Location"
        verbose_name_plural = "Hotspot Locations"

    def __str__(self):
        return self.name


# Hotspot network device model
class HotspotNetworkDevice(models.Model):
    """
    A trusted Nexavo network device that is allowed to communicate
    with the Django Hotspot network-handoff endpoint.
    """

    identifier = models.CharField(
        max_length=64,
        unique=True,
        help_text=(
            "Stable identifier used to identify this network device "
            "when authenticating with Nexavo Core."
        ),
    )

    name = models.CharField(
        max_length=150,
        help_text="Human-readable name for this network device.",
    )

    location = models.ForeignKey(
        HotspotLocation,
        on_delete=models.PROTECT,
        related_name="network_devices",
    )

    network_device = models.OneToOneField(
        "clients.NetworkDevice",
        on_delete=models.PROTECT,
        related_name="hotspot_device",
        null=True,
        blank=True,
    )

    secret_hash = models.CharField(
        max_length=128,
        editable=False,
        help_text="Hashed network authentication secret.",
    )

    active = models.BooleanField(
        default=True,
        help_text=(
            "Inactive devices cannot authenticate with the "
            "network handoff endpoint."
        ),
    )

    last_seen_at = models.DateTimeField(
        null=True,
        blank=True,
        editable=False,
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    class Meta:
        ordering = ["name"]
        verbose_name = "Hotspot Network Device"
        verbose_name_plural = "Hotspot Network Devices"

    def __str__(self):
        return f"{self.name} ({self.identifier})"


class HotspotDeviceHandoff(models.Model):
    """
    Persistent state for a customer's Hotspot
    'Use on This Device' handoff.

    The network device is unknown when the handoff
    is first created and is assigned later when the
    trusted MikroTik identifies the connecting device.
    """

    STATUS_PENDING = "pending"
    STATUS_CONSUMED = "consumed"

    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending"),
        (STATUS_CONSUMED, "Consumed"),
    ]

    handoff_id = models.UUIDField(
        default=uuid.uuid4,
        unique=True,
        editable=False,
    )

    purchase = models.ForeignKey(
        "HotspotPurchase",
        on_delete=models.PROTECT,
        related_name="device_handoffs",
    )

    network_device = models.ForeignKey(
        "HotspotNetworkDevice",
        on_delete=models.PROTECT,
        related_name="device_handoffs",
        null=True,
        blank=True,
    )

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_PENDING,
    )

    mac_address = models.CharField(
        max_length=17,
        blank=True,
    )

    ip_address = models.GenericIPAddressField(
        null=True,
        blank=True,
    )

    hotspot_server = models.CharField(
        max_length=100,
        blank=True,
    )

    interface_name = models.CharField(
        max_length=100,
        blank=True,
    )

    vlan_id = models.CharField(
        max_length=50,
        blank=True,
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    consumed_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Hotspot Device Handoff"
        verbose_name_plural = "Hotspot Device Handoffs"

    def __str__(self):
        return (
            f"{self.handoff_id} - "
            f"{self.purchase.payment_reference} - "
            f"{self.status}"
        )


# Hotspot plan model
# plan can be either "time" or "data".
class HotspotPlan(models.Model):
    name = models.CharField(max_length=100)

    price = models.DecimalField(
        max_digits=10,
        decimal_places=2
    )

    duration_minutes = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Maximum duration of the plan in minutes."
    )

    data_limit_mb = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Maximum data allowance in MB."
    )

    download_speed_kbps = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Download speed limit in Kbps."
    )

    upload_speed_kbps = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Upload speed limit in Kbps."
    )

    simultaneous_devices = models.PositiveIntegerField(
        default=1,
        help_text="Maximum number of devices allowed at the same time."
    )

    active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["price", "name"]
        verbose_name = "Hotspot Plan"
        verbose_name_plural = "Hotspot Plans"

    def __str__(self):
        return f"{self.name} - KES {self.price}"


# HotspotVoucher model
class HotspotVoucher(models.Model):
    STATUS_CHOICES = [
        ("generated", "Generated"),
        ("active", "Active"),
        ("expired", "Expired"),
        ("disabled", "Disabled"),
    ]

    code = models.CharField(
        max_length=100,
        unique=True,
        editable=False,
    )

    plan = models.ForeignKey(
        HotspotPlan,
        on_delete=models.PROTECT,
        related_name="vouchers"
    )

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="generated",
    )

    activated_at = models.DateTimeField(
        null=True,
        blank=True,
        editable=False,
    )

    expires_at = models.DateTimeField(
        null=True,
        blank=True,
        editable=False,
    )

    bound_mac = models.CharField(
        max_length=17,
        blank=True,
        null=True,
        editable=False,
        help_text="Device MAC address permanently bound while the voucher is active."
    )

    data_used_mb = models.PositiveIntegerField(
        default=0,
        editable=False,
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Hotspot Voucher"
        verbose_name_plural = "Hotspot Vouchers"
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(status="generated", activated_at__isnull=True)
                    & models.Q(expires_at__isnull=True)
                )
                | (
                    models.Q(
                        status__in=["active", "expired"],
                        activated_at__isnull=False,
                        expires_at__isnull=False,
                    )
                )
                | models.Q(status="disabled"),
                name="hotspot_voucher_valid_activation_state",
            ),
        ]

    def __str__(self):
        return self.code

    @staticmethod
    def generate_code():
        alphabet = string.ascii_uppercase + string.digits

        while True:
            part_one = "".join(
                secrets.choice(alphabet)
                for _ in range(4)
            )
            part_two = "".join(
                secrets.choice(alphabet)
                for _ in range(4)
            )

            code = f"NXV-HS-{part_one}-{part_two}"

            if not HotspotVoucher.objects.filter(code=code).exists():
                return code

    @staticmethod
    def normalize_mac(mac_address):
        if not mac_address:
            raise ValueError("MAC address is required.")

        mac = mac_address.strip().upper()

        # Accept:
        # AA:BB:CC:DD:EE:FF
        # AA-BB-CC-DD-EE-FF
        # AABBCCDDEEFF
        mac = re.sub(r"[:-]", "", mac)

        if not re.fullmatch(r"[0-9A-F]{12}", mac):
            raise ValueError("Invalid MAC address.")

        return ":".join(
            mac[i:i + 2]
            for i in range(0, 12, 2)
        )

    def clean(self):
        super().clean()

        if self.status == "generated":
            if self.activated_at is not None:
                raise ValidationError(
                    "A generated voucher cannot have an activation time."
                )

            if self.expires_at is not None:
                raise ValidationError(
                    "A generated voucher cannot have an expiry time."
                )

            if self.bound_mac:
                raise ValidationError(
                    "A generated voucher cannot have a bound MAC address."
                )

        if self.status in ["active", "expired"]:
            if self.activated_at is None:
                raise ValidationError(
                    "An active or expired voucher must have an activation time."
                )

            if self.expires_at is None:
                raise ValidationError(
                    "An active or expired voucher must have an expiry time."
                )

            if not self.bound_mac:
                raise ValidationError(
                    "An active or expired voucher must have a bound MAC address."
                )

            self.bound_mac = self.normalize_mac(self.bound_mac)

    def save(self, *args, **kwargs):
        if not self.code:
            self.code = self.generate_code()

        if self.bound_mac:
            self.bound_mac = self.normalize_mac(self.bound_mac)

        # Protect an existing voucher's original MAC binding.
        if self.pk:
            original_mac = (
                type(self).objects
                .filter(pk=self.pk)
                .values_list("bound_mac", flat=True)
                .first()
            )

            if original_mac and self.bound_mac != original_mac:
                raise ValidationError(
                    "A voucher's bound MAC address cannot be changed or cleared."
                )

        self.full_clean()

        super().save(*args, **kwargs)

# Hotspot purchase model
class HotspotPurchase(models.Model):
    PAYMENT_METHODS = [
        ("mpesa", "M-Pesa"),
        ("cash", "Cash"),
    ]

    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("paid", "Paid"),
        ("failed", "Failed"),
        ("cancelled", "Cancelled"),
    ]

    # Added payment_reference field
    payment_reference = models.CharField(
        max_length=20,
        unique=True,
        editable=False,
        blank=True,
        null=True
    )

    plan = models.ForeignKey(
        HotspotPlan,
        on_delete=models.PROTECT,
        related_name="purchases"
    )

    voucher = models.OneToOneField(
        HotspotVoucher,
        on_delete=models.PROTECT,
        related_name="purchase",
        null=True,
        blank=True
    )

    phone_number = models.CharField(
        max_length=20,
        blank=True,
        null=True
    )

    amount = models.DecimalField(
        max_digits=10,
        decimal_places=2
    )

    payment_method = models.CharField(
        max_length=20,
        choices=PAYMENT_METHODS
    )

    transaction_reference = models.CharField(
        max_length=100,
        unique=True,
        null=True,
        blank=True
    )

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="pending"
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    paid_at = models.DateTimeField(
        null=True,
        blank=True
    )

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Hotspot Purchase"
        verbose_name_plural = "Hotspot Purchases"

    def __str__(self):
        return (
            f"{self.payment_reference or 'Pending'} - "
            f"{self.plan.name} (KES {self.amount})"
        )

    # Generate a unique payment reference for each purchase
    @staticmethod
    def generate_payment_reference():
        """
        Generates a unique reference in the format:
        HS-8F3K92LM
        """
        alphabet = string.ascii_uppercase + string.digits

        while True:
            random_str = "".join(
                secrets.choice(alphabet)
                for _ in range(8)
            )
            reference = f"HS-{random_str}"

            if not HotspotPurchase.objects.filter(
                payment_reference=reference
            ).exists():
                return reference

    def save(self, *args, **kwargs):
        if self.payment_reference:
            super().save(*args, **kwargs)
            return

        for _ in range(10):
            self.payment_reference = self.generate_payment_reference()

            try:
                with transaction.atomic():
                    super().save(*args, **kwargs)
                return
            except IntegrityError:
                self.payment_reference = None

        raise IntegrityError(
            "Unable to generate a unique Hotspot payment reference "
            "after multiple attempts."
        )

# Hotspot session model
class HotspotSession(models.Model):
    voucher = models.ForeignKey(
        HotspotVoucher,
        on_delete=models.PROTECT,
        related_name="sessions"
    )

    location = models.ForeignKey(
        HotspotLocation,
        on_delete=models.PROTECT,
        related_name="sessions"
    )

    network_device = models.ForeignKey(
        HotspotNetworkDevice,
        on_delete=models.PROTECT,
        related_name="sessions",
        null=True,
        blank=True,
    )

    username = models.CharField(
        max_length=100,
        blank=True,
        null=True
    )

    mac_address = models.CharField(
        max_length=17
    )

    ip_address = models.GenericIPAddressField(
        blank=True,
        null=True
    )

    started_at = models.DateTimeField()

    last_seen = models.DateTimeField(
        null=True,
        blank=True,
    )

    ended_at = models.DateTimeField(
        blank=True,
        null=True
    )

    bytes_in = models.BigIntegerField(
        default=0
    )

    bytes_out = models.BigIntegerField(
        default=0
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    class Meta:
        ordering = ["-started_at"]
        verbose_name = "Hotspot Session"
        verbose_name_plural = "Hotspot Sessions"

        constraints = [
            models.UniqueConstraint(
                fields=["voucher"],
                condition=models.Q(ended_at__isnull=True),
                name="unique_active_hotspot_session_per_voucher",
            ),
        ]

    def __str__(self):
        return f"{self.voucher.code} - {self.mac_address}"


# Hotspot notification log model
class HotspotNotificationLog(models.Model):
    NOTIFICATION_TYPES = [
        ("voucher_sms", "Voucher SMS"),
    ]

    DELIVERY_STATUSES = [
        ("sent", "Sent"),
        ("failed", "Failed"),
    ]

    purchase = models.ForeignKey(
        HotspotPurchase,
        on_delete=models.PROTECT,
        related_name="notification_logs",
    )

    notification_type = models.CharField(
        max_length=30,
        choices=NOTIFICATION_TYPES,
    )

    message = models.TextField()

    phone_number = models.CharField(
        max_length=20,
    )

    delivery_status = models.CharField(
        max_length=20,
        choices=DELIVERY_STATUSES,
    )

    gateway_message_id = models.CharField(
        max_length=255,
        blank=True,
        null=True,
    )

    gateway_response = models.TextField(
        blank=True,
        null=True,
    )

    sent_at = models.DateTimeField(
        blank=True,
        null=True,
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Hotspot Notification Log"
        verbose_name_plural = "Hotspot Notification Logs"
        constraints = [
            models.UniqueConstraint(
                fields=[
                    "purchase",
                    "notification_type",
                ],
                name="unique_hotspot_purchase_notification",
            ),
        ]

    def __str__(self):
        return (
            f"{self.purchase.payment_reference} - "
            f"{self.notification_type} - "
            f"{self.delivery_status}"
        )
