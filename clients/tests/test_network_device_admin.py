
from django.contrib import admin
from django.test import SimpleTestCase

from clients.admin import NetworkDeviceAdmin
from clients.models import NetworkDevice

from hotspot.admin import HotspotNetworkDeviceAdmin
from hotspot.models import HotspotNetworkDevice


class NetworkDeviceAdminTests(SimpleTestCase):

    def test_network_device_is_registered_with_admin(self):
        self.assertIn(
            NetworkDevice,
            admin.site._registry,
        )

    def test_network_device_uses_expected_admin_class(self):
        registered_admin = admin.site._registry[
            NetworkDevice
        ]

        self.assertIsInstance(
            registered_admin,
            NetworkDeviceAdmin,
        )

    def test_network_device_admin_list_display(self):
        registered_admin = admin.site._registry[
            NetworkDevice
        ]

        self.assertEqual(
            registered_admin.list_display,
            (
                "identifier",
                "name",
                "device_type",
                "vendor",
                "active",
                "created_at",
            ),
        )

    def test_network_device_admin_search_and_filters(self):
        registered_admin = admin.site._registry[
            NetworkDevice
        ]

        self.assertEqual(
            registered_admin.search_fields,
            (
                "identifier",
                "name",
            ),
        )

        self.assertEqual(
            registered_admin.list_filter,
            (
                "device_type",
                "vendor",
                "active",
            ),
        )

    def test_network_device_timestamps_are_read_only(self):
        registered_admin = admin.site._registry[
            NetworkDevice
        ]

        self.assertEqual(
            registered_admin.readonly_fields,
            (
                "created_at",
                "updated_at",
            ),
        )


class HotspotNetworkDeviceAdminTests(SimpleTestCase):

    def test_hotspot_network_device_is_registered_with_admin(self):
        self.assertIn(
            HotspotNetworkDevice,
            admin.site._registry,
        )

    def test_hotspot_network_device_uses_expected_admin_class(self):
        registered_admin = admin.site._registry[
            HotspotNetworkDevice
        ]

        self.assertIsInstance(
            registered_admin,
            HotspotNetworkDeviceAdmin,
        )

    def test_hotspot_network_device_admin_list_display(self):
        registered_admin = admin.site._registry[
            HotspotNetworkDevice
        ]

        self.assertEqual(
            registered_admin.list_display,
            (
                "identifier",
                "name",
                "network_device",
                "location",
                "active",
                "last_seen_at",
            ),
        )

    def test_hotspot_network_device_admin_search_and_filters(self):
        registered_admin = admin.site._registry[
            HotspotNetworkDevice
        ]

        self.assertEqual(
            registered_admin.search_fields,
            (
                "identifier",
                "name",
                "network_device__identifier",
                "network_device__name",
                "location__name",
            ),
        )

        self.assertEqual(
            registered_admin.list_filter,
            (
                "active",
                "location",
            ),
        )

    def test_hotspot_network_device_fields_are_read_only(self):
        registered_admin = admin.site._registry[
            HotspotNetworkDevice
        ]

        readonly_fields = registered_admin.get_readonly_fields(
            None
        )

        self.assertIn("network_device", readonly_fields)
        self.assertIn("last_seen_at", readonly_fields)
        self.assertIn("created_at", readonly_fields)
        self.assertIn("updated_at", readonly_fields)


    def test_hotspot_network_device_cannot_be_manually_added(self):
        registered_admin = admin.site._registry[
            HotspotNetworkDevice
        ]

        self.assertFalse(
            registered_admin.has_add_permission(None)
        )

    def test_hotspot_secret_hash_is_not_exposed_in_admin_configuration(self):
        registered_admin = admin.site._registry[
            HotspotNetworkDevice
        ]

        self.assertNotIn(
            "secret_hash",
            registered_admin.list_display,
        )

        self.assertNotIn(
            "secret_hash",
            registered_admin.readonly_fields,
        )

        self.assertNotIn(
            "secret_hash",
            registered_admin.search_fields,
        )

        self.assertNotIn(
            "secret_hash",
            registered_admin.list_filter,
        )
