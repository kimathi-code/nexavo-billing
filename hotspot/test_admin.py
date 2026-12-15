
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse

from clients.models import (
    NetworkDevice,
    NetworkDeviceType,
    NetworkDeviceVendor,
)

from hotspot.models import (
    HotspotLocation,
    HotspotNetworkDevice,
)

from hotspot.services.network_device_service import (
    authenticate_network_device,
)


User = get_user_model()


class HotspotNetworkDeviceProvisioningAdminTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="hotspot-admin",
            password="test-password-123",
            is_staff=True,
        )

        permissions = Permission.objects.filter(
            content_type__app_label="hotspot",
            codename__in=[
                "view_hotspotnetworkdevice",
                "add_hotspotnetworkdevice",
            ],
        )

        self.user.user_permissions.add(*permissions)

        self.client.force_login(self.user)

        self.location = HotspotLocation.objects.create(
            name="Nexavo Admin Test Location",
            address="Gachie",
            active=True,
        )

        self.network_device = NetworkDevice.objects.create(
            identifier="NEXAVO-ADMIN-CCR",
            name="NEXAVO ADMIN TEST CCR2004",
            device_type=NetworkDeviceType.ROUTER,
            vendor=NetworkDeviceVendor.MIKROTIK,
            active=True,
        )

        self.provision_url = reverse(
            "admin:hotspot_hotspotnetworkdevice_provision"
        )

        self.changelist_url = reverse(
            "admin:hotspot_hotspotnetworkdevice_changelist"
        )

    def test_provisioning_page_requires_add_permission(self):
        self.user.user_permissions.clear()

        response = self.client.get(self.provision_url)

        self.assertEqual(response.status_code, 403)

    def test_authorized_user_can_open_provisioning_page(self):
        response = self.client.get(self.provision_url)

        self.assertEqual(response.status_code, 200)

        self.assertContains(
            response,
            "Provision an existing network device for Hotspot",
        )

    def test_successful_provisioning_creates_linked_device(self):
        response = self.client.post(
            self.provision_url,
            {
                "network_device": self.network_device.pk,
                "identifier": "H-NXV-ADMIN-CCR",
                "name": "NEXAVO ADMIN HOTSPOT CCR2004",
                "location": self.location.pk,
            },
        )

        self.assertEqual(response.status_code, 200)

        hotspot_device = HotspotNetworkDevice.objects.get(
            network_device=self.network_device
        )

        self.assertEqual(
            hotspot_device.identifier,
            "h-nxv-admin-ccr",
        )

        self.assertEqual(
            hotspot_device.location,
            self.location,
        )

        self.assertContains(
            response,
            "Hotspot device successfully provisioned",
        )

    def test_generated_credential_is_displayed_once_in_response(self):
        response = self.client.post(
            self.provision_url,
            {
                "network_device": self.network_device.pk,
                "identifier": "H-NXV-CREDENTIAL-TEST",
                "name": "Credential Test Device",
                "location": self.location.pk,
            },
        )

        self.assertEqual(response.status_code, 200)

        hotspot_device = HotspotNetworkDevice.objects.get(
            network_device=self.network_device
        )

        credential = response.context["credential"]

        self.assertTrue(
            credential.startswith("nxd_h-nxv-credential-test.")
        )

        self.assertContains(response, credential)

        self.assertNotEqual(
            hotspot_device.secret_hash,
            credential,
        )

        self.assertIsNotNone(
            authenticate_network_device(credential)
        )

    def test_credential_response_has_security_headers(self):
        response = self.client.post(
            self.provision_url,
            {
                "network_device": self.network_device.pk,
                "identifier": "H-NXV-HEADER-TEST",
                "name": "Header Test Device",
                "location": self.location.pk,
            },
        )

        self.assertEqual(response.status_code, 200)

        self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(response["Pragma"], "no-cache")
        self.assertEqual(response["Expires"], "0")
        self.assertEqual(
            response["Referrer-Policy"],
            "no-referrer",
        )
        self.assertEqual(
            response["X-Content-Type-Options"],
            "nosniff",
        )

    def test_invalid_submission_does_not_create_device(self):
        response = self.client.post(
            self.provision_url,
            {
                "network_device": self.network_device.pk,
                "identifier": "   ",
                "name": "Invalid Device",
                "location": self.location.pk,
            },
        )

        self.assertEqual(response.status_code, 200)

        self.assertFalse(
            HotspotNetworkDevice.objects.filter(
                network_device=self.network_device
            ).exists()
        )

    def test_inactive_network_device_is_not_available(self):
        self.network_device.active = False
        self.network_device.save(update_fields=["active"])

        response = self.client.get(self.provision_url)

        self.assertEqual(response.status_code, 200)

        form = response.context["form"]

        self.assertFalse(
            form.fields["network_device"].queryset.filter(
                pk=self.network_device.pk
            ).exists()
        )

    def test_already_linked_device_is_not_available(self):
        from hotspot.services.network_device_service import (
            create_network_device,
        )

        create_network_device(
            identifier="h-nxv-already-linked",
            name="Already Linked Device",
            location=self.location,
        )

        # Link the general device through the existing relationship.
        existing = NetworkDevice.objects.create(
            identifier="NEXAVO-ALREADY-LINKED",
            name="Already Linked Router",
            device_type=NetworkDeviceType.ROUTER,
            vendor=NetworkDeviceVendor.MIKROTIK,
        )

        hotspot_device = HotspotNetworkDevice.objects.get(
            identifier="h-nxv-already-linked"
        )

        hotspot_device.network_device = existing
        hotspot_device.save(update_fields=["network_device"])

        response = self.client.get(self.provision_url)

        self.assertEqual(response.status_code, 200)

        form = response.context["form"]

        self.assertFalse(
            form.fields["network_device"].queryset.filter(
                pk=existing.pk
            ).exists()
        )

    def test_inactive_location_is_not_available(self):
        self.location.active = False
        self.location.save(update_fields=["active"])

        response = self.client.get(self.provision_url)

        self.assertEqual(response.status_code, 200)

        form = response.context["form"]

        self.assertFalse(
            form.fields["location"].queryset.filter(
                pk=self.location.pk
            ).exists()
        )

    def test_provisioning_button_is_visible_to_authorized_user(self):
        response = self.client.get(self.changelist_url)

        self.assertEqual(response.status_code, 200)

        self.assertContains(
            response,
            "Provision Hotspot device",
        )

    def test_provisioning_button_is_hidden_without_permission(self):
        self.user.user_permissions.clear()

        view_permission = Permission.objects.get(
            content_type__app_label="hotspot",
            codename="view_hotspotnetworkdevice",
        )

        self.user.user_permissions.add(view_permission)

        response = self.client.get(self.changelist_url)

        self.assertEqual(response.status_code, 200)

        self.assertNotContains(
            response,
            "Provision Hotspot device",
        )
