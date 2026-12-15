from django.contrib import admin

from django.core.exceptions import PermissionDenied
from django.template.response import TemplateResponse
from django.urls import path

from hotspot.forms import HotspotNetworkDeviceProvisioningForm

from hotspot.services.network_device_provisioning_service import (
    NetworkDeviceProvisioningError,
    provision_hotspot_network_device,
)

from hotspot.services.network_device_service import (
    NetworkDeviceServiceError,
)

from .models import (
    HotspotLocation,
    HotspotPlan,
    HotspotVoucher,
    HotspotPurchase,
    HotspotSession,
    HotspotNetworkDevice,
)


@admin.register(HotspotLocation)
class HotspotLocationAdmin(admin.ModelAdmin):
    list_display = ("name", "address", "active", "created_at")
    list_filter = ("active",)
    search_fields = ("name", "address")


@admin.register(HotspotPlan)
class HotspotPlanAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "price",
        "duration_minutes",
        "data_limit_mb",
        "download_speed_kbps",
        "upload_speed_kbps",
        "active",
    )
    list_filter = ("active",)
    search_fields = ("name",)


@admin.register(HotspotVoucher)
class HotspotVoucherAdmin(admin.ModelAdmin):
    list_display = (
        "code",
        "plan",
        "status",
        "activated_at",
        "expires_at",
        "bound_mac",
        "data_used_mb",
    )
    list_filter = ("status", "plan")
    search_fields = ("code", "bound_mac")


@admin.register(HotspotPurchase)
class HotspotPurchaseAdmin(admin.ModelAdmin):
    list_display = (
        "plan",
        "voucher",
        "amount",
        "payment_method",
        "status",
        "transaction_reference",
        "created_at",
        "paid_at",
    )
    list_filter = ("status", "payment_method")
    search_fields = (
        "transaction_reference",
        "phone_number",
    )


@admin.register(HotspotSession)
class HotspotSessionAdmin(admin.ModelAdmin):
    list_display = (
        "voucher",
        "location",
        "mac_address",
        "ip_address",
        "started_at",
        "ended_at",
        "bytes_in",
        "bytes_out",
    )
    list_filter = ("location",)
    search_fields = (
        "mac_address",
        "ip_address",
        "username",
        "voucher__code",
    )


@admin.register(HotspotNetworkDevice)
class HotspotNetworkDeviceAdmin(admin.ModelAdmin):
    change_list_template = (
        "admin/hotspot/hotspotnetworkdevice/change_list.html"
    )

    list_display = (
        "identifier",
        "name",
        "network_device",
        "location",
        "active",
        "last_seen_at",
    )

    list_filter = (
        "active",
        "location",
    )

    search_fields = (
        "identifier",
        "name",
        "network_device__identifier",
        "network_device__name",
        "location__name",
    )

    readonly_fields = (
        "last_seen_at",
        "created_at",
        "updated_at",
    )

    def get_urls(self):
        urls = super().get_urls()

        custom_urls = [
            path(
                "provision/",
                self.admin_site.admin_view(
                    self.provision_hotspot_device
                ),
                name="hotspot_hotspotnetworkdevice_provision",
            ),
        ]

        return custom_urls + urls

    def provision_hotspot_device(self, request):
        if not request.user.has_perm(
            "hotspot.add_hotspotnetworkdevice"
        ):
            raise PermissionDenied

        form = HotspotNetworkDeviceProvisioningForm(
            request.POST or None
        )

        if request.method == "POST" and form.is_valid():
            try:
                hotspot_device, credential = (
                    provision_hotspot_network_device(
                        network_device=form.cleaned_data[
                            "network_device"
                        ],
                        identifier=form.cleaned_data["identifier"],
                        name=form.cleaned_data["name"],
                        location=form.cleaned_data["location"],
                    )
                )

            except (
                NetworkDeviceProvisioningError,
                NetworkDeviceServiceError,
            ) as exc:
                form.add_error(None, str(exc))

            else:
                context = {
                    **self.admin_site.each_context(request),
                    "opts": self.model._meta,
                    "title": "Hotspot device provisioned",
                    "device": hotspot_device,
                    "credential": credential,
                }

                response = TemplateResponse(
                    request,
                    "admin/hotspot/hotspotnetworkdevice/provision.html",
                    context,
                )

                response["Cache-Control"] = (
                    "no-store, no-cache, must-revalidate, max-age=0"
                )
                response["Pragma"] = "no-cache"
                response["Expires"] = "0"

                # Additional protection for the one-time credential.
                response["Referrer-Policy"] = "no-referrer"
                response["X-Content-Type-Options"] = "nosniff"

                return response

        context = {
            **self.admin_site.each_context(request),
            "opts": self.model._meta,
            "title": "Provision Hotspot network device",
            "form": form,
        }

        return TemplateResponse(
            request,
            "admin/hotspot/hotspotnetworkdevice/provision.html",
            context,
        )

    def has_add_permission(self, request):
        # Device creation must go through the provisioning service.
        return False

    def get_readonly_fields(self, request, obj=None):
        readonly_fields = list(super().get_readonly_fields(request, obj))

        if "network_device" not in readonly_fields:
            readonly_fields.append("network_device")

        return tuple(readonly_fields)
