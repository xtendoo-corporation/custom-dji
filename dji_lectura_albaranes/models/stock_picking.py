from odoo import _, api, fields, models


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    # Fase 2 los rellenará al aplicar la lectura; de momento son solo informativos.
    dji_albaran_proveedor = fields.Char(string='Nº albarán del proveedor', copy=False)
    dji_fecha_albaran_proveedor = fields.Date(string='Fecha albarán del proveedor', copy=False)
    dji_lectura_ids = fields.One2many('dji.albaran.lectura', 'picking_id', string='Lecturas del proveedor')
    dji_lectura_count = fields.Integer(compute='_compute_dji_lectura_count')

    @api.depends('dji_lectura_ids')
    def _compute_dji_lectura_count(self):
        for picking in self:
            picking.dji_lectura_count = len(picking.dji_lectura_ids)

    def action_dji_ver_lecturas(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Lecturas del proveedor'),
            'res_model': 'dji.albaran.lectura',
            'view_mode': 'list,form',
            'domain': [('picking_id', '=', self.id)],
            'context': {'default_picking_id': self.id},
        }

    def action_dji_leer_albaran_proveedor(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Leer albarán del proveedor'),
            'res_model': 'dji.lectura.subir',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_picking_id': self.id},
        }
