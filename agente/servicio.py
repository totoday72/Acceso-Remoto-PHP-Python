"""Agente como servicio de Windows, para usar también la pantalla de inicio de sesión.

    python servicio.py instalar     copia el agente a Archivos de programa y crea el servicio
    python servicio.py quitar       borra el servicio y vuelve al agente normal

El servicio no toca la pantalla: Windows lo aísla de ella. Lo que hace es mantener abierto agente.py dentro de
la sesión que se ve en el monitor, con permisos del sistema, y volver a abrirlo cuando esa sesión cambia.
"""
import ctypes
import json
import logging
import logging.handlers
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path

AQUI = Path(__file__).resolve().parent
DESTINO = Path(os.environ["ProgramFiles"]) / "AccesoRemoto"
DATOS = DESTINO / "datos"
SERVICIO = "AccesoRemoto"
CODIGO_CERRADO = 10  # agente.py sale con este código si lo cierran desde el icono
ARCHIVOS = ("agente.py", "entrada.py", "permisos.py", "escritorio.py", "pantalla.py", "video.py", "sonido.py", "portapapeles.py",
            "transferencia.py", "archivos.py", "carpetas.py", "rutas.py", "vista.py", "actualizar.py", "servicio.py",
            "requirements.txt")

log = logging.getLogger("servicio")

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
HANDLE, DWORD, BOOL, LPWSTR = wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.LPWSTR


class InicioProceso(ctypes.Structure):
    _fields_ = [("cb", DWORD), ("lpReserved", LPWSTR), ("lpDesktop", LPWSTR), ("lpTitle", LPWSTR),
                ("dwX", DWORD), ("dwY", DWORD), ("dwXSize", DWORD), ("dwYSize", DWORD),
                ("dwXCountChars", DWORD), ("dwYCountChars", DWORD), ("dwFillAttribute", DWORD),
                ("dwFlags", DWORD), ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD),
                ("lpReserved2", ctypes.c_void_p), ("hStdInput", HANDLE), ("hStdOutput", HANDLE),
                ("hStdError", HANDLE)]


class DatosProceso(ctypes.Structure):
    _fields_ = [("hProcess", HANDLE), ("hThread", HANDLE), ("dwProcessId", DWORD), ("dwThreadId", DWORD)]


class EstadoServicio(ctypes.Structure):
    _fields_ = [("dwServiceType", DWORD), ("dwCurrentState", DWORD), ("dwControlsAccepted", DWORD),
                ("dwWin32ExitCode", DWORD), ("dwServiceSpecificExitCode", DWORD), ("dwCheckPoint", DWORD),
                ("dwWaitHint", DWORD)]


FuncionServicio = ctypes.WINFUNCTYPE(None, DWORD, ctypes.POINTER(LPWSTR))
FuncionControl = ctypes.WINFUNCTYPE(DWORD, DWORD, DWORD, ctypes.c_void_p, ctypes.c_void_p)


class EntradaServicio(ctypes.Structure):
    _fields_ = [("lpServiceName", LPWSTR), ("lpServiceProc", FuncionServicio)]


kernel32.GetCurrentProcess.restype = HANDLE
kernel32.WTSGetActiveConsoleSessionId.restype = DWORD
kernel32.CloseHandle.argtypes = [HANDLE]
kernel32.WaitForSingleObject.argtypes = [HANDLE, DWORD]
kernel32.TerminateProcess.argtypes = [HANDLE, wintypes.UINT]
kernel32.GetExitCodeProcess.argtypes = [HANDLE, ctypes.POINTER(DWORD)]
advapi32.OpenProcessToken.argtypes = [HANDLE, DWORD, ctypes.POINTER(HANDLE)]
advapi32.DuplicateTokenEx.argtypes = [HANDLE, DWORD, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                      ctypes.POINTER(HANDLE)]
advapi32.SetTokenInformation.argtypes = [HANDLE, ctypes.c_int, ctypes.c_void_p, DWORD]
advapi32.CreateProcessAsUserW.argtypes = [
    HANDLE, wintypes.LPCWSTR, LPWSTR, ctypes.c_void_p, ctypes.c_void_p, BOOL, DWORD, ctypes.c_void_p,
    wintypes.LPCWSTR, ctypes.POINTER(InicioProceso), ctypes.POINTER(DatosProceso)]
advapi32.RegisterServiceCtrlHandlerExW.argtypes = [wintypes.LPCWSTR, FuncionControl, ctypes.c_void_p]
advapi32.RegisterServiceCtrlHandlerExW.restype = HANDLE
advapi32.SetServiceStatus.argtypes = [HANDLE, ctypes.POINTER(EstadoServicio)]
advapi32.StartServiceCtrlDispatcherW.argtypes = [ctypes.POINTER(EntradaServicio)]


def exigir(resultado):
    if not resultado:
        raise ctypes.WinError(ctypes.get_last_error())
    return resultado


# ---------------------------------------------------------------- El servicio en marcha

