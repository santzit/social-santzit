# Minimal WAHA gateway service skeleton.
# This file provides a safe, minimal implementation to integrate a WAHA-style
# WhatsApp gateway with the Odoo mail_gateway framework. It's intentionally
# light-weight so you can extend it for WAHA-specific APIs.

import logging

from odoo import _, models

_logger = logging.getLogger(__name__)


class MailGatewayWahaService(models.AbstractModel):
    _name = "mail.gateway.waha"
    _inherit = "mail.gateway.abstract"
    _description = "WAHA Gateway services"

    def _set_webhook(self, gateway):
        """Mark webhook as pending. Real webhook configuration depends on WAHA API."""
        gateway.integrated_webhook_state = "pending"

    def _receive_get_update(self, bot_data, req, **kwargs):
        """Optional GET verification endpoint. Override if WAHA requires challenge."""
        # Default implementation does nothing special; subclasses or future
        # changes can implement challenge/verification if needed.
        return None

    def _receive_update(self, gateway, update):
        """Process an incoming webhook update from WAHA. Minimal behaviour:
        - log the payload
        - (placeholder) create messages in the related gateway channel
        Extend this to parse WAHA payload, create/rescue partner and post messages.
        """
        _logger.debug(
            "[mail_gateway_waha] received update for gateway %s: %s", gateway.id, update
        )
        # A proper implementation should:
        # 1) parse the update and extract sender phone, text/media, timestamp
        # 2) find or create the partner (by normalized phone)
        # 3) find or create the gateway channel (mail.channel / gateway channel)
        # 4) post the message into the channel with correct author and attachments
        return True

    def _send(
        self,
        gateway,
        record,
        auto_commit=False,
        raise_exception=False,
        parse_mode=False,
    ):
        """Send a message through the WAHA gateway.

        This is a minimal placeholder that logs the outgoing payload. Replace
        with the WAHA HTTP API specific calls (authentication, retries,
        multipart upload for media, error handling).
        """
        try:
            # Try to obtain a message body to send. mail_gateway records usually
            # reference a mail.message via record.mail_message_id
            body = None
            if hasattr(record, "mail_message_id") and record.mail_message_id:
                body = record.mail_message_id.body
            elif hasattr(record, "body"):
                body = record.body

            _logger.debug(
                "[mail_gateway_waha] sending message via gateway %s: record=%s body=%s",
                gateway.id,
                record.id,
                bool(body),
            )

            # TODO: implement WAHA HTTP request here using requests with gateway config
            # Example (pseudocode):
            # requests.post(gateway.api_url + '/send', json={...}, headers={...}, timeout=10)

            # Mark sent on the notification record for now (best-effort)
            if hasattr(record, "notification_status"):
                record.sudo().write(
                    {"notification_status": "sent", "failure_reason": False}
                )

        except Exception as exc:  # pragma: no cover - defensive
            _logger.exception("[mail_gateway_waha] error sending message: %s", exc)
            try:
                record.sudo().write(
                    {"notification_status": "exception", "failure_reason": str(exc)}
                )
            except Exception as log_exc:
                # Log the failure to write the notification status; avoid
                # swallowing exceptions silently.
                _logger.exception(
                    "Failed to write exception status on notification record: %s",
                    log_exc,
                )
            if raise_exception:
                # Reuse MailDeliveryException if available in runtime environment
                try:
                    from odoo.addons.base.models.ir_mail_server import (
                        MailDeliveryException,
                    )

                    raise MailDeliveryException(
                        _("Unable to send WAHA message")
                    ) from exc
                except Exception:
                    raise
