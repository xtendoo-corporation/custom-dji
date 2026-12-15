from markupsafe import Markup, escape

from odoo import _, api, fields, models


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    dji_amh_visible = fields.Boolean(compute='_compute_dji_amh_visible')
    dji_amh_precios = fields.Json(
        string='Precios AMH elegidos', copy=False,
        help='Artículos de este albarán a los que se aplica el precio de la tarifa AMH: {id de producto: true/false}.')

    @api.depends('partner_id', 'sale_id.partner_id', 'sale_id.partner_invoice_id')
    def _compute_dji_amh_visible(self):
        for picking in self:
            pedido = picking.sale_id
            contactos = picking.partner_id | pedido.partner_id | pedido.partner_invoice_id
            picking.dji_amh_visible = any(contactos.commercial_partner_id.mapped('dji_amh_cliente'))

    # ------------------------------------------------------------
    # Ganchos de dji_albaran: solo cambian al imprimir el albarán AMH
    # (contexto dji_amh). El albarán normal no se toca.
    # ------------------------------------------------------------
    def _dji_albaran_codigo(self, producto):
        if self.env.context.get('dji_amh') and producto.dji_amh_articulo_id:
            return producto.dji_amh_articulo_id.codigo
        return super()._dji_albaran_codigo(producto)

    def _dji_albaran_neto(self, sale_line, producto):
        neto = super()._dji_albaran_neto(sale_line, producto)
        if not self.env.context.get('dji_amh') or not producto.dji_amh_articulo_id:
            return neto
        if not (self.dji_amh_precios or {}).get(str(producto.id)):
            return neto
        precio = producto.product_tmpl_id.dji_amh_precio
        # El precio AMH va por unidad del producto; la línea puede ir en otra unidad (cajas…)
        if sale_line.product_uom_id and sale_line.product_uom_id != producto.uom_id:
            precio = producto.uom_id._compute_price(precio, sale_line.product_uom_id)
        return precio

    def _dji_amh_aplicar_venta(self, productos):
        """Pone en la línea de venta el precio AMH de los productos elegidos,
        para que el albarán del cliente y la venta no tengan diferencias.
        Las líneas ya facturadas no se tocan y se devuelven para avisar."""
        self.ensure_one()
        pedido = self._dji_albaran_pedido()
        cambiadas, facturadas = [], []
        for producto in productos:
            tmpl = producto.product_tmpl_id
            if not tmpl.dji_amh_articulo_id:
                continue
            lineas = pedido.order_line.filtered(
                lambda l: l.product_id == producto and not self._dji_es_promo(l))
            for linea in lineas:
                if linea.qty_invoiced:
                    facturadas.append(producto.display_name)
                    continue
                precio = tmpl.dji_amh_precio
                # El precio AMH va por unidad del producto; la línea puede ir en otra unidad
                if linea.product_uom_id and linea.product_uom_id != producto.uom_id:
                    precio = producto.uom_id._compute_price(precio, linea.product_uom_id)
                # El precio AMH ya es neto: se quita el descuento para que la venta coincida
                linea.write({'price_unit': precio, 'discount': 0.0})
                cambiadas.append('%s: %s' % (producto.display_name, ('%.3f' % precio).replace('.', ',')))
        if cambiadas or facturadas:
            cuerpo = Markup('<p><b>%s</b></p>') % _('Precios AMH aplicados a la venta %s', pedido.name)
            if cambiadas:
                cuerpo += Markup('<ul>%s</ul>') % Markup('').join(
                    Markup('<li>%s</li>') % escape(c) for c in cambiadas)
            if facturadas:
                cuerpo += Markup('<p>%s %s</p>') % (
                    _('No cambiados (ya facturados):'), ', '.join(facturadas))
            self.message_post(body=cuerpo)
        return cambiadas, facturadas

    def dji_amh_abrir_asistente(self):
        self.ensure_one()
        asistente = self.env['dji.albaran.amh.wizard'].create({'picking_id': self.id})
        asistente._cargar_lineas()
        return {
            'type': 'ir.actions.act_window',
            'name': 'Albarán AMH',
            'res_model': 'dji.albaran.amh.wizard',
            'res_id': asistente.id,
            'view_mode': 'form',
            'target': 'new',
        }
