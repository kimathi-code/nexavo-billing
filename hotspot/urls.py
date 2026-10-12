from django.urls import path

from . import views


app_name = "hotspot"


urlpatterns = [
    path(
        "",
        views.plans_view,
        name="plans",
    ),
    path(
        "buy/<int:plan_id>/",
        views.purchase_view,
        name="purchase",
    ),
    path(
        "payment/<str:reference>/status/",
        views.payment_status_view,
        name="payment_status",
    ),
    path(
        "voucher/<str:reference>/",
        views.voucher_view,
        name="voucher",
    ),

]
