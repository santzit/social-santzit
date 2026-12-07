from unittest.mock import MagicMock, patch

from odoo.tests.common import TransactionCase


class TestMailGatewayWaha(TransactionCase):
    def setUp(self):
        super().setUp()
        # Create a gateway configured for WAHA
        self.user = self.env.ref("base.user_root")
        self.gateway = self.env["mail.gateway"].create(
            {
                "name": "waha-gateway",
                "gateway_type": "waha",
                "token": "token",
                "waha_security_key": "key",
                "webhook_secret": "MY-SECRET",
                "webhook_user_id": self.user.id,
                "member_ids": [(4, self.user.id)],
            }
        )
        self.service = self.env["mail.gateway.waha"]

    def test_receive_text_message_creates_channel(self):
        payload = {
            "entry": [
                {
                    "changes": [
                        {
                            "field": "messages",
                            "value": {
                                "contacts": [
                                    {"profile": {"name": "Alice"}, "wa_id": "1234"}
                                ],
                                "messages": [
                                    {
                                        "from": "1234",
                                        "id": "m1",
                                        "timestamp": "1600000000",
                                        "text": {"body": "Hello"},
                                        "type": "text",
                                    }
                                ],
                            },
                        }
                    ]
                }
            ]
        }
        # Call service directly
        self.service._receive_update(self.gateway, payload)
        channel = self.env["discuss.channel"].search(
            [("gateway_id", "=", self.gateway.id)]
        )
        self.assertTrue(channel)
        self.assertTrue(channel.message_ids)

    def test_receive_image_with_caption_creates_message(self):
        payload = {
            "entry": [
                {
                    "changes": [
                        {
                            "field": "messages",
                            "value": {
                                "contacts": [
                                    {"profile": {"name": "Bob"}, "wa_id": "5678"}
                                ],
                                "messages": [
                                    {
                                        "from": "5678",
                                        "id": "mimg",
                                        "timestamp": "1600000001",
                                        "type": "image",
                                        "image": {
                                            "url": "http://example.test/img.jpg",
                                            "caption": "CAPTION",
                                        },
                                    }
                                ],
                            },
                        }
                    ]
                }
            ]
        }

        class GetImageResponse:
            def raise_for_status(self):
                pass

            def json(self):
                return {"url": "http://example.test/img.jpg", "mime_type": "image/png"}

            @property
            def content(self):
                return b"binary"

        with patch(
            "mail_gateway_waha.models.mail_gateway_waha.requests.get"
        ) as get_mock:
            get_mock.return_value = MagicMock()
            get_mock.return_value.raise_for_status = lambda: None
            get_mock.return_value.content = b"binary"
            get_mock.return_value.headers = {"Content-Type": "image/png"}
            self.service._receive_update(self.gateway, payload)
            channel = self.env["discuss.channel"].search(
                [("gateway_id", "=", self.gateway.id)]
            )
            self.assertTrue(channel)
            msgs = channel.message_ids
            self.assertTrue(msgs)
            # check caption present in body
            self.assertIn("CAPTION", msgs.body)
