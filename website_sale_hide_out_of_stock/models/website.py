from odoo import fields, models
from odoo.osv import expression
from odoo.tools import float_compare


class Website(models.Model):
    _inherit = 'website'

    hide_out_of_stock_products = fields.Boolean(
        string="Ocultar productos sin stock",
        default=True,
        help="Oculta de la tienda los productos almacenables sin stock y "
             "responde 'Página no encontrada' en su página si no tienen "
             "'Continuar vendiendo' marcado.",
    )

    def sale_product_domain(self):
        """Agrega al dominio de la tienda la condición de stock disponible."""
        domain = super().sale_product_domain()
        website = self or self.get_current_website()
        if website and website.hide_out_of_stock_products:
            stock_domain = website._get_in_stock_product_domain()
            if stock_domain:
                domain = expression.AND([domain, stock_domain])
        return domain

    def _get_in_stock_product_domain(self):
        """Dominio que deja pasar solo productos con stock libre en la tienda,
        salvo los no almacenables (servicios y consumibles sin control de
        inventario), que siempre se muestran. La casilla "Continuar vendiendo"
        no se tiene en cuenta.

        El stock se calcula exactamente igual que la tienda de Odoo
        (website_sale_stock): ``free_qty`` con ``warehouse_id`` del sitio web.
        Si el sitio web no tiene almacén asignado, se suman todos los almacenes
        de la compañía del sitio web. Como usa ``free_qty``, los kits (listas
        de materiales tipo kit de Fabricación) se calculan a partir de sus
        componentes.

        Funciona tanto sobre product.template como sobre product.product.
        """
        self.ensure_one()
        # Solo la compañía del sitio web: sin almacén asignado, free_qty suma
        # los almacenes de las compañías permitidas en el contexto.
        Product = self.env['product.product'].sudo().with_context(
            allowed_company_ids=[self.company_id.id],
        )
        candidates = Product.search([
            ('is_storable', '=', True),
            ('sale_ok', '=', True),
            ('company_id', 'in', [False, self.company_id.id]),
        ])
        if not candidates:
            return []

        variant_ids = self._get_in_stock_variants(candidates).ids

        return [
            '|',
            ('is_storable', '=', False),
            ('product_variant_ids', 'in', variant_ids),
        ]

    def _get_in_stock_variants(self, products):
        """Devuelve las variantes de ``products`` (product.product) con stock
        libre mayor que 0 en el almacén del sitio web o, si no tiene, en todos
        los almacenes de la compañía del sitio web."""
        self.ensure_one()
        products = products.sudo().with_context(
            allowed_company_ids=[self.company_id.id],
            warehouse_id=self.warehouse_id.id,
        )
        return products.filtered(
            lambda product: float_compare(
                product.free_qty, 0.0,
                precision_rounding=product.uom_id.rounding,
            ) > 0
        )

    def _is_product_page_hidden(self, template):
        """True si la página del producto debe responder "Página no
        encontrada": producto almacenable, sin "Continuar vendiendo" y sin
        stock en ninguna variante."""
        self.ensure_one()
        if not self.hide_out_of_stock_products:
            return False
        template = template.sudo()
        if not template.is_storable or template.allow_out_of_stock_order:
            return False
        return not self._get_in_stock_variants(template.product_variant_ids)
