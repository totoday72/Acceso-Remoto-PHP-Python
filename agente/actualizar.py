"""Actualización automática del agente desde el repositorio de GitHub.

El agente compara sus archivos con los de la carpeta «agente» de la rama principal. Si algo cambió, descarga lo nuevo
y abre este programa, que espera a que el agente se cierre, cambia los archivos y lo vuelve a abrir. Si la versión
nueva no logra hablar con el portal, repone la anterior.

    python actualizar.py aplicar <proceso del agente> [servicio]     lo abre el propio agente
"""
import ctypes
import hashlib
import json
import logging
import logging.handlers
import os
import re
import shutil
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

# El repositorio va escrito aquí para que el portal no pueda elegir de dónde sale el código.
REPOSITORIO = "https://api.github.com/repos/totoday72/Acceso-Remoto-PHP-Python"
AQUI = Path(__file__).resolve().parent
COMPONENTES = "requirements.txt"
MAX_ARCHIVO = 2_000_000
ESPERA_CIERRE = 60       # segundos para que el agente anterior termine
ESPERA_ARRANQUE = 120    # segundos para que el agente nuevo hable con el portal
REINTENTO = 86400        # segundos antes de volver a probar una versión que falló
NOMBRE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")

log = logging.getLogger("actualizar")


class Problema(Exception):
    """Algo impide actualizar. El texto se muestra en el menú del icono."""


# ---------------------------------------------------------------- Buscar y descargar (dentro del agente)

def huella(datos):
    """El identificador que Git da a un archivo. Los .bat se guardan allí sin los saltos de línea de Windows."""
    datos = datos.replace(b"\r\n", b"\n")
    return hashlib.sha1(b"blob %d\0" % len(datos) + datos).hexdigest()


def pedir_github(clave, ruta, formato):
    import requests

    cabeceras = {"Accept": f"application/vnd.github.{formato}+json"}
    if clave:  # solo hace falta mientras el repositorio sea privado
        cabeceras["Authorization"] = f"Bearer {clave}"
    r = requests.get(f"{REPOSITORIO}/{ruta}", timeout=30, allow_redirects=False, headers=cabeceras)
    if r.status_code == 401:
        raise Problema("la clave de GitHub caducó o no es correcta")
    if r.status_code == 429 or r.headers.get("X-RateLimit-Remaining") == "0" and r.status_code == 403:
        raise Problema("GitHub pide esperar; se reintentará")
    if r.status_code in (403, 404):
        raise Problema("la clave de GitHub no da acceso al repositorio" if clave
                       else "el repositorio es privado y falta GITHUB_CLAVE en el portal")
    r.raise_for_status()
    return r


def descargar(clave, carpeta, servicio):
    """Deja en carpeta/nueva los archivos que cambiaron. Devuelve False si no hay nada nuevo."""
    if (AQUI.parent / ".git").exists():
        raise Problema("esta carpeta es una copia de trabajo de Git")
    lista = {}
    for entrada in pedir_github(clave, "contents/agente?ref=main", "object").json()["entries"]:
        nombre = entrada["name"]
        if entrada["type"] != "file" or (servicio and not nombre.endswith(".py") and nombre != COMPONENTES):
            continue
        if not NOMBRE.fullmatch(nombre) or entrada["size"] > MAX_ARCHIVO:
            raise Problema(f"archivo no esperado en el repositorio: {nombre[:60]}")
        lista[nombre] = entrada["sha"]
    if not {"agente.py", "actualizar.py", COMPONENTES} <= lista.keys():
        raise Problema("al repositorio le faltan archivos del agente")

    cambios = {n: s for n, s in lista.items()
               if not (AQUI / n).is_file() or huella((AQUI / n).read_bytes()) != s}
    if not cambios:
        return False
    version = hashlib.sha256(json.dumps(sorted(lista.items())).encode()).hexdigest()
    if version == fallida(carpeta):
        raise Problema("la última versión falló y se repuso la anterior")

    nueva = carpeta / "nueva"
    shutil.rmtree(nueva, ignore_errors=True)
    nueva.mkdir(parents=True)
    for nombre, esperada in cambios.items():
        datos = pedir_github(clave, f"git/blobs/{esperada}", "raw").content
        if huella(datos) != esperada:
            raise Problema(f"{nombre} llegó dañado")
        if nombre.endswith(".py"):
            try:
                compile(datos, nombre, "exec")
            except (SyntaxError, ValueError) as error:
                raise Problema(f"la versión nueva tiene un error en {nombre}") from error
        elif nombre.endswith(".bat"):
            datos = datos.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        (nueva / nombre).write_bytes(datos)
    (carpeta / "version.txt").write_text(version, encoding="utf-8")
    log.info("versión nueva descargada: %s", ", ".join(cambios))
    return True


def fallida(carpeta):
    """La versión que no arrancó, si todavía no toca volver a probarla."""
    archivo = carpeta / "fallida.txt"
    try:
        if time.time() - archivo.stat().st_mtime < REINTENTO:
            return archivo.read_text(encoding="utf-8")
    except OSError:
        pass
    return None


