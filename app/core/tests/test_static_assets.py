"""Integration checks for locally served front-end dependencies."""

from django.contrib.staticfiles import finders
from django.test import SimpleTestCase
from django.urls import reverse


class BootstrapLocalAssetsTests(SimpleTestCase):
    """Keep the base interface independent from the Bootstrap CDN."""

    css_path = "vendor/bootstrap/5.3.8/css/bootstrap.min.css"
    js_path = "vendor/bootstrap/5.3.8/js/bootstrap.bundle.min.js"

    def test_base_template_uses_local_bootstrap_assets(self):
        response = self.client.get(reverse("core:home"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f"/static/{self.css_path}")
        self.assertContains(response, f"/static/{self.js_path}")
        self.assertNotContains(response, "cdn.jsdelivr.net")

    def test_local_bootstrap_assets_are_discoverable(self):
        self.assertIsNotNone(finders.find(self.css_path))
        self.assertIsNotNone(finders.find(self.js_path))

    def test_login_page_still_renders_with_local_bootstrap(self):
        response = self.client.get(reverse("accounts:login"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f"/static/{self.css_path}")
        self.assertContains(response, f"/static/{self.js_path}")
        self.assertNotContains(response, "cdn.jsdelivr.net")
