{
    'name': 'DJI · Preparar y validar / Venta directa y facturar',
    'version': '19.0.1.0.0',
    'summary': 'Botones en el presupuesto para preparar y validar el reparto, o entregar y facturar una venta directa',
    'description': (
        'Preparar y validar: confirma el presupuesto, reserva y valida el picking de preparación del almacén '
        'central al furgón (sin entregas parciales). Venta directa y facturar: confirma, entrega en una sola '
        'operación desde el almacén al cliente y confirma la factura como último paso. Si cualquier comprobación '
        'falla, se deshace todo y se indica qué hacer a mano.'
    ),
    'author': 'DJI',
    'category': 'Sales/Inventory',
    'license': 'LGPL-3',
    'depends': ['sale_stock', 'account', 'product_expiry'],
    'data': [
        'security/groups.xml',
        'data/parametros.xml',
        'views/sale_order_views.xml',
    ],
    'installable': True,
    'application': False,
}
