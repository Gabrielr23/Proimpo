# -*- coding: utf-8 -*-

{
    "name": "NEXPRINT: Motor e-CF (Facturación Electrónica DGII)",
    "summary": "Conector oficial de NEXPRINT para facturación electrónica en República Dominicana. Totalmente compatible con la normativa de la DGII.",
    "description": "Integración nativa con el Gestor de Autorizaciones Electrónicas (GAE) de la DGII "
                   "para la emisión de Comprobantes Fiscales Electrónicos bajo la Ley 32-23.",
    "author": "SERVICIOS NEXPRINT, ELABORADO POR ING. MARY DEL VILLAR SAEZ",
    "website": "https://www.gruponexprint.com",
    "category": "Accounting/Localizations/Account Charts",
    "license": "LGPL-3",
    "version": "18.0.1.3.1",
    "images": ["static/description/banner.png"],
    "support": "gruponexprint@gmail.com",
    "depends": ["account", "l10n_latam_invoice_document", "nexprint_l10n_do_accounting"],
    "data": [
        "security/ir.model.access.csv",
        "data/ecf_type_data.xml",
        "data/l10n_latam_document_type_data.xml",
        "data/ir_cron.xml",
        "views/res_config_settings_view.xml",
        "views/account_move_views.xml",
        "views/account_move_reversal_views.xml",
        "views/account_tax_views.xml",
        "views/report_invoice_ecf.xml",
    ],
    "external_dependencies": {
        "python": ["qrcode", "requests"],
    },
    "post_init_hook": "post_init_hook",
    "post_migrate": "post_migrate",
    "installable": True,
    "application": False,
    "auto_install": False,
}
