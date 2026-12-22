import logging

from markupsafe import Markup

from odoo import Command, fields, models
from odoo.tools import formatLang

from . import lector

_logger = logging.getLogger(__name__)


class PurchaseOrder(models.Model):
    _inherit = 'purchase.order'

    pfr_factura_ids = fields.Many2many('account.move', 'pfr_move_purchase_rel', 'order_id', 'move_id', 'Facturas recibidas', copy=False)
    pfr_facturas = fields.Html('Factura del proveedor', compute='_compute_pfr_facturas', sanitize=False)

    def _compute_pfr_facturas(self):
        for orden in self:
            orden.pfr_facturas = orden.sudo().pfr_factura_ids._pfr_enlaces()

    def button_approve(self, force=False):
        """La OC creada después de recibir la factura: si trae su número en Referencia del proveedor, se cruza sola."""
        res = super().button_approve(force=force)
        for orden in self.sudo().filtered(lambda o: o.state in ('purchase', 'done') and o.company_id.pfr_activo):
            facturas = self.env['account.move'].sudo().search([
                ('pfr_estado', 'in', ('sin_oc', 'oc_sugerida')), ('state', '=', 'draft'), ('company_id', '=', orden.company_id.id),
                ('commercial_partner_id', '=', orden.partner_id.commercial_partner_id.id)])
            numero = lector.normalizar_numero(orden.partner_ref)
            propia = facturas.filtered(lambda m: numero and lector.normalizar_numero(m.ref) == numero)
            for factura in propia or facturas.filtered(lambda m: m.pfr_estado == 'sin_oc'):
                try:
                    with self.env.cr.savepoint():
                        if propia:
                            factura.pfr_oc_ids = [Command.set(orden.ids)]
                        factura.with_context(pfr_oc_elegida=bool(propia))._pfr_cruzar()
                except Exception:  # una falla en el cruce nunca debe impedir confirmar la OC
                    _logger.exception('Recepción de facturas: no se pudo cruzar %s', factura.ref)
        return res

    def _pfr_entradas_pendientes(self):
        return self.sudo().picking_ids.filtered(lambda p: p.picking_type_code == 'incoming' and p.state not in ('done', 'cancel'))


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    pfr_facturas = fields.Html('Factura del proveedor', compute='_compute_pfr_facturas', sanitize=False)

    def _compute_pfr_facturas(self):
        for entrada in self:
            entrada.pfr_facturas = entrada.picking_type_code == 'incoming' and entrada.sudo().purchase_id.pfr_factura_ids._pfr_enlaces()

    def _action_done(self):
        res = super()._action_done()
        ordenes = self.sudo().filtered(lambda p: p.picking_type_code == 'incoming').purchase_id
        for factura in ordenes.pfr_factura_ids.filtered(
                lambda m: m.state == 'draft' and m.pfr_estado in ('esperando_entrada', 'diferencia') and not m.invoice_line_ids.purchase_line_id):
            try:
                with self.env.cr.savepoint():
                    factura._pfr_cruzar()
            except Exception:  # una falla en el cruce nunca debe impedir registrar la entrada
                _logger.exception('Recepción de facturas: no se pudo cruzar %s', factura.ref)
        return res


class AccountMove(models.Model):
    _inherit = 'account.move'

    def _pfr_pdf(self):
        self.ensure_one()
        return self.env['ir.attachment'].sudo().search([
            ('res_model', '=', 'account.move'), ('res_id', '=', self.id), ('mimetype', '=', 'application/pdf')], order='id', limit=1)

    def _pfr_enlaces(self):
        """Enlaces al PDF original; el archivo queda solo en la factura."""
        etiquetas = dict(self._fields['pfr_estado'].selection)
        return Markup('<br/>').join(
            Markup('<b>%s</b> · %s · %s · <a href="/pfr/factura/%s" target="_blank">Ver factura</a>') % (
                m.ref or 'Sin número', formatLang(self.env, m.pfr_total, currency_obj=m.currency_id), etiquetas.get(m.pfr_estado, ''), m.id)
            for m in self.filtered(lambda m: m.state != 'cancel' and m.pfr_estado)) or False
