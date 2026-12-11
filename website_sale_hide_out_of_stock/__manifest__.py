{
    'name': 'eCommerce: ocultar productos sin stock',
    'version': '18.0.1.4.1',
    'summary': 'Oculta de la tienda los productos sin stock (configurable por sitio web)',
    'description': """
Oculta de la tienda los productos sin stock. Se activa por sitio web en
Ajustes > Sitio web > "Ocultar productos sin stock" (debajo de Almacén; activo por defecto).

Reglas:
1. Listados (tienda, búsqueda, categorías y snippets): un producto almacenable sin
   stock se oculta, tenga o no "Continuar vendiendo". Reaparece cuando entra inventario.
   No se modifica el campo "Publicado".
2. Página del producto por URL directa: si no hay stock y "Continuar vendiendo" está
   desmarcado, responde "Página no encontrada" (404). Si está marcado, la página abre
   y se puede comprar. Los usuarios internos siempre ven la página.
3. Servicios y consumibles sin control de inventario: se muestran siempre (si están publicados).
4. Stock validado: el almacén del sitio web; si no tiene, todos los almacenes de la
   compañía del sitio. Cuenta el stock libre (a mano menos reservado).
5. Basta con que una variante tenga stock. Los kits cuentan según el stock de sus componentes.
    """,
    'category': 'Website/Website',
    'author': '',
    'license': 'LGPL-3',
    'depends': ['website_sale_stock'],
    'data': [
        'views/res_config_settings_views.xml',
    ],
    'installable': True,
    'application': False,
}
