from odoo import api, fields, models


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    dji_amh_articulo_id = fields.Many2one(
        'dji.amh.articulo', string='Artículo AMH', index=True, ondelete='set null',
        context={'active_test': False},
        help='Equivalente de este artículo en la tarifa de AMH. Vacío = en el albarán AMH sale con código y precio de DJI.')
    dji_amh_factor = fields.Float(
        'Factor AMH', default=1.0, digits=(12, 3),
        help='Unidades AMH que equivalen a 1 unidad nuestra. P. ej. 2 si nuestra unidad son 2 tarros de AMH.')
    dji_amh_precio_base = fields.Selection(
        [('ud', 'Precio unidad'), ('caja', 'Precio de su unidad de facturación (caja/estuche)')],
        string='Precio AMH desde', default='ud', required=True)
    dji_amh_revisar = fields.Boolean('Equivalencia por revisar')
    dji_amh_nota = fields.Char('Nota AMH')
    dji_amh_codigo = fields.Char('Código AMH', related='dji_amh_articulo_id.codigo')
    dji_amh_precio = fields.Float(
        'Precio AMH', compute='_compute_dji_amh_precio', digits=(12, 4),
        help='Precio de la tarifa AMH por una unidad nuestra (con el factor aplicado).')
    dji_amh_descatalogado = fields.Boolean(compute='_compute_dji_amh_precio', string='Descatalogado en AMH')

    @api.depends('dji_amh_articulo_id.precio_ud', 'dji_amh_articulo_id.precio_facturacion',
                 'dji_amh_articulo_id.active', 'dji_amh_factor', 'dji_amh_precio_base')
    def _compute_dji_amh_precio(self):
        for prod in self:
            art = prod.dji_amh_articulo_id
            if not art:
                prod.dji_amh_precio = 0.0
                prod.dji_amh_descatalogado = False
                continue
            base = art.precio_facturacion if prod.dji_amh_precio_base == 'caja' else art.precio_ud
            prod.dji_amh_precio = base * (prod.dji_amh_factor or 1.0)
            prod.dji_amh_descatalogado = not art.active
