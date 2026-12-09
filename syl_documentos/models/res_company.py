from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    syl_registro_mercantil = fields.Char(
        string='Registro Mercantil (pie de documentos)',
        help='Texto que sale al pie de facturas, presupuestos y pedidos de compra, p. ej. '
             '"Sylonuba S.L. · Inscrita en el Registro Mercantil de Huelva, tomo 000, folio 00, hoja H-0000".',
    )
