"""El explorador de archivos del portal: enseña carpetas, envía archivos al visor y guarda los que llegan en Descargas.

Usa un canal de datos propio. Cada petición lleva un número, «n», que se repite en las respuestas:

    listar {ruta}         ->  lista {elementos, mas}, en varias partes; sin ruta, las unidades
    bajar {ruta}          ->  archivo {tam}, el contenido en trozos binarios y fin
    subir {nombre, tam}   ->  adelante; entonces el visor manda el contenido y fin, y recibe guardado {nombre}
    cancelar              ->  fin, o nada si ya había terminado

Si algo falla, la respuesta es error {motivo}.
"""
import asyncio
import json
import logging
import os
import secrets
import shutil
import stat
import time

import carpetas
from transferencia import MB, TROZO, nombre_seguro

log = logging.getLogger("archivos")

MAX_ELEMENTOS = 20_000
MAX_PARTE = 40_000  # letras por mensaje, porque un canal de datos no admite mensajes muy grandes


def explicar(error):
    if isinstance(error, PermissionError):
        return "Windows no da permiso o el archivo está en uso."
    if isinstance(error, FileNotFoundError):
        return "Ya no existe o la unidad no está disponible."
    if isinstance(error, OSError) and error.strerror:
        return f"Windows respondió: {error.strerror}."
    texto = str(error)
    return f"{texto[:1].upper()}{texto[1:].rstrip('.')}."


