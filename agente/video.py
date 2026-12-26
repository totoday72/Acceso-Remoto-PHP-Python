"""Convierte la pantalla en vídeo gastando el mínimo de procesador.

Casi todo el gasto está en convertir los colores y codificar cada imagen, así que:
- si la pantalla no cambia, no se convierte ni se codifica nada, y se mira con menos frecuencia;
- si cambia una parte, solo se convierten las filas que cambiaron;
- la pantalla se mira más o menos seguido según cuánto se mueva y si el visor está haciendo algo;
- si el equipo lo permite, la tarjeta gráfica captura y codifica.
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

# Lo que se elige en el portal: (CRF, tope de bits por segundo, ancho máximo). Menos CRF es más nitidez.
CALIDADES = {
    "baja": (32, 2_500_000, 1280),
    "media": (27, 6_000_000, 1920),
    "alta": (22, 12_000_000, 1920),
    "maxima": (17, 25_000_000, 2560),
}
CUADROS = (5, 10, 15, 20, 30)

RITMO_POCO = 1 / 5       # segundos entre capturas si solo cambia una parte pequeña y nadie está usando el visor
RITMO_RATON = 1 / 10     # mientras solo se mueve el puntero, que se dibuja en el visor y no viaja en el vídeo
RITMO_QUIETO = 1 / 3     # cuando lleva un rato sin cambiar nada
TIEMPO_ACTIVO = 1.5      # segundos que se mantiene el ritmo alto tras una orden del visor o un cambio grande
REPASOS = 3              # imágenes extra tras un cambio grande, para que el texto termine de verse nítido
REPASOS_POCO = 1         # lo mismo cuando cambió poco, por ejemplo al escribir
RITMO_REPASO = 1 / 5     # segundos entre esas imágenes extra
LATIDO = 2               # segundos máximos sin enviar nada
BANDA = 40               # filas que se comparan de una vez

PERDIDA_ALTA, PERDIDA_BAJA = 0.06, 0.01  # parte de los paquetes que no llega
MARGEN_MAXIMO = 3        # veces que se puede recortar la calidad si la red no da abasto

BASE = Fraction(1, 90000)
NEGRO = np.zeros((360, 640, 4), np.uint8)


class Codificador:
    """Codifica las imágenes con lo más ligero que funcione en este equipo.

    1. La tarjeta gráfica de Intel (h264_qsv).
    2. x264 en su modo más rápido: en pantallas gasta cerca de la mitad que VP8 y el texto sale más nítido.
    3. VP8, solo para los navegadores que no aceptan H.264.
    """

    descartados = set()  # los que fallaron en este equipo; se recuerda entre conexiones

    def __init__(self, h264):
        self._opciones = ("h264_qsv", "libx264") if h264 else ("libvpx",)
        self._codec = None
        self._nombre = None
        self._ajustes = None
        self._elegir()

    def _elegir(self):
        self._nombre = next(n for n in self._opciones if n not in self.descartados)
        self.formato = "nv12" if self._nombre == "h264_qsv" else "yuv420p"
        self._codec = None

    def _abrir(self, ancho, alto, ajustes):
        crf, tope = ajustes
        codec = av.CodecContext.create(self._nombre, "w")
        codec.width, codec.height, codec.pix_fmt, codec.time_base = ancho, alto, self.formato, BASE
        codec.framerate = 15
        codec.gop_size = 3000
        limite = {"maxrate": str(tope), "bufsize": str(tope // 2)}
        if self._nombre == "h264_qsv":
            codec.max_b_frames = 0
            codec.options = {"preset": "veryfast", "async_depth": "1", "forced_idr": "1", "profile": "baseline",
                             "global_quality": str(crf)}
        elif self._nombre == "libx264":
            codec.thread_count = 2
            codec.options = {"preset": "ultrafast", "tune": "zerolatency", "sc_threshold": "0", "crf": str(crf), **limite}
        else:
            codec.thread_count = 2
            codec.bit_rate, codec.qmin, codec.qmax = tope, 4, 56
            codec.options = {"deadline": "realtime", "cpu-used": "-16", "lag-in-frames": "0", "static-thresh": "100",
                             "crf": str(crf), **limite}
        self._codec, self._ajustes = codec, ajustes

    def codificar(self, cuadro, ajustes, completa):
        """Devuelve los datos de la imagen, o None si hubo que cambiar de codificador y hay que repetirla."""
        codec = self._codec
        nuevo = (codec is None or (codec.width, codec.height) != (cuadro.width, cuadro.height)
                 or self._ajustes != ajustes)
        cuadro.pict_type = av.video.frame.PictureType.I if completa else av.video.frame.PictureType.NONE
        try:
            if nuevo:
                self._abrir(cuadro.width, cuadro.height, ajustes)
            datos = b"".join(self._con_cabeceras(p) for p in self._codec.encode(cuadro))
            if not datos:
                raise RuntimeError("no entrega cada imagen en el momento")
            if nuevo and self._nombre == "h264_qsv":
                self._comprobar(datos, cuadro)
        except Exception as error:
            if self._nombre == self._opciones[-1]:
                raise
            log.warning("%s no sirve en este equipo: %s", self._nombre, error)
            self.descartados.add(self._nombre)
            self._elegir()
            return None
        if nuevo:
            log.info("codificador: %s", self._nombre)
        return datos

    def _con_cabeceras(self, paquete):
        """Cada imagen completa debe llevar los datos que el navegador necesita para empezar a leer el vídeo."""
        datos = bytes(paquete)
        if self._nombre == "h264_qsv" and paquete.is_keyframe:
            tipos = {datos[i + 3] & 31 for i in _inicios(datos)}
            if 7 not in tipos and self._codec.extradata:
                return self._codec.extradata + datos
        return datos

    @staticmethod
    def _comprobar(datos, cuadro):
        """Lee la primera imagen como haría el navegador y mira que se parezca a la original."""
        lector = av.CodecContext.create("h264", "r")
        vistos = lector.decode(av.Packet(datos)) + lector.decode(None)
        if not vistos or (vistos[0].width, vistos[0].height) != (cuadro.width, cuadro.height):
            raise RuntimeError("el vídeo no se puede leer")
        diferencia = np.abs(_brillo(vistos[0]).astype(np.int16) - _brillo(cuadro)).mean()
        if diferencia > 20:
            raise RuntimeError(f"la imagen sale mal (diferencia {diferencia:.0f})")


def _inicios(datos):
    """Posiciones de cada bloque H.264 (marcados con 00 00 01) al principio de los datos."""
    i = datos.find(b"\0\0\1", 0, 400)
    while i >= 0:
        yield i
        i = datos.find(b"\0\0\1", i + 3, 400)


def _brillo(cuadro):
    plano = cuadro.planes[0]
    return np.frombuffer(plano, np.uint8).reshape(-1, plano.line_size)[:cuadro.height:4, :cuadro.width:4]


class Pista(VideoStreamTrack):
    """Vídeo en negro hasta que se autoriza; después, la pantalla. Entrega las imágenes ya codificadas."""

    def __init__(self, pantalla, al_cambiar_captura, h264):
        super().__init__()
        self.autorizada = False
        self.emisor = None  # el RTCRtpSender que lee esta pista
        self._pantalla = pantalla
        self._al_cambiar_captura = al_cambiar_captura
        self._codificador = Codificador(h264)
        self._calidad = "alta"
        self._fps = 15
        self._reiniciar = False
        self._recorte = 0  # veces que se ha recortado la calidad por culpa de la red
        self._buena_desde = time.monotonic()
        self._red_revisada = 0.0
        self._despertar = asyncio.Event()
        self._inicio = self._cambio = self._cambio_grande = self._orden = time.monotonic()
        self._captura = self._envio = self._raton = 0.0
        self._repasos = 0
        self._anterior = None
        self._cuadro = None
        self._visible = True
        self._cuentas = [0, 0, time.monotonic(), time.process_time()]

    def despertar(self, solo_raton=False):
        """Avisa de que el visor hizo algo: la pantalla puede cambiar en cualquier momento."""
        ahora = time.monotonic()
        if solo_raton:
            self._raton = ahora
            if ahora - self._captura < RITMO_RATON:
                return
        else:
            self._orden = ahora
        self._despertar.set()

    def ajustar(self, fps, calidad):
        """Aplica lo elegido en el portal."""
        if fps not in CUADROS or calidad not in CALIDADES:
            raise ValueError(f"ajustes de vídeo desconocidos: {fps}, {calidad}")
        self._fps, self._calidad = fps, calidad
        self._recorte = 0
        self._reiniciar = True  # se vuelve a enviar la pantalla entera con la calidad nueva
        self.despertar()

    # aiortc no ofrece este dato a las pistas que ya vienen codificadas. La versión está fijada en
    # requirements.txt; al actualizarla hay que comprobar que este nombre siga existiendo.
    def _piden_completa(self):
        return getattr(self.emisor, "_RTCRtpSender__force_keyframe", False)

    def _atender_completa(self):
        self.emisor._RTCRtpSender__force_keyframe = False

    def _ajustes(self):
        crf, tope, _ = CALIDADES[self._calidad]
        return crf + 3 * self._recorte, tope >> self._recorte

    async def _revisar_red(self):
        """Recorta la calidad si se pierden muchos paquetes, y la recupera poco a poco."""
        ahora = time.monotonic()
        if ahora - self._red_revisada < 3 or not self.emisor:
            return
        self._red_revisada = ahora
        perdida = max((s.fractionLost for s in (await self.emisor.getStats()).values()
                       if s.type == "remote-inbound-rtp"), default=0)
        if perdida > PERDIDA_ALTA and self._recorte < MARGEN_MAXIMO:
            self._recorte += 1
            log.info("se pierde el %.0f %% de los paquetes: se recorta la calidad (%s)", perdida * 100, self._recorte)
        elif self._recorte and perdida < PERDIDA_BAJA and ahora - self._buena_desde > 30:
            self._recorte -= 1
            log.info("la red mejoró: se recupera calidad (%s)", self._recorte)
        else:
            if perdida >= PERDIDA_BAJA:
                self._buena_desde = ahora
            return
        self._buena_desde = ahora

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
        escala = min(1, CALIDADES[self._calidad][2] / ancho)
        destino = int(ancho * escala) // 2 * 2, int(alto * escala) // 2 * 2
        formato = self._codificador.formato
        completo = (self._cuadro is None or self._cuadro.format.name != formato
                    or (self._cuadro.width, self._cuadro.height) != destino)
        if completo or escala < 1 or ancho % 2 or filas == (0, alto):
            self._cuadro = av.VideoFrame.from_ndarray(pixeles, format="bgra").reformat(
                width=destino[0], height=destino[1], format=formato)
            return
        primera, ultima = filas[0], min(filas[1], destino[1])
        trozo = av.VideoFrame.from_ndarray(pixeles[primera:ultima], format="bgra").reformat(format=formato)
        for plano, (de, a) in enumerate(zip(trozo.planes, self._cuadro.planes)):
            mitad = 1 if plano == 0 else 2  # los planos de color tienen la mitad de filas
            origen = np.frombuffer(de, np.uint8).reshape(-1, de.line_size)
            salida = np.frombuffer(a, np.uint8).reshape(-1, a.line_size)
            n = (ultima - primera) // mitad
            largo = min(de.line_size, a.line_size)
            salida[primera // mitad:primera // mitad + n, :largo] = origen[:n, :largo]

    def _procesar(self):
        """Se ejecuta en el hilo de captura. Devuelve (datos o None, si se pudo ver la pantalla)."""
        pixeles = self._pantalla.capturar() if self.autorizada else NEGRO
        visible = pixeles is not None
        if not visible:
            pixeles = NEGRO
        ahora = time.monotonic()
        if self._reiniciar:
            self._reiniciar, self._anterior, self._cuadro = False, None, None
        self._cuentas[0] += 1
        filas = self._filas_cambiadas(pixeles)
        if filas:
            self._convertir(pixeles, filas)
            self._anterior = pixeles
            self._cambio = ahora
            poco = filas[1] - filas[0] < pixeles.shape[0] / 5
            if not poco:
                self._cambio_grande = ahora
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
        datos = self._codificador.codificar(self._sellar(ahora), self._ajustes(), completa)
        if datos is None:  # cambió de codificador, que puede pedir otro formato de color
            self._convertir(pixeles, (0, pixeles.shape[0]))
            datos = self._codificador.codificar(self._sellar(ahora), self._ajustes(), True)
        return datos, visible

    def _sellar(self, ahora):
        self._cuadro.pts, self._cuadro.time_base = int((ahora - self._inicio) * 90000), BASE
        return self._cuadro

    async def recv(self):
        while True:
            ahora = time.monotonic()
            activa = ahora - max(self._cambio_grande, self._orden) < TIEMPO_ACTIVO
            if ahora - self._raton < TIEMPO_ACTIVO:
                ritmo = RITMO_RATON
            else:
                ritmo = RITMO_POCO if ahora - self._cambio < TIEMPO_ACTIVO else RITMO_QUIETO
            espera = self._captura + (1 / self._fps if activa else max(ritmo, 1 / self._fps)) - ahora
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
            await self._revisar_red()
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
        log.info("consumo: %.1f %% de CPU, %.1f capturas y %.1f imágenes por segundo, calidad %s%s", gasto * 100,
                 capturas / pasado, envios / pasado, self._calidad, f" recortada {self._recorte}" if self._recorte else "")
        self._cuentas = [0, 0, time.monotonic(), time.process_time()]
