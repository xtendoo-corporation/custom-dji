import base64

from odoo import fields, models
from odoo.tools.misc import file_open
from odoo.tools.mimetypes import guess_mimetype

# Logo nuevo de Sylonuba que viene con el módulo: se usa en los documentos
# mientras no se suba otro en la ficha de la empresa.
LOGO_MODULO = 'syl_albaran/static/img/logo_sylonuba.png'


class ResCompany(models.Model):
    _inherit = 'res.company'

    syl_logo_documentos = fields.Binary(
        string='Logo para documentos',
        attachment=True,
        help='Logo que sale en albaranes, facturas, presupuestos y pedidos de compra. '
             'Si se deja vacío se usa el logo nuevo de Sylonuba que trae el módulo.',
    )

    def syl_logo_documento(self):
        """Logo de los documentos como data URI, listo para <img src>."""
        self.ensure_one()
        valor = self.syl_logo_documentos
        if valor:
            datos = valor if isinstance(valor, bytes) else valor.encode()
            try:
                tipo = guess_mimetype(base64.b64decode(datos)) or 'image/png'
            except Exception:
                tipo = 'image/png'
            return f'data:{tipo};base64,{datos.decode()}'
        try:
            with file_open(LOGO_MODULO, 'rb') as fichero:
                return 'data:image/png;base64,' + base64.b64encode(fichero.read()).decode()
        except Exception:
            pass
        if self.logo:
            datos = self.logo if isinstance(self.logo, bytes) else self.logo.encode()
            return 'data:image/png;base64,' + datos.decode()
        return False
