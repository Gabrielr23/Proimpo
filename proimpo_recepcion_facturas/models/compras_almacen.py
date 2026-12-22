import logging

from markupsafe import Markup

from odoo import Command, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import formatLang

from . import lector

_logger = logging.getLogger(__name__)
# Los mismos prefijos de la regla "Validación Cuenta - CeCo" que bloquea al causar.
PREFIJOS_CECO = ('51', '52', '72', '73')


class PurchaseOrder(models.Model):
    _inherit = 'purchase.order'

    pfr_factura_ids = fields.Many2many('account.move', 'pfr_move_purchase_rel', 'order_id', 'move_id', 'Facturas recibidas', copy=False)
    pfr_facturas = fields.Html('Factura del proveedor', compute='_compute_pfr_facturas', sanitize=False)
    pfr_ceco_aviso = fields.Html('Centro de costo por corregir', compute='_compute_pfr_ceco_aviso', sanitize=False)

    def _compute_pfr_facturas(self):
        for orden in self:
            orden.pfr_facturas = orden.sudo().pfr_factura_ids._pfr_enlaces()

    @api.depends('order_line.product_id', 'order_line.analytic_distribution', 'order_line.display_type', 'fiscal_position_id', 'company_id')
    def _compute_pfr_ceco_aviso(self):
        for orden in self:
            avisos = orden._pfr_revisar_ceco() if orden.company_id.pfr_activo and orden.company_id.pfr_ceco_modo != 'no' else []
            orden.pfr_ceco_aviso = Markup('<br/>').join(Markup('%s') % a for a in dict.fromkeys(avisos)) or False

    def _pfr_revisar_ceco(self):
        """Líneas cuya cuenta de gasto no corresponde al centro de costo, con la misma regla que se aplica al causar."""
        self.ensure_one()
        avisos = []
        for linea in self.sudo().order_line:
            producto = linea.product_id.with_company(self.company_id)
            # Los productos inventariables se causan contra la cuenta puente, no contra el gasto.
            if linea.display_type or not producto or producto.is_storable:
                continue
            cuenta = producto.product_tmpl_id.get_product_accounts(self.sudo().fiscal_position_id)['expense']
            codigo = cuenta.with_company(self.company_id).code or ''
            if codigo[:2] not in PREFIJOS_CECO:
                continue
            ids = [int(i) for clave in (linea.analytic_distribution or {}) for i in clave.split(',') if i.isdigit()]
            cecos = self.env['account.analytic.account'].sudo().with_context(lang='es_CO', active_test=False).browse(ids).exists().filtered(
                lambda a: (a.root_plan_id.name or '').strip().lower() == 'centros de costo')
            nombre = producto.default_code or producto.name
            if not cecos:
                avisos.append(f'{nombre}: falta el centro de costo; la cuenta {codigo} necesita uno que empiece por {codigo[:2]}.')
            for ceco in cecos.filtered(lambda a: (a.name or '').strip()[:2] != codigo[:2]):
                avisos.append(f'{nombre}: la cuenta {codigo} necesita un centro de costo que empiece por {codigo[:2]}, y tiene {ceco.name}.')
        return avisos

    def button_confirm(self):
        for orden in self.filtered(lambda o: o.state in ('draft', 'sent') and o.company_id.pfr_activo and o.company_id.pfr_ceco_modo == 'bloquear'):
            avisos = list(dict.fromkeys(orden._pfr_revisar_ceco()))
            if avisos:
                raise UserError(f'{orden.name}: corrija el centro de costo antes de confirmar.\n' + '\n'.join(avisos))
        return super().button_confirm()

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
                m.ref or 'Sin número', formatLang(self.env, m.pfr_total, currency_obj=m.currency_id), 'Causada' if m.state == 'posted' else etiquetas.get(m.pfr_estado, ''), m.id)
            for m in self.filtered(lambda m: m.state != 'cancel' and m.pfr_estado)) or False
