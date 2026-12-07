# Tests for the simple WahaAPI client
from unittest.mock import MagicMock, patch

from odoo.tests.common import TransactionCase


class TestWahaAPI(TransactionCase):
    def setUp(self):
        super().setUp()
        from ..services.waha_api import WahaAPI

        self.WahaAPI = WahaAPI
        self.api_url = "http://waha:3000"
        self.token = "testtoken"

    @patch("mail_gateway_waha.services.waha_api.requests.post")
    def test_send_text_success(self, post_mock):
        api = self.WahaAPI(self.api_url, token=self.token, timeout=2)
        response_mock = MagicMock()
        response_mock.status_code = 200
        response_mock.json.return_value = {"messages": [{"id": "msg_123"}]}
        post_mock.return_value = response_mock
        msgid = api.send_text("+123456789", "Hello")
        self.assertEqual(msgid, "msg_123")

    @patch("mail_gateway_waha.services.waha_api.requests.post")
    def test_send_text_nonstandard_response(self, post_mock):
        api = self.WahaAPI(self.api_url, token=None, timeout=2)
        response_mock = MagicMock()
        response_mock.status_code = 200
        response_mock.json.return_value = {"id": "single_id"}
        post_mock.return_value = response_mock
        msgid = api.send_text("+123456789", "Hello")
        self.assertEqual(msgid, "single_id")

    @patch("mail_gateway_waha.services.waha_api.requests.post")
    def test_send_text_http_error(self, post_mock):
        import requests as _requests

        api = self.WahaAPI(self.api_url, token=None, timeout=2)
        response_mock = MagicMock()
        response_mock.status_code = 500
        response_mock.raise_for_status.side_effect = _requests.HTTPError("server error")
        post_mock.return_value = response_mock
        with self.assertRaises(_requests.HTTPError):
            api.send_text("+123456789", "Hello")
