from odoo import fields, models


class MailGateway(models.Model):
    _inherit = "mail.gateway"

    waha_api_url = fields.Char(string="WAHA API URL")
    waha_token = fields.Char(string="WAHA API Token")
    waha_from_phone = fields.Char(string="WAHA From Phone")
    waha_security_key = fields.Char(string="WAHA Webhook Secret")
    waha_session_name = fields.Char(string="WAHA Session Name")
    waha_timeout = fields.Integer(string="WAHA Request Timeout (s)", default=10)
    waha_integrated_webhook_state = fields.Selection(
        [
            ("not_configured", "Not configured"),
            ("pending", "Pending"),
            ("integrated", "Integrated"),
        ],
        string="WAHA Webhook State",
        default="not_configured",
    )
    gateway_type = fields.Selection(
        selection_add=[("waha", "WAHA")], ondelete={"waha": "cascade"}
    )
