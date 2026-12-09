import base64
import io

from odoo import _, fields, models
from odoo.exceptions import UserError

from .importar_tarifa import _numero, _texto


class DjiAmhImportarEquivalencias(models.TransientModel):
    """Carga el Excel de equivalencias (hoja Equivalencias):
    Código DJI · … · Código AMH · Factor · Precio base (UD/CAJA) · … · Estado · Nota."""
    _name = 'dji.amh.importar.equivalencias'
    _description = 'Importar equivalencias DJI → AMH'

    fichero = fields.Binary('Excel de equivalencias', required=True)
    nombre_fichero = fields.Char()
    resultado = fields.Text(readonly=True)

    def accion_importar(self):
        self.ensure_one()
        try:
            import openpyxl
        except ImportError:
            raise UserError(_('Falta la librería openpyxl en el servidor.'))
        libro = openpyxl.load_workbook(io.BytesIO(base64.b64decode(self.fichero)), data_only=True, read_only=True)
        hoja = libro['Equivalencias'] if 'Equivalencias' in libro.sheetnames else libro.worksheets[0]
        filas = list(hoja.iter_rows(values_only=True))
        cab = next((i for i, f in enumerate(filas[:15]) if _texto(f[0]).upper() == 'CÓDIGO DJI'), None)
        if cab is None:
            raise UserError(_('No encuentro la cabecera "Código DJI" en la hoja %s.') % hoja.title)
        col = {_texto(c).upper(): j for j, c in enumerate(filas[cab])}

        def c(nombre):
            if nombre not in col:
                raise UserError(_('Falta la columna "%s".') % nombre)
            return col[nombre]

        i_dji, i_amh, i_fac, i_base = c('CÓDIGO DJI'), c('CÓDIGO AMH'), c('FACTOR'), c('PRECIO BASE')
        i_est, i_nota = c('ESTADO'), c('NOTA')

        Articulo = self.env['dji.amh.articulo'].with_context(active_test=False)
        Producto = self.env['product.template'].with_context(active_test=False)
        ok, no_producto, no_amh, sin = 0, [], [], 0
        for fila in filas[cab + 1:]:
            cod_dji = _texto(fila[i_dji])
            if not cod_dji:
                continue
            estado = _texto(fila[i_est]).lower()
            cod_amh = _texto(fila[i_amh])
            if estado.startswith('sin') or not cod_amh:
                sin += 1
                continue
            productos = Producto.search([('default_code', '=', cod_dji)])
            if not productos:
                no_producto.append(cod_dji)
                continue
            art = Articulo.search([('codigo', '=', cod_amh)], limit=1)
            if not art:
                no_amh.append(f'{cod_dji} → {cod_amh}')
                continue
            productos.write({
                'dji_amh_articulo_id': art.id,
                'dji_amh_factor': _numero(fila[i_fac]) or 1.0,
                'dji_amh_precio_base': 'caja' if _texto(fila[i_base]).upper() == 'CAJA' else 'ud',
                'dji_amh_revisar': estado.startswith('revis'),
                'dji_amh_nota': _texto(fila[i_nota]) or False,
            })
            ok += 1
        lineas = [f'{ok} artículos con equivalencia guardada · {sin} sin equivalencia (se dejan como están).']
        if no_producto:
            lineas.append(f'\nCódigos DJI que no existen en Odoo ({len(no_producto)}): ' + ', '.join(no_producto))
        if no_amh:
            lineas.append(f'\nCódigos AMH que no están en la tarifa importada ({len(no_amh)}): ' + ', '.join(no_amh))
        self.resultado = '\n'.join(lineas)
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id,
                'view_mode': 'form', 'target': 'new', 'name': 'Importar equivalencias AMH'}
