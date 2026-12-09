import base64
import logging
from datetime import date

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from . import lectura_ia

_logger = logging.getLogger(__name__)

TOLERANCIA_PRECIO = 0.01  # € de diferencia en el precio neto


class DjiAlbaranLectura(models.Model):
    _name = 'dji.albaran.lectura'
    _description = 'Lectura de albarán o factura del proveedor'
    _order = 'create_date desc, id desc'

    name = fields.Char(string='Referencia', compute='_compute_name', store=True)
    picking_id = fields.Many2one('stock.picking', string='Albarán de entrada', required=True, ondelete='cascade')
    purchase_id = fields.Many2one('purchase.order', string='Pedido de compra')
    partner_id = fields.Many2one('res.partner', string='Proveedor')
    attachment_id = fields.Many2one('ir.attachment', string='Documento', readonly=True)
    tipo_documento = fields.Selection([('albaran', 'Albarán'), ('factura', 'Factura')], string='Tipo')
    numero_documento = fields.Char(string='Nº documento del proveedor')
    fecha_documento = fields.Date(string='Fecha del documento')
    referencia_pedido_leida = fields.Char(string='Referencia de nuestro pedido (leída)')
    numero_pedido_proveedor = fields.Char(string='Pedido del proveedor (leído)')
    estado = fields.Selection([
        ('leido', 'Leído, pendiente de revisar'),
        ('revisado', 'Revisado'),
        ('aplicado', 'Aplicado'),
        ('error', 'Error de lectura'),
    ], string='Estado', default='leido', required=True)
    respuesta_ia = fields.Text(string='Respuesta de la IA (JSON)', readonly=True)
    line_ids = fields.One2many('dji.albaran.lectura.linea', 'lectura_id', string='Líneas')
    aviso_cabecera = fields.Text(string='Avisos del documento')
    semaforo_global = fields.Selection([
        ('verde', 'Verde'), ('amarillo', 'Amarillo'), ('rojo', 'Rojo'),
    ], string='Semáforo', compute='_compute_semaforo_global')

    @api.depends('tipo_documento', 'numero_documento', 'picking_id.name')
    def _compute_name(self):
        for rec in self:
            rec.name = _('%(tipo)s %(num)s · %(pick)s') % {
                'tipo': dict(self._fields['tipo_documento'].selection).get(rec.tipo_documento, ''),
                'num': rec.numero_documento or '',
                'pick': rec.picking_id.name or '',
            }

    @api.depends('line_ids.semaforo')
    def _compute_semaforo_global(self):
        for rec in self:
            colores = set(rec.line_ids.mapped('semaforo'))
            if 'rojo' in colores:
                rec.semaforo_global = 'rojo'
            elif 'amarillo' in colores:
                rec.semaforo_global = 'amarillo'
            elif colores:
                rec.semaforo_global = 'verde'
            else:
                rec.semaforo_global = False

    # ------------------------------------------------------------
    # Lectura con IA
    # ------------------------------------------------------------
    def _lineas_pedido_texto(self):
        """Texto con las líneas del pedido que se envía a la IA como referencia."""
        partes = []
        for pl in self.purchase_id.order_line.filtered(lambda l: not l.display_type):
            partes.append(
                f'- id={pl.id} | ref={pl.product_id.default_code or ""} | '
                f'nombre={pl.product_id.display_name} | cantidad={pl.product_qty} {pl.product_uom.name} | '
                f'precio={pl.price_unit} | dto={getattr(pl, "discount", 0.0) or 0.0}'
            )
        return '\n'.join(partes) or '(sin líneas)'

    def _llamar_ia(self):
        """Lee el documento adjunto y rellena cabecera y líneas. Devuelve el JSON leído."""
        ICP = self.env['ir.config_parameter'].sudo()
        api_key = (ICP.get_param('dji_lectura_albaranes.anthropic_api_key') or '').strip()
        modelo = (ICP.get_param('dji_lectura_albaranes.modelo') or 'claude-sonnet-5-5').strip()
        if not api_key:
            raise UserError(_('Falta el parámetro dji_lectura_albaranes.anthropic_api_key.'))
        datos = base64.b64decode(self.attachment_id.datas)
        datos_json, texto = lectura_ia.leer_documento(
            api_key, modelo, datos, self.attachment_id.mimetype, self._lineas_pedido_texto())
        self.respuesta_ia = texto
        return datos_json

    def _aplicar_cabecera(self, cabecera):
        tipo = (cabecera.get('tipo') or '').lower()
        self.tipo_documento = 'factura' if tipo.startswith('fact') else 'albaran'
        self.numero_documento = cabecera.get('numero') or False
        self.fecha_documento = self._parsear_fecha(cabecera.get('fecha'))
        self.referencia_pedido_leida = cabecera.get('referencia_pedido') or False
        self.numero_pedido_proveedor = cabecera.get('pedido_proveedor') or False

    @api.model
    def _parsear_fecha(self, texto):
        if not texto:
            return False
        try:
            return date.fromisoformat(str(texto)[:10])
        except ValueError:
            return False

    def _avisos_cabecera(self):
        """Comprueba que el documento es de este pedido y que no se ha leído antes."""
        avisos = []
        if self.purchase_id and self.referencia_pedido_leida:
            if self.referencia_pedido_leida.strip().upper() != self.purchase_id.name.strip().upper():
                avisos.append(_('El documento dice que es del pedido %(leido)s, no del %(ours)s.',
                                leido=self.referencia_pedido_leida, ours=self.purchase_id.name))
        if self.numero_documento and self.partner_id:
            dup = self.search([
                ('id', '!=', self.id),
                ('partner_id', '=', self.partner_id.id),
                ('numero_documento', '=', self.numero_documento),
                ('estado', '!=', 'error'),
            ], limit=1)
            if dup:
                avisos.append(_('Ya se leyó el documento %(num)s de este proveedor (%(pick)s).',
                                num=self.numero_documento, pick=dup.picking_id.name))
        return avisos

    # ------------------------------------------------------------
    # Emparejamiento: lo determinista manda sobre la IA
    # ------------------------------------------------------------
    def _proveedor_sellers(self):
        """Tarifas del proveedor en el pedido, por producto."""
        comercial = self.partner_id.commercial_partner_id
        return self.env['product.supplierinfo'].search([
            ('partner_id.commercial_partner_id', '=', comercial.id),
        ])

    def _emparejar_linea(self, linea_doc, lineas_pedido, asignadas, sellers):
        """Devuelve (linea_pedido, motivo_empareje) o (None, motivo)."""
        codigo = (linea_doc.get('codigo') or '').strip()
        descripcion = lectura_ia.normalizar(linea_doc.get('descripcion'))

        def libre(producto):
            return next((pl for pl in lineas_pedido
                         if pl.product_id == producto and pl.id not in asignadas), None)

        def producto_de(seller):
            return seller.product_id or seller.product_tmpl_id.product_variant_id

        if codigo:
            for seller in sellers.filtered(lambda s: (s.product_code or '').strip().upper() == codigo.upper()):
                if libre(producto_de(seller)):
                    return libre(producto_de(seller)), _('Emparejado por código de proveedor')
            producto = self.env['product.product'].search([('barcode', '=', codigo)], limit=1)
            if producto and libre(producto):
                return libre(producto), _('Emparejado por código de barras')

        if descripcion:
            for seller in sellers:
                if lectura_ia.normalizar(seller.product_name) == descripcion and libre(producto_de(seller)):
                    return libre(producto_de(seller)), _('Emparejado por descripción del proveedor')

        sugerida = linea_doc.get('linea_pedido_sugerida')
        pl = lineas_pedido.filtered(lambda l: l.id == sugerida and l.id not in asignadas)[:1]
        if pl:
            return pl, _('Sugerido por la IA (revisar)')
        return None, _('No se encuentra en este pedido de compra')

    def _cantidad_doc(self, linea_doc):
        cantidad = linea_doc.get('cantidad')
        envases, contenido = linea_doc.get('envases'), linea_doc.get('contenido')
        if cantidad is None and envases and contenido:
            cantidad = envases * contenido
        return cantidad

    def _comparar_linea(self, lin, linea_doc, pl):
        """Calcula cantidades, lotes y precio de una línea emparejada y devuelve (avisos, valores)."""
        avisos = []
        valores = {'purchase_line_id': pl.id, 'product_id': pl.product_id.id,
                   'uom_id': pl.product_uom.id, 'cantidad_pedida': pl.product_qty}
        cantidad_doc = self._cantidad_doc(linea_doc)
        uom_doc = (linea_doc.get('unidad') or '').strip()
        if cantidad_doc is None:
            avisos.append(_('No se pudo leer la cantidad.'))
            cantidad_doc = 0.0
        valores['cantidad_doc'] = cantidad_doc
        valores['uom_doc'] = uom_doc
        valores['envases'] = linea_doc.get('envases') or 0.0
        valores['contenido'] = linea_doc.get('contenido') or 0.0
        valores['uom_envase'] = ''

        if uom_doc and uom_doc.lower() not in (pl.product_uom.name or '').lower() and \
                uom_doc.upper() not in ('UD', 'UDS', 'UNIDAD', 'UNIDADES', 'UNIT', 'UNITS'):
            avisos.append(_('Unidad del documento (%s) distinta de la del pedido (%s).') % (uom_doc, pl.product_uom.name))
        valores['cantidad_a_recibir'] = cantidad_doc

        tolerancia = 0.0
        if pl.product_uom.category_id == self.env.ref('uom.product_uom_categ_kgm'):
            tolerancia = float(self.env['ir.config_parameter'].sudo().get_param(
                'dji_lectura_albaranes.tolerancia_peso_pct', '10')) / 100.0
        diferencia = cantidad_doc - pl.product_qty
        limite = abs(pl.product_qty) * tolerancia
        if abs(diferencia) > max(limite, 1e-6):
            if diferencia > 0:
                avisos.append(_('Llega más cantidad (%(doc)s) que la pedida (%(ped)s).', doc=cantidad_doc, ped=pl.product_qty))
            else:
                avisos.append(_('Llega menos cantidad (%(doc)s) que la pedida (%(ped)s).', doc=cantidad_doc, ped=pl.product_qty))

        lotes_suma = sum(float(lo.get('cantidad') or 0.0) for lo in (linea_doc.get('lotes') or []))
        if linea_doc.get('lotes') and abs(lotes_suma - cantidad_doc) > 1e-6:
            avisos.append(_('La suma de los lotes (%(s)s) no coincide con la cantidad (%(c)s).', s=lotes_suma, c=cantidad_doc))

        precio_doc = linea_doc.get('precio')
        dto_doc = float(linea_doc.get('descuento') or 0.0)
        valores['precio_doc'] = precio_doc or 0.0
        valores['descuento_doc'] = dto_doc
        dto_ped = float(getattr(pl, 'discount', 0.0) or 0.0)
        neto_ped = pl.price_unit * (1 - dto_ped / 100.0)
        valores['precio_pedido_neto'] = neto_ped
        if precio_doc is not None:
            neto_doc = float(precio_doc) * (1 - dto_doc / 100.0)
            valores['precio_doc_neto'] = neto_doc
            if abs(neto_doc - neto_ped) > TOLERANCIA_PRECIO:
                avisos.append(_('Precio neto distinto: documento %(d).2f € frente a pedido %(p).2f €.',
                                d=neto_doc, p=neto_ped))
        return avisos, valores

    def _crear_lineas(self, lineas_doc):
        """Crea las líneas de revisión con su semáforo. No escribe en el albarán."""
        self.line_ids.unlink()
        lineas_pedido = self.purchase_id.order_line.filtered(lambda l: not l.display_type)
        sellers = self._proveedor_sellers()
        asignadas = set()
        for orden, linea_doc in enumerate(lineas_doc, start=1):
            pl, motivo_empareje = self._emparejar_linea(linea_doc, lineas_pedido, asignadas, sellers)
            lote_vals = []
            for lo in linea_doc.get('lotes') or []:
                if not str(lo.get('nombre') or '').strip():
                    continue  # lote sin número: no se puede crear
                lote_vals.append((0, 0, {
                    'nombre': str(lo.get('nombre') or '').strip(),
                    'cantidad': float(lo.get('cantidad') or 0.0),
                    'caducidad': self._parsear_fecha(lo.get('caducidad')),
                }))
            vals = {
                'lectura_id': self.id,
                'sequence': orden * 10,
                'codigo_proveedor': linea_doc.get('codigo') or False,
                'descripcion_proveedor': linea_doc.get('descripcion') or False,
                'envases': linea_doc.get('envases') or 0.0,
                'contenido': linea_doc.get('contenido') or 0.0,
                'confianza': linea_doc.get('confianza') or False,
                'lote_ids': lote_vals,
            }
            if pl is None:
                vals.update({
                    'semaforo': 'rojo',
                    'motivo': motivo_empareje,
                    'cantidad_doc': self._cantidad_doc(linea_doc) or 0.0,
                    'uom_doc': linea_doc.get('unidad') or False,
                    'precio_doc': linea_doc.get('precio') or 0.0,
                    'descuento_doc': float(linea_doc.get('descuento') or 0.0),
                })
                self.env['dji.albaran.lectura.linea'].create(vals)
                continue
            asignadas.add(pl.id)
            avisos, valores = self._comparar_linea(self, linea_doc, pl)
            motivos = [motivo_empareje] + avisos
            vals.update(valores)
            vals['semaforo'] = 'amarillo' if avisos else 'verde'
            vals['motivo'] = '\n'.join(motivos)
            self.env['dji.albaran.lectura.linea'].create(vals)

    # ------------------------------------------------------------
    # Proceso completo de lectura
    # ------------------------------------------------------------
    def action_procesar(self):
        """Lee el documento con la IA, lo empareja y deja el registro listo para revisar."""
        for rec in self:
            try:
                datos = rec._llamar_ia()
                rec._aplicar_cabecera(datos['cabecera'])
                rec.aviso_cabecera = '\n'.join(rec._avisos_cabecera()) or False
                rec._crear_lineas(datos['lineas'])
                rec.estado = 'leido'
            except Exception as err:  # noqa: BLE001 - se muestra al usuario y queda registrado
                _logger.exception('Error leyendo albarán de proveedor %s', rec.id)
                rec.line_ids.unlink()
                rec.estado = 'error'
                rec.aviso_cabecera = str(err)
        return True