def abrir_agente(sesion):
    """Abre agente.py con permisos del sistema en la sesión indicada. Devuelve el manejador del proceso."""
    propio, copia = HANDLE(), HANDLE()
    # ASSIGN_PRIMARY | DUPLICATE | QUERY | ADJUST_DEFAULT | ADJUST_SESSIONID
    derechos = 0x0001 | 0x0002 | 0x0008 | 0x0080 | 0x0100
    exigir(advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), derechos, ctypes.byref(propio)))
    try:
        exigir(advapi32.DuplicateTokenEx(propio, derechos, None, 2, 1, ctypes.byref(copia)))
        numero = DWORD(sesion)
        exigir(advapi32.SetTokenInformation(copia, 12, ctypes.byref(numero), 4))  # TokenSessionId
        inicio = InicioProceso(cb=ctypes.sizeof(InicioProceso), lpDesktop="winsta0\\default")
        datos = DatosProceso()
        orden = subprocess.list2cmdline([sys.executable, "-E", "-s", str(AQUI / "agente.py"), "servicio"])
        exigir(advapi32.CreateProcessAsUserW(copia, sys.executable, ctypes.create_unicode_buffer(orden), None, None,
                                             False, 0, None, str(AQUI), ctypes.byref(inicio), ctypes.byref(datos)))
        kernel32.CloseHandle(datos.hThread)
        return datos.hProcess
    finally:
        for token in (propio, copia):
            if token:
                kernel32.CloseHandle(token)


def vigilar(parar):
    """Mantiene un agente abierto en la sesión del monitor hasta que se pida parar."""
    proceso, sesion, abierto = None, None, 0.0

    def cerrar():
        kernel32.TerminateProcess(proceso, 0)
        kernel32.WaitForSingleObject(proceso, 5000)
        kernel32.CloseHandle(proceso)

    while not parar.wait(1):
        actual = kernel32.WTSGetActiveConsoleSessionId()
        if proceso:
            if kernel32.WaitForSingleObject(proceso, 0) == 0:
                codigo = DWORD()
                kernel32.GetExitCodeProcess(proceso, ctypes.byref(codigo))
                kernel32.CloseHandle(proceso)
                proceso = None
                log.info("el agente terminó con el código %s", codigo.value)
                if codigo.value == CODIGO_CERRADO:
                    log.info("cerrado desde el icono: no se vuelve a abrir hasta reiniciar")
                    return
            elif actual != sesion:
                log.info("cambió la sesión del monitor")
                cerrar()
                proceso = None
        # 0xFFFFFFFF: Windows está cambiando de sesión. Los 5 segundos evitan reabrir sin parar si falla.
        if not proceso and actual != 0xFFFFFFFF and time.monotonic() - abierto > 5:
            abierto = time.monotonic()
            try:
                proceso, sesion = abrir_agente(actual), actual
                log.info("agente abierto en la sesión %s", actual)
            except OSError as error:
                log.error("no se pudo abrir el agente en la sesión %s: %s", actual, error)
    if proceso:
        cerrar()


def servir():
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.handlers.RotatingFileHandler(DATOS / "servicio.log", maxBytes=200_000, backupCount=1,
                                                       encoding="utf-8")])
    parar = threading.Event()

    @FuncionControl
    def al_controlar(control, _tipo, _datos, _contexto):
        if control in (1, 5):  # detener, apagar Windows
            parar.set()
        return 0

    @FuncionServicio
    def principal(_n, _argumentos):
        manejador = advapi32.RegisterServiceCtrlHandlerExW(SERVICIO, al_controlar, None)

        def informar(estado):
            advapi32.SetServiceStatus(manejador, ctypes.byref(EstadoServicio(0x10, estado, 1 | 4, 0, 0, 0, 0)))

        informar(4)  # en marcha
        try:
            vigilar(parar)
        except Exception:
            log.exception("el servicio falló")
        informar(1)  # detenido

    tabla = (EntradaServicio * 2)(EntradaServicio(SERVICIO, principal), EntradaServicio())
    exigir(advapi32.StartServiceCtrlDispatcherW(tabla))


# ---------------------------------------------------------------- Instalación

def ejecutar(*orden, obligatorio=True):
    r = subprocess.run([str(x) for x in orden], capture_output=True, text=True, errors="replace",
                       cwd=DESTINO if DESTINO.exists() else None)
    if obligatorio and r.returncode:
        raise RuntimeError(f"Falló {orden[0]}: {(r.stdout + r.stderr).strip()[-1500:]}")
    return r


def detener_servicio():
    ejecutar("sc.exe", "stop", SERVICIO, obligatorio=False)
    for _ in range(30):
        r = ejecutar("sc.exe", "query", SERVICIO, obligatorio=False)
        if r.returncode or re.search(r":\s*1\s+\w", r.stdout):  # estado 1: detenido
            return
        time.sleep(0.5)


