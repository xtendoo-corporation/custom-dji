from odoo import fields, models


class ResPartner(models.Model):
    _inherit = 'res.partner'

    dji_amh_cliente = fields.Boolean(
        string='Albarán con códigos AMH',
        help='Muestra el botón "Albarán AMH" en los albaranes de este cliente (o de sus pedidos facturados a él).')
