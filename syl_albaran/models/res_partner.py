from odoo import fields, models


class ResPartner(models.Model):
    _inherit = 'res.partner'

    syl_albaran_sin_precios = fields.Boolean(
        string='Albarán sin precios',
        help='Si se marca, los albaranes de este cliente se imprimen sin precios, IVA ni totales.',
    )
