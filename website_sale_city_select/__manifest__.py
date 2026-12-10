{
    'name': 'Selector de municipio en checkout',
    'version': '18.0.1.3.0',
    'summary': 'Checkout con Departamento → Municipio del maestro, país fijo u opción internacional, por sitio web.',
    'description': """
Ajustes por sitio web (apagados por defecto):

* Seleccionar municipio del maestro: el cliente elige Departamento y luego
  Municipio (res.city) en una lista filtrada; el municipio es obligatorio.
* Permitir envíos internacionales: si está apagado, el campo País se oculta y
  la dirección queda en el país de la compañía del sitio.

Además muestra un mensaje claro cuando el municipio no tiene cobertura de
ningún método de envío (la compra queda bloqueada por las validaciones
estándar de Odoo).
""",
    'category': 'Website/Website',
    'author': 'Proimpo S.A.S.',
    'license': 'LGPL-3',
    'depends': ['website_sale', 'delivery_city_restriction'],
    'data': [
        'data/ir_model_fields.xml',
        'views/res_config_settings_views.xml',
        'views/templates.xml',
    ],
    'assets': {
        'web.assets_frontend': [
            'website_sale_city_select/static/src/js/address.js',
        ],
        'web.assets_tests': [
            'website_sale_city_select/static/tests/tours/*.js',
        ],
    },
    'installable': True,
    'application': False,
}