def instalar_como_admin(config):
    """Todo lo que ejecuta el servicio queda en Archivos de programa, donde solo un administrador puede escribir.

    Si el servicio usara la carpeta del usuario, cualquier programa sin permisos podría cambiar esos archivos
    y convertirse en sistema. Por eso también se copia Python.
    """
    datos = json.loads(Path(config).read_text(encoding="utf-8"))
    try:  # conserva lo elegido en el icono mientras se usaba el servicio
        anterior = json.loads((DATOS / "config.json").read_text(encoding="utf-8"))
        datos.update({ajuste: anterior[ajuste] for ajuste in ("actualizar", "vista") if ajuste in anterior})
    except (OSError, ValueError):
        pass
    detener_servicio()
    print("Copiando Python…")
    DESTINO.mkdir(exist_ok=True)
    python = DESTINO / "python"
    shutil.rmtree(python, ignore_errors=True)
    shutil.copytree(sys.base_prefix, python, ignore=shutil.ignore_patterns(
        "site-packages", "__pycache__", "Doc", "test", "Scripts", "Tools", "EXTERNALLY-MANAGED"),
        dirs_exist_ok=True)
    for nombre in ARCHIVOS:
        shutil.copy2(AQUI / nombre, DESTINO / nombre)

    print("Instalando los componentes. Tarda unos minutos…")
    exe = python / "python.exe"
    ejecutar(exe, "-E", "-s", "-m", "ensurepip")
    ejecutar(exe, "-E", "-s", "-m", "pip", "install", "--disable-pip-version-check", "--no-cache-dir", "-q",
             "-r", DESTINO / "requirements.txt")

    # La configuración y los registros solo los leen el sistema y los administradores.
    DATOS.mkdir(exist_ok=True)
    ejecutar("icacls.exe", DATOS, "/inheritance:r", "/grant:r", "*S-1-5-18:(OI)(CI)F", "*S-1-5-32-544:(OI)(CI)F")
    (DATOS / "config.json").write_text(json.dumps(datos, indent=2), encoding="utf-8")

    orden = f'"{python / "pythonw.exe"}" -E -s "{DESTINO / "servicio.py"}" servir'
    existe = ejecutar("sc.exe", "query", SERVICIO, obligatorio=False).returncode == 0
    ejecutar("sc.exe", "config" if existe else "create", SERVICIO, "binPath=", orden, "start=", "auto",
             "DisplayName=", "Acceso remoto personal")
    ejecutar("sc.exe", "failure", SERVICIO, "reset=", "86400", "actions=", "restart/10000/restart/30000/restart/60000")
    ejecutar("sc.exe", "start", SERVICIO)


def quitar_como_admin():
    detener_servicio()
    ejecutar("sc.exe", "delete", SERVICIO, obligatorio=False)
    if DESTINO.exists():
        shutil.rmtree(DESTINO)


class DatosElevar(ctypes.Structure):
    _fields_ = [("cbSize", DWORD), ("fMask", wintypes.ULONG), ("hwnd", wintypes.HWND), ("lpVerb", wintypes.LPCWSTR),
                ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR), ("lpDirectory", wintypes.LPCWSTR),
                ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE), ("lpIDList", ctypes.c_void_p),
                ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY), ("dwHotKey", DWORD),
                ("hIcon", HANDLE), ("hProcess", HANDLE)]


def como_admin(*argumentos):
    """Repite este programa con permisos de administrador y espera. Devuelve su código de salida."""
    datos = DatosElevar(cbSize=ctypes.sizeof(DatosElevar), fMask=0x40, lpVerb="runas", lpFile=sys.executable,
                        lpParameters=subprocess.list2cmdline([str(AQUI / "servicio.py"), *map(str, argumentos)]),
                        nShow=1)
    if not ctypes.WinDLL("shell32", use_last_error=True).ShellExecuteExW(ctypes.byref(datos)):
        print("No se dio el permiso de administrador.")
        return 1
    codigo = DWORD()
    kernel32.WaitForSingleObject(datos.hProcess, 0xFFFFFFFF)
    kernel32.GetExitCodeProcess(datos.hProcess, ctypes.byref(codigo))
    return codigo.value


def main():
    orden = sys.argv[1] if len(sys.argv) > 1 else ""
    if orden == "servir":
        return servir()
    if orden in ("instalar-admin", "quitar-admin"):
        try:
            instalar_como_admin(sys.argv[2]) if orden == "instalar-admin" else quitar_como_admin()
            return 0
        except Exception as error:
            print(f"\nAlgo falló: {error}")
            input("Copia este mensaje y pulsa Entrar para cerrar.")
            return 1

    import agente
    if orden == "instalar":
        if not agente.CONFIG.exists():
            print("Primero abre instalar.bat para enlazar este equipo con el portal.")
            return 1
        print("Windows va a pedir permiso de administrador.")
        agente.pedir_cierre()  # el agente normal deja su sitio al servicio
        if como_admin("instalar-admin", agente.CONFIG):
            return 1
        agente.desactivar_inicio()
        print("\nListo. El servicio arranca con Windows, antes de iniciar sesión.")
        return 0
    if orden == "quitar":
        if como_admin("quitar-admin"):
            return 1
        if agente.CONFIG.exists():
            agente.activar_inicio()
        print("\nServicio quitado. Desde ahora se usa otra vez abrir-agente.bat.")
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main())
