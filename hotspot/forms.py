from django import forms

from common.phone import (
    is_valid_phone_number,
    normalize_phone_number,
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
