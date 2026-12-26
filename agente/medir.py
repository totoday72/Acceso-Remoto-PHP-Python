"""Mide qué formas de capturar y codificar la pantalla funcionan en este equipo y cuánto procesador gastan.

No se conecta a nada ni guarda imágenes. Cada prueba va en un proceso aparte para que un fallo no pare las demás.
"""
import os
import platform
import subprocess
import sys
import time
from fractions import Fraction
from pathlib import Path

SEGUNDOS = 3
CODIFICADORES = {
    "libvpx": {"deadline": "realtime", "cpu-used": "-16", "static-thresh": "100", "lag-in-frames": "0"},
    "h264_qsv": {"preset": "veryfast", "async_depth": "1"},
    "h264_nvenc": {"preset": "p1", "tune": "ull"},
    "h264_amf": {"usage": "ultralowlatency"},
    "h264_mf": {"hw_encoding": "1"},
}


def repetir(paso, por_segundo=15):
    """Repite el paso al ritmo de una conexión real y devuelve el gasto como % de todo el procesador."""
    veces, inicio, cpu = 0, time.perf_counter(), time.process_time()
    trabajo = 0.0
    while time.perf_counter() - inicio < SEGUNDOS:
        t = time.perf_counter()
        paso()
        trabajo += time.perf_counter() - t
        veces += 1
        time.sleep(max(0, inicio + veces / por_segundo - time.perf_counter()))
    pasado = time.perf_counter() - inicio
    gasto = (time.process_time() - cpu) / pasado / os.cpu_count() * 100
    return f"{gasto:5.1f} % de CPU, {trabajo / veces * 1000:5.1f} ms por imagen, {veces / pasado:4.1f} por segundo"


def captura_normal():
    import entrada  # noqa: F401  (ajusta la escala de la pantalla)
    import mss
    camara = mss.MSS()
    monitor = camara.monitors[1]
    print(f"{monitor['width']}x{monitor['height']}", end="  ")
    return repetir(lambda: camara.grab(monitor))


def captura_tarjeta():
    import av.filter
    grafo = av.filter.Graph()
    pasos = [grafo.add("ddagrab", "framerate=15"), grafo.add("hwdownload"), grafo.add("format", "bgra"),
             grafo.add("buffersink")]
    for a, b in zip(pasos, pasos[1:]):
        a.link_to(b)
    grafo.configure()
    return repetir(lambda: pasos[-1].pull())


def captura_colores():
    """La captura completa del agente: la tarjeta entrega la imagen con los colores ya convertidos."""
    import entrada  # noqa: F401
    from pantalla import Pantalla
    pantalla = Pantalla()
    if pantalla.capturar(2560).cuadro is None:
        raise RuntimeError("la tarjeta no convierte los colores")
    return repetir(lambda: pantalla.capturar(2560))


def codificar(nombre):
    import av
    import numpy as np
    formato = "yuv420p" if nombre == "libvpx" else "nv12"
    pixeles = np.random.default_rng(1).integers(0, 255, (68, 120, 4), np.uint8).repeat(16, 0).repeat(16, 1)[:1080]
    cuadros = [av.VideoFrame.from_ndarray(np.roll(pixeles, 8 * i, 0), format="bgra").reformat(format=formato)
               for i in range(8)]
    codec = av.CodecContext.create(nombre, "w")
    codec.width, codec.height, codec.pix_fmt, codec.bit_rate = 1920, 1080, formato, 3_000_000
    codec.time_base, codec.framerate, codec.max_b_frames = Fraction(1, 15), 15, 0
    codec.options = CODIFICADORES[nombre]
    cuenta = [0, 0]

    def paso():
        cuadro = cuadros[cuenta[0] % 8]
        cuadro.pts, cuadro.time_base = cuenta[0], Fraction(1, 15)
        cuenta[0] += 1
        cuenta[1] += sum(p.size for p in codec.encode(cuadro))

    texto = repetir(paso)
    return texto if cuenta[1] else "no produjo vídeo"


def probar(argumentos):
    try:
        r = subprocess.run([sys.executable, __file__, *argumentos], capture_output=True, text=True, timeout=40,
                           errors="replace")
    except subprocess.TimeoutExpired:
        return "no respondió"
    lineas = (r.stdout if r.returncode == 0 else r.stderr).strip().splitlines()
    return lineas[-1][:150] if lineas and r.returncode == 0 else f"no disponible ({lineas[-1][:110] if lineas else r.returncode})"


def main():
    if len(sys.argv) > 1:
        print({"normal": captura_normal, "tarjeta": captura_tarjeta, "colores": captura_colores}[sys.argv[2]]() if sys.argv[1] == "captura"
              else codificar(sys.argv[2]))
        return
    print("Midiendo. Tarda menos de un minuto; mientras, mueve alguna ventana.\n")
    informe = [f"Windows {platform.version()}, {os.cpu_count()} hilos, {platform.processor()}"]
    print(informe[0])
    pruebas = [("captura", "normal"), ("captura", "tarjeta"), ("captura", "colores")] + [("codificar", n) for n in CODIFICADORES]
    for prueba in pruebas:
        informe.append(f"{' '.join(prueba):22} {probar(prueba)}")
        print(informe[-1], flush=True)
    archivo = Path(__file__).with_name("rendimiento.txt")
    archivo.write_text("\n".join(informe), encoding="utf-8")
    print(f"\nGuardado en {archivo}")


if __name__ == "__main__":
    main()
