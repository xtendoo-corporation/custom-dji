"""Llamada a la API de Anthropic para leer el documento del proveedor.

Funciones puras (sin modelos de Odoo) para poder probarlas aparte.
"""
import base64
import io
import json
import re
import unicodedata

import requests

ANTHROPIC_URL = 'https://api.anthropic.com/v1/messages'
ANTHROPIC_VERSION = '2023-06-01'
TIMEOUT = 120
MAX_LADO_IMAGEN = 1600  # px: las fotos grandes se reducen antes de enviarlas

PROMPT = """Eres un lector de albaranes y facturas de proveedor. Lee el documento adjunto y
responde SOLO con un objeto JSON válido, sin texto antes ni después, con esta forma:

{
  "cabecera": {
    "tipo": "albaran" | "factura",
    "numero": "string",
    "fecha": "YYYY-MM-DD",
    "referencia_pedido": "string o null (la referencia de OUR pedido de compra, p. ej. COM/2026/01307)",
    "pedido_proveedor": "string o null (número de pedido del proveedor)"
  },
  "lineas": [
    {
      "codigo": "código del proveedor o null",
      "descripcion": "texto de la línea",
      "envases": number o null,
      "contenido": number o null,
      "cantidad": number o null,
      "unidad": "unidad de la cantidad (UD, KG, CJ...) o null",
      "precio": number o null (precio unitario; null si el documento no trae precio),
      "descuento": number o null (porcentaje),
      "lotes": [{"nombre": "string", "cantidad": number, "caducidad": "YYYY-MM-DD o null"}],
      "linea_pedido_sugerida": number o null (id de la línea del pedido de la lista),
      "confianza": "alta" | "media" | "baja"
    }
  ]
}

Reglas:
- Si recibes varias imágenes o páginas, son UN solo documento en orden de página: lee todas
  y une las líneas, sin duplicar las que aparezcan en dos páginas.
- La columna "%Iva" NO es precio. Si la columna Precio está vacía, precio = null.
- Precio = precio unitario BRUTO que aparece en la columna de precio (antes de descuento).
- Descuento = columna de descuento, dto, %Dto o similar, en porcentaje. Si la línea no tiene descuento, null (no pongas 0 si la columna está vacía).
- Si el documento tiene columna de descuento, léela en todas las líneas, también en fotos.
- Cantidad = envases x contenido cuando el documento lo muestra así.
- Los lotes van debajo de cada producto (lote / cantidad / caducidad). Un producto puede tener varios.
- No inventes datos: si no lo ves, null.

Líneas del pedido de compra (para sugerir linea_pedido_sugerida, solo de esta lista):
{lineas_pedido}
"""


def normalizar(texto):
    """Mayúsculas, sin tildes ni espacios dobles, para comparar descripciones."""
    if not texto:
        return ''
    texto = unicodedata.normalize('NFKD', str(texto))
    texto = ''.join(c for c in texto if not unicodedata.combining(c))
    return re.sub(r'\s+', ' ', texto).strip().upper()


def preparar_documento(datos, mimetype):
    """Devuelve (tipo_bloque, data_b64, media_type) listo para el mensaje.

    PDF se envía como bloque 'document'; las imágenes como 'image' y reducidas si son grandes.
    """
    if mimetype == 'application/pdf':
        return 'document', base64.b64encode(datos).decode(), 'application/pdf'
    from PIL import Image  # Pillow viene con Odoo

    img = Image.open(io.BytesIO(datos))
    img = img.convert('RGB')
    if max(img.size) > MAX_LADO_IMAGEN:
        img.thumbnail((MAX_LADO_IMAGEN, MAX_LADO_IMAGEN))
    salida = io.BytesIO()
    img.save(salida, format='JPEG', quality=88)
    return 'image', base64.b64encode(salida.getvalue()).decode(), 'image/jpeg'


def leer_documento(api_key, modelo, documentos, lineas_pedido_texto):
    """Llama a la IA. Devuelve (dict_respuesta, texto_bruto).

    documentos: lista de (datos, mimetype), en orden de página.
    Lanza ValueError si la respuesta no es un JSON válido con la forma esperada.
    """
    bloques = []
    for datos, mimetype in documentos:
        tipo, b64, media = preparar_documento(datos, mimetype)
        bloques.append({'type': tipo, 'source': {'type': 'base64', 'media_type': media, 'data': b64}})
    payload = {
        'model': modelo,
        'max_tokens': 8192,
        'messages': [{
            'role': 'user',
            'content': bloques + [
                {'type': 'text', 'text': PROMPT.replace('{lineas_pedido}', lineas_pedido_texto)},
            ],
        }],
    }
    cabeceras = {
        'x-api-key': api_key,
        'anthropic-version': ANTHROPIC_VERSION,
        'content-type': 'application/json',
    }
    resp = requests.post(ANTHROPIC_URL, headers=cabeceras, json=payload, timeout=TIMEOUT)
    if resp.status_code != 200:
        raise ValueError(f'La API de Anthropic respondió {resp.status_code}: {resp.text[:500]}')
    cuerpo = resp.json()
    if cuerpo.get('stop_reason') == 'max_tokens':
        raise ValueError('El documento tiene demasiadas líneas para leerlo de una vez. '
                         'Divídelo en dos documentos (por páginas) y léelos por separado.')
    texto = ''.join(b.get('text', '') for b in cuerpo.get('content', []) if b.get('type') == 'text')
    return parsear_json(texto), texto


def parsear_json(texto):
    """Extrae el objeto JSON de la respuesta y valida la forma mínima."""
    inicio, fin = texto.find('{'), texto.rfind('}')
    if inicio < 0 or fin < 0:
        raise ValueError('La respuesta de la IA no contiene JSON.')
    try:
        datos = json.loads(texto[inicio:fin + 1])
    except json.JSONDecodeError as err:
        raise ValueError(f'JSON no válido en la respuesta de la IA: {err}') from err
    if not isinstance(datos.get('cabecera'), dict) or not isinstance(datos.get('lineas'), list):
        raise ValueError('El JSON de la IA no tiene "cabecera" y "lineas".')
    return datos
