"""Detecta las ventanas que Windows no deja controlar a este agente.

Windows descarta sin avisar los clics y las teclas simulados cuando la ventana que los recibiría tiene más
permisos que el programa que los envía (UIPI). Pasa con el Administrador de tareas, el Editor del Registro,
muchos instaladores y todo lo que se abra «como administrador».
"""
import ctypes
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

user32.GetForegroundWindow.restype = user32.WindowFromPoint.restype = user32.GetAncestor.restype = wintypes.HWND
user32.WindowFromPoint.argtypes = [wintypes.POINT]
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
kernel32.GetCurrentProcess.restype = kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
advapi32.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                         ctypes.POINTER(wintypes.DWORD)]

ACCESO_DENEGADO = 5
TIPO_ELEVACION, ELEVACION = 18, 20  # TokenElevationType y TokenElevation


def _dato_token(proceso, clase):
    """Lee un número del token de un proceso. Lanza PermissionError si Windows no deja mirarlo."""
    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(proceso, 0x0008, ctypes.byref(token)):
        if ctypes.get_last_error() == ACCESO_DENEGADO:
            raise PermissionError
        return 0
    try:
        valor, tamano = wintypes.DWORD(), wintypes.DWORD()
        advapi32.GetTokenInformation(token, clase, ctypes.byref(valor), 4, ctypes.byref(tamano))
        return valor.value
    finally:
        kernel32.CloseHandle(token)


ELEVADO = bool(_dato_token(kernel32.GetCurrentProcess(), ELEVACION))
# Cuenta de administrador que está usando sus permisos recortados, lo normal en un equipo personal.
LIMITADO = _dato_token(kernel32.GetCurrentProcess(), TIPO_ELEVACION) == 3


def _es_protegida(ventana):
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(ventana, ctypes.byref(pid))
    proceso = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not proceso:
        return ctypes.get_last_error() == ACCESO_DENEGADO
    try:
        return bool(_dato_token(proceso, ELEVACION))
    except PermissionError:
        return True
    finally:
        kernel32.CloseHandle(proceso)


def ventana_protegida():
    """Título de la ventana que bloquea el control (la activa o la que está bajo el puntero), o None."""
    if ELEVADO:
        return None
    punto = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(punto))
    for ventana in (user32.GetForegroundWindow(), user32.WindowFromPoint(punto)):
        ventana = ventana and user32.GetAncestor(ventana, 2)  # la ventana principal
        if ventana and _es_protegida(ventana):
            titulo = ctypes.create_unicode_buffer(200)
            user32.GetWindowTextW(ventana, titulo, 200)
            return titulo.value or "una ventana"
    return None
