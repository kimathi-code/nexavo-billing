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
        "redeem/",
        views.voucher_redeem_view,
        name="redeem",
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
    path(
        "use/<str:token>/",
        views.device_handoff_view,
        name="device_handoff",
    ),
    path(
        "network/heartbeat/",
        views.network_heartbeat_view,
        name="network_heartbeat",
    ),
    path(
        "network/handoff/",
        views.network_handoff_view,
        name="network_handoff",
    ),
]
