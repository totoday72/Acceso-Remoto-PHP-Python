"""Captura la pantalla: con la tarjeta gráfica si se puede y, si no, con el método clásico de Windows (GDI)."""
import asyncio
import logging
import time
from concurrent.futures import ThreadPoolExecutor

import mss
import numpy as np

import escritorio

log = logging.getLogger("pantalla")

REINTENTO = 10  # segundos antes de volver a probar la tarjeta tras un fallo; se triplica con cada fallo seguido


class Pantalla:
    """Captura un monitor. Hay que usar siempre el mismo hilo, por eso tiene el suyo."""

    def __init__(self):
        self._hilo = ThreadPoolExecutor(1, thread_name_prefix="captura")
        self._mss = None
        self._tarjeta = None
        self._fallos_tarjeta = 0
        self._probar_tarjeta = 0.0  # momento a partir del cual se puede probar la tarjeta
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

    def capturar(self):
        """Devuelve los píxeles BGRA del monitor elegido, o None si Windows no deja capturar."""
        if escritorio.seguir():
            self._reiniciar()  # lo abierto pertenece al escritorio anterior
            self._probar_tarjeta, self._fallos_tarjeta = 0.0, 0
        try:
            lista = self._abrir().monitors[1:]
            self.area = lista[min(self.monitor, len(lista) - 1)]
            # Con varios monitores la tarjeta puede numerarlos en otro orden, así que ahí se usa GDI.
            if len(lista) == 1 and time.monotonic() >= self._probar_tarjeta:
                pixeles = self._con_tarjeta()
                if pixeles is not None:
                    return pixeles
            return self._con_gdi()
        except Exception as error:
            log.debug("sin captura: %s", error)
            self._reiniciar()
            return None

    def _con_gdi(self):
        foto = self._mss.grab(self.area)
        return np.frombuffer(foto.raw, np.uint8).reshape(foto.height, foto.width, 4)

    def _con_tarjeta(self):
        try:
            nueva = self._tarjeta is None
            if nueva:
                self._tarjeta = abrir_tarjeta()
            pixeles = self._tarjeta.pull().to_ndarray(format="bgra")
            if pixeles.shape != (self.area["height"], self.area["width"], 4):
                raise RuntimeError(f"tamaño inesperado {pixeles.shape[1]}x{pixeles.shape[0]}")
            if nueva:
                # La primera imagen se compara con la de GDI, por si la tarjeta entrega otra cosa o sale en negro.
                muestra = self._con_gdi()[::8, ::8, :3].astype(np.int16)
                diferencia = np.abs(muestra - pixeles[::8, ::8, :3]).mean()
                if diferencia > 30:
                    raise RuntimeError(f"la imagen no coincide (diferencia {diferencia:.0f})")
                log.info("captura: tarjeta gráfica")
                self._fallos_tarjeta = 0
            return pixeles
        except Exception as error:
            log.info("captura: método clásico (%s)", error)
            self._tarjeta = None
            self._probar_tarjeta = time.monotonic() + REINTENTO * 3 ** self._fallos_tarjeta
            self._fallos_tarjeta += 1
            return None

    def cerrar(self):
        self._hilo.submit(self._reiniciar)
        self._hilo.shutdown(wait=False)


def abrir_tarjeta():
    """Prepara la captura por Desktop Duplication, con el filtro ddagrab de FFmpeg. Devuelve su salida."""
    import av.filter
    grafo = av.filter.Graph()
    # El ritmo lo marca video.py; aquí se pone uno alto para que la captura no espere.
    pasos = [grafo.add("ddagrab", "framerate=60:draw_mouse=0"), grafo.add("hwdownload"),
             grafo.add("format", "bgra"), grafo.add("buffersink")]
    for a, b in zip(pasos, pasos[1:]):
        a.link_to(b)
    grafo.configure()
    return Salida(grafo, pasos[-1])


class Salida:
    def __init__(self, grafo, final):
        self._grafo, self._final = grafo, final  # el grafo se guarda para que siga existiendo

    def pull(self):
        return self._final.pull()
