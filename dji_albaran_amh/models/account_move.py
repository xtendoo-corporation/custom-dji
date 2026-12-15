from odoo import api, fields, models


class AccountMove(models.Model):
    _inherit = 'account.move'

    dji_amh_visible = fields.Boolean(compute='_compute_dji_amh_visible')

    @api.depends('move_type', 'partner_id.commercial_partner_id.dji_amh_cliente')
    def _compute_dji_amh_visible(self):
        for move in self:
            move.dji_amh_visible = (
                move.move_type == 'out_invoice'
                and bool(move.partner_id.commercial_partner_id.dji_amh_cliente))

    def dji_amh_imprimir_factura(self):
        """Imprime la factura de DJI con los códigos AMH (precios: los de la factura,
        que ya salen de la venta, incluido lo cambiado desde el albarán AMH)."""
        self.ensure_one()
        return self.with_context(dji_amh=True).env.ref('account.account_invoices').report_action(self)

    def dji_factura_datos(self):
        datos = super().dji_factura_datos()
        if not self.env.context.get('dji_amh'):
            return datos
        codigos = {}
        for producto in self.invoice_line_ids.product_id:
            tmpl = producto.product_tmpl_id
            if producto.default_code and tmpl.dji_amh_articulo_id and tmpl.dji_amh_codigo:
                codigos[producto.default_code] = tmpl.dji_amh_codigo
        for grupo in datos.get('grupos', []):
            for linea in grupo.get('lineas', []):
                if linea.get('codigo') in codigos:
                    linea['codigo'] = codigos[linea['codigo']]
        return datos
