from django import forms

from common.phone import (
    is_valid_phone_number,
    normalize_phone_number,
)

from hotspot.models import HotspotVoucher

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
