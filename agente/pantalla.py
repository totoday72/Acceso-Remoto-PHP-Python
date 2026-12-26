"""Captura la pantalla: con la tarjeta gráfica si se puede y, si no, con el método clásico de Windows (GDI)."""
import asyncio
import logging
import time
from concurrent.futures import ThreadPoolExecutor

import av
import av.filter
import mss
import numpy as np

import escritorio

log = logging.getLogger("pantalla")

NV12, BGRA = "nv12", "bgra"
REINTENTO = 10  # segundos antes de volver a probar la tarjeta tras un fallo; se triplica con cada fallo seguido


class Foto:
    """Una imagen de la pantalla, en BGRA o en NV12 (brillo y color por separado, como la piden los codificadores)."""

    def __init__(self, pixeles=None, cuadro=None):
        self.cuadro = cuadro  # solo en NV12: listo para codificar
        if cuadro is None:
            self.pixeles = pixeles
            self.alto, self.ancho = pixeles.shape[:2]
            self.planos = [pixeles.reshape(self.alto, -1)]
        else:
            self.ancho, self.alto = cuadro.width, cuadro.height
            self.planos = [np.frombuffer(p, np.uint8).reshape(-1, p.line_size)[:, :self.ancho] for p in cuadro.planes]


class Pantalla:
    """Captura un monitor. Hay que usar siempre el mismo hilo, por eso tiene el suyo."""

    sin_nv12 = False  # la tarjeta de este equipo no convierte bien los colores; se recuerda entre conexiones

    def __init__(self):
        self._hilo = ThreadPoolExecutor(1, thread_name_prefix="captura")
        self._mss = None
        self._tarjeta = None
        self._fallos_tarjeta = 0
        self._probar_tarjeta = 0.0  # momento a partir del cual se puede probar la tarjeta
        self._pedido = None    # (formato, ancho, alto) con que se abrió la tarjeta
        self.monitor = 0
        self.area = None

    async def en_hilo(self, funcion):
        return await asyncio.get_running_loop().run_in_executor(self._hilo, funcion)

    def _reiniciar(self):
        self._mss = self._tarjeta = None

    def _abrir(self):
        if self._mss is None:
            self._mss = mss.MSS()
        return self._mss

    def monitores(self):
        escritorio.seguir()
        self._reiniciar()  # se vuelve a abrir para notar si se conectó o quitó un monitor
        return self._abrir().monitors[1:]

    def capturar(self, ancho_maximo=0):
        """Devuelve una Foto del monitor elegido, o None si Windows no deja capturar.

        Con ancho_maximo, la tarjeta entrega NV12 y ya reducido si puede. Si no, la Foto sale en BGRA y entera.
        """
        if escritorio.seguir():
            self._reiniciar()  # lo abierto pertenece al escritorio anterior
            self._probar_tarjeta, self._fallos_tarjeta = 0.0, 0
        try:
            lista = self._abrir().monitors[1:]
            self.area = lista[min(self.monitor, len(lista) - 1)]
            # Con varios monitores la tarjeta puede numerarlos en otro orden, así que ahí se usa GDI.
            if len(lista) == 1 and time.monotonic() >= self._probar_tarjeta:
                foto = self._con_tarjeta(ancho_maximo)
                if foto is not None:
                    return foto
            return Foto(self._con_gdi())
        except Exception as error:
            log.debug("sin captura: %s", error)
            self._reiniciar()
            return None

    def _con_gdi(self):
        foto = self._mss.grab(self.area)
        return np.frombuffer(foto.raw, np.uint8).reshape(foto.height, foto.width, 4)

    def _con_tarjeta(self, ancho_maximo):
        error = None
        for formato in (NV12, BGRA):
            if formato == NV12 and (not ancho_maximo or self.sin_nv12):
                continue
            ancho, alto = self.area["width"], self.area["height"]
            if formato == NV12:
                ancho, alto = tamano_reducido(ancho, alto, ancho_maximo)
            try:
                nueva = self._pedido != (formato, ancho, alto) or self._tarjeta is None
                if nueva:
                    self._tarjeta = None
                    self._tarjeta = abrir_tarjeta(formato, ancho, alto)
                    self._pedido = formato, ancho, alto
                cuadro = self._tarjeta.pull()
                if (cuadro.width, cuadro.height) != (ancho, alto):
                    raise RuntimeError(f"tamaño inesperado {cuadro.width}x{cuadro.height}")
                if formato == NV12:  # ddagrab las deja marcadas como RGB, aunque la tarjeta ya las convirtió
                    cuadro.color_range, cuadro.colorspace = 0, 2
                    cuadro.color_primaries = cuadro.color_trc = 2
                foto = Foto(cuadro=cuadro) if formato == NV12 else Foto(cuadro.to_ndarray(format=BGRA))
                if nueva:
                    self._comprobar(foto)
                    log.info("captura: tarjeta gráfica%s", ", también para los colores" if formato == NV12 else "")
                    self._fallos_tarjeta = 0
                    if error and formato == BGRA:
                        # Con BGRA sí funciona, así que el problema es la conversión y no un fallo pasajero.
                        log.info("la tarjeta no convierte los colores: %s", error)
                        Pantalla.sin_nv12 = True
                return foto
            except Exception as fallo:
                error, self._tarjeta = fallo, None
        log.info("captura: método clásico (%s)", error)
        self._probar_tarjeta = time.monotonic() + REINTENTO * 3 ** self._fallos_tarjeta
        self._fallos_tarjeta += 1
        return None

    def _comprobar(self, foto):
        """Compara la primera imagen con la de GDI, por si la tarjeta entrega otra cosa o sale en negro."""
        muestra = self._con_gdi()
        if foto.cuadro is None:
            diferencia = np.abs(muestra[::8, ::8, :3].astype(np.int16) - foto.pixeles[::8, ::8, :3]).mean()
            if diferencia > 30:
                raise RuntimeError(f"la imagen no coincide (diferencia {diferencia:.0f})")
            return
        esperado = Foto(cuadro=a_yuv(muestra, foto.ancho, foto.alto, NV12))
        for plano, otro in zip(foto.planos, esperado.planos):
            resta = np.abs(plano[::4, ::3].astype(np.int16) - otro[::4, ::3])
            # La mediana descubre unos colores mal convertidos aunque algo se haya movido entre las dos capturas.
            if np.median(resta) > 4 or resta.mean() > 25:
                raise RuntimeError(f"los colores no coinciden ({np.median(resta):.0f} y {resta.mean():.0f})")

    def cerrar(self):
        self._hilo.submit(self._reiniciar)
        self._hilo.shutdown(wait=False)


