from django import forms

from clients.models import NetworkDevice
from common.phone import (
    is_valid_phone_number,
    normalize_phone_number,
)

from hotspot.models import (
    HotspotVoucher,
    HotspotLocation
)

class HotspotPurchaseForm(forms.Form):
    phone_number = forms.CharField(
        label="M-Pesa phone number",
        max_length=20,
        widget=forms.TextInput(
            attrs={
                "class": "form-control form-control-lg",
                "type": "tel",
                "inputmode": "tel",
                "autocomplete": "tel",
                "placeholder": "07XXXXXXXX",
            }
        ),
    )

    def clean_phone_number(self):
        phone = self.cleaned_data["phone_number"].strip()

        normalized_phone = normalize_phone_number(phone)

        if not is_valid_phone_number(normalized_phone):
            raise forms.ValidationError(
                "Enter a valid Kenyan phone number."
            )

        return normalized_phone


class HotspotVoucherForm(forms.Form):
    voucher_code = forms.CharField(
        label="Voucher code",
        max_length=30,
        widget=forms.TextInput(
            attrs={
                "class": "form-control form-control-lg text-center font-monospace",
                "autocomplete": "off",
                "autocapitalize": "characters",
                "spellcheck": "false",
                "placeholder": "NXV-HS-XXXXXXXX",
            }
        ),
    )

    def clean_voucher_code(self):
        code = self.cleaned_data["voucher_code"].strip().upper()

        try:
            voucher = HotspotVoucher.objects.select_related("plan").get(
                code=code
            )
        except HotspotVoucher.DoesNotExist:
            raise forms.ValidationError(
                "We could not find a voucher with that code."
            )

        if voucher.status == "expired":
            raise forms.ValidationError(
                "This voucher has expired."
            )

        if voucher.status == "disabled":
            raise forms.ValidationError(
                "This voucher is no longer available."
            )

        self.voucher = voucher
        return code


class HotspotNetworkDeviceProvisioningForm(forms.Form):
    network_device = forms.ModelChoiceField(
        label="General network device",
        queryset=NetworkDevice.objects.none(),
        help_text="Select an existing active network device that is not yet linked to Hotspot.",
    )

    identifier = forms.CharField(
        label="Hotspot device identifier",
        max_length=64,
        help_text="Example: H-NXV-CCR2004",
    )

    name = forms.CharField(
        label="Hotspot device name",
        max_length=150,
    )

    location = forms.ModelChoiceField(
        label="Hotspot location",
        queryset=HotspotLocation.objects.none(),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields["network_device"].queryset = (
            NetworkDevice.objects.filter(
                active=True,
                hotspot_device__isnull=True,
            ).order_by("name")
        )

        self.fields["location"].queryset = (
            HotspotLocation.objects.filter(
                active=True,
            ).order_by("name")
        )

    def clean_identifier(self):
        identifier = self.cleaned_data["identifier"].strip().lower()

        if not identifier:
            raise forms.ValidationError(
                "A Hotspot device identifier is required."
            )

        return identifier

    def clean_name(self):
        name = self.cleaned_data["name"].strip()

        if not name:
            raise forms.ValidationError(
                "A Hotspot device name is required."
            )

        return name
