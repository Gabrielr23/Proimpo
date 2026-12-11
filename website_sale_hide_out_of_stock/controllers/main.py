from werkzeug.exceptions import NotFound

from odoo.http import request, route

from odoo.addons.website_sale.controllers.main import WebsiteSale


class WebsiteSaleHideOutOfStock(WebsiteSale):

    @route()
    def product(self, product, category='', search='', **kwargs):
        """Responde "Página no encontrada" si el producto no tiene stock y
        tiene "Continuar vendiendo" desmarcado. Los usuarios internos siguen
        viendo la página para poder gestionarla."""
        if (
            not request.env.user._is_internal()
            and request.website._is_product_page_hidden(product)
        ):
            raise NotFound()
        return super().product(product, category=category, search=search, **kwargs)
