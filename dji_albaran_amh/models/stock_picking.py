from odoo import api, fields, models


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
