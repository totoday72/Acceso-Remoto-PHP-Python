"""Captura lo que suena en este equipo, con el modo "loopback" de WASAPI."""
import asyncio
import ctypes
import logging
import threading
import time
import uuid
from collections import deque
from ctypes import wintypes
from fractions import Fraction

import numpy as np
from aiortc import MediaStreamTrack
from av import AudioFrame

log = logging.getLogger("sonido")

RITMO = 48000
MUESTRAS = 960  # 20 ms, lo que lleva cada paquete
COLA_MAXIMA = 10  # paquetes en espera; si se acumulan más, se tiran los viejos para no ir con retraso

ole32 = ctypes.WinDLL("ole32")
ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]


def _guid(texto):
    return (ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID(texto).bytes_le)


CLSID_ENUMERADOR = _guid("BCDE0395-E52F-467C-8E3D-C4579291692E")
IID_ENUMERADOR = _guid("A95664D2-9614-4F35-A746-DE8DB63617E6")
IID_CLIENTE = _guid("1CB9AD4C-DBFA-4C32-B178-C2F568A703B2")
IID_CAPTURA = _guid("C8ADBD64-E71E-48A0-A4DE-185C395CD317")


class Formato(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("wFormatTag", wintypes.WORD), ("nChannels", wintypes.WORD), ("nSamplesPerSec", wintypes.DWORD),
                ("nAvgBytesPerSec", wintypes.DWORD), ("nBlockAlign", wintypes.WORD),
                ("wBitsPerSample", wintypes.WORD), ("cbSize", wintypes.WORD)]


class Objeto:
    """Un objeto COM: llama a sus métodos por la posición que ocupan en la interfaz."""

    def __init__(self, puntero):
        self.puntero = puntero

    def llamar(self, posicion, *argumentos):
        tabla = ctypes.cast(self.puntero, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        tipos = [type(a) if isinstance(a, ctypes._SimpleCData) else ctypes.c_void_p for a in argumentos]
        funcion = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *tipos)(tabla[posicion])
        resultado = funcion(self.puntero, *argumentos)
        if resultado < 0:
            raise OSError(f"WASAPI devolvió 0x{resultado & 0xFFFFFFFF:08X}")
        return resultado

    def obtener(self, posicion, *argumentos):
        """Llama a un método que devuelve otro objeto en su último argumento."""
        salida = ctypes.c_void_p()
        self.llamar(posicion, *argumentos, ctypes.addressof(salida))
        return Objeto(salida)

    def soltar(self):
        if self.puntero:
            self.llamar(2)
            self.puntero = None


class Grabadora:
    """Abre la salida de sonido predeterminada y lee lo que suena, en 48 kHz estéreo de 16 bits."""

    DIRECCION = 0  # eRender: un dispositivo de salida
    # LOOPBACK | AUTOCONVERTPCM | SRC_DEFAULT_QUALITY: escuchar la salida y que Windows convierta el formato.
    BANDERAS = 0x00020000 | 0x80000000 | 0x08000000

    def __init__(self):
        self._objetos = []
        self._cliente = None
        try:
            enumerador = ctypes.c_void_p()
            r = ole32.CoCreateInstance(CLSID_ENUMERADOR, None, 23, IID_ENUMERADOR, ctypes.byref(enumerador))
            if r < 0:
                raise OSError(f"no hay sistema de sonido (0x{r & 0xFFFFFFFF:08X})")
            self._enumerador = self._guardar(Objeto(enumerador))
            salida = self._guardar(self._enumerador.obtener(4, ctypes.c_int(self.DIRECCION), ctypes.c_int(0)))
            self.nombre = self._identificador(salida)
            cliente = self._guardar(salida.obtener(3, ctypes.addressof(IID_CLIENTE), ctypes.c_uint(23), None))
            formato = Formato(1, 2, RITMO, RITMO * 4, 4, 16, 0)
            cliente.llamar(3, ctypes.c_int(0), ctypes.c_uint(self.BANDERAS),
                           ctypes.c_longlong(2_000_000), ctypes.c_longlong(0), ctypes.addressof(formato), None)
            self._captura = self._guardar(cliente.obtener(14, ctypes.addressof(IID_CAPTURA)))
            cliente.llamar(10)
            self._cliente = cliente
        except BaseException:
            self.cerrar()
            raise

    def _guardar(self, objeto):
        self._objetos.append(objeto)
        return objeto

    @staticmethod
    def _identificador(dispositivo):
        texto = ctypes.c_void_p()
        dispositivo.llamar(5, ctypes.addressof(texto))
        nombre = ctypes.wstring_at(texto.value)
        ole32.CoTaskMemFree(texto)
        return nombre

    def cambio_de_salida(self):
        actual = self._enumerador.obtener(4, ctypes.c_int(self.DIRECCION), ctypes.c_int(0))
        try:
            return self._identificador(actual) != self.nombre
        finally:
            actual.soltar()

    def leer(self):
        """Devuelve todo lo que haya sonado desde la última vez, o b"" si no sonó nada."""
        partes = []
        while True:
            pendiente = ctypes.c_uint()
            self._captura.llamar(5, ctypes.addressof(pendiente))
            if not pendiente.value:
                return b"".join(partes)
            datos, cuantas, banderas = ctypes.c_void_p(), ctypes.c_uint(), ctypes.c_uint()
            self._captura.llamar(3, ctypes.addressof(datos), ctypes.addressof(cuantas), ctypes.addressof(banderas),
                                 None, None)
            silencio = banderas.value & 2
            partes.append(bytes(cuantas.value * 4) if silencio else ctypes.string_at(datos.value, cuantas.value * 4))
            self._captura.llamar(4, cuantas)

    def cerrar(self):
        if self._cliente:
            self._cliente.llamar(11)
            self._cliente = None
        for objeto in reversed(self._objetos):
            objeto.soltar()
        self._objetos = []


