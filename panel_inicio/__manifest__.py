{
    'name': 'Panel de inicio',
    'version': '19.0.1.0.0',
    'summary': 'Panel con accesos directos a las funciones más usadas (presupuestos, pedidos, facturas, clientes, productos, historial de movimientos)',
    'description': (
        'Página "Panel" en el menú superior con tarjetas que llevan a las acciones más usadas. '
        'Las tarjetas se resuelven por el identificador de la acción estándar de Odoo, así que el '
        'mismo módulo sirve en cualquier instalación. Solo muestra las tarjetas a las que el usuario '
        'tiene acceso.'
    ),
    'author': 'Xtendoo',
    'category': 'Tools',
    'license': 'LGPL-3',
    'depends': ['web', 'sale', 'account', 'stock'],
    'data': [
        'views/panel_templates.xml',
        'views/menus.xml',
    ],
    'installable': True,
    'application': False,
}
