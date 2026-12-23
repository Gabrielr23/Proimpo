# -*- coding: utf-8 -*-
"""18.0.1.8.0: las hojas con fecha toman el año de su fecha. Las sin fecha
ya impresas quedan sin año (salieron sin año impreso)."""


def migrate(cr, version):
    cr.execute("UPDATE mrp_hoja_hora SET anio = EXTRACT(YEAR FROM fecha)::int "
               "WHERE fecha IS NOT NULL AND anio IS NULL")
