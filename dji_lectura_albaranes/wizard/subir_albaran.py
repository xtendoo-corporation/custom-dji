from odoo import _, api, fields, models
from odoo.exceptions import UserError


class DjiLecturaSubir(models.TransientModel):
    _name = 'dji.lectura.subir'
    _description = 'Subir albarán o factura del proveedor para leerlo'

    picking_id = fields.Many2one('stock.picking', readonly=True)
    partner_id = fields.Many2one('res.partner', string='Proveedor', domain="[('supplier_rank', '>', 0)]",
                                 help='Obligatorio si el albarán se crea desde cero.')
    archivo = fields.Binary(string='Documento (PDF o foto)', required=True, attachment=False)
    nombre_archivo = fields.Char(string='Nombre del archivo', required=True)

    @api.onchange('picking_id')
    def _onchange_picking(self):
        if self.picking_id:
            self.partner_id = self.picking_id.partner_id

    def _crear_recepcion(self):
        """Crea un albarán de recepción nuevo para el proveedor elegido."""
        company = self.env.company
        if not self.partner_id:
            raise UserError(_('Elige el proveedor.'))
        tipo = self.env['stock.picking.type'].search([
            ('code', '=', 'incoming'), ('company_id', '=', company.id),
        ], limit=1)
        if not tipo:
            raise UserError(_('No hay tipo de operación de recepción para la empresa %s.') % company.name)
        origen = self.partner_id.property_stock_supplier or self.env.ref('stock.stock_location_suppliers')
        return self.env['stock.picking'].create({
            'partner_id': self.partner_id.id,
            'picking_type_id': tipo.id,
            'location_id': origen.id,
            'location_dest_id': tipo.default_location_dest_id.id,
            'company_id': company.id,
            'origin': _('Lectura de documento'),
        })

    def action_leer(self):
        self.ensure_one()
        picking = self.picking_id or self._crear_recepcion()
        if picking.picking_type_code != 'incoming':
            raise UserError(_('Solo se puede leer un documento desde un albarán de recepción.'))
        compra = picking.move_ids.mapped('purchase_line_id.order_id')[:1]
        proveedor = compra.partner_id if compra else (self.partner_id or picking.partner_id)
        adjunto = self.env['ir.attachment'].create({
            'name': self.nombre_archivo,
            'datas': self.archivo,
            'res_model': 'stock.picking',
            'res_id': picking.id,
        })
        if adjunto.mimetype not in ('application/pdf', 'image/jpeg', 'image/png'):
            mimetype = adjunto.mimetype
            adjunto.unlink()
            raise UserError(_('Formato no admitido: %s. Usa PDF, JPG o PNG.') % mimetype)
        lectura = self.env['dji.albaran.lectura'].create({
            'picking_id': picking.id,
            'purchase_id': compra.id or False,
            'partner_id': proveedor.id,
            'attachment_id': adjunto.id,
        })
        lectura.action_procesar()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Revisión de la lectura'),
            'res_model': 'dji.albaran.lectura',
            'res_id': lectura.id,
            'view_mode': 'form',
            'target': 'current',
        }
