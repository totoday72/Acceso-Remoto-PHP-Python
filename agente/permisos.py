"""Detecta las ventanas que Windows no deja controlar a este agente.

Windows descarta sin avisar los clics y las teclas simulados cuando la ventana que los recibiría tiene más
permisos que el programa que los envía (UIPI). Pasa con el Administrador de tareas, el Editor del Registro,
muchos instaladores y todo lo que se abra «como administrador». Basta con que esa ventana sea la activa,
aunque el clic vaya a otra: por ejemplo, si Windows la activa al cerrarse la que estaba delante.
"""
import ctypes
import threading
from ctypes import wintypes

import escritorio

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

user32.GetForegroundWindow.restype = user32.WindowFromPoint.restype = user32.GetAncestor.restype = wintypes.HWND
user32.GetShellWindow.restype = user32.CreateWindowExW.restype = wintypes.HWND
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.CreateWindowExW.argtypes = [
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                ctypes.POINTER(wintypes.DWORD)]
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

advapi32.GetSidSubAuthorityCount.argtypes = advapi32.GetSidSubAuthority.argtypes = [ctypes.c_void_p]
advapi32.GetSidSubAuthority.argtypes = [ctypes.c_void_p, wintypes.DWORD]
advapi32.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
advapi32.GetSidSubAuthority.restype = ctypes.POINTER(wintypes.DWORD)

ACCESO_DENEGADO = 5
TIPO_ELEVACION, NIVEL = 18, 25  # TokenElevationType y TokenIntegrityLevel


def _dato_token(proceso, clase):
    """Lee el tipo de elevación o el nivel de un proceso. Lanza PermissionError si Windows no deja mirarlo."""
    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(proceso, 0x0008, ctypes.byref(token)):
        if ctypes.get_last_error() == ACCESO_DENEGADO:
            raise PermissionError
        return 0
    try:
        tamano = wintypes.DWORD()
        if clase == NIVEL:
            datos = (ctypes.c_void_p * 32)()
            if not advapi32.GetTokenInformation(token, clase, datos, ctypes.sizeof(datos), ctypes.byref(tamano)):
                return 0
            sid = datos[0]  # el nivel es el último número del SID
            return advapi32.GetSidSubAuthority(sid, advapi32.GetSidSubAuthorityCount(sid)[0] - 1)[0]
        valor = wintypes.DWORD()
        advapi32.GetTokenInformation(token, clase, ctypes.byref(valor), 4, ctypes.byref(tamano))
        return valor.value
    finally:
        kernel32.CloseHandle(token)


# 0x2000 es un programa normal, 0x3000 uno de administrador y 0x4000 uno del sistema.
MI_NIVEL = _dato_token(kernel32.GetCurrentProcess(), NIVEL)
# Cuenta de administrador que está usando sus permisos recortados, lo normal en un equipo personal.
LIMITADO = _dato_token(kernel32.GetCurrentProcess(), TIPO_ELEVACION) == 3


def _es_protegida(ventana):
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(ventana, ctypes.byref(pid))
    proceso = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not proceso:
        return ctypes.get_last_error() == ACCESO_DENEGADO
    try:
        return _dato_token(proceso, NIVEL) > MI_NIVEL
    except PermissionError:
        return True
    finally:
        kernel32.CloseHandle(proceso)


def ventana_protegida():
    """Título de la ventana que bloquea el control (la activa o la que está bajo el puntero), o None."""
    punto = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(punto))
    for ventana in (user32.GetForegroundWindow(), user32.WindowFromPoint(punto)):
        ventana = ventana and user32.GetAncestor(ventana, 2)  # la ventana principal
        if ventana and _es_protegida(ventana):
            titulo = ctypes.create_unicode_buffer(200)
            user32.GetWindowTextW(ventana, titulo, 200)
            return titulo.value or "una ventana"
    return None


class _EstadoHilo(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD)] + [
        (n, wintypes.HWND) for n in ("activa", "foco", "captura", "menu", "mueve", "cursor")] + [
        ("rect", wintypes.RECT)]


