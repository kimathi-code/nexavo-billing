import json
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt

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

from .services.network_handoff_service import (
    NetworkHandoffAuthenticationError,
    NetworkHandoffValidationError,
    process_network_handoff,
)

from .services.network_device_service import (
    authenticate_network_device_from_header,
    record_network_device_seen,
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

@csrf_exempt
def network_heartbeat_view(request):
    """
    Receive an authenticated heartbeat from a Nexavo
    Hotspot network device.

    This endpoint updates only the network device's
    last_seen_at timestamp.
    """
    if request.method != "POST":
        return JsonResponse(
            {
                "success": False,
                "error": "POST requests are required.",
            },
            status=405,
        )

    network_device = authenticate_network_device_from_header(
        request.META.get("HTTP_AUTHORIZATION")
    )

    if network_device is None:
        return JsonResponse(
            {
                "success": False,
                "error": "Invalid or missing network device credentials.",
            },
            status=401,
        )

    record_network_device_seen(network_device)

    return JsonResponse(
        {
            "success": True,
            "status": "online",
            "device": network_device.identifier,
            "last_seen_at": network_device.last_seen_at.isoformat(),
        },
        status=200,
    )

@csrf_exempt
def network_handoff_view(request):
    """
    Receive an authenticated Hotspot network handoff from
    a trusted Nexavo network device.
    """
    if request.method != "POST":
        return JsonResponse(
            {
                "success": False,
                "error": "POST requests are required.",
            },
            status=405,
        )

    if not request.content_type.startswith("application/json"):
        return JsonResponse(
            {
                "success": False,
                "error": "Content-Type must be application/json.",
            },
            status=400,
        )

    try:
        payload = json.loads(request.body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse(
            {
                "success": False,
                "error": "Request body must contain valid JSON.",
            },
            status=400,
        )

    if not isinstance(payload, dict):
        return JsonResponse(
            {
                "success": False,
                "error": "JSON request body must be an object.",
            },
            status=400,
        )

    handoff_token = payload.get("handoff_token")
    mac_address = payload.get("mac_address")

    if not handoff_token:
        return JsonResponse(
            {
                "success": False,
                "error": "Handoff token is required.",
            },
            status=400,
        )

    if not mac_address:
        return JsonResponse(
            {
                "success": False,
                "error": "MAC address is required.",
            },
            status=400,
        )

    try:
        result = process_network_handoff(
            authorization_header=request.META.get(
                "HTTP_AUTHORIZATION"
            ),
            handoff_token=handoff_token,
            mac_address=mac_address,
            ip_address=payload.get("ip_address"),
            hotspot_server=payload.get("hotspot_server", ""),
            interface_name=payload.get("interface_name", ""),
            vlan_id=payload.get("vlan_id", ""),
            username=payload.get("username"),
        )

    except NetworkHandoffAuthenticationError as exc:
        return JsonResponse(
            {
                "success": False,
                "error": str(exc),
            },
            status=401,
        )

    except NetworkHandoffValidationError as exc:
        return JsonResponse(
            {
                "success": False,
                "error": str(exc),
            },
            status=400,
        )

    return JsonResponse(
        {
            "success": True,
            "status": "connected",
            "handoff_id": str(
                result["handoff"].handoff_id
            ),
            "session_id": result["session"].pk,
            "voucher_status": result["voucher"].status,
            "network_device": result["network_device"].identifier,
            "location": result["network_device"].location.name,
        },
        status=200,
    )
