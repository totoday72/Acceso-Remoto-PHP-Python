"""La imagen de la última conexión que se enseña en la lista de equipos del portal."""
import base64
import io
from concurrent.futures import ThreadPoolExecutor

import mss
from PIL import Image

import escritorio

ANCHO = 480
CALIDAD = 60
# Un hilo propio, porque Windows ata cada hilo a un escritorio.
hilo = ThreadPoolExecutor(1, thread_name_prefix="vista")


def capturar(monitor):
    """El monitor que se estaba viendo, reducido, como JPEG en base64. Falla si Windows no deja capturar."""
    escritorio.seguir()
    with mss.MSS() as captura:
        monitores = captura.monitors[1:]
        foto = captura.grab(monitores[min(monitor, len(monitores) - 1)])
    imagen = Image.frombuffer("RGB", foto.size, foto.raw, "raw", "BGRX", 0, 1)
    imagen.thumbnail((ANCHO, ANCHO), Image.Resampling.BOX, reducing_gap=None)
    salida = io.BytesIO()
    imagen.save(salida, "JPEG", quality=CALIDAD)
    return base64.b64encode(salida.getvalue()).decode()
