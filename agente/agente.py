"""Agente de acceso remoto para Windows.

Uso:
    python agente.py configurar    enlaza este equipo con el portal y activa el inicio automático
    python agente.py               abre el agente (icono junto al reloj)
    python agente.py reemplazar    cierra el agente que esté abierto y abre este en su lugar
    python agente.py quitar        borra la configuración y el inicio automático
"""
import asyncio
import contextlib
import ctypes
import getpass
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

import requests

import actualizar
import escritorio
import permisos
import vista
from archivos import Archivos
from pantalla import Pantalla
from transferencia import Transferencia

VERSION = "18.1.0.0"  # se sube con cada cambio del agente; sale en el menú del icono. El README explica cada número

# servicio.py abre este archivo con la orden "servicio", desde Archivos de programa.
COMO_SERVICIO = sys.argv[1:2] == ["servicio"]
CARPETA = Path(__file__).resolve().parent / "datos" if COMO_SERVICIO else Path(os.environ["LOCALAPPDATA"]) / "AccesoRemoto"
CARPETA_SERVICIO = Path(os.environ["ProgramFiles"]) / "AccesoRemoto"
# Lo que se pega desde el visor. Como servicio va fuera de "datos", para que el Explorador del usuario pueda leerlo.
CARPETA_RECIBIDOS = (CARPETA_SERVICIO if COMO_SERVICIO else CARPETA) / "recibidos"
CODIGO_CERRADO = 10      # le dice a servicio.py que el usuario cerró el agente a propósito
CONFIG = CARPETA / "config.json"
CARPETA_ACTUALIZACION = CARPETA / "actualizacion"
CLAVE_INICIO = r"Software\Microsoft\Windows\CurrentVersion\Run"
NOMBRE_INICIO = "AccesoRemoto"
AJUSTES = ("actualizar", "vista")  # lo que se elige en el icono

VUELTAS_PIN = 600_000
MAX_FALLOS_PIN = 5
BLOQUEO_PIN = 900        # segundos sin aceptar conexiones tras demasiados PIN malos
LIMITE_ACCESO = 45       # segundos para completar la conexión y el PIN
LIMITE_PULSO = 15        # segundos sin noticias del visor antes de cortar
REVISAR_CADA = 3600      # segundos entre una búsqueda de actualizaciones y la siguiente
MAX_REGISTRO = 100_000_000  # al llegar a este tamaño en bytes, agente.log se borra y empieza de nuevo

log = logging.getLogger("agente")


# ---------------------------------------------------------------- Registro

class Registro(logging.FileHandler):
    """Guarda el registro en un solo archivo, que se vacía al llegar al tamaño máximo o cuando se pide."""

    def emit(self, linea):
        if self.stream.tell() >= MAX_REGISTRO:
            self.vaciar()
        super().emit(linea)

    def vaciar(self):
        with self.lock:
            self.stream.truncate(0)
            self.stream.seek(0)
        with contextlib.suppress(OSError):
            Path(self.baseFilename + ".1").unlink(missing_ok=True)  # la copia que dejaban las versiones anteriores

    def ocupa(self):
        with self.lock:
            return self.stream.tell()


# ---------------------------------------------------------------- Portal

class Portal:
    def __init__(self, config):
        self.url = config["url"]
        self.cabeceras = {"X-Equipo": config["id"], "X-Token": config["token"]}
        self.sesion = requests.Session()

    def pedir(self, accion, datos=None):
        # Sin redirecciones, para no entregar el código del equipo a otra dirección.
        r = self.sesion.post(f"{self.url}/api.php", params={"a": accion}, json=datos or {},
                             headers=self.cabeceras, timeout=(6, 15), allow_redirects=False)
        if r.status_code != 200:
            raise RuntimeError(f"el portal respondió {r.status_code}: {r.text[:200]}")
        return r.json()


def clave_del_pin(pin, sal):
    return hashlib.pbkdf2_hmac("sha256", pin.encode(), sal, VUELTAS_PIN)


def huellas(sdp):
    """Las huellas de cifrado de un lado. Debe dar lo mismo que huellas() en visor.js."""
    lineas = {l.strip().lower() for l in re.findall(r"^a=fingerprint:.*$", sdp, re.M)}
    return "\n".join(sorted(lineas))