def tamano_reducido(ancho, alto, ancho_maximo):
    """Tamaño del vídeo: como mucho ese ancho, y siempre par porque el color va a media resolución."""
    escala = min(1, ancho_maximo / ancho)
    return int(ancho * escala) // 2 * 2, int(alto * escala) // 2 * 2


def a_yuv(pixeles, ancho, alto, formato):
    # Con un solo hilo la conversión gasta un tercio menos de procesador, aunque tarde un milisegundo más.
    return av.VideoFrame.from_numpy_buffer(pixeles, format=BGRA).reformat(
        width=ancho, height=alto, format=formato, threads=1)


def abrir_tarjeta(formato, ancho, alto):
    """Prepara la captura por Desktop Duplication, con el filtro ddagrab de FFmpeg. Devuelve su salida.

    En NV12 la propia tarjeta convierte los colores y reduce la imagen. Así el procesador se ahorra ese trabajo y
    recibe menos de la mitad de los datos.
    """
    grafo = av.filter.Graph()
    # El ritmo lo marca video.py; aquí se pone uno alto para que la captura no espere.
    pasos = [grafo.add("ddagrab", "framerate=60:draw_mouse=0")]
    if formato == NV12:
        pasos.append(grafo.add("scale_d3d11", f"width={ancho}:height={alto}:format=nv12"))
    pasos += [grafo.add("hwdownload"), grafo.add("format", formato), grafo.add("buffersink")]
    for a, b in zip(pasos, pasos[1:]):
        a.link_to(b)
    grafo.configure()
    return Salida(grafo, pasos[-1])


class Salida:
    def __init__(self, grafo, final):
        self._grafo, self._final = grafo, final  # el grafo se guarda para que siga existiendo

    def pull(self):
        return self._final.pull()
