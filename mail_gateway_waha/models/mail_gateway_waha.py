"""WAHA gateway service (incoming webhook processing and helpers)."""
import base64
import hashlib
import hmac
import logging
import mimetypes
import re
from datetime import datetime

import requests
from markupsafe import Markup

from odoo import models
from odoo.http import request
from odoo.tools import plaintext2html
from odoo.tools.mail import html2plaintext

_logger = logging.getLogger(__name__)

from ..services.waha_api import WahaAPI

# Text formatting markers and helpers (inspired by OCA whatsapp)
WHATSAPP_MARKERS = {"*": "strong", "_": "em", "~": "s", "```": "code"}
HTML_TAGS = {
    "b": "*",
    "strong": "*",
    "i": "_",
    "em": "_",
    "s": "~",
    "del": "~",
    "code": "```",
}
MARKED_TEXT = r"(?<!\w){0}(\S(?:.*?\S)?){0}(?!\w)"
HTML_TAG = re.compile(r"(<a\b[^>]*>.*?</a>|<[^>]+>)", re.DOTALL)
WAHA_WEBHOOK_EVENTS = [
    "session.status",
    "message.any",
    "message.ack",
    "message.waiting",
    "message.reaction",
    "message.edited",
    "message.revoked",
]
WAHA_WEBHOOK_RETRIES = {"policy": "exponential", "delaySeconds": 2, "attempts": 8}
WAHA_NOTIFICATION_STATUS_PRIORITY = {
    "ready": 0,
    "process": 1,
    "pending": 1,
    "sent": 2,
    "exception": 3,
    "bounce": 3,
    "canceled": 3,
}
WAHA_ACK_STATUS_MAPPING = {
    "server": "pending",
    "waiting": "pending",
    "sent": "sent",
    "delivered": "sent",
    "device": "sent",
    "read": "sent",
    "played": "sent",
    "failed": "exception",
    "error": "exception",
}
WAHA_REVOKED_BODY = Markup("<p><em>WAHA message was revoked by the sender.</em></p>")


