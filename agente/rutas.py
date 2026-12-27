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
        fin = asyncio.get_running_loop().time() + ESPERA
        while not ice._early_checks and not ice._closing and asyncio.get_running_loop().time() < fin:
            abrir_paso(ice, saltos)
            for _ in range(10):
                await asyncio.sleep(0.05)
                if ice._early_checks or ice._closing:
                    break
        await empezar()

    ice.connect = connect


def abrir_paso(ice, saltos):
    """Manda a cada dirección pública del visor un paquete que caduca por el camino."""
    paquete = bytes(stun.Message(message_method=stun.Method.BINDING, message_class=stun.Class.INDICATION))
    destinos = {(c._network_host, c.port) for c in ice._remote_candidates}
    for protocolo in ice._protocols:
        canal = protocolo.transport.get_extra_info("socket")
        if canal is None or canal.family != socket.AF_INET:
            continue
        with contextlib.suppress(OSError):  # sin esa red, o Windows no deja cambiarlo
            normal = canal.getsockopt(socket.IPPROTO_IP, socket.IP_TTL)
            canal.setsockopt(socket.IPPROTO_IP, socket.IP_TTL, saltos)
            try:
                for destino in destinos:
                    if ip_address(destino[0]).version == 4 and ip_address(destino[0]).is_global:
                        canal._sock.sendto(paquete, destino)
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


def explicar(local, visor):
    """El motivo que se enseña en el historial del portal cuando no hubo camino."""
    culpables = [nombre for nombre, dificil in (("la de este equipo", local), ("la del navegador", visor)) if dificil]
    if culpables:
        return f"sin camino directo: {' y '.join(culpables)} es una red que necesita un servidor TURN"
    mudas = [nombre for nombre, dificil in (("este equipo", local), ("el navegador", visor)) if dificil is None]
    if mudas:
        return f"sin camino directo: {' y '.join(mudas)} no pudo averiguar su dirección pública"
    return "sin camino directo entre las dos redes"
