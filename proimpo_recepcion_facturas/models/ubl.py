from odoo import api, fields, models

from . import lector


class AccountMove(models.Model):
    _inherit = 'account.move'

    @api.model
    def _get_ubl_cii_builder_from_xml_tree(self, tree):
        # La DIAN escribe "UBL 2.1" y Odoo estándar espera "2.1".
        builder = super()._get_ubl_cii_builder_from_xml_tree(tree)
        if builder is None and (tree.findtext('{*}UBLVersionID') or '').strip() == 'UBL 2.1':
            return self.env['account.edi.xml.ubl_21']
        return builder


class AccountEdiCommon(models.AbstractModel):
    _inherit = 'account.edi.common'

    def _import_partner(self, company_id, *args, **kwargs):
        # Busca por NIT, con o sin dígito de verificación. Un proveedor nuevo no se crea solo: se avisa.
        if self.env.context.get('pfr_nit_proveedor'):
            return self.env['res.partner']._pfr_por_nit(self.env.context['pfr_nit_proveedor'], company_id), []
        return super()._import_partner(company_id, *args, **kwargs)


class ResPartner(models.Model):
    _inherit = 'res.partner'

    pfr_rtefte_modo = fields.Selection(
        [('historial', 'Según historial'), ('no_aplica', 'No aplica'), ('fija', 'Tarifa fija'), ('producto', 'Según el producto')],
        'ReteFuente compras', company_dependent=True,
        help='Cómo se propone la retención en la fuente en las facturas recibidas. Vacío equivale a Según historial.')
    pfr_rtefte_tax_id = fields.Many2one(
        'account.tax', 'Tarifa ReteFuente', company_dependent=True,
        domain="[('type_tax_use', '=', 'purchase'), ('amount', '<', 0), ('name', 'ilike', 'RteFte')]")

    @api.model
    def _pfr_por_nit(self, nit, company):
        if not nit:
            return self.browse()
        candidatos = self.search([
            ('vat', '!=', False), ('parent_id', '=', False), ('company_id', 'in', (False, company.id)),
            '|', ('vat', '=like', nit[:-1] + '%'), ('vat', 'like', '.'),
        ]).filtered(lambda p: lector.nit_coincide(p.vat, nit))
        return candidatos.sorted(lambda p: (p.supplier_rank, -p.id), reverse=True)[:1]