def texto_firmado(nonce, oferta, respuesta):
    """Lo que el visor firma con el PIN. Debe dar lo mismo que textoFirmado() en visor.js.

    Cada lado va por separado: con todas las huellas juntas, un portal manipulado podía ponerse en medio
    añadiendo las suyas en ambos lados.
    """
    return f"v2\n{nonce}\nvisor\n{huellas(oferta)}\nagente\n{huellas(respuesta)}"


# ---------------------------------------------------------------- Configuración

def configurar():
    print("\n=== Acceso remoto: configurar este equipo ===\n")
    if CONFIG.exists() and not input("Este equipo ya está configurado. ¿Quieres cambiar el código o el PIN? (s/N): "
                                     ).strip().lower().startswith("s"):
        activar_inicio()
        print("\nSe conserva la configuración que ya tenías.")
        return
    while True:
        url = input("Dirección del portal (ej. https://midominio.com/remoto): ").strip().rstrip("/")
        url = re.sub(r"/index\.php$", "", url)
        partes = urlparse(url)
        if partes.scheme == "https" and partes.hostname:
            break
        if partes.scheme == "http" and partes.hostname in ("localhost", "127.0.0.1"):
            break
        print("  Tiene que empezar por https://")
    while True:
        codigo = input("Código del equipo (sale en el portal al agregarlo): ").strip()
        if not re.fullmatch(r"\d+\.[0-9a-f]{64}", codigo):
            print("  El código no está completo. Cópialo entero.")
            continue
        id_equipo, token = codigo.split(".")
        config = {"url": url, "id": id_equipo, "token": token}
        try:
            Portal(config).pedir("agente_consultar")
            break
        except Exception as error:
            print(f"  No se pudo entrar al portal: {error}")
            if input("  ¿Volver a escribir la dirección? (s/n): ").strip().lower().startswith("s"):
                return configurar()
    print("\nElige un PIN para este equipo. Se pide cada vez que te conectas y no se guarda en el portal.")
    while True:
        pin = getpass.getpass("PIN (8 caracteres o más, no se ve al escribir): ")
        if len(pin) < 8:
            print("  Es muy corto.")
        elif pin != getpass.getpass("Repite el PIN: "):
            print("  No son iguales.")
        else:
            break
    sal = secrets.token_bytes(16)
    config.update(sal=sal.hex(), pin=clave_del_pin(pin, sal).hex())
    if CONFIG.exists():
        anterior = json.loads(CONFIG.read_text(encoding="utf-8"))
        config.update({ajuste: anterior[ajuste] for ajuste in AJUSTES if ajuste in anterior})
    config["preguntar"] = input(
        "¿Pedir permiso en esta pantalla antes de cada conexión? (s/N): ").strip().lower().startswith("s")

    CARPETA.mkdir(parents=True, exist_ok=True)
    CONFIG.write_text(json.dumps(config, indent=2), encoding="utf-8")
    activar_inicio()
    print("\nListo. El agente se abrirá solo cada vez que inicies sesión en Windows.")


def activar_inicio():
    if (CARPETA_SERVICIO / "servicio.py").exists():
        print("\nOjo: este equipo usa el servicio. Abre instalar-servicio.bat para que tome estos cambios.")
        return
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, CLAVE_INICIO) as clave:
        orden = f'"{Path(sys.executable).with_name("pythonw.exe")}" "{Path(__file__).resolve()}"'
        winreg.SetValueEx(clave, NOMBRE_INICIO, 0, winreg.REG_SZ, orden)


def desactivar_inicio():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, CLAVE_INICIO, 0, winreg.KEY_SET_VALUE) as clave:
            winreg.DeleteValue(clave, NOMBRE_INICIO)
    except FileNotFoundError:
        pass


def quitar():
    desactivar_inicio()
    CONFIG.unlink(missing_ok=True)
    print("Configuración borrada. Quita también el equipo en el portal y cierra el icono junto al reloj.")


# ---------------------------------------------------------------- Una conexión

