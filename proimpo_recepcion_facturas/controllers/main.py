from odoo import http
from odoo.http import request


class FacturaRecibida(http.Controller):

    @http.route('/pfr/factura/<int:factura_id>', type='http', auth='user')
    def ver_factura(self, factura_id):
        """Muestra el PDF a quien pueda ver la OC o la entrada relacionada, sin copiar el archivo."""
        factura = request.env['account.move'].sudo().search([('id', '=', factura_id), ('pfr_estado', '!=', False)])
        ordenes = factura.pfr_oc_ids.ids
        usuario = request.env(user=request.env.user.id, su=False)
        permitido = bool(factura) and (
            (usuario['account.move'].has_access('read') and usuario['account.move'].search_count([('id', '=', factura.id)]))
            or (ordenes and usuario['purchase.order'].has_access('read') and usuario['purchase.order'].search_count([('id', 'in', ordenes)]))
            or (ordenes and usuario['stock.picking'].has_access('read') and usuario['stock.picking'].search_count([('purchase_id', 'in', ordenes)])))
        pdf = factura._pfr_pdf() if permitido else None
        if not pdf:
            return request.not_found()
        return request.env['ir.binary'].sudo()._get_stream_from(pdf).get_response(as_attachment=False)
