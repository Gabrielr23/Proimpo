# -*- coding: utf-8 -*-
{
    'name': 'PROIMPO - Documento soporte sin ReteICA en el XML',
    'version': '18.0.1.0.0',
    'summary': 'Quita la ReteICA del XML del documento soporte (Carvajal) '
               'sin quitarla del asiento contable.',
    'description': """
El anexo técnico del documento soporte de la DIAN no admite ReteICA (código 07)
dentro del grupo de retenciones, y el documento se rechaza.

Este módulo deja la ReteICA en el documento soporte (asiento contable completo:
gasto, 2368 ReteICA y cuenta por pagar neta) y la elimina únicamente del XML
que se envía a Carvajal. Las facturas de venta y las notas de venta no cambian.
    """,
    'author': 'PROIMPO S.A.S.',
    'category': 'Accounting/Localizations/EDI',
    'depends': ['l10n_co_edi'],
    'data': [],
    'installable': True,
    'application': False,
    'license': 'LGPL-3',
}
