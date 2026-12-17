import base64
import io
from collections import defaultdict

from odoo import api, fields, models
from odoo.exceptions import UserError

TOLERANCIA_KG = 0.10


class DjiEstudioAmhWizard(models.TransientModel):
    """Compara la tarifa de un cliente con la tarifa AMH y estudia sus compras."""
    _name = 'dji.estudio.amh.wizard'
    _description = 'Estudio tarifa AMH por cliente'

    partner_id = fields.Many2one('res.partner', string='Cliente', required=True)
    tarifa_id = fields.Many2one('product.pricelist', string='Tarifa del cliente',
                                compute='_compute_tarifa')
    resumen = fields.Char(readonly=True)
    equivalencia_ids = fields.One2many('dji.estudio.amh.linea', 'wizard_id',
                                       domain=[('seccion', '=', 'equivalencia')], string='Equivalencias')
    sin_amh_ids = fields.One2many('dji.estudio.amh.linea', 'wizard_id',
                                  domain=[('seccion', '=', 'sin_amh')], string='Sin equivalencia en AMH')
    compra_ids = fields.One2many('dji.estudio.amh.linea', 'wizard_id',
                                 domain=[('seccion', '=', 'compra')], string='Compras')

    @api.depends('partner_id')
    def _compute_tarifa(self):
        for wiz in self:
            wiz.tarifa_id = wiz.partner_id.commercial_partner_id.property_product_pricelist

    def action_calcular(self):
        self.ensure_one()
        self._borrar_lineas()
        partner = self.partner_id.commercial_partner_id
        tarifa = partner.property_product_pricelist
        lineas = self.env['sale.order.line'].search([
            ('order_id.partner_id.commercial_partner_id', '=', partner.id),
            ('order_id.state', 'in', ('sale', 'done')),
            ('product_id', '!=', False),
        ], order='order_id, id')

        # ventas[producto][año] = {uds, uds_precio, importe}
        ventas = defaultdict(lambda: defaultdict(lambda: {'uds': 0.0, 'uds_precio': 0.0, 'importe': 0.0}))
        for linea in lineas:
            producto = linea.product_id
            if producto.type == 'service':
                # Servicios y conceptos (p. ej. "AMPLIACION") no son artículos de tarifa
                continue
            anio = str(linea.order_id.date_order.year)
            uds = linea.product_uom_id._compute_quantity(linea.product_uom_qty, producto.uom_id)
            datos = ventas[producto.id][anio]
            datos['uds'] += uds
            precio = linea.price_unit * (1 - (linea.discount or 0.0) / 100.0)
            if precio:
                datos['uds_precio'] += uds
                datos['importe'] += precio * linea.product_uom_qty

        Linea = self.env['dji.estudio.amh.linea']
        n_eq = n_sin = 0
        for producto_id, anios in ventas.items():
            producto = self.env['product.product'].browse(producto_id)
            tmpl = producto.product_tmpl_id
            art = tmpl.dji_amh_articulo_id
            precio_tarifa = tarifa._get_product_price(producto, 1.0) if tarifa else 0.0
            base = {
                'wizard_id': self.id,
                'producto_id': producto.id,
                'codigo_nuestro': producto.default_code or '',
                'descripcion': producto.display_name,
                'precio_tarifa': precio_tarifa,
            }
            if not art:
                n_sin += 1
                Linea.create(dict(base, seccion='sin_amh'))
                continue

            n_eq += 1
            precio_amh = tmpl.dji_amh_precio
            Linea.create(dict(
                base, seccion='equivalencia',
                codigo_amh=art.codigo, descripcion_amh=art.name,
                precio_amh=precio_amh,
                diferencia=precio_tarifa - precio_amh,
                fuera_tolerancia=self._fuera_tolerancia(producto, precio_tarifa, precio_amh),
            ))

            total = {'uds': 0.0, 'uds_precio': 0.0, 'importe': 0.0}
            for anio in sorted(anios):
                datos = anios[anio]
                for clave in total:
                    total[clave] += datos[clave]
                Linea.create(self._fila_compra(base, art, precio_amh, anio, datos, producto))
            Linea.create(self._fila_compra(base, art, precio_amh, 'Total', total, producto))

        self.resumen = (f'{n_eq} productos con equivalencia AMH · '
                        f'{n_sin} sin equivalencia (anotados aparte)')
        return self._reabrir()

    def _borrar_lineas(self):
        self.env['dji.estudio.amh.linea'].search([('wizard_id', '=', self.id)]).unlink()

    def _fila_compra(self, base, art, precio_amh, anio, datos, producto):
        precio_nuestro = datos['importe'] / datos['uds_precio'] if datos['uds_precio'] else 0.0
        diferencia = precio_nuestro - precio_amh if precio_nuestro else 0.0
        return dict(
            base, seccion='compra', anio=anio,
            codigo_amh=art.codigo, descripcion_amh=art.name,
            unidades=datos['uds'], precio_nuestro=precio_nuestro, precio_amh=precio_amh,
            diferencia=diferencia,
            importe_diferencia=diferencia * datos['uds_precio'],
            fuera_tolerancia=self._fuera_tolerancia(producto, precio_nuestro, precio_amh),
        )

    def _fuera_tolerancia(self, producto, precio, precio_amh):
        """Solo para productos que se venden por kilo: tolerancia del 10 %."""
        categoria_kg = self.env.ref('uom.product_uom_categ_kgm', raise_if_not_found=False)
        if not categoria_kg or producto.uom_id.category_id != categoria_kg:
            return False
        if not precio_amh or not precio:
            return False
        return abs(precio - precio_amh) > TOLERANCIA_KG * precio_amh

    def _reabrir(self):
        return {
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'new',
            'name': 'Estudio AMH',
        }

    def action_exportar_excel(self):
        self.ensure_one()
        try:
            from openpyxl import Workbook
        except ImportError as error:
            raise UserError('Falta la librería openpyxl en el servidor.') from error

        libro = Workbook()
        hoja = libro.active
        hoja.title = 'Equivalencias'
        cabecera = ['Código DJI', 'Descripción DJI', 'Código AMH', 'Descripción AMH',
                    'Precio tarifa cliente', 'Precio AMH', 'Diferencia', 'Fuera tolerancia']
        hoja.append(cabecera)
        for linea in self.equivalencia_ids:
            hoja.append([linea.codigo_nuestro, linea.descripcion, linea.codigo_amh, linea.descripcion_amh,
                         linea.precio_tarifa, linea.precio_amh, linea.diferencia,
                         'Sí' if linea.fuera_tolerancia else ''])

        hoja = libro.create_sheet('Sin equivalencia AMH')
        hoja.append(['Código DJI', 'Descripción DJI', 'Precio tarifa cliente'])
        for linea in self.sin_amh_ids:
            hoja.append([linea.codigo_nuestro, linea.descripcion, linea.precio_tarifa])

        hoja = libro.create_sheet('Compras')
        hoja.append(['Código DJI', 'Descripción DJI', 'Código AMH', 'Año', 'Unidades',
                     'Precio nuestro', 'Precio AMH', 'Diferencia (ud)', 'Diferencia importe',
                     'Fuera tolerancia'])
        for linea in self.compra_ids:
            hoja.append([linea.codigo_nuestro, linea.descripcion, linea.codigo_amh, linea.anio,
                         linea.unidades, linea.precio_nuestro, linea.precio_amh, linea.diferencia,
                         linea.importe_diferencia, 'Sí' if linea.fuera_tolerancia else ''])

        flujo = io.BytesIO()
        libro.save(flujo)
        nombre = f'estudio_amh_{self.partner_id.name or self.id}.xlsx'.replace(' ', '_')
        adjunto = self.env['ir.attachment'].create({
            'name': nombre,
            'type': 'binary',
            'datas': base64.b64encode(flujo.getvalue()),
            'res_model': self._name,
            'res_id': self.id,
        })
        return {'type': 'ir.actions.act_url', 'url': f'/web/content/{adjunto.id}?download=true',
                'target': 'self'}


