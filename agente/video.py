"""Convierte la pantalla en vídeo gastando el mínimo de procesador.

Casi todo el gasto está en convertir los colores y codificar cada imagen, así que:
- si la pantalla no cambia, no se convierte ni se codifica nada, y se mira con menos frecuencia;
- si cambia una parte, solo se convierten las filas que cambiaron;
- se codifica con los ajustes más ligeros de VP8, los pensados para pantallas.
"""
import asyncio
import logging
import os
import time
from fractions import Fraction

import av
import numpy as np
from aiortc import VideoStreamTrack

log = logging.getLogger("video")

ANCHO_MAXIMO = 1920      # las pantallas más grandes se reducen a este ancho
RITMO_ACTIVO = 1 / 15    # segundos entre capturas mientras hay movimiento
RITMO_QUIETO = 1 / 4     # cuando lleva un rato sin cambiar nada
TIEMPO_ACTIVO = 2        # segundos sin cambios ni órdenes para pasar al ritmo quieto
REPASOS = 8              # imágenes extra tras un cambio grande, para que el texto termine de verse nítido
REPASOS_POCO = 2         # lo mismo cuando cambió poco, por ejemplo al escribir
RITMO_REPASO = 1 / 5     # segundos entre esas imágenes extra
LATIDO = 2               # segundos máximos sin enviar nada
BANDA = 40               # filas que se comparan de una vez

BITRATE_INICIAL, BITRATE_MINIMO, BITRATE_MAXIMO = 3_000_000, 500_000, 8_000_000
BASE = Fraction(1, 90000)
NEGRO = np.zeros((360, 640, 4), np.uint8)


class Codificador:
    def __init__(self):
        self._vp8 = None
        self._creado = 0.0

    def _abrir(self, ancho, alto, bitrate):
        vp8 = av.CodecContext.create("libvpx", "w")
        vp8.width, vp8.height, vp8.bit_rate = ancho, alto, bitrate
        vp8.pix_fmt, vp8.time_base = "yuv420p", BASE
        vp8.gop_size = 3000
        vp8.qmin, vp8.qmax = 2, 56
        vp8.thread_count = 2
        vp8.options = {
            "deadline": "realtime", "cpu-used": "-16", "lag-in-frames": "0",
            "noise-sensitivity": "0", "static-thresh": "100",
            "minrate": str(bitrate), "maxrate": str(bitrate), "bufsize": str(bitrate),
            "undershoot-pct": "100", "overshoot-pct": "15",
        }
        self._vp8, self._creado = vp8, time.monotonic()

    def codificar(self, cuadro, bitrate, completa):
        vp8 = self._vp8
        # Cambiar el bitrate obliga a mandar una imagen completa, así que se hace solo si vale la pena.
        if (vp8 is None or (vp8.width, vp8.height) != (cuadro.width, cuadro.height)
                or (abs(bitrate / vp8.bit_rate - 1) > 0.25 and time.monotonic() - self._creado > 5)):
            self._abrir(cuadro.width, cuadro.height, bitrate)
        cuadro.pict_type = av.video.frame.PictureType.I if completa else av.video.frame.PictureType.NONE
        return b"".join(bytes(p) for p in self._vp8.encode(cuadro))


