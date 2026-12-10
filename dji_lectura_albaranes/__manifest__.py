{
    'name': 'DJI · Lectura de albaranes de proveedor con IA',
    'version': '19.0.2.2.2',
    'summary': 'Lee el albarán o factura del proveedor con IA y lo empareja con el pedido de compra',
    'description': (
        'Desde el albarán de entrada de una compra se sube el documento del proveedor (PDF o foto). '
        'La IA lo lee, cada línea se empareja con el pedido de compra y se revisa con semáforo. '
        'Recepción desde cero (sin pedido) y con pedido. Revisión con semáforo, aplicación al albarán con '
        'confirmación y deshacer mientras no esté validado, y validación.'
    ),
    'author': 'DJI',
    'category': 'Inventory/Purchase',
    'license': 'LGPL-3',
    'depends': ['purchase_stock'],
    'external_dependencies': {'python': ['requests']},
    'data': [
        'security/groups.xml',
        'security/ir.model.access.csv',
        'data/parametros.xml',
        'views/lectura_views.xml',
        'views/stock_picking_views.xml',
        'wizard/subir_albaran_views.xml',
        'views/menus.xml',
    ],
    'installable': True,
    'application': False,
}
