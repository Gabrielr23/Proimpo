# -*- coding: utf-8 -*-
{
    'name': "API de Seguimiento de tiempo",
    'version': '18.0.1.0.0',
    'category': 'Manufacturing',
    'summary': "Recibe por POST buenas, averías tipificadas y paradas, y las "
               "carga en el Seguimiento de tiempo de la orden de trabajo",
    'description': """
POST /api/v1/seguimiento-tiempo

Crea líneas de Seguimiento de tiempo en una orden de trabajo, tipifica las
averías y, si se pide, ajusta el centro de trabajo y marca la operación como
hecha. El token y el usuario se configuran en Parámetros del sistema
(mrp_seguimiento_api.*). No agrega campos, vistas ni menús.
""",
    'author': "PROIMPO S.A.S",
    'depends': ['mrp_averias_execution'],
    'data': ['data/ir_config_parameter_data.xml'],
    'installable': True,
    'application': False,
    'license': 'LGPL-3',
}
