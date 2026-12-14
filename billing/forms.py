from django import forms
from appointments.services import normalize_brazilian_phone

class CheckoutEmailForm(forms.Form):
    email = forms.EmailField(
        label="E-mail",
        max_length=254,
        widget=forms.EmailInput(
            attrs={
                "autocomplete": "email",
                "placeholder": "suaempresa@avisanozap.com.br",
            }
        ),
    )
    whatsapp_number = forms.CharField(
        label="WhatsApp com DDD",
        max_length=20,
        help_text="Informe um número brasileiro com DDD.",
    )
    coupon_code = forms.CharField(
        label="Cupom de desconto",
        max_length=40,
        required=False,
        help_text="Opcional. Um cupom por compra, sem acumular.",
        widget=forms.TextInput(
            attrs={
                "autocomplete": "off",
                "placeholder": "Ex.: NATAL30",
                "style": "text-transform: uppercase",
            }
        ),
    )

    def clean_coupon_code(self):
        return self.cleaned_data["coupon_code"].strip().upper()

    def clean_email(self):
        return self.cleaned_data["email"].strip().lower()

    def clean_whatsapp_number(self):
        number = self.cleaned_data["whatsapp_number"]

        try:
            return normalize_brazilian_phone(number)
        except ValueError as exc:
            raise forms.ValidationError(
                "Informe um número de WhatsApp válido com DDD."
            ) from exc
