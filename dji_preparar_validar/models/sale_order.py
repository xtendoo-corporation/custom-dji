from odoo import _, fields, models
from odoo.exceptions import UserError

PARAM = 'dji_preparar_validar.'


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    # ------------------------------------------------------------------
    # Utilidades
    # ------------------------------------------------------------------
    def _dpv_param(self, name, default=''):
        return self.env['ir.config_parameter'].sudo().get_param(PARAM + name, default)

    def _dpv_report_action(self, param_name, records):
        xmlid = self._dpv_param(param_name)
        report = self.env.ref(xmlid, raise_if_not_found=False)
        if not report:
            raise UserError(_(
                'No se encuentra el informe configurado en el parámetro %s (%s). '
                'Se ha deshecho todo; revisa la configuración.', PARAM + param_name, xmlid))
        return report.report_action(records)

    def _dpv_no_validado(self, problems):
        return UserError(_(
            'No se ha validado. Hazlo de forma manual:\n%s',
            '\n'.join('- %s' % p for p in problems),
        ))

    def _dpv_check_picking(self, picking, problems):
        """Añade a problems cada motivo por el que el picking no se puede validar."""
        today = fields.Date.context_today(self)
        for move in picking.move_ids.filtered(lambda m: m.state not in ('done', 'cancel')):
            product = move.product_id
            name = product.display_name
            reservado = sum(move.move_line_ids.mapped('quantity'))
            if reservado + 1e-6 < move.product_uom_qty:
                problems.append(_(
                    '%(product)s: solo hay %(res)s de %(dem)s %(uom)s disponibles '
                    '(el resto está reservado por otros pedidos o no hay stock).',
                    product=name, res=reservado, dem=move.product_uom_qty,
                    uom=move.product_uom.name,
                ))
                continue
            if product.tracking in ('lot', 'serial'):
                sin_lote = move.move_line_ids.filtered(lambda ml: not ml.lot_id)
                if sin_lote:
                    problems.append(_('%s: tiene seguimiento por lote y falta asignar el lote.', name))
            for ml in move.move_line_ids.filtered('lot_id'):
                caduca = ml.lot_id.expiration_date
                if caduca and fields.Date.to_date(caduca) < today:
                    problems.append(_(
                        '%(product)s: el lote %(lot)s está caducado (%(date)s).',
                        product=name, lot=ml.lot_id.name, date=fields.Date.to_string(caduca),
                    ))

    def _dpv_validate_pickings(self, pickings):
        """Reserva, comprueba y valida todos los pickings, o lanza UserError sin validar ninguno."""
        pickings = pickings.filtered(lambda p: p.state not in ('done', 'cancel'))
        if not pickings:
            raise UserError(_('No hay ningún picking pendiente de validar para este pedido.'))
        pickings.action_assign()
        problems = []
        for picking in pickings:
            self._dpv_check_picking(picking, problems)
        if problems:
            raise self._dpv_no_validado(problems)
        for picking in pickings:
            picking.move_ids.filtered(lambda m: m.state not in ('done', 'cancel')).write({'picked': True})
        for picking in pickings:
            try:
                res = picking.button_validate()
            except UserError as e:
                raise self._dpv_no_validado([_('%(ref)s: %(err)s', ref=picking.name, err=e.args[0])])
            if isinstance(res, dict) and res.get('res_model'):
                raise self._dpv_no_validado([_(
                    '%s: Odoo pide una confirmación adicional (entrega parcial, cantidades o lotes). '
                    'Se para sin validar.', picking.name)])
        return pickings

    # ------------------------------------------------------------------
    # Botón 1: preparar y validar (almacén central -> furgón)
    # ------------------------------------------------------------------
    def action_dpv_preparar_validar(self):
        self.ensure_one()
        if self.state not in ('draft', 'sent'):
            raise UserError(_('Solo se puede usar en presupuestos en borrador o enviados.'))
        self.action_confirm()
        picks = self.picking_ids.filtered(
            lambda p: p.picking_type_code == 'internal' and p.state not in ('done', 'cancel'))
        if not picks:
            raise UserError(_(
                'No hay picking de preparación para este pedido. Revisa la ruta del pedido; '
                'se ha deshecho todo.'))
        validated = self._dpv_validate_pickings(picks)
        self.message_post(body=_('Preparado y validado en un paso por %s', self.env.user.name))
        return self._dpv_report_action('report_picking', validated)

    # ------------------------------------------------------------------
    # Botón 2: venta directa y facturar
    # ------------------------------------------------------------------
    def action_dpv_venta_directa(self):
        self.ensure_one()
        if self.state not in ('draft', 'sent'):
            raise UserError(_('Solo se puede usar en presupuestos en borrador o enviados.'))
        if self.invoice_ids.filtered(lambda i: i.state != 'cancel'):
            raise UserError(_('Este pedido ya tiene factura. No se ha hecho nada.'))

        partner = self.partner_id.commercial_partner_id
        faltan = []
        if not partner.vat:
            faltan.append(_('NIF'))
        if not partner.street:
            faltan.append(_('dirección'))
        if not partner.zip:
            faltan.append(_('código postal'))
        if not partner.city:
            faltan.append(_('población'))
        if not partner.country_id:
            faltan.append(_('país'))
        if faltan:
            raise UserError(_(
                'El cliente %(name)s no tiene los datos obligatorios para facturar: %(datos)s. '
                'No se ha hecho nada.', name=partner.display_name, datos=', '.join(faltan)))

        route_name = self._dpv_param('ruta_venta_directa', 'Entrega directa al cliente')
        route = self.env['stock.route'].with_context(lang='en_US').search(
            [('name', '=', route_name)], limit=1)
        if not route:
            raise UserError(_(
                'No existe la ruta "%s". Revisa el parámetro dji_preparar_validar.ruta_venta_directa. '
                'No se ha hecho nada.', route_name))
        storable = self.order_line.filtered(lambda l: l.product_id.is_storable)
        storable.write({'route_ids': [(6, 0, route.ids)]})

        self.action_confirm()
        pickings = self.picking_ids.filtered(lambda p: p.state not in ('done', 'cancel'))
        self._dpv_validate_pickings(pickings)

        invoices = self._create_invoices()
        if not invoices:
            raise UserError(_('No se ha podido crear la factura. Se ha deshecho todo.'))
        # Se confirma con _post y no con action_post para no disparar el correo de dji_auto_invoice.
        for invoice in invoices:
            invoice._post(soft=False)

        self.message_post(body=_(
            'Venta directa: entregado y facturado (%(inv)s) por %(user)s',
            inv=', '.join(invoices.mapped('name')), user=self.env.user.name))
        return self._dpv_report_action('report_invoice', invoices)
