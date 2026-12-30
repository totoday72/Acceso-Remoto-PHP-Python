"""Ayuda a que los dos equipos encuentren un camino directo a través de sus routers.

Un router solo deja entrar lo que viene de una dirección a la que ya se envió algo. Algunos, además, si reciben un paquete
que no esperaban, cambian el puerto de salida que el otro equipo ya conocía y la conexión falla. El agente siempre está
listo antes que el navegador, así que sus paquetes llegaban demasiado pronto.

Por eso primero manda paquetes que cruzan su propio router pero caducan antes de llegar al otro, y empieza de verdad cuando
llama el navegador.
"""
import asyncio
import contextlib
import logging
import re
import socket
from ipaddress import ip_address

from aioice import stun
from aioice.ice import server_reflexive_candidate

log = logging.getLogger("rutas")

# Routers que cruza un paquete antes de caducar. Pocos no salen de una red grande y muchos llegan al otro router si está
# cerca, así que en cada reintento se prueba el siguiente. Con 0 se empieza sin esperar al navegador.
SALTOS = (5, 2, 0)
ESPERA = 6       # segundos que se espera la llamada del navegador antes de empezar de todas formas
ESPERA_TURN = 2  # segundos de ventaja que se da al camino directo antes de abrir el del servidor TURN
VENTAJA = 1      # segundos que se espera la llamada directa cuando ya llegó la del servidor TURN
PAQUETE = bytes(stun.Message(message_method=stun.Method.BINDING, message_class=stun.Class.INDICATION))
OTRO_STUN = ("stun.cloudflare.com", 3478)  # para comparar con el primero; visor.js usa el mismo


def conexion_ice(pc):
    """La parte de aiortc que busca el camino. No es pública; la versión está fijada en requirements.txt."""
    return pc.getTransceivers()[0].sender.transport.transport._connection


def siguiente(saltos):
    return SALTOS[(SALTOS.index(saltos) + 1) % len(SALTOS)]


def esperar_al_visor(pc, saltos):
    """Hace que se espere la llamada del navegador. Va entre setRemoteDescription y setLocalDescription."""
    ice = conexion_ice(pc)
    empezar = ice.connect

    async def connect():
        reloj = asyncio.get_running_loop().time
        inicio, retransmision = reloj(), False
        limite = inicio + ESPERA
        while not llamada_directa(ice) and not ice._closing and reloj() < limite:
            if ice._early_checks:  # llama por su servidor TURN: el camino directo tiene un segundo para aparecer
                limite = min(limite, reloj() + VENTAJA)
            abrir_paso(ice, saltos)
            if not retransmision and reloj() > inicio + ESPERA_TURN:
                abrir_retransmision(ice)
                retransmision = True
            for _ in range(10):
                await asyncio.sleep(0.05)
                if llamada_directa(ice) or ice._closing:
                    break
        # Gana la primera que se responda, así que las directas van delante.
        llamadas = sorted(ice._early_checks, key=lambda llamada: not es_directa(ice, llamada))
        ice._early_checks.clear()
        ice._early_checks.extend(llamadas)
        await empezar()

    ice.connect = connect


def es_directa(ice, llamada):
    _, origen, protocolo = llamada
    return protocolo.local_candidate.type != "relay" and not any(
        c.type == "relay" and (c.host, c.port) == origen for c in ice._remote_candidates)


def llamada_directa(ice):
    return any(es_directa(ice, llamada) for llamada in ice._early_checks)


def abrir_retransmision(ice):
    """Pide al servidor TURN que deje pasar lo que llegue de las direcciones públicas del visor."""
    for protocolo in ice._protocols:
        if protocolo.local_candidate.type == "relay":
            for direccion, puerto in destinos(ice):
                protocolo.transport.sendto(PAQUETE, (direccion, puerto))


def destinos(ice):
    publicos = {(c._network_host, c.port) for c in ice._remote_candidates}
    return [d for d in publicos if ip_address(d[0]).version == 4 and ip_address(d[0]).is_global]


async def elegir_servidores(servidores, saltos):
    """Deja un solo servidor TURN, que es lo que usa aiortc: el que funcione en la red de este equipo."""
    urls = [(s, u) for s in servidores for u in ([s["urls"]] if isinstance(s["urls"], str) else s["urls"])]
    por_tcp = [(s, u) for s, u in urls if u.startswith("turn") and u.endswith("=tcp")]
    udp = next((u for _, u in urls if u.startswith("turn:") and not u.endswith("=tcp")), "")
    datos = re.match(r"turn:([^:?]+)(?::(\d+))?", udp)
    if not por_tcp or (datos and await responde_udp(datos[1], int(datos[2] or 3478))):
        return servidores
    # Esta red cierra UDP. Se entra por el puerto de las webs y, en el segundo intento, sin TLS por si algo lo intercepta.
    # Tampoco se deja ningún STUN: también va por UDP y solo haría esperar.
    cifrados = [par for par in por_tcp if re.match(r"turns:.*:443\b", par[1])]
    sencillos = [par for par in por_tcp if par[1].startswith("turn:")]
    servidor, url = ((sencillos or cifrados) if saltos == 2 else (cifrados or sencillos) or por_tcp)[0]
    log.info("esta red no deja pasar UDP; se usa %s", url)
    return [servidor | {"urls": url}]


