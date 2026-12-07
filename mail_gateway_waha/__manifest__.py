# Copyright 2026 Santzit
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

{
    "name": "Mail WAHA Gateway",
    "summary": "WAHA (WhatsApp) gateway integration for Odoo",
    "version": "18.0.1.0.0",
    "license": "AGPL-3",
    "author": "Santzit",
    "website": "https://github.com/santzit/social-santzit",
    "depends": ["mail_gateway", "phone_validation"],
    "external_dependencies": {"python": ["requests"]},
    "data": [],
    "installable": True,
    "auto_install": False,
}
