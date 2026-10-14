from django.http import JsonResponse
from django.shortcuts import (
    render,
    get_object_or_404,
)

from services.mpesa_service import MpesaService

from .forms import (
    HotspotPurchaseForm,
    HotspotVoucherForm,
)

from .models import (
    HotspotPlan,
    HotspotPurchase,
)

from .services.purchase_service import (
    create_hotspot_purchase,
    PurchaseServiceError,
)

from .services.device_handoff_service import (
    DeviceHandoffError,
    create_device_handoff_token,
    verify_device_handoff_token,
)

def _format_duration(minutes):
    """Return a human-readable duration for a time-based plan."""
    if not minutes:
        return None

    days, remainder = divmod(minutes, 1440)
    hours, remaining_minutes = divmod(remainder, 60)

    if days and not hours and not remaining_minutes:
        return f"{days} day" if days == 1 else f"{days} days"

    if hours and not remaining_minutes:
        return f"{hours} hour" if hours == 1 else f"{hours} hours"

    parts = []

    if days:
        parts.append(f"{days} day" if days == 1 else f"{days} days")

    if hours:
        parts.append(f"{hours} hour" if hours == 1 else f"{hours} hours")

    if remaining_minutes:
        parts.append(
            f"{remaining_minutes} minute"
            if remaining_minutes == 1
            else f"{remaining_minutes} minutes"
        )

    return " ".join(parts)


def _format_data_limit(data_limit_mb):
    """Return a human-readable data allowance."""
    if data_limit_mb is None:
        return None

    if data_limit_mb >= 1024 and data_limit_mb % 1024 == 0:
        gb = data_limit_mb // 1024
        return f"{gb} GB"

    return f"{data_limit_mb} MB"


def plans_view(request):
    plans = HotspotPlan.objects.filter(
        active=True
    )

    for plan in plans:
        plan.display_duration = _format_duration(
            plan.duration_minutes
        )
        plan.display_data_limit = _format_data_limit(
            plan.data_limit_mb
        )

    return render(
        request,
        "hotspot/plans.html",
        {
            "plans": plans,
        },
    )


def _mask_phone_number(phone_number):
    """Return a masked Kenyan phone number for display."""
    if not phone_number:
        return ""

    return f"••••••••{phone_number[-4:]}"


def purchase_view(request, plan_id):
    plan = get_object_or_404(
        HotspotPlan,
        pk=plan_id,
        active=True,
    )

    plan.display_duration = _format_duration(
        plan.duration_minutes
    )
    plan.display_data_limit = _format_data_limit(
        plan.data_limit_mb
    )

    if request.method == "POST":
        form = HotspotPurchaseForm(request.POST)

        if form.is_valid():
            try:
                purchase = create_hotspot_purchase(
                    plan=plan,
                    payment_method="mpesa",
                    phone_number=form.cleaned_data["phone_number"],
                )

                mpesa_service = MpesaService()

                stk_result = mpesa_service.initiate_stk_push(
                    amount=purchase.amount,
                    phone_number=purchase.phone_number,
                    account_reference=purchase.payment_reference,
                    transaction_description="Nexavo Hotspot",
                )

            except PurchaseServiceError as exc:
                form.add_error(None, str(exc))

            else:
                if stk_result["success"]:
                    return render(
                        request,
                        "hotspot/payment_waiting.html",
                    
                        {
                            "purchase": purchase,
                            "stk_request": stk_result["stk_request"],
                            "masked_phone": _mask_phone_number(
                                purchase.phone_number
                            ),
                        }
                    )
                form.add_error(
                    None,
                    "We could not initiate the M-Pesa payment request. "
                    "Please try again.",
                )

    else:
        form = HotspotPurchaseForm()

    return render(
        request,
        "hotspot/purchase.html",
        {
            "plan": plan,
            "form": form,
        },
    )

def voucher_redeem_view(request):
    if request.method == "POST":
        form = HotspotVoucherForm(request.POST)

        if form.is_valid():
            voucher = form.voucher

            return render(
                request,
                "hotspot/redeem_ready.html",
                {
                    "voucher": voucher,
                },
            )
    else:
        form = HotspotVoucherForm()

    return render(
        request,
        "hotspot/redeem.html",
        {
            "form": form,
        },
    )

def payment_status_view(request, reference):
    purchase = get_object_or_404(
        HotspotPurchase,
        payment_reference=reference,
    )

    return JsonResponse({
        "status": purchase.status,
    })

def voucher_view(request, reference):
    purchase = get_object_or_404(
        HotspotPurchase.objects.select_related(
            "plan",
            "voucher",
        ),
        payment_reference=reference,
    )

    if purchase.status != "paid" or not purchase.voucher:
        return render(
            request,
            "hotspot/voucher_unavailable.html",
            {
                "purchase": purchase,
            },
            status=404,
        )

    try:
        device_handoff_token = create_device_handoff_token(
            purchase
        )
    except DeviceHandoffError:
        device_handoff_token = None

    return render(
        request,
        "hotspot/voucher.html",
        {
            "purchase": purchase,
            "voucher": purchase.voucher,
            "device_handoff_token": device_handoff_token,
        },
    )

def device_handoff_view(request, token):
    """
    Handle the 'Use on this device' Hotspot handoff.

    This stage verifies the signed purchase handoff but does not
    activate the voucher because a normal browser request cannot
    authoritatively provide the device MAC address.

    Network-aware activation will be connected later through the
    captive portal / MikroTik integration.
    """
    try:
        payload = verify_device_handoff_token(token)
    except DeviceHandoffError as exc:
        return render(
            request,
            "hotspot/device_handoff_unavailable.html",
            {
                "message": str(exc),
            },
            status=400,
        )

    purchase = get_object_or_404(
        HotspotPurchase.objects.select_related(
            "plan",
            "voucher",
        ),
        pk=payload["purchase_id"],
    )

    if (
        purchase.status != "paid"
        or not purchase.voucher
    ):
        return render(
            request,
            "hotspot/device_handoff_unavailable.html",
            {
                "message": (
                    "This Hotspot purchase is not ready "
                    "for device activation."
                ),
            },
            status=400,
        )

    return render(
        request,
        "hotspot/device_handoff.html",
        {
            "purchase": purchase,
            "voucher": purchase.voucher,
        },
    )