class Conexion:
    def __init__(self, agente, solicitud):
        self.agente = agente
        self.id = solicitud["id"]
        self.ip = solicitud["ip"]
        self.solicitud = solicitud
        self.nonce = secrets.token_hex(32)
        self.canal = None
        self.autorizada = False
        self.reto_usado = False
        self.cerrada = False
        self.rechazo = None
        self.captura_visible = True
        self.ventana_protegida = None
        self.ultimo_pulso = time.monotonic()
        self.pantalla = Pantalla()
        self.sonido = None
        self.inicio = None      # cuándo se envió la respuesta al visor
        self.red_dificil = None
        self.transferencia = None
        self.archivos = None
        self.tareas = set()

    def lanzar(self, corrutina):
        """Guarda una referencia a la tarea; sin ella Python podría descartarla a medias."""
        tarea = asyncio.create_task(corrutina)
        self.tareas.add(tarea)
        tarea.add_done_callback(self.tareas.discard)

    async def iniciar(self):
        from aiortc import RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCRtpSender, RTCSessionDescription

        import rutas
        from video import Pista

        self.transferencia = Transferencia(self, self.agente.portapapeles, CARPETA_RECIBIDOS)
        self.archivos = Archivos(self)
        self.saltos = self.agente.elegir_saltos()
        servidores = await rutas.elegir_servidores(self.solicitud["ice"], self.saltos)
        self.pc = RTCPeerConnection(RTCConfiguration([RTCIceServer(**s) for s in servidores]))
        h264 = "h264/90000" in self.solicitud["oferta"].lower()
        self.pista = Pista(self.pantalla, self.avisar_captura, h264)

        @self.pc.on("datachannel")
        def _(canal):
            if canal.label == "datos" and self.transferencia.canal is None:
                self.transferencia.abrir(canal)
                return
            if canal.label == "archivos" and self.archivos.canal is None:
                self.archivos.abrir(canal)
                return
            if self.canal is not None:
                return
            self.canal = canal
            self.agente.saltos_buenos = self.saltos
            canal.on("message", self.recibir)
            canal.on("close", lambda: self.lanzar(self.cerrar("desconectado")))
            self.enviar(t="reto", version=2, nonce=self.nonce, sal=self.agente.config["sal"], vueltas=VUELTAS_PIN)

        @self.pc.on("connectionstatechange")
        async def _():
            if self.pc.connectionState in ("failed", "closed"):
                await self.cerrar("se perdió la conexión")

        self.pista.emisor = self.pc.addTrack(self.pista)
        formatos = ("video/H264" if h264 else "video/VP8", "video/rtx")  # el que produce video.py
        self.pc.getTransceivers()[0].setCodecPreferences(
            [c for c in RTCRtpSender.getCapabilities("video").codecs if c.mimeType in formatos])
        if "\nm=audio" in self.solicitud["oferta"]:
            from sonido import PistaSonido
            self.sonido = PistaSonido()
            self.pc.addTrack(self.sonido)
        # Va después de elegir el formato: aiortc lo decide al recibir la oferta.
        await self.pc.setRemoteDescription(RTCSessionDescription(self.solicitud["oferta"], "offer"))
        if self.saltos:
            rutas.esperar_al_visor(self.pc, self.saltos)
        await self.pc.setLocalDescription(await self.pc.createAnswer())
        respuesta = self.pc.localDescription.sdp
        self.texto_firmado = texto_firmado(self.nonce, self.solicitud["oferta"], respuesta)
        await asyncio.to_thread(self.agente.portal.pedir, "agente_responder",
                                {"id": self.id, "respuesta": respuesta})
        self.inicio = time.monotonic()
        self.lanzar(self.vigilar())
        self.red_dificil = await rutas.red_local_dificil(self.pc)

    async def vigilar(self):
        """Corta si no se completa el acceso a tiempo o si el visor deja de dar señales."""
        inicio = time.monotonic()
        while not self.cerrada:
            await asyncio.sleep(1)
            ahora = time.monotonic()
            if not self.autorizada and ahora - inicio > LIMITE_ACCESO:
                await self.cerrar("no se completó el acceso", "rechazada")
            elif self.autorizada and ahora - self.ultimo_pulso > LIMITE_PULSO:
                await self.cerrar("se perdió la conexión")
            elif self.autorizada:
                self.revisar_permisos()

    def revisar_permisos(self):
        """Avisa cuando Windows va a ignorar los clics por haber una ventana de administrador delante."""
        ventana = permisos.ventana_protegida()
        if ventana == self.ventana_protegida:
            return
        self.ventana_protegida = ventana
        if ventana:
            log.warning("Windows ignora el ratón y el teclado: «%s» está abierta como administrador", ventana)
        else:
            log.info("el ratón y el teclado vuelven a funcionar")
        self.avisar()

    def recuperar_clics(self, punto):
        """Windows está ignorando los clics: anota por qué e intenta devolver el foco a la ventana pulsada."""
        antes = permisos.describir_clic()
        logrado = permisos.recuperar_foco(*punto)
        if self.agente.entrada.ignorados >= 3:  # hay ventana activa, pero Windows tampoco mueve el puntero
            logrado = permisos.ancla.activar()
        log.warning("foco perdido (%s; movimientos perdidos: %s). Recuperado: %s", antes,
                    self.agente.entrada.ignorados, "sí" if logrado else "no")
        self.agente.entrada.mover(*punto)

    async def anotar_clic(self):
        """Deja en el registro cómo quedó Windows tras el clic, para poder encontrar los que se pierden."""
        await asyncio.sleep(0.2)
        log.info("clic: %s", permisos.describir_clic())

    def enviar(self, **mensaje):
        if self.canal and self.canal.readyState == "open":
            self.canal.send(json.dumps(mensaje))

    def avisar_captura(self, visible):
        self.captura_visible = visible
        self.avisar()

    def avisar(self):
        texto = "Conectado"
        if not self.captura_visible:
            texto = "Windows no deja ver la pantalla: puede estar bloqueada o mostrar un aviso de administrador"
        elif self.ventana_protegida:
            texto = (f"Clics bloqueados por Windows: «{self.ventana_protegida}» está abierta como administrador. "
                     "En ese equipo, usa abrir-como-administrador.bat")
        self.enviar(t="aviso", texto=texto)

    async def rechazar(self, motivo):
        self.rechazo = motivo  # si el visor cierra antes que nosotros, el historial conserva el motivo
        self.enviar(t="no", motivo=motivo)
        await asyncio.sleep(0.5)  # da tiempo a que llegue el mensaje
        await self.cerrar(motivo, "rechazada")

    async def comprobar_pin(self, firma):
        clave = bytes.fromhex(self.agente.config["pin"])
        esperada = hmac.new(clave, self.texto_firmado.encode(), "sha256").hexdigest()
        if self.agente.pin_bloqueado():
            return await self.rechazar("Demasiados PIN incorrectos. Espera 15 minutos.")
        if not hmac.compare_digest(esperada.encode(), str(firma).encode()):
            self.agente.fallos_pin.append(time.monotonic())
            log.warning("PIN incorrecto desde %s", self.ip)
            return await self.rechazar("El PIN no es correcto.")
        self.agente.fallos_pin.clear()
        if self.agente.config.get("preguntar"):
            self.enviar(t="espera")
            if not await asyncio.to_thread(preguntar_permiso, self.ip):
                return await self.rechazar("No se aceptó la conexión en el otro equipo.")
        if self.cerrada:
            return
        await self.agente.activar(self)
        import rutas
        rutas.anotar_camino(self.pc)
        self.ultimo_pulso = time.monotonic()
        lista = await self.pantalla.en_hilo(self.pantalla.monitores)
        self.enviar(t="listo", funciones=["portapapeles", "sonido", "archivos"],
                    monitores=[f"Monitor {i + 1} ({m['width']}×{m['height']})" for i, m in enumerate(lista)])
        self.autorizada = self.pista.autorizada = True
        self.pista.despertar()
        # La buena es la del final; esta queda si el equipo se apaga a mitad de la conexión.
        await asyncio.sleep(3)
        if not self.cerrada:
            await self.agente.guardar_vista(self.pantalla.monitor)

    def recibir(self, texto):
        try:
            m = json.loads(texto)
            if self.autorizada and not self.cerrada:
                self.ejecutar(m)
            elif m["t"] == "pin" and not self.reto_usado:
                self.reto_usado = True  # un solo intento por conexión
                self.lanzar(self.comprobar_pin(m["firma"]))
        except Exception:
            log.exception("mensaje ignorado")  # un mensaje malo no debe cortar el control

    def ejecutar(self, m):
        entrada = self.agente.entrada
        self.ultimo_pulso = time.monotonic()
        tipo = m["t"]
        if tipo != "pulso":
            self.pista.despertar(solo_raton=tipo == "mover" and not entrada.arrastrando)
        if tipo in ("mover", "boton"):
            area = self.pantalla.area
            if area is None:
                return
            x, y = (min(1.0, max(0.0, float(m[eje]))) for eje in "xy")
            punto = (area["left"] + min(area["width"] - 1, int(x * area["width"])),
                     area["top"] + min(area["height"] - 1, int(y * area["height"])))
            entrada.mover(*punto)
            if tipo == "boton":
                if m["abajo"] and (entrada.ignorados >= 3 or permisos.foco_perdido()):
                    self.recuperar_clics(punto)
                entrada.boton(int(m["boton"]), bool(m["abajo"]))
                if not m["abajo"]:
                    self.lanzar(self.anotar_clic())
        elif tipo == "rueda":
            entrada.rueda(*(min(2400, max(-2400, int(m[eje]))) for eje in ("dx", "dy")))
        elif tipo == "tecla":
            if m["codigo"] == "Escape" and entrada.pulsadas("Control", "Shift") and permisos.LIMITADO:
                # El Administrador de tareas se abriría como administrador y bloquearía el control.
                if m["abajo"]:
                    self.enviar(t="aviso", texto="Para usar el Administrador de tareas, abre el agente de ese "
                                                 "equipo con abrir-como-administrador.bat")
                return
            entrada.tecla(m["codigo"], bool(m["abajo"]))
        elif tipo == "texto":
            entrada.texto(str(m["texto"])[:10000])
        elif tipo == "video":
            self.pista.ajustar(int(m["fps"]), m["calidad"])
        elif tipo == "sonido":
            if self.sonido:
                self.sonido.activar(bool(m["activo"]))
        elif tipo == "portapapeles":
            self.transferencia.activar(bool(m["activo"]))
        elif tipo == "monitor":
            self.pantalla.monitor = max(0, int(m["indice"]))
        elif tipo == "soltar":
            entrada.soltar_todo()

    async def cerrar(self, detalle, estado="terminada"):
        if self.cerrada:
            return
        self.cerrada = True
        if self.inicio and not self.canal:
            import rutas
            detalle = rutas.explicar(self.red_dificil, rutas.red_del_visor_dificil(self.solicitud["oferta"]),
                                     "turn:" in json.dumps(self.solicitud["ice"]))
            estado = "rechazada"
            log.warning("%s (saltos: %d)", detalle, self.saltos)
            self.agente.saltos_fallidos = (self.saltos, time.monotonic())
        if self.rechazo:
            detalle, estado = self.rechazo, "rechazada"
        if self.autorizada:
            self.agente.entrada.soltar_todo()
        self.agente.olvidar(self)
        if self.transferencia:
            self.transferencia.cerrar()
        if self.archivos:
            self.archivos.cerrar()
        if self.sonido:
            self.sonido.stop()
        await self.pc.close()
        self.pantalla.cerrar()
        await self.agente.informar(self.id, estado, detalle)
        if self.autorizada:
            self.lanzar(self.agente.guardar_vista(self.pantalla.monitor))  # sin hacer esperar a la conexión siguiente


