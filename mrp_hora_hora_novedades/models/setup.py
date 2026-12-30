# -*- coding: utf-8 -*-
from odoo import api, models

PARAM_BLOQUEO = 'mrp_hora_hora_novedades.bloquear_hojas_pendientes'
PARAM_INICIALIZADO = 'mrp_hora_hora_novedades.bloqueo_inicializado'


class MrpHoraHoraNovedadSetup(models.AbstractModel):
    """Igual que print_hora_hora: los menús se buscan por nombre, sin xml_id
    ajeno. Si no aparece "Hora a hora", no se crea nada y el módulo carga."""
    _name = 'mrp.hora.hora.novedad.setup'
    _description = "Setup de novedades hora a hora"

    @api.model
    def configurar(self):
        Parametros = self.env['ir.config_parameter'].sudo()
        # Se enciende una sola vez. Si después lo apagan (Odoo borra el
        # parámetro), una actualización no lo vuelve a encender.
        if not Parametros.get_param(PARAM_INICIALIZADO):
            Parametros.set_param(PARAM_BLOQUEO, 'True')
            Parametros.set_param(PARAM_INICIALIZADO, '1')
        self._menus()

    def _menus(self):
        Menu = self.env['ir.ui.menu'].sudo()
        raiz = Menu.search([('name', 'in', ['Fabricación', 'Manufacturing']),
                            ('parent_id', '=', False)], limit=1)
        grupo = raiz and Menu.search([('name', '=', "Hora a hora"), ('parent_id', '=', raiz.id)], limit=1)
        if not grupo:
            return
        for nombre, xmlid, secuencia in (
                ("Novedades de máquina", 'mrp_hora_hora_novedades.action_novedades', 30),
                ("Configuración de novedades", 'mrp_hora_hora_novedades.action_configuracion', 90)):
            accion = self.env.ref(xmlid, raise_if_not_found=False)
            if not accion:
                continue
            valores = {'name': nombre, 'parent_id': grupo.id, 'sequence': secuencia,
                       'action': '%s,%s' % (accion._name, accion.id)}
            existente = Menu.search([('name', '=', nombre), ('parent_id', '=', grupo.id)], limit=1)
            if existente:
                existente.write(valores)
            else:
                Menu.create(valores)