class PistaSonido(MediaStreamTrack):
    """Solo entrega datos mientras suena algo, así el silencio no gasta nada."""

    kind = "audio"

    def __init__(self):
        super().__init__()
        self.contentHint = "music"
        self._bucle = asyncio.get_running_loop()
        self._cola = deque(maxlen=COLA_MAXIMA)
        self._hay = asyncio.Event()
        self._activa = threading.Event()
        self._fin = False
        self._hilo = None

    def activar(self, activa):
        if activa and not self._activa.is_set():
            self._activa.set()
            self._hilo = threading.Thread(target=self._grabar, args=(self._hilo,), name="sonido", daemon=True)
            self._hilo.start()
        elif not activa:
            self._activa.clear()

    def stop(self):
        self._fin = True
        self._activa.clear()
        super().stop()

    def _grabar(self, anterior):
        if anterior:
            anterior.join()
        ole32.CoInitializeEx(None, 0)
        grabadora, resto, revisado, avisado = None, b"", 0.0, None
        ultimo_sonido, muestras, base = -10.0, 0, time.monotonic()
        while self._activa.is_set() and not self._fin:
            try:
                if grabadora is None:
                    grabadora, resto = Grabadora(), b""
                    log.info("escuchando la salida de sonido predeterminada")
                    avisado = None
                ahora = time.monotonic()
                if ahora - revisado > 2:
                    revisado = ahora
                    if grabadora.cambio_de_salida():
                        raise OSError("cambió la salida de sonido")
                resto += grabadora.leer()
            except OSError as error:
                if str(error) != avisado:
                    avisado = str(error)
                    log.info("sin sonido por ahora: %s", error)
                if grabadora:
                    try:
                        grabadora.cerrar()
                    except OSError:
                        pass
                    grabadora = None
                time.sleep(1)
                continue
            while len(resto) >= MUESTRAS * 4:
                trozo, resto = resto[:MUESTRAS * 4], resto[MUESTRAS * 4:]
                if np.frombuffer(trozo, np.int16).any():
                    ultimo_sonido = ahora
                if ahora - ultimo_sonido < 0.5:
                    # La marca de tiempo sigue al reloj tras un silencio y es continua mientras suena.
                    muestras = max(muestras + MUESTRAS, int((ahora - base) * RITMO) - RITMO // 5)
                    self._bucle.call_soon_threadsafe(self._poner, trozo, muestras)
            time.sleep(0.02 if ahora - ultimo_sonido < 0.5 else 0.08)  # en silencio basta con asomarse de vez en cuando
        if grabadora:
            grabadora.cerrar()
        ole32.CoUninitialize()

    def _poner(self, trozo, marca):
        self._cola.append((trozo, marca))
        self._hay.set()

    async def recv(self):
        while not self._cola:
            self._hay.clear()
            await self._hay.wait()
        trozo, marca = self._cola.popleft()
        cuadro = AudioFrame.from_ndarray(np.frombuffer(trozo, np.int16).reshape(1, -1), format="s16", layout="stereo")
        cuadro.sample_rate, cuadro.pts, cuadro.time_base = RITMO, marca, Fraction(1, RITMO)
        return cuadro
