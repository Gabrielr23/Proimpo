{
    'name': 'Restricción de envío por municipio',
    'version': '18.0.1.0.1',
    'summary': 'Limita los métodos de envío a municipios (res.city) específicos.',
    'description': """
Agrega el campo «Municipios» a los métodos de envío (pestaña Disponibilidad).
Si el campo está vacío, el método se comporta como en el estándar.
Si tiene valores, solo está disponible para direcciones cuyo municipio
(city_id) esté en la lista. Incluye un aviso de municipios repetidos entre
métodos del mismo sitio y un asistente para importar municipios desde
Excel o CSV.
""",
    'category': 'Inventory/Delivery',
    'author': 'Proimpo S.A.S.',
    'license': 'LGPL-3',
    'depends': ['delivery', 'base_address_extended'],
    'data': [
        'security/ir.model.access.csv',
        'views/delivery_carrier_views.xml',
        'wizard/delivery_carrier_city_import_views.xml',
    ],
    'installable': True,
    'application': False,
}
