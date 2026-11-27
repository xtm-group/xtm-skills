from django.contrib import messages
from django.shortcuts import redirect, render

from store.forms import CheckoutForm


def checkout(request):
    form = CheckoutForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        messages.success(request, "Your order was placed.")
        return redirect("checkout")
    return render(request, "store/checkout.html", {"form": form})
