# -*- coding: utf-8 -*-
{
    'name': "API de Seguimiento de tiempo",
    'version': '18.0.1.1.0',
    'category': 'Manufacturing',
    'summary': "Recibe por POST buenas, averías tipificadas y paradas, y las "
               "carga en el Seguimiento de tiempo de la orden de trabajo",
    'description': """
POST /api/v1/seguimiento-tiempo

Recibe una hoja hora a hora (print_hora_hora): crea sus líneas de
Seguimiento de tiempo, tipifica las averías, ajusta el centro de trabajo, puede
marcar la operación como hecha y deja la hoja Cargada con su link de escaneo.
También anula hojas con su motivo. El token y el usuario se configuran en Parámetros del sistema
(mrp_seguimiento_api.*). No agrega campos, vistas ni menús.
""",
    'author': "PROIMPO S.A.S",
    'depends': ['mrp_averias_execution', 'print_hora_hora'],
    'data': ['data/ir_config_parameter_data.xml'],
    'installable': True,
    'application': False,
    'license': 'LGPL-3',
}
