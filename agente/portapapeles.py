"""Lee y escribe el portapapeles de Windows: texto, imágenes y archivos."""
import ctypes
import io
import logging
import os
import queue
import struct
import threading
import time
from concurrent.futures import Future
from ctypes import wintypes

import escritorio

log = logging.getLogger("portapapeles")

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
PUNTERO = ctypes.c_void_p
user32.CreateWindowExW.restype = user32.GetClipboardOwner.restype = wintypes.HWND
user32.CreateWindowExW.argtypes = [
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
user32.OpenClipboard.argtypes = user32.AddClipboardFormatListener.argtypes = [wintypes.HWND]
user32.GetClipboardData.argtypes, user32.GetClipboardData.restype = [wintypes.UINT], PUNTERO
user32.SetClipboardData.argtypes, user32.SetClipboardData.restype = [wintypes.UINT, PUNTERO], PUNTERO
user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
kernel32.GlobalAlloc.argtypes, kernel32.GlobalAlloc.restype = [wintypes.UINT, ctypes.c_size_t], PUNTERO
kernel32.GlobalLock.argtypes, kernel32.GlobalLock.restype = [PUNTERO], PUNTERO
kernel32.GlobalUnlock.argtypes = kernel32.GlobalFree.argtypes = [PUNTERO]
kernel32.GlobalSize.argtypes, kernel32.GlobalSize.restype = [PUNTERO], ctypes.c_size_t
shell32.DragQueryFileW.argtypes = [PUNTERO, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]

CF_DIB, CF_UNICODETEXT, CF_HDROP = 8, 13, 15
CF_PNG = user32.RegisterClipboardFormatW("PNG")
CF_EFECTO = user32.RegisterClipboardFormatW("Preferred DropEffect")
WM_CAMBIO, WM_ENCARGO = 0x031D, 0x8001


class Portapapeles:
    """Usa un hilo propio con una ventana oculta, porque Windows exige una ventana dueña que atienda mensajes."""

    def __init__(self):
        self.al_copiar = None  # función que recibe (clase, contenido) cuando alguien copia algo en este equipo
        self._encargos = queue.Queue()
        self._lista = threading.Event()
        self._ventana = None
        self._hilo = threading.Thread(target=self._trabajar, name="portapapeles", daemon=True)
        self._hilo.start()

    def _trabajar(self):
        escritorio.seguir()
        self._ventana = user32.CreateWindowExW(0, "STATIC", None, 0, 0, 0, 0, 0, wintypes.HWND(-3), None, None, None)
        user32.AddClipboardFormatListener(self._ventana)
        mensaje = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(mensaje), None, 0, 0, 0)
        self._lista.set()
        while user32.GetMessageW(ctypes.byref(mensaje), None, 0, 0) > 0:
            if mensaje.message == WM_CAMBIO:
                self._cambio()
            elif mensaje.message == WM_ENCARGO:
                self._atender_encargo()
            else:
                user32.DispatchMessageW(ctypes.byref(mensaje))

    def _atender_encargo(self):
        funcion, resultado = self._encargos.get()
        try:
            resultado.set_result(funcion())
        except Exception as error:
            resultado.set_exception(error)

    def _cambio(self):
        avisar = self.al_copiar
        if not avisar or user32.GetClipboardOwner() == self._ventana:
            return  # nadie conectado, o lo pusimos nosotros
        try:
            contenido = self._leer()
        except Exception as error:
            log.warning("no se pudo leer lo copiado: %s", error)
            return
        if contenido:
            avisar(*contenido)

    def escribir(self, clase, contenido):
        """Pone en el portapapeles un texto, una imagen PNG o una lista de rutas. Espera a que termine."""
        self._lista.wait(5)
        datos = {"texto": _de_texto, "imagen": _de_imagen, "archivos": _de_archivos}[clase](contenido)
        resultado = Future()
        self._encargos.put((lambda: self._poner(datos), resultado))
        user32.PostThreadMessageW(self._hilo.native_id, WM_ENCARGO, 0, 0)
        resultado.result(10)

    def _abrir(self):
        for _ in range(20):  # otro programa puede tenerlo abierto un instante
            if user32.OpenClipboard(self._ventana):
                return
            time.sleep(0.03)
        raise OSError("otro programa tiene ocupado el portapapeles")

    def _poner(self, datos):
        self._abrir()
        try:
            user32.EmptyClipboard()
            for formato, contenido in datos.items():
                memoria = kernel32.GlobalAlloc(0x0002, len(contenido))
                if not memoria:
                    raise MemoryError("no hay memoria para el portapapeles")
                ctypes.memmove(kernel32.GlobalLock(memoria), contenido, len(contenido))
                kernel32.GlobalUnlock(memoria)
                if not user32.SetClipboardData(formato, memoria):
                    kernel32.GlobalFree(memoria)
                    raise ctypes.WinError(ctypes.get_last_error())
        finally:
            user32.CloseClipboard()

    def _leer(self):
        self._abrir()
        try:
            if user32.IsClipboardFormatAvailable(CF_HDROP):
                rutas = _rutas(user32.GetClipboardData(CF_HDROP))
                return ("archivos", rutas) if rutas else None
            if user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
                texto = _bytes(CF_UNICODETEXT).decode("utf-16-le", "replace").split("\0", 1)[0]
                return ("texto", texto) if texto else None
            if user32.IsClipboardFormatAvailable(CF_PNG):
                return "imagen", _bytes(CF_PNG)
            dib = _bytes(CF_DIB) if user32.IsClipboardFormatAvailable(CF_DIB) else None
        finally:
            user32.CloseClipboard()
        return ("imagen", _dib_a_png(dib)) if dib else None


