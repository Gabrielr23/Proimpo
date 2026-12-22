{
    'name': 'PROIMPO - Recepción de facturas de proveedor',
    'version': '18.0.1.4.0',
    'category': 'Accounting',
    'summary': 'Lee el ZIP de la factura electrónica, la cruza con la orden de compra y avisa al responsable',
    'author': 'PROIMPO S.A.S',
    'license': 'LGPL-3',
    'depends': ['account_edi_ubl_cii', 'purchase_stock'],
    'data': [
        'data/cron.xml',
        'views/account_move_views.xml',
        'views/res_company_views.xml',
        'views/res_partner_views.xml',
        'views/compras_almacen_views.xml',
    ],
}