class DjiEstudioAmhLinea(models.TransientModel):
    _name = 'dji.estudio.amh.linea'
    _description = 'Línea del estudio tarifa AMH'
    _order = 'codigo_nuestro, anio'

    wizard_id = fields.Many2one('dji.estudio.amh.wizard', required=True, ondelete='cascade')
    seccion = fields.Selection([
        ('equivalencia', 'Equivalencia'),
        ('sin_amh', 'Sin equivalencia en AMH'),
        ('compra', 'Compra'),
    ], required=True)
    producto_id = fields.Many2one('product.product', string='Producto')
    codigo_nuestro = fields.Char('Código DJI')
    descripcion = fields.Char('Descripción DJI')
    codigo_amh = fields.Char('Código AMH')
    descripcion_amh = fields.Char('Descripción AMH')
    anio = fields.Char('Año')
    unidades = fields.Float('Unidades', digits=(12, 3))
    precio_nuestro = fields.Float('Precio nuestro', digits=(12, 4))
    precio_tarifa = fields.Float('Precio tarifa cliente', digits=(12, 4))
    precio_amh = fields.Float('Precio AMH', digits=(12, 4))
    diferencia = fields.Float('Diferencia (ud)', digits=(12, 4))
    importe_diferencia = fields.Float('Diferencia importe', digits=(12, 2))
    fuera_tolerancia = fields.Boolean('Fuera de tolerancia')