class MailGatewayWahaService(models.AbstractModel):
    _name = "mail.gateway.waha"
    _inherit = "mail.gateway.abstract"
    _description = "WAHA Gateway services"

    def _set_webhook(self, gateway):
        gateway = gateway.sudo()
        gateway.write(
            {
                "waha_integrated_webhook_state": "pending",
                "integrated_webhook_state": "pending",
            }
        )
        try:
            self._configure_waha_webhook(gateway)
        except Exception as exc:
            _logger.warning(
                "Failed to configure WAHA webhook for gateway %s: %s",
                gateway.id,
                exc,
            )
            gateway.write({"waha_integrated_webhook_state": "not_configured"})
            return
        gateway.write(
            {
                "integrated_webhook_state": "integrated",
                "waha_integrated_webhook_state": "integrated",
            }
        )

    def _remove_webhook(self, gateway):
        gateway = gateway.sudo()
        gateway.write(
            {
                "integrated_webhook_state": False,
                "waha_integrated_webhook_state": "not_configured",
            }
        )

    def _receive_get_update(self, bot_data, req, **kwargs):
        """Optional GET verification endpoint. Many providers send a hub.challenge
        during webhook registration. If the gateway is configured with a webhook
        secret, verify it and reply with the challenge string.
        """
        gateway = (
            self.env["mail.gateway"].sudo().browse(bot_data["id"])
            if bot_data.get("id")
            else None
        )
        secret = self._get_webhook_secret(gateway) if gateway else None
        # Verify token if provided
        if secret and kwargs.get("hub.verify_token") != secret:
            return None
        if kwargs.get("hub.challenge"):
            try:
                if gateway:
                    try:
                        gateway.write(
                            {
                                "waha_integrated_webhook_state": "integrated",
                                "integrated_webhook_state": "integrated",
                            }
                        )
                    except Exception:
                        try:
                            gateway.write({"integrated_webhook_state": "integrated"})
                        except Exception:
                            _logger.exception(
                                "Failed to mark gateway integrated %s", gateway.id
                            )
                response = request.make_response(kwargs.get("hub.challenge"))
                response.status_code = 200
                return response
            except Exception:
                return None
        return None

    def _configure_waha_webhook(self, gateway):
        session_name = (gateway.waha_session_name or "").strip()
        if not session_name:
            raise ValueError("WAHA session name is not configured.")
        webhook_payload = {
            "webhooks": [self._build_waha_webhook(gateway)]
        }
        self._get_api(gateway).update_session(session_name, webhook_payload)

    def _build_waha_webhook(self, gateway):
        secret = self._get_webhook_secret(gateway)
        webhook = {
            "url": gateway._get_webhook_url(),
            "events": WAHA_WEBHOOK_EVENTS,
            "customHeaders": self._waha_webhook_headers(gateway),
            "retries": WAHA_WEBHOOK_RETRIES,
        }
        if secret:
            webhook["hmac"] = {"key": secret}
        return webhook

    def _waha_webhook_headers(self, gateway):
        headers = []
        dbname = getattr(gateway.env.cr, "dbname", None)
        if dbname:
            headers.append({"name": "X-Odoo-Database", "value": dbname})
        return headers

    def _get_webhook_secret(self, gateway):
        return gateway.waha_security_key or gateway.webhook_secret

    def _verify_update(self, bot_data, kwargs, http_request=None):
        """Verify webhook signature if a secret is configured on the gateway."""
        gateway = self.env["mail.gateway"].browse(bot_data.get("id")) if bot_data.get("id") else False
        webhook_secret = self._get_webhook_secret(gateway) if gateway else None
        secret = webhook_secret or bot_data.get("webhook_secret")
        if not secret:
            return False
        http_req = http_request or request.httprequest
        request_data = http_req.data or b""
        signature = http_req.headers.get("x-hub-signature-256")
        if signature:
            expected = hmac.new(
                secret.encode(), request_data, hashlib.sha256
            ).hexdigest()
            return hmac.compare_digest(f"sha256={expected}", signature)
        waha_hmac = (
            http_req.headers.get("X-Webhook-Hmac")
            or http_req.headers.get("x-webhook-hmac")
        )
        if waha_hmac:
            algorithm = (
                http_req.headers.get("X-Webhook-Hmac-Algorithm")
                or http_req.headers.get("x-webhook-hmac-algorithm")
                or "sha512"
            )
            normalized = algorithm.replace("-", "").lower()
            algo = getattr(hashlib, normalized, None)
            if not algo:
                return False
            expected = hmac.new(secret.encode(), request_data, algo).hexdigest()
            return hmac.compare_digest(expected, waha_hmac)
        return False

    def _get_channel_vals(self, gateway, token, update):
        """Extend default channel values with sender profile name if present."""
        result = super()._get_channel_vals(gateway, token, update)
        for contact in update.get("contacts", []):
            if contact.get("wa_id") == token:
                profile = contact.get("profile") or {}
                if profile.get("name"):
                    result["name"] = profile.get("name")
                break
        if not result.get("name"):
            result["name"] = f"WAHA {token}"
        return result

    def _whatsapp_to_html(self, body):
        """Turn the text markers of an incoming body into HTML tags."""
        parts = HTML_TAG.split(plaintext2html(body))
        for index in range(0, len(parts), 2):
            for marker, tag in WHATSAPP_MARKERS.items():
                parts[index] = re.sub(
                    MARKED_TEXT.format(re.escape(marker)),
                    rf"<{tag}>\1</{tag}>",
                    parts[index],
                    flags=re.DOTALL,
                )
        return Markup("".join(parts))

    def _receive_update(self, gateway, update):
        """Process incoming WAHA webhook payloads and post messages."""
        if not update:
            return
        for entry in self._entries_from_update(gateway, update):
            for change in entry.get("changes", []):
                if change.get("field") != "messages":
                    continue
                value = change.get("value", {})
                contacts = value.get("contacts", [])
                for payload in value.get("messages", []):
                    message = self._normalize_waha_message(gateway, payload)
                    conversation_token = message.get("conversation_token")
                    if not conversation_token:
                        conversation_token = payload.get("from")
                    try:
                        chat = self._get_channel(
                            gateway,
                    conversation_token,
                    value,
                    force_create=True,
                )
                    except Exception:
                        _logger.exception("Error finding/creating channel")
                        continue
                    if not chat:
                        continue
                    provider_id = message.get("provider_id")
                    self._lock_provider_message(gateway, provider_id)
                    if self._is_duplicate_message(gateway, provider_id):
                        _logger.debug(
                            "Duplicate WAHA message %s ignored", provider_id
                        )
                        continue
                    try:
                        self._process_update(chat, message, contacts)
                    except Exception:
                        _logger.exception("Error processing incoming message")
                for status_info in value.get("statuses", []):
                    self._process_update_status(
                        gateway,
                        status_info,
                    )
                for revoked in value.get("revoked", []):
                    self._process_revoked_message(gateway, revoked)
                for edited in value.get("edited", []):
                    self._process_edited_message(gateway, edited)

    def _entries_from_update(self, gateway, update):
        if not update:
            return []
        entry_payload = update.get("entry")
        if isinstance(entry_payload, list):
            return entry_payload
        normalized = self._normalize_waha_event(gateway, update)
        return [normalized] if normalized and normalized.get("changes") else []

    def _normalize_waha_event(self, gateway, update):
        event = (update.get("event") or "").lower()
        payload = update.get("payload") or {}
        if not payload:
            return {}
        if event.startswith("message.ack") or event == "message.waiting":
            return {
                "changes": [
                    {
                        "field": "messages",
                        "value": {"statuses": [self._normalize_waha_status(payload)]},
                    }
                ]
            }
        if event.startswith("message.revoked"):
            return {
                "changes": [
                    {
                        "field": "messages",
                        "value": {"revoked": [self._normalize_waha_revoked(payload)]},
                    }
                ]
            }
        if event.startswith("message.edited"):
            return {
                "changes": [
                    {
                        "field": "messages",
                        "value": {"edited": [self._normalize_waha_edited(payload)]},
                    }
                ]
            }
        if event.startswith("message") and not event.startswith("message.status"):
            return {
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "contacts": self._waha_contacts(payload),
                            "messages": [payload],
                        },
                    }
                ]
            }
        return {}

    def _waha_contacts(self, payload):
        contacts = []
        wa_id = payload.get("from")
        if not wa_id:
            return contacts
        contact = {"wa_id": wa_id}
        name = (
            payload.get("profile", {}).get("name")
            or payload.get("name")
            or payload.get("contactName")
            or payload.get("sender_name")
        )
        if name:
            contact["profile"] = {"name": name}
        contacts.append(contact)
        return contacts

    def _normalize_waha_message(self, gateway, payload):
        message = {
            "provider_id": self._provider_message_id(payload.get("id")),
            "conversation_token": self._conversation_identity(gateway, payload),
            "author_token": self._participant_identity(payload),
            "timestamp": payload.get("timestamp") or payload.get("sentTimestamp"),
            "body": self._normalize_text_body(payload),
            "attachments": self._collect_media_payloads(payload),
            "location": payload.get("location"),
            "reply_id": self._extract_reply_id(payload),
        }
        return message

    def _normalize_waha_revoked(self, payload):
        return {
            "id": self._provider_message_id(payload.get("id")),
            "recipient_id": payload.get("from"),
        }

    def _normalize_waha_edited(self, payload):
        return {
            "id": self._provider_message_id(payload.get("id")),
            "body": self._normalize_text_body(payload),
        }

    def _normalize_waha_status(self, payload):
        ack_name = (payload.get("ackName") or payload.get("status") or "").lower()
        normalized = WAHA_ACK_STATUS_MAPPING.get(ack_name, "sent")
        return {
            "recipient_id": payload.get("from"),
            "status": normalized,
            "ack": ack_name,
            "id": payload.get("id"),
            "errors": payload.get("errors", []),
        }

    def _normalize_text_body(self, payload):
        text = payload.get("text") or {}
        body = None
        if isinstance(text, dict):
            body = text.get("body")
        if body:
            return body
        return payload.get("body") or ""

    def _collect_media_payloads(self, payload):
        attachments = []
        for key in ["image", "audio", "video", "document", "sticker", "media"]:
            media = payload.get(key)
            if not media:
                continue
            attachments.append(
                {
                    "type": key,
                    "media_id": media.get("id") or payload.get("id"),
                    "url": media.get("url") or media.get("media_url"),
                    "mime_type": media.get("mime_type")
                    or media.get("mimetype")
                    or media.get("mimeType"),
                    "filename": media.get("filename"),
                    "caption": media.get("caption") or payload.get("caption"),
                }
            )
        return attachments

    def _extract_reply_id(self, payload):
        reply_payload = payload.get("replyTo") or payload.get("quotedMessage")
        if isinstance(reply_payload, dict):
            reply_id = reply_payload.get("id") or reply_payload.get("messageId")
        else:
            reply_id = (payload.get("context") or {}).get("id")
        return self._provider_message_id(reply_id)

    def _provider_message_id(self, message_id):
        if not message_id:
            return None
        return str(message_id)

    def _reply_message_id(self, message):
        return self._provider_message_id(message.get("reply_id"))

    def _conversation_identity(self, gateway, message):
        chat_id = message.get("chatId")
        if chat_id:
            return chat_id
        if message.get("fromMe") and message.get("to"):
            return message.get("to")
        return message.get("from") or message.get("to")

    def _participant_identity(self, message):
        conversation = str(message.get("from") or "")
        if conversation.endswith("@g.us"):
            return message.get("participant") or message.get("author")
        return message.get("from") or message.get("author")

    def _process_update(self, chat, message, contacts):
        """Process a single normalized message payload."""
        chat.ensure_one()
        body = message.get("body") or ""
        attachments = []
        missing_media = False
        for media_payload in message.get("attachments", []):
            if media_payload.get("caption"):
                body += media_payload.get("caption")
            appended = self._append_media_attachment(
                chat,
                media_payload,
                attachments,
                media_id=media_payload.get("media_id"),
            )
            if not appended:
                missing_media = True

        if not body and (message.get("attachments") or missing_media):
            body = "[WAHA media received]"

        body = self._whatsapp_to_html(body) if body else Markup()
        if message.get("location"):
            body += Markup(
                '<a target="_blank" href="https://www.google.com/maps/search/?api=1&query=%s,%s">Location</a>'
            ) % (message["location"]["latitude"], message["location"]["longitude"])

        if len(body) > 0 or attachments:
            author = self._get_author(
                chat.gateway_id,
                {
                    "messages": [
                        {"from": message.get("author_token")}
                    ],
                    "contacts": contacts,
                },
            )
            if getattr(author, "_name", "") == "mail.guest":
                chat = chat.with_user(self.env.ref("base.public_user").id).with_context(
                    guest=author
                )
            new_message = chat.sudo().message_post(
                body=body,
                author_id=author and author._name == "res.partner" and author.id,
                gateway_type="waha",
                date=datetime.fromtimestamp(
                    int(message.get("timestamp", datetime.now().timestamp()))
                ),
                subtype_xmlid="mail.mt_comment",
                message_type="comment",
                attachments=attachments,
            )
            try:
                self._post_process_message(new_message, chat)
            except Exception:
                _logger.exception("_post_process_message failed")
            related_message_id = self._reply_message_id(message)
            if related_message_id:
                related_message = (
                    self.env["mail.notification"]
                    .search(
                        [
                            ("gateway_channel_id", "=", chat.id),
                            ("gateway_message_id", "=", related_message_id),
                        ]
                    )
                    .mail_message_id
                )
                if related_message:
                    new_message.parent_id = related_message.id
            self._register_processed_message(
                chat.gateway_id,
                chat,
                message.get("provider_id"),
                mail_message=new_message,
            )
            self._ensure_incoming_gateway_notification(
                chat,
                new_message,
                message.get("provider_id"),
            )

    def _append_media_attachment(self, chat, media, attachments, media_id=None):
        media_url = media.get("url") or media.get("media_url")
        if not media_url:
            return False
        headers = {}
        token = getattr(chat.gateway_id, "waha_token", None) or getattr(
            chat.gateway_id, "token", None
        )
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            resp = requests.get(media_url, headers=headers, timeout=10)
            resp.raise_for_status()
            content = resp.content
            mime_type = (
                media.get("mime_type")
                or media.get("mimetype")
                or media.get("mimeType")
                or resp.headers.get("Content-Type")
            )
        except Exception:
            _logger.exception("Failed to fetch media url")
            return False
        if not content:
            return False
        ext = mimetypes.guess_extension(mime_type or "") or ""
        if not ext and mime_type:
            subtype = mime_type.split("/", 1)[-1]
            ext = f".{subtype}" if subtype else ""
        filename = media.get("filename")
        if filename:
            name = filename
        else:
            name = f"{media_id or 'media'}{ext}"
        attachment_info = {}
        if mime_type and mime_type.startswith("audio/"):
            attachment_info["voice"] = True
        if mime_type:
            attachment_info["mimetype"] = mime_type
        attachments.append((name, content, attachment_info))
        return True

    def _process_update_status(self, gateway, status_info):
        provider_id = self._provider_message_id(status_info.get("id"))
        if not provider_id:
            return
        notification = (
            self.env["mail.notification"]
            .sudo()
            .search(
                [
                    ("gateway_message_id", "=", provider_id),
                    ("gateway_channel_id.gateway_id", "=", gateway.id),
                ],
                limit=1,
            )
        )
        if not notification:
            return
        status_token = (
            (status_info.get("ack") or "")
            or (status_info.get("status") or "")
        ).lower()
        normalized_status = WAHA_ACK_STATUS_MAPPING.get(status_token, "sent")
        ack_name = status_token or normalized_status
        existing_priority = self._notification_status_priority(
            notification.notification_status
        )
        new_priority = self._notification_status_priority(normalized_status)
        allow_pending = (
            normalized_status == "pending"
            and ack_name in {"server", "waiting"}
            and notification.notification_status
            not in {"exception", "bounce", "canceled"}
        )
        if not allow_pending and new_priority < existing_priority:
            return
        update_values = {
            "waha_ack_status": ack_name,
        }
        if normalized_status == "exception":
            errors = [
                f"[{error.get('code')}] {error.get('error_data', {}).get('details', '')}"
                for error in status_info.get("errors", [])
            ]
            failure_text = "\n".join(filter(None, errors)) or "WAHA reported failure"
            update_values.update(
                {
                    "failure_type": "unknown",
                    "notification_status": "exception",
                    "failure_reason": failure_text,
                    "gateway_failure_reason": failure_text,
                }
            )
            notification.write(update_values)
            if notification.mail_message_id:
                notification.mail_message_id._notify_message_notification_update()
            return
        update_values.update(
            {
                "notification_status": normalized_status,
                "failure_type": False,
                "failure_reason": False,
                "gateway_failure_reason": False,
            }
        )
        notification.write(update_values)

    def _notification_status_priority(self, status):
        return WAHA_NOTIFICATION_STATUS_PRIORITY.get(status, 0)

    def _process_revoked_message(self, gateway, revoked):
        provider_id = self._provider_message_id(revoked.get("id"))
        if not provider_id:
            return
        processed = (
            self.env["mail.gateway.waha.message"]
            .sudo()
            .search(
                [
                    ("gateway_id", "=", gateway.id),
                    ("provider_id", "=", provider_id),
                ],
                limit=1,
            )
        )
        mail_message = processed.mail_message_id
        if not mail_message:
            return
        if not mail_message.waha_revoked:
            body = mail_message.body or ""
            separator = "" if not body else "<br/>"
            mail_message.sudo().write(
                {
                    "body": f"{body}{separator}{WAHA_REVOKED_BODY}",
                    "waha_revoked": True,
                }
            )
        notifications = mail_message.notification_ids.filtered(
            lambda n: n.gateway_channel_id
            and n.gateway_channel_id.gateway_id.id == gateway.id
        )
        if notifications:
            notifications = notifications.filtered(
                lambda n: n.notification_status != "exception"
            )
            if notifications:
                notifications.write(
                    {
                        "notification_status": "exception",
                        "failure_type": "unknown",
                        "failure_reason": "Message revoked by WAHA",
                        "gateway_failure_reason": "Message revoked by WAHA",
                    }
                )
                if mail_message:
                    mail_message._notify_message_notification_update()

    def _process_edited_message(self, gateway, edited):
        provider_id = self._provider_message_id(edited.get("id"))
        if not provider_id:
            return
        processed = (
            self.env["mail.gateway.waha.message"]
            .sudo()
            .search(
                [
                    ("gateway_id", "=", gateway.id),
                    ("provider_id", "=", provider_id),
                ],
                limit=1,
            )
        )
        mail_message = processed.mail_message_id
        if not mail_message:
            return
        new_body = edited.get("body")
        if not new_body:
            return
        html_body = self._whatsapp_to_html(new_body)
        if html_body and str(html_body) != mail_message.body:
            mail_message.sudo().write({"body": str(html_body)})

    def _get_author(self, gateway, update):
        if not update:
            return False
        author_token = None
        messages = update.get("messages") or []
        if messages:
            author_token = messages[0].get("from")
        contacts = update.get("contacts", [])
        return self._get_author_from_identity(gateway, author_token, contacts)

    def _get_author_from_identity(self, gateway, author_token, contacts):
        if not author_token:
            return False
        token = str(author_token)
        gw_partner = (
            self.env["res.partner.gateway.channel"]
            .sudo()
            .search(
                [
                    ("gateway_id", "=", gateway.id),
                    ("gateway_token", "=", token),
                ],
                limit=1,
            )
        )
        if gw_partner:
            return gw_partner.partner_id
        partner = self._find_partner_by_phone(token)
        if partner:
            self.env["res.partner.gateway.channel"].create(
                {
                    "name": gateway.name,
                    "partner_id": partner.id,
                    "gateway_id": gateway.id,
                    "gateway_token": token,
                }
            )
            return partner
        guest = self.env["mail.guest"].search(
            [
                ("gateway_id", "=", gateway.id),
                ("gateway_token", "=", token),
            ],
            limit=1,
        )
        if guest:
            return guest
        author_vals = self._get_author_vals(gateway, token, contacts)
        if author_vals:
            return self.env["mail.guest"].sudo().create(author_vals)
        return False

    def _find_partner_by_phone(self, author_id):
        normalized = str(author_id)
        if not normalized.startswith("+"):
            normalized = f"+{normalized}"
        partner_model = self.env["res.partner"]
        return partner_model.search([("phone", "=", normalized)], limit=1)

    def _get_author_vals(self, gateway, author_id, contacts):
        for contact in contacts:
            if contact.get("wa_id") == author_id:
                return {
                    "name": contact.get("profile", {}).get("name", "Anonymous"),
                    "gateway_id": gateway.id,
                    "gateway_token": str(author_id),
                }

    def _get_proxies(self):
        # Hook for proxies if needed
        return {}

    def _register_processed_message(self, gateway, chat, provider_id, mail_message=None):
        if not provider_id:
            return
        values = {
            "gateway_id": gateway.id,
            "channel_id": chat.id,
            "provider_id": str(provider_id),
        }
        if mail_message:
            values["mail_message_id"] = mail_message.id
        try:
            self.env["mail.gateway.waha.message"].sudo().create(values)
        except Exception:
            _logger.debug(
                "WAHA message %s already stored or could not be recorded",
                provider_id,
            )

    def _ensure_incoming_gateway_notification(self, chat, mail_message, provider_id):
        if not provider_id or not mail_message or not chat:
            return False
        notification = (
            self.env["mail.notification"]
            .sudo()
            .search(
                [
                    ("gateway_message_id", "=", provider_id),
                    ("gateway_channel_id", "=", chat.id),
                ],
                limit=1,
            )
        )
        if notification:
            return notification
        values = {
            "mail_message_id": mail_message.id,
            "gateway_message_id": provider_id,
            "gateway_channel_id": chat.id,
            "gateway_type": chat.gateway_id.gateway_type,
            "notification_type": "gateway",
            "notification_status": "sent",
        }
        return self.env["mail.notification"].sudo().create(values)

    def _is_duplicate_message(self, gateway, provider_id):
        if not provider_id:
            return False
        return bool(
            self.env["mail.gateway.waha.message"]
            .sudo()
            .search(
                [
                    ("gateway_id", "=", gateway.id),
                    ("provider_id", "=", str(provider_id)),
                ],
                limit=1,
            )
        )

    def _lock_provider_message(self, gateway, provider_id):
        key = self._provider_advisory_key(gateway, provider_id)
        if not key:
            return
        gateway_key, provider_key = key
        self.env.cr.execute(
            "SELECT pg_advisory_xact_lock(%s::int, %s::int)",
            (gateway_key, provider_key),
        )

    def _provider_advisory_key(self, gateway, provider_id):
        if not gateway or not provider_id:
            return None
        digest = hashlib.sha256(str(provider_id).encode()).digest()
        provider_key = int.from_bytes(digest[:4], "big")
        if provider_key > 0x7FFFFFFF:
            provider_key -= 0x100000000
        return gateway.id, provider_key

    def _get_api(self, gateway):
        if not gateway.waha_api_url:
            raise ValueError("WAHA API URL is not configured")
        timeout = gateway.waha_timeout or 10
        return WahaAPI(gateway.waha_api_url, token=gateway.waha_token, timeout=timeout)

    def _send(
        self,
        gateway,
        notification,
        auto_commit=False,
        raise_exception=False,
        parse_mode=False,
    ):
        channel = notification.gateway_channel_id
        if not channel or not channel.gateway_channel_token:
            reason = "Missing WAHA channel token"
            notification.write(
                {
                    "notification_status": "exception",
                    "failure_type": "unknown",
                    "failure_reason": reason,
                    "gateway_failure_reason": reason,
                }
            )
            if raise_exception:
                raise ValueError(reason)
            return

        message = notification.mail_message_id
        if not message:
            reason = "Missing mail.message"
            notification.write(
                {
                    "notification_status": "exception",
                    "failure_type": "unknown",
                    "failure_reason": reason,
                    "gateway_failure_reason": reason,
                }
            )
            if raise_exception:
                raise ValueError(reason)
            return

        try:
            api = self._get_api(gateway)
            last_message_id = None
            attachments = message.attachment_ids
            if attachments:
                last_message_id = self._send_media_attachments(
                    api, channel, attachments
                )
            body = html2plaintext(message.body or "")
            if body:
                message_id = api.send_text(channel.gateway_channel_token, body)
                if message_id:
                    last_message_id = message_id
            elif not attachments:
                raise ValueError("Message body is empty")
        except Exception as exc:
            reason = str(exc)
            notification.write(
                {
                    "notification_status": "exception",
                    "failure_type": "unknown",
                    "failure_reason": reason,
                    "gateway_failure_reason": reason,
                }
            )
            _logger.exception("Failed to send WAHA message %s", notification.id)
            if raise_exception:
                raise
            return
        update_values = {
            "notification_status": "sent",
            "failure_type": False,
            "failure_reason": False,
            "gateway_failure_reason": False,
        }
        if last_message_id:
            update_values["gateway_message_id"] = last_message_id
        notification.write(update_values)
        if auto_commit:
            self.env.cr.commit()

    def _send_media_attachments(self, api, channel, attachments):
        last_message_id = None
        for attachment in attachments:
            media_type = self._attachment_media_type(attachment)
            if not media_type:
                raise ValueError("Unsupported attachment mimetype")
            content = self._attachment_content(attachment)
            if not content:
                raise ValueError("Attachment has no content")
            filename = attachment.datas_fname or attachment.name
            media_id = api.upload_media(filename, content, mimetype=attachment.mimetype)
            if not media_id:
                raise ValueError("Failed to upload attachment")
            message_id = api.send_media(
                channel.gateway_channel_token,
                media_id,
                media_type,
                filename=filename,
            )
            if message_id:
                last_message_id = message_id
        return last_message_id

    def _attachment_media_type(self, attachment):
        mimetype = (attachment.mimetype or "").lower()
        if mimetype.startswith("image/"):
            return "image"
        if mimetype.startswith("audio/"):
            return "audio"
        if mimetype.startswith("video/"):
            return "video"
        return "document"

    def _attachment_content(self, attachment):
        raw = attachment.raw
        if not raw and attachment.store_fname:
            raw = attachment._file_read(attachment.store_fname)
        if raw:
            if isinstance(raw, str):
                return base64.b64decode(raw)
            return raw
        return None
