from odoo import models


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    def _get_delivery_methods(self):
        """Un solo método por municipio.

        Primero se aplican todas las reglas estándar de disponibilidad (destino, peso,
        volumen, etiquetas, reglas de precio). Si después quedan dos o más métodos que
        restringen por municipio para la dirección de entrega, se conserva solo el de mayor
        prioridad (menor secuencia en la lista de métodos de envío). Los métodos sin
        restricción por municipio (p. ej. recogida en tienda) no se ven afectados.
        """
        methods = super()._get_delivery_methods()
        website = self.website_id
        if (
            not website or not website.shop_city_select
            or not website.shop_single_method_per_city or len(methods) < 2
        ):
            return methods
        restricted = methods.filtered('city_ids')
        if len(restricted) < 2:
            return methods
        keep = restricted.sorted(lambda carrier: (carrier.sequence, carrier.id))[:1]
        return methods - (restricted - keep)