class DjiAlbaranLecturaLinea(models.Model):
    _name = 'dji.albaran.lectura.linea'
    _description = 'Línea leída de un albarán o factura del proveedor'
    _order = 'sequence, id'

    lectura_id = fields.Many2one('dji.albaran.lectura', required=True, ondelete='cascade')
    sequence = fields.Integer(default=10)
    codigo_proveedor = fields.Char(string='Código proveedor')
    descripcion_proveedor = fields.Char(string='Descripción proveedor')
    envases = fields.Float(string='Envases')
    uom_envase = fields.Char(string='Unidad de envase')
    contenido = fields.Float(string='Contenido por envase')
    cantidad_doc = fields.Float(string='Cantidad (documento)')
    uom_doc = fields.Char(string='Unidad (documento)')
    precio_doc = fields.Float(string='Precio (documento)', digits='Product Price')
    descuento_doc = fields.Float(string='Dto. % (documento)')
    product_id = fields.Many2one('product.product', string='Producto')
    purchase_line_id = fields.Many2one('purchase.order.line', string='Línea del pedido')
    uom_id = fields.Many2one('uom.uom', string='UdM del pedido')
    cantidad_pedida = fields.Float(string='Cantidad pedida', digits='Product Unit of Measure')
    cantidad_a_recibir = fields.Float(string='Cantidad a recibir', digits='Product Unit of Measure')
    precio_pedido_neto = fields.Float(string='Precio neto pedido', digits='Product Price')
    precio_doc_neto = fields.Float(string='Precio neto documento', digits='Product Price')
    semaforo = fields.Selection([
        ('verde', 'Verde'), ('amarillo', 'Amarillo'), ('rojo', 'Rojo'),
    ], string='Semáforo', required=True, default='rojo')
    motivo = fields.Text(string='Motivo')
    aprobado_extra = fields.Boolean(string='Aprobado a pesar de no estar en el pedido', default=False)
    confianza = fields.Char(string='Confianza de la IA')
    lote_ids = fields.One2many('dji.albaran.lectura.lote', 'linea_id', string='Lotes')


class DjiAlbaranLecturaLote(models.Model):
    _name = 'dji.albaran.lectura.lote'
    _description = 'Lote leído de un albarán del proveedor'
    _order = 'id'

    linea_id = fields.Many2one('dji.albaran.lectura.linea', required=True, ondelete='cascade')
    nombre = fields.Char(string='Lote', required=True)
    cantidad = fields.Float(string='Cantidad', digits='Product Unit of Measure')
    caducidad = fields.Date(string='Caducidad')
