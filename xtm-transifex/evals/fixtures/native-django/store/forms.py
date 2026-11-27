from django import forms


class CheckoutForm(forms.Form):
    name = forms.CharField(label="Full name", max_length=100)
