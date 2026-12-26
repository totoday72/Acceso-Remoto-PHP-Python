"""Sigue al escritorio visible de Windows: el normal, el de inicio de sesión o el de los avisos de permisos.

Cada hilo de un programa trabaja sobre un solo escritorio. Para ver y manejar la pantalla de inicio de sesión,
el hilo tiene que cambiarse al escritorio que se esté mostrando. Windows solo lo permite a los procesos del
sistema, así que esto se usa únicamente cuando el agente corre como servicio.
"""
import ctypes
import logging
import threading
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
user32.OpenInputDesktop.restype = wintypes.HANDLE
user32.SetThreadDesktop.argtypes = user32.CloseDesktop.argtypes = [wintypes.HANDLE]
user32.GetUserObjectInformationW.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                             ctypes.POINTER(wintypes.DWORD)]

log = logging.getLogger("escritorio")

ACCESO_TOTAL = 0x10000000  # GENERIC_ALL
activo = False             # lo enciende agente.py al arrancar como servicio
_hilo = threading.local()


def _nombre(escritorio):
    texto, tamano = ctypes.create_unicode_buffer(256), wintypes.DWORD()
    user32.GetUserObjectInformationW(escritorio, 2, texto, ctypes.sizeof(texto), ctypes.byref(tamano))
    return texto.value


def seguir():
    """Pasa este hilo al escritorio visible. Devuelve True si hubo que cambiar."""
    if not activo:
        return False
    escritorio = user32.OpenInputDesktop(0, False, ACCESO_TOTAL)
    if not escritorio:
        return False
    nombre = _nombre(escritorio)
    if not nombre or nombre == getattr(_hilo, "nombre", None):
        user32.CloseDesktop(escritorio)
        return False
    if not user32.SetThreadDesktop(escritorio):
        if getattr(_hilo, "fallo", None) != nombre:
            _hilo.fallo = nombre
            log.error("no se pudo pasar al escritorio %s: error %s", nombre, ctypes.get_last_error())
        user32.CloseDesktop(escritorio)
        return False
    log.info("escritorio visible: %s", nombre)
    anterior = getattr(_hilo, "escritorio", None)
    _hilo.nombre, _hilo.escritorio, _hilo.fallo = nombre, escritorio, None
    if anterior:
        user32.CloseDesktop(anterior)
    return True
