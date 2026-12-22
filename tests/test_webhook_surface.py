import unittest

from server.stripePayment import stripeApp


class WebhookSurfaceTests(unittest.TestCase):
    def test_webhook_app_does_not_serve_static_files(self):
        self.assertEqual({rule.rule for rule in stripeApp.url_map.iter_rules()}, {"/webhook"})
        self.assertEqual(stripeApp.test_client().get("/assets/placeholder.txt").status_code, 404)