def preguntar_permiso(ip):
    # Sí/No, con icono de pregunta, siempre encima y "No" por defecto. Se cierra sola a los 30 segundos.
    si = 6
    return ctypes.windll.user32.MessageBoxTimeoutW(
        None, f"Alguien quiere ver y controlar este equipo desde {ip}.\n\n¿Lo permites?",
        "Acceso remoto", 0x4 | 0x20 | 0x100 | 0x40000 | 0x10000, 0, 30000) == si


# ---------------------------------------------------------------- Agente

class Agente:
    def __init__(self, config, registro):
        from entrada import Entrada
        from portapapeles import Portapapeles

        self.config = config
        self.registro = registro
        self.portal = Portal(config)
        self.entrada = Entrada()
        self.portapapeles = Portapapeles()
        self.conexiones = set()
        self.activa = None
        self.fallos_pin = []
        self.saltos_buenos = 5      # lo explica rutas.py
        self.saltos_fallidos = None
        self.icono = None
        self.bucle = None
        self.cerrado_a_mano = False
        self.revisar = None  # se activa para buscar actualizaciones sin esperar
        self.estado_actualizacion = "sin comprobar todavía"
        self.turno_vista = asyncio.Lock()

    def pin_bloqueado(self):
        limite = time.monotonic() - BLOQUEO_PIN
        self.fallos_pin = [m for m in self.fallos_pin if m > limite]
        return len(self.fallos_pin) >= MAX_FALLOS_PIN

    async def informar(self, id_sesion, estado, detalle=""):
        try:
            await asyncio.to_thread(self.portal.pedir, "agente_estado",
                                    {"id": id_sesion, "estado": estado, "detalle": detalle})
        except Exception as error:
            log.warning("no se pudo informar al portal: %s", error)

    async def activar(self, conexion):
        """Solo hay una conexión a la vez: la nueva, que ya demostró el PIN, reemplaza a la anterior."""
        if self.activa:
            await self.activa.cerrar("reemplazada por otra conexión")
        self.activa = conexion
        # Evita que el equipo se suspenda mientras lo están usando.
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000003)
        log.info("conectado desde %s", conexion.ip)
        self.mostrar(f"Conectado desde {conexion.ip}", avisar=True)
        conexion.lanzar(self.informar(conexion.id, "activa"))

    def olvidar(self, conexion):
        self.conexiones.discard(conexion)
        if self.activa is conexion:
            self.activa = None
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
            log.info("desconectado")
            self.mostrar("En espera", avisar=True)

    def elegir_saltos(self):
        """Lo que funcionó la última vez o, si el visor está reintentando, lo siguiente a lo que acaba de fallar."""
        import rutas

        if self.saltos_fallidos and time.monotonic() - self.saltos_fallidos[1] < 60:
            return rutas.siguiente(self.saltos_fallidos[0])
        return self.saltos_buenos

    async def atender(self, solicitud):
        # El visor vuelve a llamar cuando no encuentra camino, así que los intentos anteriores ya no sirven.
        for anterior in list(self.conexiones):
            if anterior.inicio and not anterior.canal and time.monotonic() - anterior.inicio > 5:
                await anterior.cerrar("")
        conexion = Conexion(self, solicitud)
        self.conexiones.add(conexion)
        try:
            await conexion.iniciar()
        except Exception:
            log.exception("no se pudo atender la solicitud")
            await conexion.cerrar("error del agente", "rechazada")

    async def bucle_principal(self):
        self.bucle = asyncio.get_running_loop()
        self.fin = asyncio.Event()
        self.revisar = asyncio.Event()
        actualizaciones = None
        threading.Thread(target=self.esperar_reemplazo, daemon=True).start()
        espera, estado, borrado = 4, None, 0
        while not self.fin.is_set():
            try:
                datos = await asyncio.to_thread(self.portal.pedir, "agente_consultar",
                                                {"registro": self.registro.ocupa(), "borrado": borrado})
                espera = datos["esperar"]
                if datos.get("vista") and not self.con_vista():  # el portal guarda una, y aquí se desactivó
                    await self.mandar_vista("")
                if not actualizaciones:
                    self.confirmar_version()
                    actualizaciones = asyncio.create_task(self.vigilar_actualizaciones())
                # Cada petición lleva un número. Se repite hasta que el portal sabe que ya se cumplió.
                if datos.get("borrar_registro", 0) not in (0, borrado):
                    self.registro.vaciar()
                    log.info("registro borrado desde el portal")
                    borrado = datos["borrar_registro"]
                    espera = 1
                nuevo = "En espera"
                if datos["solicitud"]:
                    if self.pin_bloqueado():
                        await self.informar(datos["solicitud"]["id"], "rechazada",
                                            "Demasiados PIN incorrectos. Espera 15 minutos.")
                    elif len(self.conexiones) < 4:
                        asyncio.create_task(self.atender(datos["solicitud"]))
            except Exception as error:
                log.warning("sin contacto con el portal: %s", error)
                nuevo = "Sin contacto con el portal"
                # Un fallo del hosting suele durar poco, y mientras tanto nadie puede conectarse a este equipo.
                espera = 60 if "respondió 401" in str(error) else min(8, espera * 2)
            if nuevo != estado and not self.activa:
                self.mostrar(nuevo)
            estado = nuevo
            try:
                await asyncio.wait_for(self.fin.wait(), espera)
            except TimeoutError:
                pass
        await self.cortar("agente cerrado")

    # --- Vista previa ---

    def con_vista(self):
        # Quien quiere dar permiso antes de cada conexión tampoco querrá que se vea la pantalla sin pedirlo.
        return self.config.get("vista", not self.config.get("preguntar"))

    async def guardar_vista(self, monitor):
        """Manda al portal una imagen pequeña de la pantalla, que reemplaza a la de la conexión anterior."""
        if not self.con_vista():
            return
        async with self.turno_vista:
            try:
                imagen = await asyncio.get_running_loop().run_in_executor(vista.hilo, vista.capturar, monitor)
            except Exception as error:
                log.info("sin vista previa: %s", error)
                return
            if self.con_vista():
                await self.mandar_vista(imagen)

    async def mandar_vista(self, imagen):
        """Una imagen vacía borra la que tenga el portal."""
        try:
            await asyncio.to_thread(self.portal.pedir, "agente_vista", {"imagen": imagen})
        except Exception as error:
            log.debug("vista previa sin enviar: %s", error)  # los portales anteriores al 17 no la conocen

    # --- Actualizaciones ---

    def confirmar_version(self):
        """Se llama tras hablar con el portal. Si falta alguna pieza, no se confirma y vuelve la versión anterior."""
        if actualizar.pendiente(CARPETA_ACTUALIZACION):
            import sonido  # noqa: F401
            import video  # noqa: F401

            actualizar.confirmar(CARPETA_ACTUALIZACION)
            log.info("agente actualizado")
            self.mostrar("Agente actualizado", avisar=True)

    async def vigilar_actualizaciones(self):
        await self.esperar_revision(60)
        while not self.fin.is_set():
            if self.config.get("actualizar", True):
                try:
                    if await self.buscar_actualizacion():
                        return
                except actualizar.Problema as error:
                    self.anotar_actualizacion(f"no se actualiza: {error}")
                except Exception as error:
                    log.warning("no se pudo buscar actualizaciones: %s", error)
                    self.anotar_actualizacion("no se pudo comprobar; se reintentará")
            await self.esperar_revision(REVISAR_CADA)

    async def esperar_revision(self, segundos):
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self.revisar.wait(), segundos)
        self.revisar.clear()

    async def buscar_actualizacion(self):
        """Descarga lo nuevo y lo aplica cuando no haya nadie conectado. Devuelve True si el agente va a cerrarse."""
        try:
            clave = (await asyncio.to_thread(self.portal.pedir, "agente_actualizaciones"))["clave"]
        except RuntimeError:
            clave = ""  # un portal anterior a la versión 15 no la da; con el repositorio público no hace falta
        if not await asyncio.to_thread(actualizar.descargar, clave, CARPETA_ACTUALIZACION, COMO_SERVICIO):
            self.anotar_actualizacion(f"al día, comprobado a las {time.strftime('%H:%M')}")
            return False
        if self.conexiones:
            self.anotar_actualizacion("hay otra lista; se instalará al desconectar")
        while self.conexiones:
            await asyncio.sleep(5)
        if self.fin.is_set() or not self.config.get("actualizar", True):
            return False
        log.info("se cierra para actualizarse")
        actualizar.aplicar_y_salir(CARPETA_ACTUALIZACION, COMO_SERVICIO)
        if not COMO_SERVICIO:
            self.fin.set()
        return True

    def texto_version(self):
        return f"Versión {VERSION}" + (f": {self.estado_actualizacion}" if self.config.get("actualizar", True) else "")

    def anotar_actualizacion(self, texto):
        if texto.split(",")[0] != self.estado_actualizacion.split(",")[0]:
            log.info("actualizaciones: %s", texto)
        self.estado_actualizacion = texto
        if self.icono:
            self.icono.update_menu()

    def esperar_reemplazo(self):
        cierre = kernel32.CreateEventW(None, False, False, EVENTO_CIERRE)
        if cierre and kernel32.WaitForSingleObject(cierre, 0xFFFFFFFF) == 0:
            log.info("otro agente toma el relevo")
            self.bucle.call_soon_threadsafe(self.fin.set)

    async def cortar(self, motivo="cortado desde este equipo"):
        for conexion in list(self.conexiones):
            await conexion.cerrar(motivo)

    # --- Icono junto al reloj ---

    def mostrar(self, texto, avisar=False):
        if not self.icono:
            return
        self.icono.update_menu()  # «Desconectar ahora» solo se puede pulsar si hay alguien conectado
        try:
            self.icono.icon = dibujar_icono(bool(self.activa))
            self.icono.title = f"Acceso remoto: {texto}"
            if avisar:
                self.icono.notify(texto, "Acceso remoto")
        except OSError as error:
            log.debug("sin icono: %s", error)  # no hay barra de tareas; el control no depende de ella

    def ejecutar(self):
        import pystray

        def salir():
            self.cerrado_a_mano = True
            self.bucle.call_soon_threadsafe(self.fin.set)

        def cortar():
            asyncio.run_coroutine_threadsafe(self.cortar(), self.bucle)

        def guardar(ajuste, valor):
            self.config[ajuste] = valor
            temporal = CONFIG.with_suffix(".tmp")
            temporal.write_text(json.dumps(self.config, indent=2), encoding="utf-8")
            os.replace(temporal, CONFIG)

        def cambiar_vista():
            guardar("vista", not self.con_vista())
            log.info("vista previa en el portal: %s", "sí" if self.config["vista"] else "no")

        def cambiar_actualizar():
            guardar("actualizar", not self.config.get("actualizar", True))
            log.info("actualizaciones automáticas: %s", "sí" if self.config["actualizar"] else "no")
            if self.config["actualizar"]:
                self.estado_actualizacion = "comprobando…"
                if self.revisar:
                    self.bucle.call_soon_threadsafe(self.revisar.set)

        self.icono = pystray.Icon("AccesoRemoto", dibujar_icono(False), "Acceso remoto", pystray.Menu(
            pystray.MenuItem("Desconectar ahora", cortar, enabled=lambda _: bool(self.activa)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Actualizar automáticamente", cambiar_actualizar,
                             checked=lambda _: self.config.get("actualizar", True)),
            pystray.MenuItem(lambda _: self.texto_version(), None, enabled=False),
            pystray.MenuItem("Vista previa en el portal", cambiar_vista, checked=lambda _: self.con_vista()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Cerrar hasta reiniciar" if COMO_SERVICIO else "Salir", salir)))

        def trabajo():
            try:
                # El bucle normal de Windows gasta el triple en cada paquete, y con mucho movimiento son miles por segundo.
                asyncio.run(self.bucle_principal(), loop_factory=asyncio.SelectorEventLoop)
            except Exception:
                log.exception("el agente se detuvo")
            finally:
                self.icono.stop()

        def preparado(icono):
            threading.Thread(target=trabajo, daemon=True).start()
            while not icono.visible:
                try:
                    icono.visible = True
                except OSError:
                    time.sleep(5)  # en la pantalla de inicio de sesión todavía no hay barra de tareas

        self.icono.run(preparado)


def dibujar_icono(activo):
    from PIL import Image, ImageDraw
    imagen = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    lapiz = ImageDraw.Draw(imagen)
    lapiz.rounded_rectangle((4, 8, 60, 46), 6, fill="#c0392b" if activo else "#0b6b5d")
    lapiz.rectangle((26, 46, 38, 54), fill="#8a97a3")
    lapiz.rectangle((16, 54, 48, 58), fill="#8a97a3")
    return imagen


def mostrar_error(texto):
    ctypes.windll.user32.MessageBoxW(None, texto, "Acceso remoto", 0x30 | 0x40000)


kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.CreateMutexW.restype = kernel32.CreateEventW.restype = ctypes.c_void_p
kernel32.CloseHandle.argtypes = kernel32.SetEvent.argtypes = [ctypes.c_void_p]
kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
EVENTO_CIERRE = "Local\\AccesoRemotoCerrar"


def ser_el_unico(reemplazar):
    """Reserva el puesto de agente. Con reemplazar, pide antes al que esté abierto que se cierre."""
    for _ in range(40):
        puesto = kernel32.CreateMutexW(None, False, "Local\\AccesoRemotoAgente")
        # Si el otro agente es de administrador, Windows niega el acceso y no se obtiene el puesto.
        if puesto and ctypes.get_last_error() != 183:
            return True
        if puesto:
            kernel32.CloseHandle(puesto)
        if not reemplazar:
            return False
        pedir_cierre()
        time.sleep(0.5)
    return False


def pedir_cierre():
    evento = kernel32.CreateEventW(None, False, False, EVENTO_CIERRE)
    if evento:
        kernel32.SetEvent(evento)
        kernel32.CloseHandle(evento)


def main():
    orden = sys.argv[1] if len(sys.argv) > 1 else ""
    if orden == "configurar":
        return configurar()
    if orden == "quitar":
        return quitar()
    escritorio.activo = COMO_SERVICIO
    if COMO_SERVICIO and not ser_el_unico(True):
        sys.exit("hay otro agente abierto")
    if not CONFIG.exists():
        return mostrar_error("Este usuario de Windows todavía no tiene el agente configurado. Abre instalar.bat.")
    if not COMO_SERVICIO and not ser_el_unico(orden == "reemplazar"):
        return mostrar_error("El agente ya está abierto. Busca su icono junto al reloj; puede estar dentro de la flecha ^.")
    registro = Registro(CARPETA / "agente.log", encoding="utf-8")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", handlers=[registro])
    logging.getLogger("aioice").setLevel(logging.WARNING)
    log.info("agente abierto, versión %s (%s)", VERSION,
             "con permisos limitados" if permisos.LIMITADO else "sin límites de permisos")
    agente = Agente(json.loads(CONFIG.read_text(encoding="utf-8")), registro)
    agente.ejecutar()
    if COMO_SERVICIO:
        sys.exit(CODIGO_CERRADO if agente.cerrado_a_mano else 0)


if __name__ == "__main__":
    main()
