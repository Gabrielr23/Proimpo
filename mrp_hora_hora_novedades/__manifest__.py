# -*- coding: utf-8 -*-
{
    'name': "Novedades hora a hora (cambio de máquina)",
    'version': '18.0.1.0.0',
    'category': 'Manufacturing',
    'summary': "Resuelve el cambio de centro de trabajo al cargar hojas hora a "
               "hora por la API y deja registro de cada novedad",
    'description': """
Cuando una hoja llega por la API con otro centro de trabajo que el de su
operación:

* A. Operación sin empezar: la API le cambia el centro (ya lo hacía). Aquí se
  registra la novedad.
* B. Operación En proceso sin piezas: borra las líneas vacías, cancela la
  operación y crea una igual en el centro correcto.
* C. Operación En proceso con piezas, averías o paradas tipificadas: la cierra
  con lo que hizo y crea la continuación en el centro nuevo con lo que falta.

B y C solo se hacen con confirmar_cambio_ct = true. Nunca borra líneas con
buenas, averías o paradas tipificadas. Bloqueo opcional si la máquina anterior
tiene hojas impresas sin cargar (Fabricación > Hora a hora > Configuración de
novedades).
""",
    'author': "PROIMPO S.A.S",
    'depends': ['mrp_seguimiento_api'],
    'data': [
        'security/ir.model.access.csv',
        'data/ir_sequence_data.xml',
        'views/mrp_hora_hora_novedad_views.xml',
        'views/res_config_settings_views.xml',
        'data/setup_data.xml',
    ],
    'uninstall_hook': 'uninstall_hook',
    'installable': True,
    'application': False,
    'license': 'LGPL-3',
}