def aplicar_y_salir(carpeta, servicio):
    """Abre este programa aparte. Después, el agente normal tiene que cerrarse; al del servicio lo cierra Windows."""
    orden = [sys.executable, "-E", "-s", str(AQUI / "actualizar.py"), "aplicar", str(os.getpid()), str(carpeta)]
    subprocess.Popen(orden + ["servicio"] * servicio, cwd=carpeta, close_fds=True)


def pendiente(carpeta):
    """Indica si este agente es una versión recién puesta que todavía tiene que demostrar que funciona."""
    return (carpeta / "esperando").exists()


def confirmar(carpeta):
    (carpeta / "esperando").unlink(missing_ok=True)


# ---------------------------------------------------------------- Cambiar los archivos (programa aparte)

def esperar_cierre(proceso):
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    manejador = kernel32.OpenProcess(0x00100001, False, proceso)  # SYNCHRONIZE | TERMINATE
    if not manejador:
        return  # ya terminó
    if kernel32.WaitForSingleObject(manejador, ESPERA_CIERRE * 1000):
        log.warning("el agente no se cerró a tiempo: se termina")
        kernel32.TerminateProcess(manejador, 0)
        kernel32.WaitForSingleObject(manejador, 5000)
    kernel32.CloseHandle(manejador)


def poner(origen, nombres):
    for nombre in nombres:
        temporal = AQUI / f"{nombre}.nuevo"
        shutil.copyfile(origen / nombre, temporal)
        os.replace(temporal, AQUI / nombre)


def instalar_componentes():
    orden = [Path(sys.executable).with_name("python.exe"), "-E", "-s", "-m", "pip", "install",
             "--disable-pip-version-check", "--no-cache-dir", "-q", "-r", AQUI / COMPONENTES]
    r = subprocess.run([str(x) for x in orden], capture_output=True, text=True, errors="replace",
                       stdin=subprocess.DEVNULL, creationflags=0x08000000, timeout=1200)  # sin ventana
    if r.returncode:
        raise RuntimeError(f"no se instalaron los componentes: {(r.stdout + r.stderr).strip()[-1500:]}")


class AgenteNormal:
    def __init__(self, proceso):
        self.proceso = proceso
        self.abierto = None

    def cerrar(self):
        if self.abierto:
            self.abierto.terminate()
            self.abierto.wait(30)
        else:
            esperar_cierre(self.proceso)

    def abrir(self):
        self.abierto = subprocess.Popen([sys.executable, str(AQUI / "agente.py"), "reemplazar"], cwd=AQUI)

    def murio(self):
        return self.abierto.poll() is not None


class AgenteServicio:
    def cerrar(self):
        import servicio
        servicio.detener_servicio()

    def abrir(self):
        import servicio
        servicio.ejecutar("sc.exe", "start", servicio.SERVICIO)

    def murio(self):
        return False  # el servicio lo reabre; si no llega a funcionar, lo dirá el tiempo de espera


def aplicar(carpeta, agente):
    nueva, anterior, esperando = carpeta / "nueva", carpeta / "anterior", carpeta / "esperando"
    nombres = sorted(p.name for p in nueva.iterdir())
    componentes = COMPONENTES in nombres
    shutil.rmtree(anterior, ignore_errors=True)
    anterior.mkdir()
    agente.cerrar()
    antiguos = [n for n in nombres if (AQUI / n).exists()]
    try:
        for nombre in antiguos:
            shutil.copyfile(AQUI / nombre, anterior / nombre)
        poner(nueva, nombres)
        if componentes:
            instalar_componentes()
        esperando.touch()
        agente.abrir()
        limite = time.monotonic() + ESPERA_ARRANQUE
        while esperando.exists():
            if agente.murio():
                raise RuntimeError("el agente nuevo se cerró al abrirse")
            if time.monotonic() > limite:
                raise RuntimeError("el agente nuevo no logró hablar con el portal")
            time.sleep(0.5)
        log.info("agente actualizado: %s", ", ".join(nombres))
        (carpeta / "fallida.txt").unlink(missing_ok=True)
    except Exception:
        log.exception("la versión nueva falló: se repone la anterior")
        shutil.copyfile(carpeta / "version.txt", carpeta / "fallida.txt")
        esperando.unlink(missing_ok=True)
        try:
            agente.cerrar()
            poner(anterior, antiguos)
            for nombre in set(nombres) - set(antiguos):
                (AQUI / nombre).unlink(missing_ok=True)
            if componentes:
                instalar_componentes()
        except Exception:
            log.exception("no se pudo reponer todo")
        agente.abrir()
    finally:
        shutil.rmtree(nueva, ignore_errors=True)


def main():
    if sys.argv[1:2] != ["aplicar"]:
        return print(__doc__)
    carpeta = Path(sys.argv[3])
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.handlers.RotatingFileHandler(carpeta / "actualizar.log", maxBytes=200_000, backupCount=1,
                                                       encoding="utf-8")])
    try:
        aplicar(carpeta, AgenteServicio() if sys.argv[4:] == ["servicio"] else AgenteNormal(int(sys.argv[2])))
    except Exception:
        log.exception("no se pudo actualizar")


if __name__ == "__main__":
    main()
