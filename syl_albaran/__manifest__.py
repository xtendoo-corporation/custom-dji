{
    'name': 'Sylonuba · Albarán de entrega',
    'version': '19.0.1.0.0',
    'summary': 'Albarán de entrega y de devolución con el diseño corporativo de Sylonuba (sustituye al de serie)',
    'description': 'Albarán rediseñado para Sylonuba: número del albarán sin prefijo (2026/07570; '
                   'devoluciones Ret/00001), también al imprimir desde el PICK; precios del pedido, '
                   'comercial, observaciones, recibí conforme y firma del cliente. Logo de documentos '
                   'propio en la ficha de la empresa. Opción por cliente de albarán sin precios.',
    'author': 'Sylonuba',
    'category': 'Inventory/Inventory',
    'license': 'LGPL-3',
    'depends': ['stock', 'sale_stock'],
    'data': [
        'views/res_partner_views.xml',
        'views/res_company_views.xml',
        'report/paperformat.xml',
        'report/albaran_templates.xml',
        'report/albaran_action.xml',
    ],
    'assets': {
        'web.report_assets_common': [
            'syl_albaran/static/src/scss/albaran.scss',
        ],
    },
    'installable': True,
    'application': False,
}
