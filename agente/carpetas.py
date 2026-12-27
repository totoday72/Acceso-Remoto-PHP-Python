"""Las unidades de Windows y las carpetas personales de quien usa el equipo.

Como servicio, el agente es la cuenta del sistema y tiene sus propias carpetas. Por eso aquí se pregunta siempre por las
de la persona que tiene la sesión abierta.
"""
import contextlib
import ctypes
import os
import re
import shutil
import uuid
from ctypes import wintypes
from pathlib import Path

import escritorio

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32")
ole32 = ctypes.WinDLL("ole32")
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.GetVolumeInformationW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD, ctypes.c_void_p,
                                           ctypes.c_void_p, ctypes.c_void_p, wintypes.LPWSTR, wintypes.DWORD]
advapi32.ImpersonateLoggedOnUser.argtypes = [wintypes.HANDLE]
shell32.SHGetKnownFolderPath.argtypes = [ctypes.c_char_p, wintypes.DWORD, wintypes.HANDLE,
                                         ctypes.POINTER(ctypes.c_void_p)]
ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]

DESCARGAS = "374DE290-123F-4565-9164-39C4925E467B"
PERSONALES = {"Escritorio": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641", "Descargas": DESCARGAS,
              "Documentos": "FDD39AD0-238F-46AF-ADB4-6C85480369C7", "Imágenes": "33E28130-4E1E-4676-835A-98395C3BC3BB"}
TIPOS = {2: "Unidad extraíble", 3: "Disco local", 4: "Unidad de red", 5: "Unidad de CD"}


@contextlib.contextmanager
def permiso_del_usuario():
    """El permiso de quien tiene la sesión abierta. Fuera del servicio es el del propio agente, y se devuelve None."""
    if not escritorio.activo:
        yield None
        return
    sesion, permiso = wintypes.DWORD(), wintypes.HANDLE()
    kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(sesion))
    if not ctypes.WinDLL("wtsapi32", use_last_error=True).WTSQueryUserToken(sesion, ctypes.byref(permiso)):
        raise OSError("nadie ha iniciado sesión en ese equipo")
    try:
        yield permiso
    finally:
        kernel32.CloseHandle(permiso)


@contextlib.contextmanager
def como_usuario():
    """Hace lo de dentro con los permisos del usuario, en este hilo.

    Sin esto, alguien sin permisos podría desviar su carpeta Descargas y hacer que el sistema escribiera en otra parte.
    """
    with permiso_del_usuario() as permiso:
        if permiso and not advapi32.ImpersonateLoggedOnUser(permiso):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            yield
        finally:
            if permiso and not advapi32.RevertToSelf():
                os._exit(1)  # seguir con permisos cambiados sería peor que reiniciar el agente


def personal(identificador):
    ruta = ctypes.c_void_p()
    with permiso_del_usuario() as permiso:
        fallo = shell32.SHGetKnownFolderPath(uuid.UUID(identificador).bytes_le, 0, permiso, ctypes.byref(ruta))
    try:
        if fallo:
            raise OSError(f"Windows no encuentra la carpeta (error {fallo & 0xFFFFFFFF:#x})")
        return Path(ctypes.wstring_at(ruta))
    finally:
        ole32.CoTaskMemFree(ruta)


def inicio():
    """Lo primero que enseña el explorador: las carpetas personales y las unidades."""
    lista = []
    for nombre, identificador in PERSONALES.items():
        with contextlib.suppress(OSError):
            lista.append({"nombre": nombre, "ruta": str(personal(identificador)), "carpeta": True})
    kernel32.SetThreadErrorMode(1, None)  # sin avisos en pantalla por una unidad vacía
    letras = kernel32.GetLogicalDrives()
    for i in range(26):
        if not letras >> i & 1:
            continue
        ruta = f"{chr(65 + i)}:\\"
        tipo = kernel32.GetDriveTypeW(ruta)
        etiqueta = ctypes.create_unicode_buffer(64)
        unidad = {"ruta": ruta, "carpeta": True, "unidad": True}
        if tipo in (2, 3):  # preguntar a una unidad de red apagada puede tardar medio minuto
            kernel32.GetVolumeInformationW(ruta, etiqueta, 64, None, None, None, None, 0)
            with contextlib.suppress(OSError):
                espacio = shutil.disk_usage(ruta)
                unidad.update(libre=espacio.free, total=espacio.total)
        unidad["nombre"] = f"{etiqueta.value or TIPOS.get(tipo, 'Unidad')} ({ruta[:2]})"
        lista.append(unidad)
    return lista


def ruta_larga(ruta):
    """Comprueba que sea una ruta de una unidad y le quita el límite de 260 letras de Windows."""
    if not isinstance(ruta, str) or not re.match(r"[A-Za-z]:\\", ruta) or "\0" in ruta:
        raise ValueError("la ruta no es válida")
    return "\\\\?\\" + os.path.normpath(ruta)
