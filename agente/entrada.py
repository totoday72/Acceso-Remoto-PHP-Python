"""Ratón y teclado en Windows, con la función SendInput del sistema."""
import ctypes
import logging
import time
from ctypes import wintypes

import escritorio
import permisos

user32 = ctypes.WinDLL("user32", use_last_error=True)
log = logging.getLogger("entrada")

try:
    # Sin esto, en pantallas con escala (125 %, 150 %…) los clics caerían en otro sitio.
    ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)
except OSError:
    user32.SetProcessDPIAware()


class _Raton(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _Teclado(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _Union(ctypes.Union):
    _fields_ = [("mi", _Raton), ("ki", _Teclado)]


class _Input(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _Union)]


user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_Input), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT

MOVER, RUEDA, RUEDA_H, ESCRITORIO, ABSOLUTO = 0x0001, 0x0800, 0x1000, 0x4000, 0x8000
# botón del navegador: (bandera al pulsar, bandera al soltar, dato)
BOTONES = {0: (0x0002, 0x0004, 0), 1: (0x0020, 0x0040, 0), 2: (0x0008, 0x0010, 0),
           3: (0x0080, 0x0100, 1), 4: (0x0080, 0x0100, 2)}

EXTENDIDA, SOLTAR, UNICODE, SCANCODE = 0x0001, 0x0002, 0x0004, 0x0008


def _tabla_teclas():
    """Nombre de la tecla en el navegador (KeyboardEvent.code) -> código físico. 0xE0xx son extendidas."""
    t = {"Escape": 0x01, "Minus": 0x0C, "Equal": 0x0D, "Backspace": 0x0E, "Tab": 0x0F,
         "BracketLeft": 0x1A, "BracketRight": 0x1B, "Enter": 0x1C, "ControlLeft": 0x1D,
         "Semicolon": 0x27, "Quote": 0x28, "Backquote": 0x29, "ShiftLeft": 0x2A, "Backslash": 0x2B,
         "Comma": 0x33, "Period": 0x34, "Slash": 0x35, "ShiftRight": 0x36, "NumpadMultiply": 0x37,
         "AltLeft": 0x38, "Space": 0x39, "CapsLock": 0x3A, "ScrollLock": 0x46,
         "NumpadSubtract": 0x4A, "NumpadAdd": 0x4E, "NumpadDecimal": 0x53, "IntlBackslash": 0x56,
         "F11": 0x57, "F12": 0x58,
         "NumLock": 0xE045, "NumpadEnter": 0xE01C, "ControlRight": 0xE01D, "NumpadDivide": 0xE035,
         "PrintScreen": 0xE037, "AltRight": 0xE038, "Home": 0xE047, "ArrowUp": 0xE048,
         "PageUp": 0xE049, "ArrowLeft": 0xE04B, "ArrowRight": 0xE04D, "End": 0xE04F,
         "ArrowDown": 0xE050, "PageDown": 0xE051, "Insert": 0xE052, "Delete": 0xE053,
         "MetaLeft": 0xE05B, "MetaRight": 0xE05C, "ContextMenu": 0xE05D}
    for i, n in enumerate("1234567890"):
        t[f"Digit{n}"] = 0x02 + i
    for inicio, letras in ((0x10, "QWERTYUIOP"), (0x1E, "ASDFGHJKL"), (0x2C, "ZXCVBNM")):
        for i, letra in enumerate(letras):
            t[f"Key{letra}"] = inicio + i
    for i in range(10):
        t[f"F{i + 1}"] = 0x3B + i
    for n, codigo in zip("7894561230", (0x47, 0x48, 0x49, 0x4B, 0x4C, 0x4D, 0x4F, 0x50, 0x51, 0x52)):
        t[f"Numpad{n}"] = codigo
    return t


TECLAS = _tabla_teclas()


def _enviar(*eventos):
    escritorio.seguir()
    lote = (_Input * len(eventos))(*eventos)
    if user32.SendInput(len(eventos), lote, ctypes.sizeof(_Input)) != len(eventos):
        log.warning("Windows rechazó la entrada: error %s", ctypes.get_last_error())


def _raton(banderas, dx=0, dy=0, dato=0):
    return _Input(0, _Union(mi=_Raton(dx, dy, dato & 0xFFFFFFFF, banderas, 0, 0)))


def _tecla(codigo, banderas, virtual=0):
    return _Input(1, _Union(ki=_Teclado(virtual, codigo, banderas, 0, 0)))


