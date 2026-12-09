from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    shop_city_select = fields.Boolean(related='website_id.shop_city_select', readonly=False)
    shop_allow_international_shipping = fields.Boolean(
        related='website_id.shop_allow_international_shipping', readonly=False,
    )
