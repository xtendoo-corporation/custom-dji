import base64
import io

from odoo import _, fields, models
from odoo.exceptions import UserError


def _texto(v):
    if v is None:
        return ''
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def _numero(v):
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).replace(',', '.'))
    except (TypeError, ValueError):
        return 0.0


class DjiAmhImportarTarifa(models.TransientModel):
    """Carga la TARIFA GENERAL de AMH (Excel, hoja TARIFA COMPLETA).
    Actualiza precios, da de alta los nuevos y desactiva los que ya no vienen."""
    _name = 'dji.amh.importar.tarifa'
    _description = 'Importar tarifa AMH'

    fichero = fields.Binary('Excel de la tarifa AMH', required=True)
    nombre_fichero = fields.Char()
    fecha_tarifa = fields.Date('Fecha de la tarifa', required=True, default=fields.Date.context_today)
    resultado = fields.Text(readonly=True)

    def accion_importar(self):
        self.ensure_one()
        try:
            import openpyxl
        except ImportError:
            raise UserError(_('Falta la librería openpyxl en el servidor.'))
        libro = openpyxl.load_workbook(io.BytesIO(base64.b64decode(self.fichero)), data_only=True, read_only=True)
        hoja = next((h for h in libro.worksheets if 'TARIFA COMPLETA' in h.title.upper()), libro.worksheets[0])
        filas = list(hoja.iter_rows(values_only=True))
        # Busca la fila de cabecera (la que tiene "CÓDIGO ARTÍCULO AMH")
        cab = None
        for i, fila in enumerate(filas[:15]):
            textos = [_texto(c).upper() for c in fila]
            if any('CÓDIGO ARTÍCULO' in t or 'CODIGO ARTICULO' in t for t in textos):
                cab = i
                break
        if cab is None:
            raise UserError(_('No encuentro la cabecera "CÓDIGO ARTÍCULO AMH" en la hoja %s.') % hoja.title)
        col = {}
        for j, t in enumerate(_texto(c).upper() for c in filas[cab]):
            col.setdefault(t, j)

        def c(*nombres):
            for n in nombres:
                for k, j in col.items():
                    if k.startswith(n):
                        return j
            raise UserError(_('Falta la columna %s en la tarifa.') % nombres[0])

        i_cod, i_desc, i_marca, i_fam = c('CÓDIGO ARTÍCULO', 'CODIGO ARTICULO'), c('DESCRIPCIÓN', 'DESCRIPCION'), c('MARCA'), c('FAMILIA')
        i_udc, i_pud, i_uf = c('UD/CAJA'), c('PRECIO UD'), c('UNIDAD DE FACTURACIÓN', 'UNIDAD DE FACTURACION')
        i_pf, i_iva = c('PRECIO VENTA UNIDAD', 'PRECIO VENTA'), c('IVA')

        Articulo = self.env['dji.amh.articulo'].with_context(active_test=False)
        existentes = {a.codigo: a for a in Articulo.search([])}
        vistos = set()
        altas = cambios = 0
        cambios_precio = []
        for fila in filas[cab + 1:]:
            codigo = _texto(fila[i_cod])
            if not codigo or codigo in vistos:
                continue
            vistos.add(codigo)
            iva = _numero(fila[i_iva])
            vals = {
                'codigo': codigo,
                'name': _texto(fila[i_desc]),
                'marca': _texto(fila[i_marca]),
                'familia': _texto(fila[i_fam]),
                'ud_caja': _numero(fila[i_udc]),
                'precio_ud': _numero(fila[i_pud]),
                'unidad_facturacion': _texto(fila[i_uf]),
                'precio_facturacion': _numero(fila[i_pf]),
                'iva': iva * 100 if iva < 1 else iva,
                'active': True,
                'fecha_tarifa': self.fecha_tarifa,
            }
            art = existentes.get(codigo)
            if not art:
                Articulo.create(vals)
                altas += 1
                continue
            if abs(art.precio_ud - vals['precio_ud']) >= 0.0005 and art.product_tmpl_ids:
                cambios_precio.append(f'  {codigo} {vals["name"]}: {art.precio_ud:.3f} → {vals["precio_ud"]:.3f}')
            art.write(vals)
            cambios += 1
        bajas = Articulo.search([('active', '=', True), ('codigo', 'not in', list(vistos))])
        afectados = bajas.product_tmpl_ids
        bajas.write({'active': False})

        lineas = [f'Tarifa: {len(vistos)} artículos ({altas} nuevos, {cambios} actualizados, '
                  f'{len(bajas)} que ya no vienen y quedan desactivados).']
        if afectados:
            lineas.append(f'\n{len(afectados)} artículos DJI apuntan a un código AMH que ya no viene:')
            lineas += [f'  {p.default_code or ""} {p.name} → {p.dji_amh_codigo}' for p in afectados]
        if cambios_precio:
            lineas.append(f'\nCambios de precio en artículos con equivalencia ({len(cambios_precio)}):')
            lineas += cambios_precio
        self.resultado = '\n'.join(lineas)
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id,
                'view_mode': 'form', 'target': 'new', 'name': 'Importar tarifa AMH'}
