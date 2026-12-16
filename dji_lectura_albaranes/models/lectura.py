import base64
import difflib
import json
import logging
from datetime import date, datetime

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from . import lectura_ia

_logger = logging.getLogger(__name__)

TOLERANCIA_PRECIO = 0.01  # € de diferencia en el precio neto
UMBRAL_SIMILITUD = 0.6  # similitud mínima de nombre para sugerir un producto
UNIDADES = ('UD', 'UDS', 'UNIDAD', 'UNIDADES', 'UNIT', 'UNITS')
# Marca fija (sin traducir) de los albaranes vacíos creados al leer un documento sin pedido.
ORIGEN_RECEPCION_VACIA = 'DJI lectura de documento sin pedido'


def precio_neto(precio, descuento):
    """Precio unitario tras el descuento del documento (porcentaje)."""
    if precio is None:
        return 0.0
    return float(precio) * (1 - float(descuento or 0.0) / 100.0)


def _a_datetime(fecha):
    return datetime.combine(fecha, datetime.min.time()) if fecha else False


class DjiAlbaranLectura(models.Model):
    _name = 'dji.albaran.lectura'
    _description = 'Lectura de albarán o factura del proveedor'
    _order = 'create_date desc, id desc'

    name = fields.Char(string='Referencia', compute='_compute_name', store=True)
    picking_id = fields.Many2one('stock.picking', string='Albarán de entrada', required=True, ondelete='cascade')
    purchase_id = fields.Many2one('purchase.order', string='Pedido de compra',
                                  help='Vacío si el albarán se crea desde cero.')
    partner_id = fields.Many2one('res.partner', string='Proveedor')
    attachment_id = fields.Many2one('ir.attachment', string='Documento (antiguo)', readonly=True,
                                    help='Lecturas anteriores a los adjuntos múltiples.')
    attachment_ids = fields.Many2many('ir.attachment', 'dji_lectura_adjunto_rel', 'lectura_id', 'attachment_id',
                                      string='Documentos', readonly=True,
                                      help='Fotos o PDF del documento, en orden de página.')
    tipo_documento = fields.Selection([('albaran', 'Albarán'), ('factura', 'Factura')], string='Tipo')
    numero_documento = fields.Char(string='Nº documento del proveedor')
    fecha_documento = fields.Date(string='Fecha del documento')
    referencia_pedido_leida = fields.Char(string='Referencia de nuestro pedido (leída)')
    numero_pedido_proveedor = fields.Char(string='Pedido del proveedor (leído)')
    estado = fields.Selection([
        ('leido', 'Leído, pendiente de revisar'),
        ('revisado', 'Revisado'),
        ('aplicado', 'Aplicado al albarán'),
        ('error', 'Error de lectura'),
    ], string='Estado', default='leido', required=True)
    respuesta_ia = fields.Text(string='Respuesta de la IA (JSON)', readonly=True)
    line_ids = fields.One2many('dji.albaran.lectura.linea', 'lectura_id', string='Líneas')
    aviso_cabecera = fields.Text(string='Avisos del documento')
    aplicacion = fields.Text(string='Registro de la aplicación (para deshacer)', readonly=True, copy=False)
    total_base = fields.Float(string='Total base (sin IVA)', digits=(16, 3),
                              compute='_compute_total_base', store=True)

    def unlink(self):
        if any(lectura.estado == 'aplicado' for lectura in self):
            raise UserError(_(
                'No se puede eliminar una lectura ya aplicada al albarán. Deshaz antes la aplicación.'))
        # Si la lectura creó un albarán vacío sin pedido, al borrarla también se borra ese albarán.
        vacios = self.picking_id.filtered(
            lambda p: p.origin == ORIGEN_RECEPCION_VACIA and p.state == 'draft' and not p.move_ids)
        res = super().unlink()
        for picking in vacios.exists():
            if not picking.move_ids and not picking.dji_lectura_ids:
                picking.unlink()
        return res

    @api.model
    def _crear_recepcion_vacia(self, partner):
        """Albarán de recepción vacío para leer un documento que no tiene pedido de compra."""
        company = self.env.company
        tipo = self.env['stock.picking.type'].search([
            ('code', '=', 'incoming'), ('company_id', '=', company.id),
        ], limit=1)
        if not tipo:
            raise UserError(_('No hay tipo de operación de recepción para la empresa %s.') % company.name)
        origen = partner.property_stock_supplier or self.env.ref('stock.stock_location_suppliers')
        return self.env['stock.picking'].create({
            'partner_id': partner.id,
            'picking_type_id': tipo.id,
            'location_id': origen.id,
            'location_dest_id': tipo.default_location_dest_id.id,
            'company_id': company.id,
            'origin': ORIGEN_RECEPCION_VACIA,
        })

    @api.depends('line_ids.importe')
    def _compute_total_base(self):
        for lectura in self:
            lectura.total_base = sum(lectura.line_ids.mapped('importe'))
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
        if not self.purchase_id:
            return '(no hay pedido de compra: el documento se leerá sin referencia)'
        partes = []
        for pl in self.purchase_id.order_line.filtered(lambda l: not l.display_type):
            partes.append(
                f'- id={pl.id} | ref={pl.product_id.default_code or ""} | '
                f'nombre={pl.product_id.display_name} | cantidad={pl.product_qty} {pl.product_uom_id.name} | '
                f'precio={pl.price_unit} | dto={getattr(pl, "discount", 0.0) or 0.0}'
            )
        return '\n'.join(partes) or '(sin líneas)'

    def _llamar_ia(self):
        """Lee el documento adjunto y devuelve el JSON leído."""
        ICP = self.env['ir.config_parameter'].sudo()
        api_key = (ICP.get_param('dji_lectura_albaranes.anthropic_api_key') or '').strip()
        modelo = (ICP.get_param('dji_lectura_albaranes.modelo') or 'claude-sonnet-5-5').strip()
        if not api_key:
            raise UserError(_('Falta el parámetro dji_lectura_albaranes.anthropic_api_key.'))
        adjuntos = self.attachment_ids.sorted('id') or self.attachment_id
        if not adjuntos:
            raise UserError(_('No hay ningún documento adjunto que leer.'))
        documentos = [(base64.b64decode(adj.datas), adj.mimetype) for adj in adjuntos]
        datos_json, texto = lectura_ia.leer_documento(
            api_key, modelo, documentos, self._lineas_pedido_texto())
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
    # Emparejamiento
    # ------------------------------------------------------------
    def _proveedor_sellers(self):
        """Tarifas del proveedor, para buscar sus códigos y descripciones."""
        comercial = self.partner_id.commercial_partner_id
        return self.env['product.supplierinfo'].search([
            ('partner_id.commercial_partner_id', '=', comercial.id),
        ])

    @api.model
    def _producto_de(self, seller):
        return seller.product_id or seller.product_tmpl_id.product_variant_id

    def _es_unidad_peso(self, uom):
        """Unidades de peso (kg, g, lb, oz, t): tienen tolerancia de cantidad."""
        ids = set()
        for ref in ('uom.product_uom_kgm', 'uom.product_uom_gram', 'uom.product_uom_lb',
                    'uom.product_uom_oz', 'uom.product_uom_ton'):
            unidad = self.env.ref(ref, raise_if_not_found=False)
            if unidad:
                ids.add(unidad.id)
        return bool(uom) and uom.id in ids

    def _emparejar_linea(self, linea_doc, lineas_pedido, asignadas, sellers):
        """Con pedido: devuelve (linea_pedido, motivo) o (None, motivo)."""
        codigo = (linea_doc.get('codigo') or '').strip()
        descripcion = lectura_ia.normalizar(linea_doc.get('descripcion'))

        def libre(producto):
            return next((pl for pl in lineas_pedido
                         if pl.product_id == producto and pl.id not in asignadas), None)

        if codigo:
            for seller in sellers.filtered(lambda s: (s.product_code or '').strip().upper() == codigo.upper()):
                if libre(self._producto_de(seller)):
                    return libre(self._producto_de(seller)), _('Emparejado por código de proveedor')
            producto = self.env['product.product'].search([('barcode', '=', codigo)], limit=1)
            if producto and libre(producto):
                return libre(producto), _('Emparejado por código de barras')

        if descripcion:
            for seller in sellers:
                if lectura_ia.normalizar(seller.product_name) == descripcion and libre(self._producto_de(seller)):
                    return libre(self._producto_de(seller)), _('Emparejado por descripción del proveedor')

        sugerida = linea_doc.get('linea_pedido_sugerida')
        pl = lineas_pedido.filtered(lambda l: l.id == sugerida and l.id not in asignadas)[:1]
        if pl:
            return pl, _('Sugerido por la IA (revisar)')
        return None, _('No se encuentra en este pedido de compra')

    def _emparejar_catalogo(self, linea_doc, sellers):
        """Sin pedido: busca en el catálogo. Devuelve (producto, motivo, exacto)."""
        codigo = (linea_doc.get('codigo') or '').strip()
        descripcion_original = linea_doc.get('descripcion') or ''
        descripcion = lectura_ia.normalizar(descripcion_original)
        Producto = self.env['product.product']

        if codigo:
            for seller in sellers.filtered(lambda s: (s.product_code or '').strip().upper() == codigo.upper()):
                if self._producto_de(seller):
                    return self._producto_de(seller), _('Encontrado por código del proveedor'), True
            producto = Producto.search([('default_code', '=', codigo)], limit=1)
            if producto:
                return producto, _('Encontrado por código interno'), True
            producto = Producto.search([('barcode', '=', codigo)], limit=1)
            if producto:
                return producto, _('Encontrado por código de barras'), True

        if descripcion:
            for seller in sellers:
                if lectura_ia.normalizar(seller.product_name) == descripcion and self._producto_de(seller):
                    return self._producto_de(seller), _('Encontrado por descripción del proveedor'), True
            for producto in Producto.search([('name', 'ilike', descripcion_original)], limit=300):
                if lectura_ia.normalizar(producto.name) == descripcion:
                    return producto, _('Encontrado por nombre'), True
            # Similitud de nombre: sugerencia que hay que confirmar
            palabras = [p for p in descripcion.split() if len(p) >= 4][:2]
            if palabras:
                dominio = [('name', 'ilike', p) for p in palabras]
                if len(dominio) > 1:
                    dominio = ['|'] * (len(dominio) - 1) + dominio
                mejor, mejor_ratio = None, 0.0
                for producto in Producto.search(dominio, limit=300):
                    ratio = difflib.SequenceMatcher(None, descripcion, lectura_ia.normalizar(producto.name)).ratio()
                    if ratio > mejor_ratio:
                        mejor, mejor_ratio = producto, ratio
                if mejor and mejor_ratio >= UMBRAL_SIMILITUD:
                    return mejor, _('Sugerido por similitud de nombre (%d %%): confirma que es el correcto') % round(mejor_ratio * 100), False
        return Producto, _('No encontrado: busca y elige el producto'), False

    def _cantidad_doc(self, linea_doc):
        cantidad = linea_doc.get('cantidad')
        envases, contenido = linea_doc.get('envases'), linea_doc.get('contenido')
        if cantidad is None and envases and contenido:
            cantidad = envases * contenido
        return cantidad

    def _comparar_linea(self, linea_doc, pl):
        """Con pedido: calcula cantidades, lotes y precio de una línea emparejada."""
        avisos = []
        valores = {'purchase_line_id': pl.id, 'product_id': pl.product_id.id,
                   'uom_id': pl.product_uom_id.id, 'cantidad_pedida': pl.product_qty}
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

        if uom_doc and uom_doc.lower() not in (pl.product_uom_id.name or '').lower() and \
                uom_doc.upper() not in UNIDADES:
            avisos.append(_('Unidad del documento (%s) distinta de la del pedido (%s).') % (uom_doc, pl.product_uom_id.name))
        valores['cantidad_a_recibir'] = cantidad_doc

        tolerancia = 0.0
        if self._es_unidad_peso(pl.product_uom_id):
            tolerancia = float(self.env['ir.config_parameter'].sudo().get_param(
                'dji_lectura_albaranes.tolerancia_peso_pct', '10')) / 100.0
        diferencia = cantidad_doc - pl.product_qty
        limite = abs(pl.product_qty) * tolerancia
        if abs(diferencia) > max(limite, 1e-6):
            if diferencia > 0:
                avisos.append(_('Llega más cantidad (%(doc)s) que la pedida (%(ped)s).', doc=cantidad_doc, ped=pl.product_qty))
            else:
                avisos.append(_('Llega menos cantidad (%(doc)s) que la pedida (%(ped)s).', doc=cantidad_doc, ped=pl.product_qty))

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
        Linea = self.env['dji.albaran.lectura.linea']
        sellers = self._proveedor_sellers()
        con_pedido = bool(self.purchase_id)
        lineas_pedido = self.purchase_id.order_line.filtered(lambda l: not l.display_type) if con_pedido else False
        asignadas = set()
        for orden, linea_doc in enumerate(lineas_doc, start=1):
            lote_vals = []
            for lo in linea_doc.get('lotes') or []:
                if not str(lo.get('nombre') or '').strip():
                    continue  # lote sin número: no se puede crear
                lote_vals.append((0, 0, {
                    'nombre': str(lo.get('nombre')).strip(),
                    'cantidad': float(lo.get('cantidad') or 0.0),
                    'caducidad': self._parsear_fecha(lo.get('caducidad')),
                }))
            precio = linea_doc.get('precio')
            vals = {
                'lectura_id': self.id,
                'sequence': orden * 10,
                'codigo_proveedor': linea_doc.get('codigo') or False,
                'descripcion_proveedor': linea_doc.get('descripcion') or False,
                'envases': linea_doc.get('envases') or 0.0,
                'contenido': linea_doc.get('contenido') or 0.0,
                'confianza': linea_doc.get('confianza') or False,
                'lote_ids': lote_vals,
                'precio_leido': precio is not None,
                'precio_doc': precio or 0.0,
                'precio_final': precio_neto(precio, linea_doc.get('descuento')),
                'descuento_doc': float(linea_doc.get('descuento') or 0.0),
                'uom_doc': linea_doc.get('unidad') or False,
            }
            if con_pedido:
                pl, motivo = self._emparejar_linea(linea_doc, lineas_pedido, asignadas, sellers)
                if pl is None:
                    vals.update({'semaforo': 'rojo', 'motivo': motivo,
                                 'cantidad_doc': self._cantidad_doc(linea_doc) or 0.0})
                    Linea.create(vals)
                    continue
                asignadas.add(pl.id)
                avisos, valores = self._comparar_linea(linea_doc, pl)
                vals.update(valores)
                vals.update({'semaforo': 'amarillo' if avisos else 'verde',
                             'motivo': '\n'.join([motivo] + avisos)})
                Linea.create(vals)
            else:
                producto, motivo, exacto = self._emparejar_catalogo(linea_doc, sellers)
                cantidad = self._cantidad_doc(linea_doc) or 0.0
                vals.update({'product_id': producto.id or False, 'motivo': motivo,
                             'emparejado_exacto': exacto, 'cantidad_doc': cantidad,
                             'cantidad_a_recibir': cantidad})
                Linea.create(vals)
        if not con_pedido:
            self.line_ids._recalcular_semaforo()

    # ------------------------------------------------------------
    # Proceso de lectura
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

    def action_recalcular(self):
        self.line_ids._recalcular_semaforo()
        return True

    # ------------------------------------------------------------
    # Aplicar al albarán de entrada
    # ------------------------------------------------------------
    def _validar_aplicacion(self, validar):
        self.ensure_one()
        if self.estado == 'aplicado':
            raise UserError(_('Este documento ya está aplicado. Deshaz la aplicación si quieres cambiarlo.'))
        if self.estado == 'error' or not self.line_ids:
            raise UserError(_('No hay líneas que aplicar.'))
        picking = self.picking_id
        if picking.state in ('done', 'cancel'):
            raise UserError(_('El albarán ya está %s y no se puede modificar.')
                            % dict(picking._fields['state'].selection).get(picking.state))
        if not self.purchase_id:
            self.line_ids._recalcular_semaforo()
        errores = []
        for linea in self.line_ids:
            if not linea.product_id:
                errores.append(_('Línea %s: falta el producto.') % (linea.codigo_proveedor or linea.descripcion_proveedor or linea.id))
                continue
            if linea.product_id.tracking == 'serial':
                errores.append(_('%s: los productos con número de serie no se aplican automáticamente.') % linea.product_id.display_name)
            if not linea.cantidad_a_recibir:
                errores.append(_('%s: falta la cantidad.') % linea.product_id.display_name)
            if linea.product_id.tracking == 'lot':
                if not linea.lote_ids:
                    errores.append(_('%s: faltan los lotes.') % linea.product_id.display_name)
            if self.purchase_id and not linea.purchase_line_id and not linea.aprobado_extra:
                errores.append(_('%s: no está en el pedido de compra. Márcala como aprobada si entra igualmente.')
                               % (linea.product_id.display_name or linea.descripcion_proveedor))
        if errores:
            raise UserError('\n'.join(errores))
        if validar and self.env['ir.config_parameter'].sudo().get_param(
                'dji_lectura_albaranes.validar_solo_verde', 'False') == 'True':
            if any(linea.semaforo != 'verde' for linea in self.line_ids):
                raise UserError(_('El parámetro "validar solo si todo está en verde" está activo: hay líneas en amarillo o rojo.'))

    def _lote_para(self, producto, lote, company, registro):
        nombre = lote.nombre.strip()
        caducidad = lote.caducidad
        tiene_caducidad = 'expiration_date' in self.env['stock.lot']._fields
        lot = self.env['stock.lot'].search([
            ('name', '=', nombre), ('product_id', '=', producto.id),
            ('company_id', 'in', [company.id, False]),
        ], limit=1)
        if lot:
            if caducidad and tiene_caducidad:
                actual = lot.expiration_date.date() if lot.expiration_date else False
                if actual != caducidad:
                    # Se guarda la caducidad del documento; la anterior queda registrada para deshacer.
                    registro.setdefault('caducidades_cambiadas', []).append(
                        {'lot': lot.id, 'prev': str(actual) if actual else False})
                    lot.expiration_date = _a_datetime(caducidad)
            return lot
        vals = {'name': nombre, 'product_id': producto.id, 'company_id': company.id}
        if caducidad and tiene_caducidad:
            vals['expiration_date'] = _a_datetime(caducidad)
        lot = self.env['stock.lot'].create(vals)
        registro['lots_created'].append(lot.id)
        return lot

    def _crear_move_line(self, move, qty, lot, registro):
        vals = {
            'move_id': move.id,
            'picking_id': move.picking_id.id,
            'product_id': move.product_id.id,
            'product_uom_id': move.product_uom.id,
            'quantity': qty,
            'location_id': move.location_id.id,
            'location_dest_id': move.location_dest_id.id,
            'company_id': move.company_id.id,
        }
        if lot:
            vals['lot_id'] = lot.id
        ml = self.env['stock.move.line'].create(vals)
        if lot and 'expiration_date' in ml._fields and lot.expiration_date:
            ml.expiration_date = lot.expiration_date
        ml.picked = True
        registro['move_lines'].append(ml.id)
        return ml

    def _aplicar_movimientos(self, compra_creada=None):
        self.ensure_one()
        picking = self.picking_id
        company = picking.company_id
        registro = {
            'moves_qty': {}, 'moves_created': [], 'moves_limpiados': [],
            'move_lines': [], 'lots_created': [],
            'purchase_created': compra_creada.id if compra_creada else False,
            'picking': {
                'dji_albaran_proveedor': picking.dji_albaran_proveedor or False,
                'dji_fecha_albaran_proveedor': str(picking.dji_fecha_albaran_proveedor) if picking.dji_fecha_albaran_proveedor else False,
            },
        }
        if picking.state == 'draft':
            picking.action_confirm()
        # Las líneas se agrupan por movimiento: las que van a la misma línea de pedido suman
        # su cantidad; las que no están en el pedido crean un movimiento nuevo por producto.
        grupos = {}
        for linea in self.line_ids:
            move = self.env['stock.move']
            if linea.purchase_line_id:
                move = picking.move_ids.filtered(
                    lambda m: m.state != 'cancel' and m.purchase_line_id == linea.purchase_line_id)[:1]
            clave = move.id if move else ('nuevo', linea.product_id.id)
            grupo = grupos.setdefault(clave, {'move': move, 'lineas': self.env['dji.albaran.lectura.linea']})
            grupo['lineas'] |= linea
        for grupo in grupos.values():
            move, lineas = grupo['move'], grupo['lineas']
            producto = lineas[0].product_id
            cantidad_total = sum(lineas.mapped('cantidad_a_recibir'))
            if move:
                # La cantidad original se guarda una sola vez, para poder deshacer
                if str(move.id) not in registro['moves_qty']:
                    registro['moves_qty'][str(move.id)] = move.product_uom_qty
                move.product_uom_qty = cantidad_total
            else:
                move = self.env['stock.move'].create({
                    'product_id': producto.id,
                    'product_uom': producto.uom_id.id,
                    'product_uom_qty': cantidad_total,
                    'picking_id': picking.id,
                    'picking_type_id': picking.picking_type_id.id,
                    'location_id': picking.location_id.id,
                    'location_dest_id': picking.location_dest_id.id,
                    'company_id': company.id,
                })
                registro['moves_created'].append(move.id)
            if move.state == 'draft':
                move._action_confirm()
            if move.id not in registro['moves_limpiados']:
                # Odoo crea líneas automáticas al asignar: se sustituyen por las del documento
                registro['moves_limpiados'].append(move.id)
                move.move_line_ids.unlink()
            for linea in lineas:
                if producto.tracking == 'lot':
                    for lote, qty in linea._cantidades_lotes():
                        lot = self._lote_para(producto, lote, company, registro)
                        self._crear_move_line(move, qty, lot, registro)
                else:
                    self._crear_move_line(move, linea.cantidad_a_recibir, False, registro)
        picking.write({
            'dji_albaran_proveedor': self.numero_documento or False,
            'dji_fecha_albaran_proveedor': self.fecha_documento or False,
        })
        compra = self.purchase_id
        if compra and self.numero_documento:
            registro['purchase'] = {'id': compra.id, 'partner_ref_prev': compra.partner_ref or False}
            compra.partner_ref = self.numero_documento
        self.write({'aplicacion': json.dumps(registro), 'estado': 'aplicado'})

    def _aprender_proveedor(self):
        """Guarda código, descripción y precio del proveedor en su tarifa, sin duplicar.
        Lo llaman solo las lecturas que venían sin pedido de compra."""
        self.ensure_one()
        partner = self.partner_id.commercial_partner_id
        Sup = self.env['product.supplierinfo']
        for linea in self.line_ids.filtered('product_id'):
            producto = linea.product_id
            tarifa = Sup.search([
                ('partner_id', '=', partner.id),
                ('product_tmpl_id', '=', producto.product_tmpl_id.id),
                ('min_qty', '=', 0),
            ], limit=1)
            vals = {}
            if linea.codigo_proveedor and not (tarifa.product_code or False):
                vals['product_code'] = linea.codigo_proveedor
            if linea.descripcion_proveedor and not (tarifa.product_name or False):
                vals['product_name'] = linea.descripcion_proveedor
            precio = linea.precio_final or False
            if precio and (not tarifa or abs((tarifa.price or 0.0) - precio) > TOLERANCIA_PRECIO):
                vals['price'] = precio
            if tarifa:
                if vals:
                    tarifa.write(vals)
            else:
                Sup.create(dict(vals, partner_id=partner.id, product_tmpl_id=producto.product_tmpl_id.id, min_qty=0))

    def _crear_pedido_desde_lectura(self):
        """Sin pedido: crea y confirma un pedido de compra con las líneas revisadas.

        El albarán que se creó al empezar la lectura está vacío; se sustituye por el albarán
        del pedido, así la entrada queda asociada al pedido, y el documento se copia a ambos.
        """
        self.ensure_one()
        vacio = self.picking_id
        if vacio.move_ids:
            raise UserError(_('El albarán %s ya tiene movimientos: no se puede enlazar a un pedido nuevo.') % vacio.name)
        # Una línea de pedido por producto: si el documento repite un producto, se suman
        # las cantidades y el precio es la media ponderada por cantidad.
        por_producto = {}
        for linea in self.line_ids:
            por_producto.setdefault(linea.product_id.id, self.env['dji.albaran.lectura.linea'])
            por_producto[linea.product_id.id] |= linea
        comandos = []
        for lineas in por_producto.values():
            producto = lineas[0].product_id
            cantidad = sum(lineas.mapped('cantidad_a_recibir'))
            importe = sum(l.cantidad_a_recibir * l.precio_final for l in lineas)
            comandos.append((0, 0, {
                'product_id': producto.id,
                'product_qty': cantidad,
                'product_uom_id': producto.uom_id.id,
                'price_unit': importe / cantidad if cantidad else (lineas[0].precio_final or 0.0),
            }))
        compra = self.env['purchase.order'].create({
            'partner_id': self.partner_id.commercial_partner_id.id,
            'company_id': vacio.company_id.id,
            'partner_ref': self.numero_documento or False,
            'order_line': comandos,
        })
        compra.button_confirm()
        nuevo = compra.picking_ids[:1]
        if not nuevo:
            raise UserError(_('El pedido %s no ha generado albarán de recepción.') % compra.name)
        # Cada línea leída queda enlazada a la línea de pedido de su producto
        pl_por_producto = {pl.product_id.id: pl for pl in compra.order_line}
        for producto_id, lineas in por_producto.items():
            lineas.write({'purchase_line_id': pl_por_producto[producto_id].id})
        for adjunto in self.attachment_ids:
            adjunto.copy({'res_model': 'purchase.order', 'res_id': compra.id})
            adjunto.write({'res_model': 'stock.picking', 'res_id': nuevo.id})
        self.write({'picking_id': nuevo.id, 'purchase_id': compra.id})
        vacio.unlink()
        return compra

    def action_aplicar(self):
        """Aplica las líneas al albarán sin validarlo (se puede deshacer)."""
        self.ensure_one()
        self._validar_aplicacion(validar=False)
        sin_pedido = not self.purchase_id
        compra = self._crear_pedido_desde_lectura() if sin_pedido else False
        self._aplicar_movimientos(compra_creada=compra)
        if sin_pedido:
            self._aprender_proveedor()
        return True

    def action_aplicar_y_validar(self):
        """Aplica y valida el albarán. Si la cantidad es menor, Odoo ofrece el backorder."""
        self.ensure_one()
        self._validar_aplicacion(validar=True)
        sin_pedido = not self.purchase_id
        compra = self._crear_pedido_desde_lectura() if sin_pedido else False
        self._aplicar_movimientos(compra_creada=compra)
        if sin_pedido:
            self._aprender_proveedor()
        picking = self.picking_id
        resultado = picking.button_validate()
        if isinstance(resultado, dict) and resultado.get('type') == 'ir.actions.act_window':
            return resultado
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'stock.picking',
            'res_id': picking.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def action_deshacer(self):
        """Deshace la aplicación mientras el albarán no esté validado."""
        for rec in self:
            if rec.estado != 'aplicado':
                raise UserError(_('Este documento no está aplicado.'))
            picking = rec.picking_id
            if picking.state == 'done':
                raise UserError(_('El albarán ya está validado: no se puede deshacer.'))
            reg = json.loads(rec.aplicacion or '{}')
            self.env['stock.move.line'].browse(reg.get('move_lines', [])).exists().unlink()
            for move_id, qty in reg.get('moves_qty', {}).items():
                move = self.env['stock.move'].browse(int(move_id)).exists()
                if move:
                    move.product_uom_qty = qty
            for move_id in reg.get('moves_created', []):
                move = self.env['stock.move'].browse(move_id).exists()
                if move:
                    move._action_cancel()
                    move.unlink()
            for cambio in reg.get('caducidades_cambiadas', []):
                lot = self.env['stock.lot'].browse(cambio['lot']).exists()
                if lot:
                    lot.expiration_date = _a_datetime(date.fromisoformat(cambio['prev'])) if cambio.get('prev') else False
            for lot_id in reg.get('lots_created', []):
                lot = self.env['stock.lot'].browse(lot_id).exists()
                if lot and not self.env['stock.move.line'].search_count([('lot_id', '=', lot.id)]) \
                        and not self.env['stock.quant'].search_count([('lot_id', '=', lot.id)]):
                    lot.unlink()
            for move in picking.move_ids.filtered(lambda m: m.state not in ('done', 'cancel')):
                move._action_assign()
            picking.write(reg.get('picking', {}))
            compra_reg = reg.get('purchase')
            if compra_reg:
                compra = self.env['purchase.order'].browse(compra_reg['id']).exists()
                if compra:
                    compra.partner_ref = compra_reg.get('partner_ref_prev') or False
            if reg.get('purchase_created'):
                rec._deshacer_pedido_creado(reg['purchase_created'])
            rec.write({'aplicacion': False, 'estado': 'revisado'})
        return True

    def _deshacer_pedido_creado(self, compra_id):
        """Cancela el pedido creado al aplicar una lectura sin pedido y devuelve el documento
        a un albarán vacío, como estaba antes de aplicar."""
        self.ensure_one()
        compra = self.env['purchase.order'].browse(compra_id).exists()
        if compra and compra.state != 'cancel':
            compra.button_cancel()
        nuevo = self._crear_recepcion_vacia(self.partner_id.commercial_partner_id)
        self.attachment_ids.write({'res_model': 'stock.picking', 'res_id': nuevo.id})
        self.line_ids.write({'purchase_line_id': False})
        self.write({'picking_id': nuevo.id, 'purchase_id': False})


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
    precio_leido = fields.Boolean(string='El documento trae precio', copy=False)
    precio_doc = fields.Float(string='Precio (documento)', digits=(16, 3))
    precio_final = fields.Float(string='Precio de compra', digits=(16, 3),
                                help='Precio con el que se guarda en la tarifa del proveedor.')
    descuento_doc = fields.Float(string='Dto. % (documento)')
    product_id = fields.Many2one('product.product', string='Producto')
    emparejado_exacto = fields.Boolean(string='Emparejado con certeza', copy=False)
    tracking = fields.Selection(related='product_id.tracking', string='Seguimiento')
    purchase_line_id = fields.Many2one('purchase.order.line', string='Línea del pedido')
    uom_id = fields.Many2one('uom.uom', string='UdM del pedido')
    cantidad_pedida = fields.Float(string='Cantidad pedida', digits='Product Unit of Measure')
    cantidad_a_recibir = fields.Float(string='Cantidad a recibir', digits='Product Unit of Measure')
    precio_pedido_neto = fields.Float(string='Precio neto pedido', digits=(16, 3))
    precio_doc_neto = fields.Float(string='Precio neto documento', digits=(16, 3))
    semaforo = fields.Selection([
        ('verde', 'Verde'), ('amarillo', 'Amarillo'), ('rojo', 'Rojo'),
    ], string='Semáforo', required=True, default='rojo')
    motivo = fields.Text(string='Motivo')
    aprobado_extra = fields.Boolean(string='Aprobado a pesar de no estar en el pedido', default=False)
    confianza = fields.Char(string='Confianza de la IA')
    lote_ids = fields.One2many('dji.albaran.lectura.lote', 'linea_id', string='Lotes')
    lote_nombre = fields.Char(string='Lote', compute='_compute_lote_principal',
                              inverse='_inverse_lote_principal')
    lote_caducidad = fields.Date(string='Caducidad', compute='_compute_lote_principal',
                                 inverse='_inverse_lote_principal')
    importe = fields.Float(string='Importe (base)', digits=(16, 3), store=True,
                           compute='_compute_importe', aggregator='sum')

    @api.depends('cantidad_a_recibir', 'precio_final')
    def _compute_importe(self):
        for linea in self:
            linea.importe = linea.cantidad_a_recibir * linea.precio_final

    @api.depends('lote_ids.nombre', 'lote_ids.caducidad')
    def _compute_lote_principal(self):
        for linea in self:
            lote = linea.lote_ids[:1]
            linea.lote_nombre = lote.nombre
            linea.lote_caducidad = lote.caducidad

    def _inverse_lote_principal(self):
        """Permite meter lote y caducidad directamente en la lista (líneas con un solo lote)."""
        for linea in self:
            if len(linea.lote_ids) > 1:
                raise UserError(_(
                    'La línea %s tiene varios lotes: edítalos en el formulario de la línea.',
                    linea.product_id.display_name or linea.descripcion_proveedor))
            if not linea.lote_nombre:
                linea.lote_ids.unlink()
            elif linea.lote_ids:
                linea.lote_ids.write({'nombre': linea.lote_nombre, 'caducidad': linea.lote_caducidad})
            else:
                self.env['dji.albaran.lectura.lote'].create({
                    'linea_id': linea.id,
                    'nombre': linea.lote_nombre,
                    'caducidad': linea.lote_caducidad,
                    'cantidad': linea.cantidad_a_recibir,
                })
            linea._recalcular_semaforo()

    def _cantidades_lotes(self):
        """Reparte la cantidad a recibir entre los lotes, proporcional a lo que indica el documento."""
        self.ensure_one()
        lotes = self.lote_ids
        total = self.cantidad_a_recibir or 0.0
        if not lotes:
            return []
        if len(lotes) == 1:
            return [(lotes[0], total)]
        suma = sum(lotes.mapped('cantidad'))
        if suma <= 0:
            return [(lote, total / len(lotes)) for lote in lotes]
        reparto, acumulado = [], 0.0
        for lote in lotes[:-1]:
            qty = round(total * lote.cantidad / suma, 6)
            reparto.append((lote, qty))
            acumulado += qty
        reparto.append((lotes[-1], round(total - acumulado, 6)))
        return reparto

    def _recalcular_semaforo(self):
        """Semáforo de las líneas sin pedido. Las líneas con pedido mantienen su cálculo."""
        for linea in self.filtered(lambda l: not l.purchase_line_id and l.lectura_id.estado != 'aplicado'):
            bloqueos, notas, avisos = [], [], []
            if not linea.product_id:
                nuevo = {'semaforo': 'rojo', 'motivo': _('No encontrado: busca y elige el producto.')}
            else:
                producto = linea.product_id
                if not linea.emparejado_exacto:
                    bloqueos.append(_('Producto sugerido: confirma que es el correcto.'))
                if producto.tracking == 'serial':
                    bloqueos.append(_('Número de serie: no soportado todavía en la aplicación automática.'))
                if producto.tracking == 'lot':
                    suma = sum(linea.lote_ids.mapped('cantidad'))
                    if not linea.lote_ids:
                        bloqueos.append(_('Faltan los lotes.'))
                    for lote in linea.lote_ids:
                        existente = self.env['stock.lot'].search([
                            ('name', '=', lote.nombre), ('product_id', '=', producto.id)], limit=1)
                        if existente and lote.caducidad and 'expiration_date' in existente._fields \
                                and existente.expiration_date and existente.expiration_date.date() != lote.caducidad:
                            avisos.append(_('El lote %s ya existe con otra caducidad: se guardará la del documento.') % lote.nombre)
                elif linea.lote_ids:
                    notas.append(_('Nota: el producto no lleva lotes; se ignoran los del documento.'))
                if not linea.cantidad_a_recibir:
                    bloqueos.append(_('Falta la cantidad.'))
                if not linea.precio_final and not linea.precio_leido:
                    notas.append(_('Sin precio: el documento no lo trae.'))
                nuevo = {
                    'semaforo': 'amarillo' if (bloqueos or avisos) else 'verde',
                    'motivo': '\n'.join(bloqueos + avisos + notas) or _('Listo para aplicar.'),
                }
            linea.with_context(dji_no_recalc=True).write(nuevo)

    def write(self, vals):
        res = super().write(vals)
        if not self.env.context.get('dji_no_recalc') and \
                any(k in vals for k in ('product_id', 'cantidad_a_recibir', 'precio_final', 'lote_ids')):
            self._recalcular_semaforo()
        return res


class DjiAlbaranLecturaLote(models.Model):
    _name = 'dji.albaran.lectura.lote'
    _description = 'Lote leído de un albarán del proveedor'
    _order = 'id'

    linea_id = fields.Many2one('dji.albaran.lectura.linea', required=True, ondelete='cascade')
    nombre = fields.Char(string='Lote', required=True)
    cantidad = fields.Float(string='Cantidad', digits='Product Unit of Measure')
    caducidad = fields.Date(string='Caducidad', help='Déjalo vacío si el lote no tiene caducidad.')
