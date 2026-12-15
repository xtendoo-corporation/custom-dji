from odoo import api, fields, models


class DjiAlbaranAmhWizard(models.TransientModel):
    """Antes de imprimir el albarán AMH: qué artículos cambian de código y
    en cuáles se aplica el precio de la tarifa AMH."""
    _name = 'dji.albaran.amh.wizard'
    _description = 'Albarán AMH: elegir precios'

    picking_id = fields.Many2one('stock.picking', required=True, ondelete='cascade')
    linea_ids = fields.One2many('dji.albaran.amh.wizard.linea', 'wizard_id', string='Líneas')
    hay_diferencias = fields.Boolean(compute='_compute_resumen')
    resumen = fields.Char(compute='_compute_resumen')

    @api.depends('linea_ids.diferencia', 'linea_ids.codigo_amh')
    def _compute_resumen(self):
        for wiz in self:
            sin = len(wiz.linea_ids.filtered(lambda l: not l.codigo_amh))
            dif = len(wiz.linea_ids.filtered(lambda l: l.codigo_amh and abs(l.diferencia) >= 0.005))
            wiz.hay_diferencias = bool(dif)
            partes = [f'{len(wiz.linea_ids)} artículos', f'{dif} con precio distinto en la tarifa AMH']
            if sin:
                partes.append(f'{sin} sin equivalencia (salen con código y precio DJI)')
            wiz.resumen = ' · '.join(partes)

    def _cargar_lineas(self):
        self.ensure_one()
        picking = self.picking_id
        pedido = picking._dji_albaran_pedido()
        elegidos = picking.dji_amh_precios or {}
        lineas = []
        vistos = set()
        for move in picking.move_ids.filtered(lambda m: m.state != 'cancel').sorted(lambda m: (m.sequence, m.id)):
            producto = move.product_id
            if producto.id in vistos:
                continue
            vistos.add(producto.id)
            sale_line = move.sale_line_id or pedido.order_line.filtered(
                lambda l: l.product_id == producto and not picking._dji_es_promo(l))[:1]
            precio = 0.0
            if sale_line and not picking._dji_es_promo(sale_line):
                precio = picking._dji_albaran_neto(sale_line, producto)
                if sale_line.product_uom_id and sale_line.product_uom_id != producto.uom_id:
                    # a precio por unidad del producto, para compararlo con AMH
                    precio = sale_line.product_uom_id._compute_price(precio, producto.uom_id)
            tmpl = producto.product_tmpl_id
            precio_amh = tmpl.dji_amh_precio if tmpl.dji_amh_articulo_id else 0.0
            distinto = bool(tmpl.dji_amh_articulo_id) and abs(precio - precio_amh) >= 0.005
            lineas.append((0, 0, {
                'product_id': producto.id,
                'precio_albaran': precio,
                'precio_amh': precio_amh,
                'aplicar': elegidos.get(str(producto.id), distinto),
            }))
        self.linea_ids = [(5, 0, 0)] + lineas

    def accion_marcar_todas(self):
        self.linea_ids.filtered(lambda l: l.codigo_amh).aplicar = True
        return self._reabrir()

    def accion_desmarcar_todas(self):
        self.linea_ids.aplicar = False
        return self._reabrir()

    def _reabrir(self):
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id,
                'view_mode': 'form', 'target': 'new', 'name': 'Albarán AMH'}

    def accion_imprimir(self):
        self.ensure_one()
        self.picking_id.dji_amh_precios = {
            str(l.product_id.id): bool(l.aplicar and l.codigo_amh) for l in self.linea_ids}
        elegidos = self.linea_ids.filtered(lambda l: l.aplicar and l.codigo_amh).mapped('product_id')
        if elegidos:
            self.picking_id._dji_amh_aplicar_venta(elegidos)
        return self.env.ref('dji_albaran_amh.action_report_albaran_amh').report_action(self.picking_id)


class DjiAlbaranAmhWizardLinea(models.TransientModel):
    _name = 'dji.albaran.amh.wizard.linea'
    _description = 'Albarán AMH: línea'

    wizard_id = fields.Many2one('dji.albaran.amh.wizard', required=True, ondelete='cascade')
    product_id = fields.Many2one('product.product', string='Artículo', readonly=True)
    codigo_dji = fields.Char('Código DJI', related='product_id.default_code')
    codigo_amh = fields.Char('Código AMH', related='product_id.product_tmpl_id.dji_amh_codigo')
    descripcion_amh = fields.Char('Artículo AMH', related='product_id.product_tmpl_id.dji_amh_articulo_id.name')
    revisar = fields.Boolean('Por revisar', related='product_id.product_tmpl_id.dji_amh_revisar')
    descatalogado = fields.Boolean('Descatalogado', related='product_id.product_tmpl_id.dji_amh_descatalogado')
    precio_albaran = fields.Float('Precio albarán', digits=(12, 3), readonly=True)
    precio_amh = fields.Float('Precio AMH', digits=(12, 3), readonly=True)
    diferencia = fields.Float('Diferencia', digits=(12, 3), compute='_compute_diferencia')
    aplicar = fields.Boolean('Aplicar precio AMH')

    @api.depends('precio_albaran', 'precio_amh', 'codigo_amh')
    def _compute_diferencia(self):
        for l in self:
            l.diferencia = (l.precio_amh - l.precio_albaran) if l.codigo_amh else 0.0