def leer_carpeta(ruta):
    """Los elementos de una carpeta, con las carpetas primero, y si quedaron fuera por ser demasiados."""
    if not ruta:
        return carpetas.inicio(), False
    lista = []
    with os.scandir(carpetas.ruta_larga(ruta)) as entradas:
        for entrada in entradas:
            if len(lista) == MAX_ELEMENTOS:
                return ordenar(lista), True
            try:
                datos = entrada.stat(follow_symlinks=False)
                carpeta = entrada.is_dir()
            except OSError:
                continue
            elemento = {"nombre": entrada.name, "ruta": os.path.join(ruta, entrada.name), "carpeta": carpeta,
                        "fecha": int(datos.st_mtime)}
            if not carpeta:
                elemento["tam"] = datos.st_size
            if getattr(datos, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_HIDDEN:
                elemento["oculto"] = True
            lista.append(elemento)
    return ordenar(lista), False


def ordenar(lista):
    return sorted(lista, key=lambda e: (not e["carpeta"], e["nombre"].casefold()))


def crear_parcial(tam):
    """Abre en Descargas el archivo donde se irá guardando lo que llega."""
    carpeta = carpetas.personal(carpetas.DESCARGAS)
    with carpetas.como_usuario():
        carpeta.mkdir(parents=True, exist_ok=True)
        if tam > shutil.disk_usage(carpeta).free:
            raise ValueError("no cabe en el disco del otro equipo")
        parcial = carpeta / f"{secrets.token_hex(6)}.parcial"
        return parcial, open(parcial, "xb")


def poner_nombre(parcial, nombre):
    """Da el nombre definitivo, sin pisar otro archivo: «foto.jpg», «foto (1).jpg»…"""
    raiz, extension = os.path.splitext(nombre)
    with carpetas.como_usuario():
        for i in range(1000):
            destino = parcial.with_name(f"{raiz} ({i}){extension}" if i else nombre)
            try:
                os.rename(parcial, destino)  # en Windows falla si ya existe
                return destino
            except FileExistsError:
                continue
    raise ValueError("ya hay demasiados archivos con ese nombre")


def borrar_parcial(parcial, abierto):
    abierto.close()
    try:
        with carpetas.como_usuario():
            parcial.unlink(missing_ok=True)
    except OSError as error:
        log.warning("quedó un archivo a medias en Descargas: %s", error)


class Archivos:
    def __init__(self, conexion):
        self.conexion = conexion
        self.canal = None
        self._bajando = None    # número de la descarga en curso
        self._subida = None     # el archivo que está llegando
        self._cancelados = set()

    def abrir(self, canal):
        self.canal = canal
        canal.on("message", self._recibir)

    def cerrar(self):
        self._descartar()

    def _recibir(self, mensaje):
        if not self.conexion.autorizada or self.conexion.cerrada:
            return
        self.conexion.ultimo_pulso = time.monotonic()
        if isinstance(mensaje, bytes):
            self._guardar_trozo(mensaje)
            return
        try:
            m = json.loads(mensaje)
            n, tipo = int(m["n"]), m["t"]
            if tipo == "cancelar":
                self._cancelar(n)
            elif tipo in ("listar", "bajar", "subir", "fin"):
                accion = {"listar": self._listar, "bajar": self._bajar, "subir": self._subir, "fin": self._terminar}[tipo]
                self.conexion.lanzar(self._atender(n, accion, m))
        except (ValueError, KeyError, TypeError) as error:
            log.warning("petición no válida: %r", error)

    async def _atender(self, n, accion, m):
        try:
            await accion(n, m)
        except Exception as error:
            log.warning("no se pudo %s: %r", m["t"], error)
            self._decir(t="error", n=n, motivo=explicar(error))

    def _decir(self, **mensaje):
        if self.canal and self.canal.readyState == "open":
            self.canal.send(json.dumps(mensaje))

    # --- Ver carpetas ---

    async def _listar(self, n, m):
        lista, recortada = await asyncio.to_thread(leer_carpeta, m.get("ruta"))
        parte, letras = [], 0
        for elemento in lista:
            letras += len(json.dumps(elemento))
            if letras > MAX_PARTE:
                self._decir(t="lista", n=n, elementos=parte, mas=True)
                await self._hueco()
                parte, letras = [], len(json.dumps(elemento))
            parte.append(elemento)
        self._decir(t="lista", n=n, elementos=parte, mas=False, recortada=recortada)

    async def _hueco(self):
        """Espera a que el canal se vacíe un poco. Devuelve False si ya no hay a quién enviar."""
        while self.canal.bufferedAmount > MB and not self.conexion.cerrada and self.canal.readyState == "open":
            await asyncio.sleep(0.01)
        return not self.conexion.cerrada and self.canal.readyState == "open"

    # --- De este equipo al visor ---

    async def _bajar(self, n, m):
        if self._bajando is not None:
            raise ValueError("ya hay otra descarga en curso")
        self._bajando = n
        try:
            ruta = m["ruta"]
            origen = await asyncio.to_thread(open, carpetas.ruta_larga(ruta), "rb")
            try:
                tam = os.fstat(origen.fileno()).st_size
                log.info("descarga desde el portal: %s (%d bytes)", ruta, tam)
                self._decir(t="archivo", n=n, tam=tam)
                enviado = 0
                while enviado < tam and n not in self._cancelados:
                    # Se lee de golpe, en otro hilo, para que un disco lento no frene la imagen ni el ratón.
                    bloque = await asyncio.to_thread(origen.read, min(MB, tam - enviado))
                    if not bloque:
                        raise ValueError("el archivo cambió mientras se enviaba")
                    for i in range(0, len(bloque), TROZO):
                        if n in self._cancelados or not await self._hueco():
                            break
                        self.canal.send(bloque[i:i + TROZO])
                    enviado += len(bloque)
                    if self.conexion.cerrada:
                        return
            finally:
                origen.close()
            self._decir(t="fin", n=n)
        finally:
            self._bajando = None
            self._cancelados.discard(n)

    # --- Del visor a la carpeta Descargas ---

    async def _subir(self, n, m):
        if self._subida:
            raise ValueError("ya se está recibiendo otro archivo")
        tam = int(m["tam"])
        if tam < 0:
            raise ValueError("el tamaño no es válido")
        self._subida = subida = {"n": n, "nombre": nombre_seguro(m["nombre"]), "falta": tam, "abierto": None}
        try:
            parcial, abierto = await asyncio.to_thread(crear_parcial, tam)
        except BaseException:
            self._subida = None
            raise
        if self._subida is not subida or self.conexion.cerrada:  # se canceló mientras se abría
            borrar_parcial(parcial, abierto)
            return
        subida.update(parcial=parcial, abierto=abierto)
        self._decir(t="adelante", n=n)

    def _guardar_trozo(self, trozo):
        s = self._subida
        if not s or not s["abierto"]:
            return  # resto de un envío cancelado
        try:
            if len(trozo) > s["falta"]:
                raise ValueError("llegaron más datos de los anunciados")
            s["abierto"].write(trozo)
            s["falta"] -= len(trozo)
        except (OSError, ValueError) as error:
            log.warning("no se pudo guardar: %r", error)
            self._descartar()
            self._decir(t="error", n=s["n"], motivo=explicar(error))

    async def _terminar(self, n, m):
        s = self._subida
        if not s or s["n"] != n or not s["abierto"]:
            return
        if s["falta"]:
            self._descartar()
            raise ValueError("el archivo llegó incompleto")
        self._subida = None
        try:
            await asyncio.to_thread(s["abierto"].close)
            destino = await asyncio.to_thread(poner_nombre, s["parcial"], s["nombre"])
        except BaseException:
            borrar_parcial(s["parcial"], s["abierto"])
            raise
        log.info("archivo recibido del portal: %s", destino)
        self._decir(t="guardado", n=n, nombre=destino.name)

    def _cancelar(self, n):
        if n == self._bajando:
            self._cancelados.add(n)
        elif self._subida and self._subida["n"] == n:
            self._descartar()
            self._decir(t="fin", n=n)

    def _descartar(self):
        s, self._subida = self._subida, None
        if s and s["abierto"]:
            borrar_parcial(s["parcial"], s["abierto"])