class Pista(VideoStreamTrack):
    """Vídeo en negro hasta que se autoriza; después, la pantalla. Entrega las imágenes ya codificadas."""

    def __init__(self, pantalla, al_cambiar_captura):
        super().__init__()
        self.autorizada = False
        self.emisor = None  # el RTCRtpSender que lee esta pista
        self._pantalla = pantalla
        self._al_cambiar_captura = al_cambiar_captura
        self._codificador = Codificador()
        self._despertar = asyncio.Event()
        self._inicio = self._cambio = self._orden = time.monotonic()
        self._captura = self._envio = 0.0
        self._repasos = 0
        self._anterior = None
        self._cuadro = None
        self._visible = True
        self._cuentas = [0, 0, time.monotonic(), time.process_time()]

    def despertar(self):
        """Avisa de que el visor hizo algo: la pantalla puede cambiar en cualquier momento."""
        self._orden = time.monotonic()
        self._despertar.set()

    # aiortc no ofrece estos dos datos a las pistas que ya vienen codificadas. La versión está fijada en
    # requirements.txt; al actualizarla hay que comprobar que estos nombres sigan existiendo.
    def _piden_completa(self):
        return getattr(self.emisor, "_RTCRtpSender__force_keyframe", False)

    def _atender_completa(self):
        self.emisor._RTCRtpSender__force_keyframe = False

    def _bitrate(self):
        estimado = getattr(self.emisor, "_RTCRtpSender__target_bitrate", None) or BITRATE_INICIAL
        return min(BITRATE_MAXIMO, max(BITRATE_MINIMO, estimado))

    def _filas_cambiadas(self, nuevo):
        """Devuelve (primera, última) fila que cambió, por bandas, o None si todo sigue igual."""
        viejo = self._anterior
        if viejo is None or viejo.shape != nuevo.shape:
            return 0, nuevo.shape[0]
        # Se comparan números de 4 bytes en vez de bytes sueltos: es bastante más rápido.
        a, b = viejo.view(np.uint32), nuevo.view(np.uint32)
        alto = nuevo.shape[0]
        bandas = range(0, alto, BANDA)
        primera = next((f for f in bandas if not np.array_equal(a[f:f + BANDA], b[f:f + BANDA])), None)
        if primera is None:
            return None
        ultima = next(f for f in reversed(bandas) if not np.array_equal(a[f:f + BANDA], b[f:f + BANDA]))
        return primera, min(alto, ultima + BANDA)

    def _convertir(self, pixeles, filas):
        alto, ancho = pixeles.shape[:2]
        escala = min(1, ANCHO_MAXIMO / ancho)
        destino = int(ancho * escala) // 2 * 2, int(alto * escala) // 2 * 2
        completo = self._cuadro is None or (self._cuadro.width, self._cuadro.height) != destino
        if completo or escala < 1 or ancho % 2 or filas == (0, alto):
            self._cuadro = av.VideoFrame.from_ndarray(pixeles, format="bgra").reformat(
                width=destino[0], height=destino[1], format="yuv420p")
            return
        primera, ultima = filas[0], min(filas[1], destino[1])
        trozo = av.VideoFrame.from_ndarray(pixeles[primera:ultima], format="bgra").reformat(format="yuv420p")
        for plano, (de, a) in enumerate(zip(trozo.planes, self._cuadro.planes)):
            mitad = 1 if plano == 0 else 2  # los planos de color tienen la mitad de filas
            origen = np.frombuffer(de, np.uint8).reshape(-1, de.line_size)
            salida = np.frombuffer(a, np.uint8).reshape(-1, a.line_size)
            n = (ultima - primera) // mitad
            salida[primera // mitad:primera // mitad + n, :a.width] = origen[:n, :a.width]

    def _procesar(self):
        """Se ejecuta en el hilo de captura. Devuelve (datos o None, si se pudo ver la pantalla)."""
        pixeles = self._pantalla.capturar() if self.autorizada else NEGRO
        visible = pixeles is not None
        if not visible:
            pixeles = NEGRO
        ahora = time.monotonic()
        self._cuentas[0] += 1
        filas = self._filas_cambiadas(pixeles)
        if filas:
            self._convertir(pixeles, filas)
            self._anterior = pixeles
            self._cambio = ahora
            poco = filas[1] - filas[0] < pixeles.shape[0] / 5
            self._repasos = max(self._repasos, REPASOS_POCO if poco else REPASOS)
        elif not self._piden_completa():
            if ahora - self._envio < (RITMO_REPASO if self._repasos else LATIDO):
                return None, visible
            self._repasos = max(0, self._repasos - 1)
        completa = self._piden_completa()
        if completa:
            self._atender_completa()
        self._envio = ahora
        self._cuentas[1] += 1
        return self._codificador.codificar(self._sellar(ahora), self._bitrate(), completa), visible

    def _sellar(self, ahora):
        self._cuadro.pts, self._cuadro.time_base = int((ahora - self._inicio) * 90000), BASE
        return self._cuadro

    async def recv(self):
        while True:
            ahora = time.monotonic()
            activa = ahora - max(self._cambio, self._orden) < TIEMPO_ACTIVO
            espera = self._captura + (RITMO_ACTIVO if activa else RITMO_QUIETO) - ahora
            if not activa:
                self._despertar.clear()
                try:
                    await asyncio.wait_for(self._despertar.wait(), max(0, espera))
                except TimeoutError:
                    pass
            elif espera > 0:
                await asyncio.sleep(espera)
            self._captura = time.monotonic()
            datos, visible = await self._pantalla.en_hilo(self._procesar)
            if visible != self._visible:
                self._visible = visible
                self._al_cambiar_captura(visible)
            self._anotar_consumo()
            if datos:
                paquete = av.Packet(datos)
                paquete.pts, paquete.time_base = self._cuadro.pts, BASE
                return paquete

    def _anotar_consumo(self):
        capturas, envios, reloj, procesador = self._cuentas
        pasado = time.monotonic() - reloj
        if pasado < 30:
            return
        gasto = (time.process_time() - procesador) / pasado / (os.cpu_count() or 1)
        log.info("consumo: %.1f %% de CPU, %.1f capturas y %.1f imágenes por segundo, %s", gasto * 100,
                 capturas / pasado, envios / pasado, f"{self._cuadro.width}x{self._cuadro.height}")
        self._cuentas = [0, 0, time.monotonic(), time.process_time()]
