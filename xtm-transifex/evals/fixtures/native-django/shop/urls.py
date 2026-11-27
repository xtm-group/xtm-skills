from django.urls import path

from store import views

urlpatterns = [
    path("checkout/", views.checkout, name="checkout"),
]
