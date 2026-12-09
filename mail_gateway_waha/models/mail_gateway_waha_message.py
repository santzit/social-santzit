from odoo import fields, models


class MailGatewayWahaMessage(models.Model):
    _name = "mail.gateway.waha.message"
    _description = "Processed WAHA message"

    gateway_id = fields.Many2one("mail.gateway", required=True)
    channel_id = fields.Many2one("discuss.channel", required=True)
    mail_message_id = fields.Many2one("mail.message", ondelete="cascade")
    provider_id = fields.Char(required=True)

    _sql_constraints = [
        (
            "mail_gateway_waha_message_unique",
            "UNIQUE(gateway_id, provider_id)",
            "Incoming WAHA message has already been processed",
        ),
    ]
