# -*- coding: utf-8 -*-
"""1.7.0: solo quedan los estados Impresa, Cargada y Anulada. Las hojas
que estuvieran en Escaneada, Leída o Revisada vuelven a Impresa (aún no
se han cargado)."""


def migrate(cr, version):
    cr.execute("""
        UPDATE mrp_hoja_hora SET state = 'impresa'
         WHERE state IN ('escaneada', 'leida', 'revisada')
    """)
