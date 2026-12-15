{
    'name': 'DJI · Albarán AMH',
    'version': '19.0.1.2.0',
    'summary': 'Albarán para AMH con sus códigos de artículo y, si se elige, los precios de su tarifa',
    'description': 'Guarda la tarifa de AMH (Agrupación Mayoristas Hostelería) y la equivalencia de cada '
                   'artículo de DJI con el suyo. Desde el albarán, el botón "Albarán AMH" enseña las '
                   'diferencias de precio, deja elegir cuáles aplicar e imprime el mismo albarán de DJI '
                   'con los códigos AMH. Los artículos sin equivalencia salen con código y precio de DJI.',
    'author': 'DJI',
    'category': 'Inventory/Inventory',
    'license': 'LGPL-3',
    'depends': ['dji_albaran', 'dji_documentos'],
    'external_dependencies': {'python': ['openpyxl']},
    'data': [
        'security/ir.model.access.csv',
        'views/amh_articulo_views.xml',
        'views/product_views.xml',
        'views/res_partner_views.xml',
        'views/stock_picking_views.xml',
        'views/account_move_views.xml',
        'wizard/albaran_amh_wizard_views.xml',
        'wizard/importar_views.xml',
        'views/menus.xml',
        'report/albaran_amh_templates.xml',
        'report/albaran_amh_action.xml',
    ],
    'installable': True,
    'application': False,
}
