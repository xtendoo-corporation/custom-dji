{
    'name': 'Sylonuba · Factura, rectificativa, presupuesto y pedido de compra',
    'version': '19.0.1.0.0',
    'summary': 'Facturas, rectificativas, presupuestos y pedidos de compra con el diseño corporativo de Sylonuba',
    'description': 'Misma familia visual que el albarán de Sylonuba (syl_albaran), pero distinguible: '
                   'factura con bloque azul marino y líneas agrupadas por albarán, rectificativa en '
                   'teja con la factura que rectifica, presupuesto en verde con fecha de validez y '
                   'teléfono del comercial, pedido de compra en turquesa con la entrega prevista.',
    'author': 'Sylonuba',
    'category': 'Accounting/Accounting',
    'license': 'LGPL-3',
    'depends': ['account', 'sale_stock', 'purchase_stock', 'syl_albaran'],
    'data': [
        'views/res_company_views.xml',
        'report/factura_templates.xml',
        'report/presupuesto_templates.xml',
        'report/compra_templates.xml',
        'report/acciones.xml',
    ],
    'assets': {
        'web.report_assets_common': [
            'syl_documentos/static/src/scss/documentos.scss',
        ],
    },
    'installable': True,
    'application': False,
}
