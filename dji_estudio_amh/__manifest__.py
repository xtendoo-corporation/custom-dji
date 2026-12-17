{
    'name': 'DJI · Estudio tarifa AMH por cliente',
    'version': '19.0.1.0.0',
    'summary': 'Compara la tarifa de un cliente con la tarifa AMH y estudia sus compras',
    'description': 'Elige un cliente y compara su tarifa en Odoo con la tarifa AMH cargada. Genera la tabla '
                   'de equivalencias (código DJI ↔ código AMH), anota los artículos sin equivalencia y estudia '
                   'las ventas confirmadas de cada producto con equivalencia: unidades por año y acumuladas, '
                   'precio nuestro frente al precio AMH. Se puede exportar a Excel.',
    'author': 'DJI',
    'category': 'Sales/Sales',
    'license': 'LGPL-3',
    'depends': ['dji_albaran_amh', 'sale'],
    'external_dependencies': {'python': ['openpyxl']},
    'data': [
        'security/ir.model.access.csv',
        'views/estudio_amh_views.xml',
        'views/menus.xml',
    ],
    'installable': True,
    'application': False,
}