async def responde_udp(host, puerto):
    """Pregunta algo a un servidor TURN, que también contesta como STUN. En una red normal tarda lo que un ping."""
    llegada = asyncio.get_running_loop().create_future()

    class Pregunta(asyncio.DatagramProtocol):
        def datagram_received(self, datos, origen):
            if not llegada.done():
                llegada.set_result(True)

    try:
        canal, _ = await asyncio.get_running_loop().create_datagram_endpoint(Pregunta, remote_addr=(host, puerto))
    except OSError:  # sin DNS o sin red
        return False
    try:
        for _ in range(3):  # puede perderse alguno
            canal.sendto(bytes(stun.Message(message_method=stun.Method.BINDING, message_class=stun.Class.REQUEST)))
            with contextlib.suppress(asyncio.TimeoutError):
                return await asyncio.wait_for(asyncio.shield(llegada), 0.5)
        return False
    finally:
        canal.close()


def abrir_paso(ice, saltos):
    """Manda a cada dirección pública del visor un paquete que caduca por el camino."""
    for protocolo in ice._protocols:
        canal = protocolo.transport.get_extra_info("socket")
        if canal is None or canal.family != socket.AF_INET:
            continue
        with contextlib.suppress(OSError):  # sin esa red, o Windows no deja cambiarlo
            normal = canal.getsockopt(socket.IPPROTO_IP, socket.IP_TTL)
            canal.setsockopt(socket.IPPROTO_IP, socket.IP_TTL, saltos)
            try:
                for destino in destinos(ice):
                    canal._sock.sendto(PAQUETE, destino)
            finally:
                canal.setsockopt(socket.IPPROTO_IP, socket.IP_TTL, normal)


async def red_local_dificil(pc):
    """Indica si el router de este equipo usa un puerto distinto para cada destino. None si no se pudo saber."""
    ice = conexion_ice(pc)
    dudas = True
    for protocolo in list(ice._protocols):
        vistos = [c for c in ice._local_candidates
                  if c.type == "srflx" and c.related_port == protocolo.local_candidate.port]
        if not vistos:
            continue
        with contextlib.suppress(Exception):
            otro, _ = await asyncio.wait_for(server_reflexive_candidate(protocolo, OTRO_STUN), 5)
            if otro.host == vistos[0].host and otro.port != vistos[0].port:
                return True
            dudas = False
    return None if dudas else False


def red_del_visor_dificil(oferta):
    """Lo mismo para la red del navegador, que preguntó a dos servidores. None si ninguno le contestó."""
    primera = re.split(r"^m=", oferta, flags=re.M)[1]
    puertos = {}
    publicas = re.findall(r"^a=candidate:\S+ 1 udp \d+ (\S+) (\d+) typ srflx(.*)$", primera, re.M | re.I)
    for direccion, puerto, resto in publicas:
        red = re.search(r"network-id (\d+)", resto)
        puertos.setdefault((direccion, red and red[1]), set()).add(puerto)
    return any(len(p) > 1 for p in puertos.values()) if puertos else None


def explicar(local, visor, con_turn):
    """El motivo que se enseña en el historial del portal cuando no hubo camino."""
    if con_turn:
        return "sin camino entre las dos redes, tampoco por el servidor TURN"
    culpables = [nombre for nombre, dificil in (("la de este equipo", local), ("la del navegador", visor)) if dificil]
    if culpables:
        return f"sin camino directo: {' y '.join(culpables)} es una red que necesita un servidor TURN"
    mudas = [nombre for nombre, dificil in (("este equipo", local), ("el navegador", visor)) if dificil is None]
    if mudas:
        return f"sin camino directo: {' y '.join(mudas)} no pudo averiguar su dirección pública"
    return "sin camino directo entre las dos redes"


def anotar_camino(pc):
    """Deja en el registro por dónde va la conexión."""
    for par in conexion_ice(pc)._nominated.values():
        tipos = (par.local_candidate.type, par.remote_candidate.type)
        log.info("camino %s (%s, %s)", "por el servidor TURN" if "relay" in tipos else "directo", *tipos)
