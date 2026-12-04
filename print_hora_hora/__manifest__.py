# -*- coding: utf-8 -*-
{
    'name': "Print hora a hora",
    'version': '18.0.1.5.2',
    'category': 'Manufacturing',
    'summary': "Imprime las hojas hora a hora por centro de trabajo, con "
               "consecutivo de control y los códigos de averías y paradas "
               "de cada tipo de CT (PROIMPO)",
    'description': """
Primera parte del módulo de la hoja hora a hora (formato v5, opción C2).

Ventana "Imprimir hojas hora a hora": uno o varios centros de trabajo (o
todos los de un tipo), rango de fechas, turnos, excluir domingos y
festivos, impresión sin fecha, cantidad por línea, y órdenes (WH/MO) u operaciones
opcionales, a mano o traídas del plan.

Cada hoja impresa queda registrada con su consecutivo por máquina (por
ejemplo INY06-000142) y su estado: Impresa, Escaneada, Leída, Revisada,
Cargada o Anulada. Un número que falta es una hoja que no volvió.

El PDF (frente y reverso) lista las averías y las paradas del catálogo de
Odoo según el tipo de centro de trabajo (mrp_averias_execution). Las horas
de los tres turnos salen del calendario del CT. El PDF no se guarda en
Odoo.

La lectura con IA, la revisión y la carga llegan en versiones siguientes.
""",
    'author': "PROIMPO S.A.S",
    'depends': ['mrp', 'mrp_averias_execution'],
    'data': [
        'security/ir.model.access.csv',
        'data/ir_config_parameter_data.xml',
        'report/report_hoja.xml',
        'report/report_hoja_templates.xml',
        'views/mrp_hoja_hora_views.xml',
        'wizard/mrp_hoja_hora_imprimir_views.xml',
        'views/mrp_workcenter_views.xml',
        'data/menu_placement.xml',
    ],
    'installable': True,
    'application': False,
    'license': 'LGPL-3',
}
