from odoo import _, fields, models
from odoo.exceptions import UserError


class DjiLecturaSubir(models.TransientModel):
    _name = 'dji.lectura.subir'
    _description = 'Subir albarán o factura del proveedor para leerlo'

    picking_id = fields.Many2one('stock.picking', required=True, readonly=True)
    archivo = fields.Binary(string='Documento (PDF o foto)', required=True, attachment=False)
    nombre_archivo = fields.Char(string='Nombre del archivo', required=True)

    def action_leer(self):
        self.ensure_one()
        picking = self.picking_id
        if picking.picking_type_code != 'incoming':
            raise UserError(_('Solo se puede leer un documento desde un albarán de recepción.'))
        compra = picking.move_ids.mapped('purchase_line_id.order_id')[:1]
        if not compra:
            raise UserError(_('Este albarán no está vinculado a un pedido de compra.'))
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
            'purchase_id': compra.id,
            'partner_id': compra.partner_id.id,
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
