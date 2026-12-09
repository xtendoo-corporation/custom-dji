from odoo import api, fields, models


class DjiAmhArticulo(models.Model):
    """Un artículo de la tarifa general de AMH (hoja TARIFA COMPLETA)."""
    _name = 'dji.amh.articulo'
    _description = 'Artículo de la tarifa AMH'
    _order = 'name'
    _rec_names_search = ['codigo', 'name', 'marca']

    codigo = fields.Char('Código AMH', required=True, index=True)
    name = fields.Char('Descripción', required=True)
    marca = fields.Char('Marca')
    familia = fields.Char('Familia')
    ud_caja = fields.Float('Ud/caja', digits=(12, 3))
    precio_ud = fields.Float('Precio ud', digits=(12, 4))
    unidad_facturacion = fields.Char('Unidad de facturación')
    precio_facturacion = fields.Float('Precio unidad de facturación', digits=(12, 4))
    iva = fields.Float('IVA %', digits=(5, 2))
    active = fields.Boolean('Activo', default=True,
                            help='Se desactiva cuando el artículo ya no viene en la tarifa de AMH (descatalogado).')
    fecha_tarifa = fields.Date('Tarifa del', help='Fecha de la última tarifa importada en la que venía este artículo.')
    product_tmpl_ids = fields.One2many('product.template', 'dji_amh_articulo_id', string='Artículos DJI')

    _codigo_unico = models.Constraint('unique(codigo)', 'Ese código AMH ya existe.')

    @api.depends('codigo', 'name')
    def _compute_display_name(self):
        for art in self:
            art.display_name = f'[{art.codigo}] {art.name}' if art.codigo else art.name