def _bytes(formato):
    memoria = user32.GetClipboardData(formato)
    if not memoria:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(kernel32.GlobalLock(memoria), kernel32.GlobalSize(memoria))
    finally:
        kernel32.GlobalUnlock(memoria)


def _rutas(memoria):
    rutas = []
    for i in range(shell32.DragQueryFileW(memoria, 0xFFFFFFFF, None, 0)):
        texto = ctypes.create_unicode_buffer(shell32.DragQueryFileW(memoria, i, None, 0) + 1)
        shell32.DragQueryFileW(memoria, i, texto, len(texto))
        rutas.append(texto.value)
    return rutas


def _dib_a_png(dib):
    from PIL import BmpImagePlugin
    salida = io.BytesIO()
    BmpImagePlugin.DibImageFile(io.BytesIO(dib)).convert("RGB").save(salida, "PNG", compress_level=3)
    return salida.getvalue()


def _de_texto(texto):
    texto = texto.replace("\r\n", "\n").replace("\n", "\r\n")
    return {CF_UNICODETEXT: texto.encode("utf-16-le", "surrogatepass") + b"\0\0"}


def _de_imagen(png):
    from PIL import Image
    imagen = Image.open(io.BytesIO(png), formats=["PNG"])
    if imagen.mode in ("RGBA", "LA", "P"):  # el formato clásico no tiene transparencia: se pone fondo blanco
        imagen = imagen.convert("RGBA")
        imagen = Image.alpha_composite(Image.new("RGBA", imagen.size, "white"), imagen)
    salida = io.BytesIO()
    imagen.convert("RGB").save(salida, "BMP")
    return {CF_PNG: png, CF_DIB: salida.getvalue()[14:]}  # sin la cabecera de archivo


def _de_archivos(rutas):
    lista = "".join(os.path.abspath(r) + "\0" for r in rutas) + "\0"
    cabecera = struct.pack("<IiiII", 20, 0, 0, 0, 1)
    return {CF_HDROP: cabecera + lista.encode("utf-16-le"), CF_EFECTO: struct.pack("<I", 1)}  # 1 = copiar
