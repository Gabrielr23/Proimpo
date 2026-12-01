# -*- coding: utf-8 -*-
from odoo import models


class MrpHojaHoraSetup(models.AbstractModel):
    """Menús ubicados en cada actualización (no post_init_hook: en esta
    base los módulos siempre se actualizan, no se instalan de cero).

    No se usa ningún xml_id de menú ajeno: el menú raíz de Fabricación se
    busca por nombre, igual que en mrp_averias_execution. Si no aparece,
    no se crea nada y el módulo carga igual.
    """
    _name = 'mrp.hoja.hora.setup'
    _description = "Setup de print_hora_hora (menús)"

    def _raiz(self, nombres):
        return self.env['ir.ui.menu'].sudo().search(
            [('name', 'in', nombres), ('parent_id', '=', False)], limit=1)

    def _menu(self, nombre, padre, accion_xmlid=None, secuencia=10):
        Menu = self.env['ir.ui.menu'].sudo()
        valores = {'name': nombre, 'parent_id': padre.id, 'sequence': secuencia}
        if accion_xmlid:
            accion = self.env.ref(accion_xmlid, raise_if_not_found=False)
            if not accion:
                return Menu
            valores['action'] = '%s,%s' % (accion._name, accion.id)
        existente = Menu.search([('name', '=', nombre), ('parent_id', '=', padre.id)], limit=1)
        if existente:
            existente.write(valores)
            return existente
        return Menu.create(valores)

    def fix_menu_placement(self):
        raiz = self._raiz(['Fabricación', 'Manufacturing'])
        if not raiz:
            return
        grupo = self._menu("Hora a hora", raiz, secuencia=25)
        self._menu("Imprimir hojas", grupo, 'print_hora_hora.action_imprimir_hojas', 10)
        self._menu("Hojas impresas", grupo, 'print_hora_hora.action_hojas_hora', 20)
        self._menu("Consecutivo por máquina", grupo, 'print_hora_hora.action_consecutivo_ct', 30)
