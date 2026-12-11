from datetime import datetime

from markupsafe import Markup

from odoo import fields
from odoo.http import Controller, request, route

# Tarjetas del panel. "accion" es el identificador (xmlid) de la acción estándar de Odoo;
# "modelo" sirve para ocultar la tarjeta si el usuario no puede leer ese modelo.
TARJETAS = [
    {'nombre': 'Presupuestos', 'descripcion': 'Presupuestos de venta',
     'accion': 'sale.action_quotations_with_onboarding', 'modelo': 'sale.order',
     'color': '#e07b10', 'icono': 'documento'},
    {'nombre': 'Pedidos', 'descripcion': 'Ventas confirmadas',
     'accion': 'sale.action_orders', 'modelo': 'sale.order',
     'color': '#d6173a', 'icono': 'carrito'},
    {'nombre': 'Facturas', 'descripcion': 'Facturas de clientes y rectificativas',
     'accion': 'account.action_move_out_invoice_type', 'modelo': 'account.move',
     'color': '#1f7a4a', 'icono': 'factura'},
    {'nombre': 'Clientes', 'descripcion': 'Fichas de clientes',
     'accion': 'base.action_partner_form', 'modelo': 'res.partner',
     'color': '#0b2a5b', 'icono': 'personas'},
    {'nombre': 'Productos', 'descripcion': 'Productos y precios',
     'accion': 'sale.product_template_action', 'modelo': 'product.template',
     'color': '#e07b10', 'icono': 'caja'},
    {'nombre': 'Historial de movimientos', 'descripcion': 'Entradas y salidas de stock',
     'accion': 'stock.stock_move_line_action', 'modelo': 'stock.move.line',
     'color': '#5a6470', 'icono': 'reloj'},
]

ICONOS = {
    'documento': '<path d="M14 2H6v20h12V8z"/><path d="M14 2v6h6M8 13h8M8 17h8"/>',
    'carrito': '<circle cx="9" cy="20" r="1.5"/><circle cx="18" cy="20" r="1.5"/>'
               '<path d="M2 3h3l2.6 12.4a2 2 0 0 0 2 1.6h9.7a2 2 0 0 0 2-1.6L23 7H6"/>',
    'factura': '<path d="M4 2h16v20l-3-2-3 2-3-2-3 2-4-2z"/><path d="M8 7h8M8 11h8"/>',
    'personas': '<circle cx="9" cy="7" r="4"/><path d="M2 21v-2a4 4 0 0 1 4-4h6a4 4 0 0 1 4 4v2"/>'
                '<path d="M16 3a4 4 0 0 1 0 8M22 21v-2a4 4 0 0 0-3-3.9"/>',
    'caja': '<path d="M21 8l-9-5-9 5v8l9 5 9-5z"/><path d="M3 8l9 5 9-5M12 13v8"/>',
    'reloj': '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
}


def url_accion(env, xmlid):
    """Ruta corta de la acción (p. ej. /odoo/sales) o /odoo/action-<xmlid> si no tiene."""
    # sudo: el usuario puede no tener lectura sobre ir.actions.act_window (p. ej. comerciales).
    # Solo se lee la URL de la acción; la visibilidad de cada tarjeta la decide tarjetas_visibles().
    accion = env.sudo().ref(xmlid, raise_if_not_found=False)
    if not accion or accion._name != 'ir.actions.act_window':
        return False
    return '/odoo/%s' % (accion.path or 'action-%s' % xmlid)


def tarjetas_visibles(env):
    tarjetas = []
    for t in TARJETAS:
        if not env[t['modelo']].with_user(env.user).check_access_rights('read', raise_exception=False):
            continue
        url = url_accion(env, t['accion'])
        if not url:
            continue
        tarjetas.append(dict(t, url=url, svg=Markup(ICONOS[t['icono']])))
    return tarjetas


def saludo(env):
    hora = fields.Datetime.context_timestamp(env.user, datetime.now()).hour
    if hora < 14:
        return 'Buenos días'
    if hora < 21:
        return 'Buenas tardes'
    return 'Buenas noches'


class PanelInicio(Controller):

    @route('/panel', type='http', auth='user', website=False)
    def panel(self, **kw):
        env = request.env
        html = env['ir.ui.view']._render_template('panel_inicio.panel_page', {
            'tarjetas': tarjetas_visibles(env),
            'saludo': saludo(env),
            'usuario': env.user,
            'empresa': env.company,
        })
        if isinstance(html, str):
            html = html.encode('utf-8')
        return request.make_response(b'<!DOCTYPE html>\n' + html,
                                     headers=[('Content-Type', 'text/html; charset=utf-8')])
