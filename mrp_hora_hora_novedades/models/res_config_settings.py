# -*- coding: utf-8 -*-
from odoo import fields, models

from .setup import PARAM_BLOQUEO


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    hh_bloquear_hojas_pendientes = fields.Boolean(
        string="Bloquear si la máquina anterior tiene hojas sin cargar",
        config_parameter=PARAM_BLOQUEO,
        help="Encendido: en un cambio de máquina con piezas (caso C), la API no "
             "crea la continuación mientras la máquina anterior tenga hojas "
             "impresas sin cargar de esa orden. Así lo hecho en la máquina "
             "anterior queda completo antes de calcular lo que falta.")