def _fisica(codigo, soltar):
    """Una tecla por su código físico. Se añade su código virtual (el 3 pide distinguir izquierda y derecha)."""
    banderas = SCANCODE | (EXTENDIDA if codigo > 0xFF else 0) | (SOLTAR if soltar else 0)
    return _tecla(codigo & 0xFF, banderas, user32.MapVirtualKeyW(codigo, 3))


def _boton_quedo(numero, abajo):
    """Comprueba en Windows que el botón esté como se pidió."""
    if user32.GetSystemMetrics(23):  # botones intercambiados para zurdos: no se puede comparar
        return True
    codigo = (1, 4, 2, 5, 6)[numero]
    for _ in range(6):
        if bool(user32.GetAsyncKeyState(codigo) & 0x8000) == abajo:
            return True
        time.sleep(0.005)
    return False


class Entrada:
    """Aplica las órdenes del visor y recuerda qué quedó pulsado para poder soltarlo."""

    def __init__(self):
        self._teclas = set()
        self._botones = set()
        self._destino = None
        self.ignorados = 0  # movimientos seguidos que Windows no aplicó

    def mover(self, x, y):
        """Lleva el puntero al píxel (x, y) del escritorio completo, contando todos los monitores."""
        punto = wintypes.POINT()
        if self._destino and user32.GetCursorPos(ctypes.byref(punto)):
            lejos = abs(punto.x - self._destino[0]) > 3 or abs(punto.y - self._destino[1]) > 3
            self.ignorados = self.ignorados + 1 if lejos else 0
        self._destino = (x, y)
        izq, arriba, ancho, alto = (user32.GetSystemMetrics(n) for n in (76, 77, 78, 79))
        dx = ((x - izq) * 65536 + 32768) // max(1, ancho)
        dy = ((y - arriba) * 65536 + 32768) // max(1, alto)
        _enviar(_raton(MOVER | ABSOLUTO | ESCRITORIO, dx, dy))

    def boton(self, numero, abajo):
        if numero not in BOTONES or (not abajo and numero not in self._botones):
            return
        self._accionar(numero, abajo)
        (self._botones.add if abajo else self._botones.discard)(numero)

    @property
    def arrastrando(self):
        return bool(self._botones)

    @staticmethod
    def _accionar(numero, abajo):
        """Pulsa o suelta el botón y, si Windows no le hizo caso, activa una ventana propia y lo repite."""
        pulsar, soltar, dato = BOTONES[numero]
        orden = _raton(pulsar if abajo else soltar, dato=dato)
        _enviar(orden)
        if _boton_quedo(numero, abajo):
            return
        antes = permisos.describir_clic()
        activada = permisos.ancla.activar()
        _enviar(orden)
        log.warning("Windows ignoró %s el botón %s (%s). Ventana propia: %s. Al repetirlo %s",
                    "pulsar" if abajo else "soltar", numero, antes, "sí" if activada else "no",
                    "funcionó" if _boton_quedo(numero, abajo) else "volvió a ignorarlo")

    def rueda(self, dx, dy):
        if dy:
            _enviar(_raton(RUEDA, dato=dy))
        if dx:
            _enviar(_raton(RUEDA_H, dato=dx))

    def tecla(self, nombre, abajo):
        codigo = TECLAS.get(nombre)
        if codigo is None or (not abajo and nombre not in self._teclas):
            return
        _enviar(_fisica(codigo, soltar=not abajo))
        (self._teclas.add if abajo else self._teclas.discard)(nombre)

    def texto(self, texto):
        """Escribe un texto tal cual, sin depender de la distribución del teclado."""
        for letra in texto.replace("\r\n", "\n"):
            if letra in "\n\t":
                codigo = TECLAS["Enter" if letra == "\n" else "Tab"]
                _enviar(_fisica(codigo, False), _fisica(codigo, True))
                continue
            datos = letra.encode("utf-16-le", "ignore")
            for i in range(0, len(datos), 2):
                unidad = int.from_bytes(datos[i:i + 2], "little")
                _enviar(_tecla(unidad, UNICODE), _tecla(unidad, UNICODE | SOLTAR))

    def pulsadas(self, *nombres):
        """Indica si están pulsadas todas esas teclas, sean las de la izquierda o las de la derecha."""
        return all(self._teclas & {f"{n}Left", f"{n}Right"} for n in nombres)

    def soltar_todo(self):
        for nombre in list(self._teclas):
            self.tecla(nombre, False)
        for numero in list(self._botones):
            self.boton(numero, False)