def describir_clic():
    """Lo que hace falta para saber dónde se pierde un clic: puntero, ventanas y quién retiene el ratón."""
    punto, hilo = wintypes.POINT(), _EstadoHilo(cbSize=ctypes.sizeof(_EstadoHilo))
    user32.GetCursorPos(ctypes.byref(punto))
    user32.GetGUIThreadInfo(0, ctypes.byref(hilo))
    debajo = user32.WindowFromPoint(punto)
    debajo = debajo and user32.GetAncestor(debajo, 2)
    botones = [n for n in (1, 2, 4) if user32.GetAsyncKeyState(n) & 0x8000]
    captura = _describir(hilo.captura) if hilo.captura else "nadie"
    return (f"puntero {punto.x},{punto.y}; activa {_describir(user32.GetForegroundWindow())}; "
            f"debajo {_describir(debajo)}; retiene el ratón {captura}; modo {hilo.flags}; botones {botones}")


def _describir(ventana):
    if not ventana:
        return "ninguna"
    clase = ctypes.create_unicode_buffer(200)
    user32.GetClassNameW(ventana, clase, 200)
    pid, ruta, largo = wintypes.DWORD(), ctypes.create_unicode_buffer(500), wintypes.DWORD(500)
    user32.GetWindowThreadProcessId(ventana, ctypes.byref(pid))
    proceso = kernel32.OpenProcess(0x1000, False, pid.value)
    if proceso:
        kernel32.QueryFullProcessImageNameW(proceso, 0, ruta, ctypes.byref(largo))
        kernel32.CloseHandle(proceso)
    return (f"[{clase.value}, {ruta.value.rpartition(chr(92))[2] or pid.value}, "
            f"{'protegida' if _es_protegida(ventana) else 'normal'}]")


def foco_perdido():
    """True si no hay ventana activa o si la que hay impide que lleguen los clics."""
    ventana = user32.GetForegroundWindow()
    return not ventana or _es_protegida(ventana)


def recuperar_foco(x, y):
    """Activa la ventana que está en ese punto, para que Windows vuelva a aceptar los clics."""
    ventana = user32.WindowFromPoint(wintypes.POINT(x, y))
    ventana = (ventana and user32.GetAncestor(ventana, 2)) or user32.GetShellWindow()
    if not ventana or _es_protegida(ventana):
        return False
    user32.SetForegroundWindow(ventana)
    if user32.GetForegroundWindow() != ventana and ancla.activar():
        user32.SetForegroundWindow(ventana)
    return not foco_perdido()


class Ancla:
    """Ventana propia, diminuta y fuera de la pantalla, que se puede activar cuando nada más acepta los clics.

    Windows suele negarse a que un programa de fondo cambie la ventana activa, pero sí activa una ventana suya al
    restaurarla. Tiene un hilo aparte porque el que crea una ventana queda atado a ella.
    """

    ACTIVAR = 0x8001  # mensaje propio

    def __init__(self):
        self._hilo = None
        self._lista = threading.Event()
        self._hecho = threading.Event()
        self._ventana = None

    def _trabajar(self):
        escritorio.seguir()
        self._ventana = user32.CreateWindowExW(0x80, "STATIC", None, 0x80000000, -100, -100, 1, 1,
                                               None, None, None, None)
        mensaje = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(mensaje), None, 0, 0, 0)  # crea la cola de mensajes del hilo
        self._lista.set()
        while user32.GetMessageW(ctypes.byref(mensaje), None, 0, 0) > 0:
            if mensaje.message == self.ACTIVAR:
                user32.ShowWindow(self._ventana, 6)  # minimizar
                user32.ShowWindow(self._ventana, 9)  # restaurar
                user32.SetForegroundWindow(self._ventana)
                self._hecho.set()
            else:
                user32.DispatchMessageW(ctypes.byref(mensaje))

    def activar(self):
        """Pone esta ventana como activa. Devuelve True si Windows lo aceptó."""
        if self._hilo is None:
            self._hilo = threading.Thread(target=self._trabajar, daemon=True)
            self._hilo.start()
        if not self._lista.wait(1):
            return False
        self._hecho.clear()
        user32.PostThreadMessageW(self._hilo.native_id, self.ACTIVAR, 0, 0)
        return self._hecho.wait(1) and user32.GetForegroundWindow() == self._ventana


ancla = Ancla()
