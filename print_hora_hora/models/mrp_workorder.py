# -*- coding: utf-8 -*-
from odoo import _, fields, models


class MrpWorkorder(models.Model):
    _inherit = 'mrp.workorder'

    hh_hojas_count = fields.Integer(
        string="Hojas hora a hora", compute='_compute_hh_hojas_count',
        help="Hojas de esta orden de trabajo ya digitalizadas (cargadas o anuladas).")

    def _hh_dominio_hojas(self):
        return [('workorder_id', 'in', self.ids), ('state', 'in', ('cargada', 'anulada'))]

    def _compute_hh_hojas_count(self):
        conteo = {}
        if self.ids:
            for wo, total in self.env['mrp.hoja.hora']._read_group(
                    self._hh_dominio_hojas(), ['workorder_id'], ['__count']):
                conteo[wo.id] = total
        for wo in self:
            wo.hh_hojas_count = conteo.get(wo.id, 0)

    def action_ver_hojas_hora(self):
        """Hojas impresas de esta orden de trabajo, cargadas o anuladas,
        agrupadas por orden de trabajo."""
        self.ensure_one()
        accion = self.env['ir.actions.act_window']._for_xml_id('print_hora_hora.action_hojas_hora')
        accion.update({
            'name': _("Hojas hora a hora · %s", self.display_name),
            'domain': self._hh_dominio_hojas(),
            'context': {'group_by': ['workorder_id'], 'create': False},
        })
        return accion
