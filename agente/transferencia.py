"""Pasa lo copiado entre el visor y este equipo por un canal de datos propio, para no frenar el ratón.

Cada envío es: un mensaje de texto {"t": "inicio", clase, archivos, tam}, el contenido en trozos binarios y un
mensaje {"t": "fin"}. El que recibe contesta {"t": "listo"} o {"t": "error", motivo}.
"""
import asyncio
import json
import logging
import os
import re
import secrets
import shutil
import tempfile
import time
import zipfile
from pathlib import Path

log = logging.getLogger("transferencia")

TROZO = 16_000
MB = 1024 * 1024
TOPES = {"texto": 5 * MB, "imagen": 30 * MB, "archivos": 500 * MB}
RESERVADOS = re.compile(r"^(con|prn|aux|nul|com\d|lpt\d)(\.|$)", re.I)


def nombre_seguro(nombre):
    """Deja solo el nombre del archivo, sin carpetas ni caracteres que Windows no admite."""
    nombre = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(nombre)).strip(". ")[-150:] or "archivo"
    return f"_{nombre}" if RESERVADOS.match(nombre) else nombre


class Transferencia:
    def __init__(self, conexion, portapapeles, carpeta):
        self.conexion = conexion
        self.portapapeles = portapapeles
        self.carpeta = carpeta  # donde se dejan los archivos recibidos
        self.canal = None
        self.compartir = False
        self._entrada = None
        self._rutas = []  # archivos copiados en este equipo, a la espera de que el visor los pida
        self._turno = asyncio.Lock()
        self._bucle = asyncio.get_running_loop()

    def abrir(self, canal):
        self.canal = canal
        canal.on("message", self._recibir)

    def activar(self, compartir):
        self.compartir = compartir
        self.portapapeles.al_copiar = self._copiado if compartir else None

    def cerrar(self):
        if self.portapapeles.al_copiar == self._copiado:
            self.portapapeles.al_copiar = None
        self._descartar()

    # --- De este equipo al visor ---

    def _copiado(self, clase, contenido):
        """Lo llama el hilo del portapapeles cuando alguien copia algo en este equipo."""
        self._bucle.call_soon_threadsafe(self._enviar_copiado, clase, contenido)

    def _enviar_copiado(self, clase, contenido):
        if not self.canal or self.canal.readyState != "open" or not self.compartir:
            return
        if clase == "archivos":
            self._rutas = contenido
            self._decir(t="archivos", nombres=[os.path.basename(r.rstrip("\\")) or r for r in contenido[:20]],
                        cuantos=len(contenido))
            return
        datos = contenido.encode("utf-8", "surrogatepass") if clase == "texto" else contenido
        if len(datos) > TOPES[clase]:
            self._decir(t="error", motivo=f"Lo copiado en el otro equipo pasa de {TOPES[clase] // MB} MB.")
            return
        self.conexion.lanzar(self._mandar(clase, datos=datos))

    async def _mandar_archivos(self):
        ruta = temporal = None
        try:
            rutas = [Path(r) for r in self._rutas]
            if not rutas:
                raise ValueError("ya no hay archivos copiados")
            if len(rutas) == 1 and rutas[0].is_file():
                ruta, nombre = rutas[0], rutas[0].name
                if ruta.stat().st_size > TOPES["archivos"]:
                    raise ValueError(f"pasa de {TOPES['archivos'] // MB} MB")
            else:  # varios archivos o carpetas viajan juntos en un ZIP
                self._decir(t="aviso", texto="Preparando un ZIP con los archivos…")
                ruta = temporal = await asyncio.to_thread(comprimir, rutas)
                nombre = f"{rutas[0].name if len(rutas) == 1 else 'archivos'}.zip"
            await self._mandar("archivos", ruta=ruta, nombre=nombre)
        except (OSError, ValueError) as error:
            log.warning("no se pudieron enviar los archivos: %s", error)
            self._decir(t="error", motivo=f"No se pudieron traer los archivos: {error}")
        finally:
            if temporal:
                temporal.unlink(missing_ok=True)

    async def _mandar(self, clase, datos=None, ruta=None, nombre=None):
        async with self._turno:
            tam = len(datos) if ruta is None else ruta.stat().st_size
            self._decir(t="inicio", clase=clase, tam=tam, nombre=nombre)
            origen = open(ruta, "rb") if ruta else None
            try:
                enviado = 0
                while enviado < tam:
                    trozo = origen.read(TROZO) if origen else datos[enviado:enviado + TROZO]
                    if not trozo:
                        raise ValueError("el archivo cambió mientras se enviaba")
                    while self.canal.bufferedAmount > MB:
                        await asyncio.sleep(0.01)
                    if self.conexion.cerrada or self.canal.readyState != "open":
                        return
                    self.canal.send(trozo[:tam - enviado])
                    enviado += len(trozo)
            finally:
                if origen:
                    origen.close()
            self._decir(t="fin")

    # --- Del visor a este equipo ---

    def _recibir(self, mensaje):
        if not self.conexion.autorizada or self.conexion.cerrada:
            return
        self.conexion.ultimo_pulso = time.monotonic()
        try:
            if isinstance(mensaje, bytes):
                self._recibir_trozo(mensaje)
                return
            m = json.loads(mensaje)
            if m["t"] == "inicio":
                self._empezar(m)
            elif m["t"] == "fin":
                self.conexion.lanzar(self._terminar())
            elif m["t"] == "pedir_archivos":
                self.conexion.lanzar(self._mandar_archivos())
        except Exception as error:
            log.warning("envío rechazado: %r", error)
            self._descartar()
            self._decir(t="error", motivo=f"No se pudo pegar: {error}")

    def _empezar(self, m):
        self._descartar()
        clase, tam = m["clase"], int(m["tam"])
        if clase not in TOPES or not 0 <= tam <= TOPES[clase]:
            raise ValueError(f"el máximo son {TOPES.get(clase, 0) // MB} MB")
        self._entrada = {"clase": clase, "falta": tam, "datos": bytearray()}
        if clase == "archivos":
            if sum(int(a["tam"]) for a in m["archivos"]) != tam or not m["archivos"]:
                raise ValueError("la lista de archivos no cuadra")
            limpiar_recibidos(self.carpeta)
            destino = self.carpeta / secrets.token_hex(8)
            destino.mkdir(parents=True)
            usados, lista = set(), []
            for a in m["archivos"]:
                nombre = nombre_seguro(a["nombre"])
                while nombre.lower() in usados:
                    nombre = f"_{nombre}"
                usados.add(nombre.lower())
                lista.append([destino / nombre, int(a["tam"])])
            self._entrada.update(destino=destino, rutas=[r for r, _ in lista], pendientes=lista, abierto=None)
            self._avanzar()

    def _avanzar(self):
        """Pasa al siguiente archivo cuando el actual ya está completo."""
        e = self._entrada
        while e["pendientes"] and (e["abierto"] is None or e["pendientes"][0][1] == 0):
            if e["abierto"]:
                e["abierto"].close()
                e["abierto"] = None
                e["pendientes"].pop(0)
                continue
            e["abierto"] = open(e["pendientes"][0][0], "xb")

    def _recibir_trozo(self, trozo):
        e = self._entrada
        if not e:
            return  # resto de un envío que ya se rechazó
        if len(trozo) > e["falta"]:
            raise ValueError("llegaron más datos de los anunciados")
        e["falta"] -= len(trozo)
        if e["clase"] != "archivos":
            e["datos"] += trozo
            return
        while trozo:
            actual = e["pendientes"][0]
            parte, trozo = trozo[:actual[1]], trozo[actual[1]:]
            e["abierto"].write(parte)
            actual[1] -= len(parte)
            self._avanzar()

    async def _terminar(self):
        e = self._entrada
        if not e:
            return
        try:
            if e["falta"]:
                raise ValueError("llegó incompleto")
            contenido = {"texto": lambda: bytes(e["datos"]).decode("utf-8", "replace"),
                         "imagen": lambda: bytes(e["datos"]), "archivos": lambda: e["rutas"]}[e["clase"]]()
            self._entrada = None
            await asyncio.to_thread(self.portapapeles.escribir, e["clase"], contenido)
            self._decir(t="listo")
        except Exception as error:
            log.warning("no se pudo poner en el portapapeles: %r", error)
            self._decir(t="error", motivo=f"No se pudo pegar: {error}")

    def _descartar(self):
        e, self._entrada = self._entrada, None
        if e and e.get("destino"):
            if e["abierto"]:
                e["abierto"].close()
            shutil.rmtree(e["destino"], ignore_errors=True)

    def _decir(self, **mensaje):
        if self.canal and self.canal.readyState == "open":
            self.canal.send(json.dumps(mensaje))


def limpiar_recibidos(carpeta):
    """Borra los archivos recibidos hace más de un día. Los recientes se quedan por si aún se están pegando."""
    if carpeta.exists():
        for vieja in carpeta.iterdir():
            if time.time() - vieja.stat().st_mtime > 86400:
                shutil.rmtree(vieja, ignore_errors=True)


def comprimir(rutas):
    descriptor, nombre = tempfile.mkstemp(suffix=".zip")
    total = 0
    try:
        with os.fdopen(descriptor, "wb") as salida, zipfile.ZipFile(salida, "w", zipfile.ZIP_DEFLATED, compresslevel=1,
                                                                    strict_timestamps=False) as comprimido:
            for ruta in rutas:
                for archivo in [ruta] if ruta.is_file() else sorted(ruta.rglob("*")):
                    if archivo.is_file():
                        total += archivo.stat().st_size
                        if total > TOPES["archivos"]:
                            raise ValueError(f"en total pasan de {TOPES['archivos'] // MB} MB")
                    comprimido.write(archivo, archivo.relative_to(ruta.parent))
        return Path(nombre)
    except BaseException:
        os.unlink(nombre)
        raise
