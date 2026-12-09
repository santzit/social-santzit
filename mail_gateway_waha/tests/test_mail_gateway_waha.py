import base64
import hashlib
import hmac
import json
import os
from unittest.mock import MagicMock, patch

from odoo.tests import new_test_user, tagged

from odoo.addons.mail_gateway.tests.common import MailGatewayTestCase


@tagged("-at_install", "post_install")
class TestMailGatewayWaha(MailGatewayTestCase):
    WEBHOOK_SECRET = "MY-SECRET"
    WEBHOOK_KEY = "waha-hook"

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.gateway_user = new_test_user(
            cls.env,
            login="gateway_waha_user",
            groups="base.group_user,mail_gateway.gateway_user",
        )
        cls.webhook_user = new_test_user(
            cls.env, login="webhook_waha_user", groups="base.group_user"
        )
        cls.gateway = cls.env["mail.gateway"].create(
            {
                "name": "waha-gateway",
                "gateway_type": "waha",
                "token": "token",
                "webhook_key": cls.WEBHOOK_KEY,
                "webhook_secret": cls.WEBHOOK_SECRET,
                "webhook_user_id": cls.webhook_user.id,
                "member_ids": [(4, cls.gateway_user.id)],
                "waha_security_key": cls.WEBHOOK_SECRET,
                "waha_api_url": "http://waha.local",
                "waha_token": "api-token",
                "waha_session_name": "waha-session",
                "waha_from_phone": "+5547999177583",
            }
        )
        cls.service = cls.env["mail.gateway.waha"]
        cls.payload_text = cls._build_payload(
            {
                "from": "34700000000",
                "id": "wamid.text.01",
                "timestamp": "1234",
                "text": {"body": "Hello WAHA"},
                "type": "text",
            }
        )
        cls.payload_image = cls._build_payload(
            {
                "from": "34700000001",
                "id": "wamid.image.01",
                "timestamp": "1235",
                "image": {
                    "url": "http://example.test/image.jpg",
                    "caption": "An image",
                    "mime_type": "image/png",
                },
                "type": "image",
            }
        )
        cls.payload_audio = cls._build_payload(
            {
                "from": "34700000002",
                "id": "wamid.audio.01",
                "timestamp": "1236",
                "audio": {
                    "url": "http://example.test/audio.oga",
                    "mime_type": "audio/oga",
                },
                "type": "audio",
            }
        )
        cls.payload_document = cls._build_payload(
            {
                "from": "34700000003",
                "id": "wamid.doc.01",
                "timestamp": "1237",
                "document": {
                    "url": "http://example.test/doc.pdf",
                    "caption": "Demo document",
                    "mime_type": "application/pdf",
                },
                "type": "document",
            }
        )

    @classmethod
    def _build_payload(cls, message):
        return {
            "entry": [
                {
                    "changes": [
                        {
                            "field": "messages",
                            "value": {
                                "contacts": [
                                    {
                                        "profile": {"name": "WAHA"},
                                        "wa_id": message.get("from"),
                                    }
                                ],
                                "messages": [message],
                            },
                        }
                    ]
                }
            ]
        }

    def setUp(self):
        super().setUp()
        self.gateway = self.__class__.gateway
        self.service = self.env["mail.gateway.waha"]
        self._use_real_waha = bool(os.environ.get("WAHA_REAL", ""))
        if not self._use_real_waha:
            self._api_mock = MagicMock()
            self._api_mock.update_session.return_value = None
            self._get_api_patcher = patch.object(
                type(self.service), "_get_api", return_value=self._api_mock
            )
            self._get_api_patcher.start()
            self.addCleanup(self._get_api_patcher.stop)
        self.gateway.write(
            {
                "member_ids": [(6, 0, [self.__class__.gateway_user.id])],
                "webhook_secret": self.WEBHOOK_SECRET,
                "waha_security_key": self.WEBHOOK_SECRET,
                "integrated_webhook_state": False,
                "waha_integrated_webhook_state": "not_configured",
            }
        )
        self.env["discuss.channel"].search(
            [("gateway_id", "=", self.gateway.id)]
        ).unlink()
        self.env["mail.gateway.waha.message"].search(
            [("gateway_id", "=", self.gateway.id)]
        ).unlink()

    def _create_outgoing_notification(self, channel, body="<p>Outbound</p>"):
        message = channel.message_post(body=body, subtype_xmlid="mail.mt_comment")
        notification = self.env["mail.notification"].create(
            {
                "mail_message_id": message.id,
                "gateway_channel_id": channel.id,
                "gateway_type": "waha",
                "notification_type": "gateway",
            }
        )
        return notification, message

    def _webhook_path(self):
        return f"/gateway/{self.gateway.gateway_type}/{self.gateway.webhook_key}/update"

    def _sign_payload(self, payload, algorithm="sha512"):
        secret = self.gateway.waha_security_key
        if not secret:
            return {}
        body = json.dumps(payload).encode()
        if algorithm == "sha256":
            digest = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
            return {"x-hub-signature-256": f"sha256={digest}"}
        digest = hmac.new(secret.encode(), body, hashlib.sha512).hexdigest()
        return {
            "X-Webhook-Hmac": digest,
            "X-Webhook-Hmac-Algorithm": "sha512",
        }

    def _post_webhook(self, payload, headers=None):
        self._configure_webhook()
        http_headers = {
            "Content-Type": "application/json",
        }
        http_headers.update(self._sign_payload(payload))
        if headers:
            http_headers.update(headers)
        return self.url_open(
            self._webhook_path(),
            data=json.dumps(payload),
            headers=http_headers,
        )

    def _configure_webhook(self):
        self.gateway.set_webhook()
        self.gateway.write({"waha_integrated_webhook_state": "integrated"})

    def _receive_message(self, payload, *, signature=True, patch_media=None):
        self._configure_webhook()
        if patch_media:
            with patch(
                "odoo.addons.mail_gateway_waha.models.mail_gateway_waha.requests.get",
                return_value=patch_media,
            ):
                self.service._receive_update(self.gateway, payload)
        else:
            self.service._receive_update(self.gateway, payload)
        channel = self.env["discuss.channel"].search(
            [("gateway_id", "=", self.gateway.id)], limit=1
        )
        self.assertTrue(channel)
        self.assertTrue(channel.message_ids)
        return channel

    def _build_status_payload(self, recipient, message_id, status, ack_name=None, errors=None):
        ack_name = (ack_name or status).upper()
        errors = errors or []
        return {
            "entry": [
                {
                    "changes": [
                        {
                            "field": "messages",
                            "value": {
                                "statuses": [
                                    {
                                        "recipient_id": recipient,
                                        "status": status,
                                        "id": message_id,
                                        "ackName": ack_name,
                                        "errors": errors,
                                    }
                                ]
                            },
                        }
                    ]
                }
            ]
        }

    def _build_revoked_payload(self, recipient, message_id):
        return {
            "entry": [
                {
                    "changes": [
                        {
                            "field": "messages",
                            "value": {
                                "revoked": [
                                    {"recipient_id": recipient, "id": message_id}
                                ]
                            },
                        }
                    ]
                }
            ]
        }

    def _run_verify_update(self, headers, data):
        bot_data = self.gateway._get_gateway_data()
        bot_data["webhook_secret"] = self.gateway.waha_security_key or bot_data.get(
            "webhook_secret"
        )
        mock_request = MagicMock()
        mock_request.headers = headers
        mock_request.data = data
        return self.service._verify_update(bot_data, {}, http_request=mock_request)

    def test_receive_text_message_creates_channel(self):
        channel = self._receive_message(self.payload_text)
        self.assertEqual(channel.message_ids[-1].body, "<p>Hello WAHA</p>")

    def test_receive_image_message_downloads_media(self):
        response = MagicMock()
        response.raise_for_status.return_value = None
        response.content = b"IMAGE"
        response.headers = {"Content-Type": "image/png"}
        channel = self._receive_message(
            self.payload_image,
            patch_media=response,
        )
        message = channel.message_ids[-1]
        self.assertIn("An image", message.body)
        self.assertEqual(message.attachment_ids.mimetype, "image/png")

    def test_receive_audio_message_marks_voice(self):
        response = MagicMock()
        response.raise_for_status.return_value = None
        response.content = b"AUDIO"
        response.headers = {"Content-Type": "audio/oga"}
        channel = self._receive_message(self.payload_audio, patch_media=response)
        attachment = channel.message_ids[-1].attachment_ids[0]
        self.assertEqual(attachment.mimetype, "audio/oga")
        self.assertTrue(attachment.name.endswith(".oga"))

    def test_receive_document_stores_filename(self):
        response = MagicMock()
        response.raise_for_status.return_value = None
        response.content = b"PDF"
        response.headers = {"Content-Type": "application/pdf"}
        channel = self._receive_message(self.payload_document, patch_media=response)
        attachment = channel.message_ids[-1].attachment_ids[0]
        self.assertIn(".pdf", attachment.name)

    def test_send_header_and_attachment_calls_media_before_text(self):
        if self._use_real_waha:
            self.skipTest("Integration mode uses a real WAHA server")
        channel = self._receive_message(self.payload_text)
        notification, message = self._create_outgoing_notification(channel)
        self.env["ir.attachment"].create(
            {
                "name": "audio.oga",
                "datas": base64.b64encode(b"AUDIO").decode(),
                "res_model": "mail.message",
                "res_id": message.id,
                "datas_fname": "audio.oga",
                "mimetype": "audio/oga",
            }
        )
        self._api_mock.upload_media.return_value = "media-id"
        self._api_mock.send_media.return_value = "media-msg-id"
        self._api_mock.send_text.return_value = "text-msg-id"
        self.service._send(self.gateway, notification)
        self._api_mock.upload_media.assert_called_once()
        self._api_mock.send_media.assert_called_once()
        self._api_mock.send_text.assert_called_once()
        notification.invalidate_recordset()
        self.assertEqual(notification.notification_status, "sent")
        self.assertEqual(notification.gateway_message_id, "text-msg-id")

    def test_send_attachment_without_body_uses_media_id(self):
        if self._use_real_waha:
            self.skipTest("Integration mode uses a real WAHA server")
        channel = self._receive_message(self.payload_text)
        notification, message = self._create_outgoing_notification(channel, body="")
        self.env["ir.attachment"].create(
            {
                "name": "doc.pdf",
                "datas": base64.b64encode(b"PDF").decode(),
                "res_model": "mail.message",
                "res_id": message.id,
                "datas_fname": "doc.pdf",
                "mimetype": "application/pdf",
            }
        )
        self._api_mock.upload_media.return_value = "media-id"
        self._api_mock.send_media.return_value = "media-msg-id"
        self._api_mock.send_text.return_value = None
        self.service._send(self.gateway, notification)
        self._api_mock.upload_media.assert_called_once()
        self._api_mock.send_media.assert_called_once()
        self._api_mock.send_text.assert_not_called()
        notification.invalidate_recordset()
        self.assertEqual(notification.notification_status, "sent")
        self.assertEqual(notification.gateway_message_id, "media-msg-id")

    def test_verify_update_accepts_waha_hmac(self):
        data = json.dumps(self.payload_text).encode()
        secret = self.gateway.waha_security_key
        digest = hmac.new(secret.encode(), data, hashlib.sha512).hexdigest()
        headers = {"X-Webhook-Hmac": digest, "X-Webhook-Hmac-Algorithm": "sha512"}
        self.assertTrue(self._run_verify_update(headers, data))

    def test_verify_update_accepts_meta_signature(self):
        data = json.dumps(self.payload_text).encode()
        secret = self.gateway.waha_security_key
        digest = hmac.new(secret.encode(), data, hashlib.sha256).hexdigest()
        headers = {"x-hub-signature-256": f"sha256={digest}"}
        self.assertTrue(self._run_verify_update(headers, data))

    def test_verify_update_rejects_unsigned_requests(self):
        data = json.dumps(self.payload_text).encode()
        self.assertFalse(self._run_verify_update({}, data))

    def test_verify_update_rejects_invalid_waha_signature(self):
        data = json.dumps(self.payload_text).encode()
        headers = {"X-Webhook-Hmac": "wrong", "X-Webhook-Hmac-Algorithm": "sha512"}
        self.assertFalse(self._run_verify_update(headers, data))

    def test_waha_webhook_payload_includes_database_header(self):
        webhook = self.service._build_waha_webhook(self.gateway)
        headers = webhook.get("customHeaders", [])
        names = {header.get("name") for header in headers}
        self.assertIn("X-Odoo-Database", names)
        db_header = next(
            (header for header in headers if header.get("name") == "X-Odoo-Database"),
            None,
        )
        self.assertIsNotNone(db_header)
        self.assertEqual(db_header.get("value"), self.gateway.env.cr.dbname)
        events = webhook.get("events", [])
        self.assertIn("message.any", events)
        self.assertIn("session.status", events)

    def test_set_webhook_configs_waha_session(self):
        api_mock = MagicMock()
        with patch.object(type(self.service), "_get_api", return_value=api_mock):
            self.service._set_webhook(self.gateway)
        api_mock.update_session.assert_called_once()
        session_name, payload = api_mock.update_session.call_args[0]
        self.assertEqual(session_name, self.gateway.waha_session_name)
        self.assertIn("webhooks", payload)
        self.assertEqual(self.gateway.integrated_webhook_state, "integrated")
        self.assertEqual(self.gateway.waha_integrated_webhook_state, "integrated")

    def test_set_webhook_requires_session_name(self):
        self.gateway.write({"waha_session_name": False})
        with patch.object(type(self.service), "_get_api") as get_api:
            self.service._set_webhook(self.gateway)
        self.assertFalse(get_api.called)
        self.assertEqual(self.gateway.waha_integrated_webhook_state, "not_configured")
        self.assertEqual(self.gateway.integrated_webhook_state, "pending")

    def test_remove_webhook_resets_states(self):
        self.gateway.write(
            {
                "integrated_webhook_state": "integrated",
                "waha_integrated_webhook_state": "integrated",
            }
        )
        self.service._remove_webhook(self.gateway)
        self.assertFalse(self.gateway.integrated_webhook_state)
        self.assertEqual(self.gateway.waha_integrated_webhook_state, "not_configured")

    def test_receive_duplicate_message_is_ignored(self):
        first_channel = self._receive_message(self.payload_text)
        first_count = len(first_channel.message_ids)
        self.service._receive_update(self.gateway, self.payload_text)
        second_channel = self.env["discuss.channel"].search(
            [("gateway_id", "=", self.gateway.id)], limit=1
        )
        self.assertEqual(len(second_channel.message_ids), first_count)

    def test_receive_failed_status_updates_notification(self):
        channel = self._receive_message(self.payload_text)
        notification = channel.message_ids[-1].notification_ids.filtered(
            lambda n: n.gateway_channel_id == channel
        )
        notification = notification[:1]
        notification.write(
            {
                "gateway_message_id": "wa-outgoing-01",
                "gateway_type": "waha",
            }
        )
        status_payload = {
            "entry": [
                {
                    "changes": [
                        {
                            "field": "messages",
                            "value": {
                                "statuses": [
                                    {
                                        "recipient_id": channel.gateway_channel_token,
                                        "status": "failed",
                                        "id": "wa-outgoing-01",
                                        "errors": [
                                            {
                                                "code": "1001",
                                                "error_data": {
                                                    "details": "Rejected",
                                                },
                                            }
                                        ],
                                    }
                                ]
                            },
                        }
                    ]
                }
            ]
        }
        self.service._receive_update(self.gateway, status_payload)
        notification.invalidate_recordset()
        self.assertEqual(notification.notification_status, "exception")
        self.assertIn("Rejected", notification.failure_reason)

    def test_generic_webhook_accepts_valid_signature(self):
        payload = {
            "event": "message.any",
            "payload": {
                "from": "34700000012",
                "id": "wamid.http.01",
                "timestamp": "1238",
                "text": {"body": "Hello HTTP WAHA"},
                "type": "text",
                "profile": {"name": "HTTP"},
            },
        }
        response = self._post_webhook(payload)
        self.assertEqual(response.status_code, 200)
        channel = self.env["discuss.channel"].search(
            [("gateway_id", "=", self.gateway.id)],
            limit=1,
        )
        self.assertTrue(channel)
        self.assertTrue(channel.message_ids)

    def test_generic_webhook_rejects_bad_signature(self):
        payload = {
            "event": "message.any",
            "payload": {
                "from": "34700000013",
                "id": "wamid.http.02",
                "timestamp": "1239",
                "text": {"body": "Bad signature"},
                "type": "text",
            },
        }
        headers = {"X-Webhook-Hmac": "bad-signature", "X-Webhook-Hmac-Algorithm": "sha512"}
        response = self._post_webhook(payload, headers=headers)
        self.assertEqual(response.status_code, 200)
        channel = self.env["discuss.channel"].search(
            [("gateway_id", "=", self.gateway.id)],
            limit=1,
        )
        self.assertFalse(channel)

    def test_http_webhook_handles_revoked_event(self):
        payload = {
            "event": "message.any",
            "payload": {
                "from": "34700000014",
                "id": "wamid.http.03",
                "timestamp": "1240",
                "text": {"body": "To be revoked"},
                "type": "text",
            },
        }
        self._post_webhook(payload)
        channel = self.env["discuss.channel"].search(
            [("gateway_id", "=", self.gateway.id)],
            limit=1,
        )
        message = channel.message_ids[-1]
        revoked_payload = {
            "event": "message.revoked",
            "payload": {
                "from": "34700000014",
                "id": "wamid.http.03",
            },
        }
        self._post_webhook(revoked_payload)
        message.invalidate_recordset()
        self.assertTrue(message.waha_revoked)
        self.assertEqual(message.notification_ids.filtered(lambda n: n.gateway_channel_id == channel)[:1].notification_status, "exception")

    def test_http_webhook_handles_edited_event(self):
        payload = {
            "event": "message.any",
            "payload": {
                "from": "34700000015",
                "id": "wamid.http.04",
                "timestamp": "1241",
                "text": {"body": "Original"},
                "type": "text",
            },
        }
        self._post_webhook(payload)
        channel = self.env["discuss.channel"].search(
            [("gateway_id", "=", self.gateway.id)],
            limit=1,
        )
        message = channel.message_ids[-1]
        edited_payload = {
            "event": "message.edited",
            "payload": {
                "from": "34700000015",
                "id": "wamid.http.04",
                "text": {"body": "Edited"},
            },
        }
        self._post_webhook(edited_payload)
        message.invalidate_recordset()
        self.assertIn("Edited", message.body)

    def test_status_delivered_marks_notification_sent(self):
        channel = self._receive_message(self.payload_text)
        notification = channel.message_ids[-1].notification_ids.filtered(
            lambda n: n.gateway_channel_id == channel
        )[:1]
        notification.write(
            {
                "gateway_message_id": "wa-status-01",
                "gateway_type": "waha",
            }
        )
        payload = self._build_status_payload(
            channel.gateway_channel_token,
            "wa-status-01",
            "delivered",
        )
        self.service._receive_update(self.gateway, payload)
        notification.invalidate_recordset()
        self.assertEqual(notification.notification_status, "sent")
        self.assertEqual(notification.waha_ack_status, "delivered")

    def test_ack_server_recorded_as_pending_status(self):
        channel = self._receive_message(self.payload_text)
        notification = channel.message_ids[-1].notification_ids.filtered(
            lambda n: n.gateway_channel_id == channel
        )[:1]
        notification.write(
            {
                "gateway_message_id": "wa-server-01",
                "gateway_type": "waha",
            }
        )
        payload = self._build_status_payload(
            channel.gateway_channel_token,
            "wa-server-01",
            "server",
            ack_name="SERVER",
        )
        self.service._receive_update(self.gateway, payload)
        notification.invalidate_recordset()
        self.assertEqual(notification.notification_status, "pending")
        self.assertEqual(notification.waha_ack_status, "server")

    def test_ack_read_keeps_sent_status_but_records_ack_name(self):
        channel = self._receive_message(self.payload_text)
        notification = channel.message_ids[-1].notification_ids.filtered(
            lambda n: n.gateway_channel_id == channel
        )[:1]
        notification.write(
            {
                "gateway_message_id": "wa-read-01",
                "gateway_type": "waha",
            }
        )
        payload = self._build_status_payload(
            channel.gateway_channel_token,
            "wa-read-01",
            "read",
            ack_name="READ",
        )
        self.service._receive_update(self.gateway, payload)
        notification.invalidate_recordset()
        self.assertEqual(notification.notification_status, "sent")
        self.assertEqual(notification.waha_ack_status, "read")

    def test_revoked_message_marks_message_and_notification(self):
        channel = self._receive_message(self.payload_text)
        message = channel.message_ids[-1]
        notification = message.notification_ids.filtered(
            lambda n: n.gateway_channel_id == channel
        )[:1]
        payload = self._build_revoked_payload(
            channel.gateway_channel_token,
            "wamid.text.01",
        )
        self.service._receive_update(self.gateway, payload)
        message.invalidate_recordset()
        notification.invalidate_recordset()
        self.assertTrue(message.waha_revoked)
        self.assertIn("revoked", message.body.lower())
        self.assertEqual(notification.notification_status, "exception")
        self.assertEqual(notification.failure_reason, "Message revoked by WAHA")

