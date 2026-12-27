'use strict';

const $ = (id) => document.getElementById(id);
const { equipo, csrf } = $('visor').dataset;
const video = $('pantalla');

let pc = null;
let canal = null;
let listo = false;
let intento = 0; // cambia en cada conexión para descartar lo que llegue de una anterior
let pulso = null;
const pulsadas = new Set(); // teclas que el otro equipo tiene pulsadas ahora mismo

const esperar = (ms) => new Promise((r) => setTimeout(r, ms));
const hex = (b) => [...new Uint8Array(b)].map((n) => n.toString(16).padStart(2, '0')).join('');
const deHex = (s) => Uint8Array.from(s.match(/../g), (n) => parseInt(n, 16));

function enviar(mensaje) {
  if (!listo || canal?.readyState !== 'open') return;
  if (mensaje.t === 'soltar') pulsadas.clear();
  if (mensaje.t === 'tecla') pulsadas[mensaje.abajo ? 'add' : 'delete'](mensaje.codigo);
  canal.send(JSON.stringify(mensaje));
}

/** Muestra un mensaje arriba durante unos segundos. */
let borrarAviso = null;
function avisar(texto, segundos = 5) {
  clearTimeout(borrarAviso);
  $('estado').textContent = texto;
  borrarAviso = setTimeout(() => { if (listo) $('estado').textContent = 'Conectado'; }, segundos * 1000);
}

async function api(accion, cuerpo) {
  const r = await fetch(`api.php?a=${accion}`, cuerpo && {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-CSRF': csrf },
    body: JSON.stringify(cuerpo),
  });
  const datos = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(datos.error || `El servidor respondió con el error ${r.status}`);
  return datos;
}

function terminar(motivo) {
  intento++;
  listo = false;
  clearInterval(pulso);
  pc?.close();
  pc = canal = null;
  video.srcObject = $('sonido').srcObject = null;
  pulsadas.clear();
  clearTimeout(borrarAviso);
  portapapeles.cerrar();
  archivos.cerrar();
  tactil.cerrar();
  teclado.mostrar(false);
  video.hidden = $('acciones').hidden = true;
  $('acceso').hidden = false;
  $('conectar').disabled = false;
  $('estado').textContent = '';
  $('error').textContent = motivo || '';
  $('error').hidden = !motivo;
  if (document.fullscreenElement) document.exitFullscreen();
  $('pin').focus();
}

// --- PIN ---
// El PIN nunca se envía. Se demuestra que se conoce firmando con él un reto del agente junto con las
// huellas de cifrado de ambos lados, así la prueba solo vale para esta conexión.

function huellas(...sdps) {
  const lineas = sdps.flatMap((s) => s.match(/^a=fingerprint:.*$/gm) || []).map((l) => l.trim().toLowerCase());
  return [...new Set(lineas)].sort().join('\n');
}

/** Las huellas de cada lado por separado, para que nadie en medio pueda colar las suyas mezcladas con las buenas. */
function textoFirmado(reto, oferta, respuesta) {
  // Los agentes anteriores a la versión 7 esperan todas las huellas juntas.
  if (reto.version !== 2) return `${reto.nonce}\n${huellas(oferta, respuesta)}`;
  return `v2\n${reto.nonce}\nvisor\n${huellas(oferta)}\nagente\n${huellas(respuesta)}`;
}

async function firmarReto(pin, reto, oferta, respuesta) {
  // Con menos vueltas, un equipo falso podría averiguar el PIN a partir de la firma mucho más rápido.
  if (!(reto.vueltas >= 600000)) throw new Error('El equipo respondió de forma extraña y no se envió el PIN.');
  const codificar = (t) => new TextEncoder().encode(t);
  const base = await crypto.subtle.importKey('raw', codificar(pin), 'PBKDF2', false, ['deriveBits']);
  const bits = await crypto.subtle.deriveBits(
    { name: 'PBKDF2', hash: 'SHA-256', salt: deHex(reto.sal), iterations: reto.vueltas }, base, 256);
  const clave = await crypto.subtle.importKey('raw', bits, { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']);
  return hex(await crypto.subtle.sign('HMAC', clave, codificar(textoFirmado(reto, oferta, respuesta))));
}

// --- Conexión ---

// Un segundo servidor STUN: si cada uno ve un puerto distinto, esta red necesita un servidor TURN. Lo comprueba rutas.py.
const OTRO_STUN = { urls: 'stun:stun.cloudflare.com:3478' };

const INTENTOS = 3;
const SIN_CAMINO = `No se encontró un camino directo entre los dos equipos tras ${INTENTOS} intentos. En un minuto verás el `
  + 'motivo en «Últimas conexiones». Si dice que hace falta un servidor TURN, mira el README.';

async function conectar(pin, vez = 1) {
  const yo = ++intento;
  const vigente = () => yo === intento;
  $('error').hidden = true;
  $('conectar').disabled = true;
  $('estado').textContent = vez > 1 ? `Probando otra vez (${vez} de ${INTENTOS})…` : 'Preparando la conexión…';

  const { ice } = await api('ice');
  if (!vigente()) return;
  // Se firman los textos tal como viajaron: el navegador cambia los suyos al procesarlos.
  let oferta = '';
  let respuesta = '';
  const conexion = pc = new RTCPeerConnection({ iceServers: [...ice, OTRO_STUN] });
  const receptor = pc.addTransceiver('video', { direction: 'recvonly' }).receiver;
  if ('jitterBufferTarget' in receptor) receptor.jitterBufferTarget = 0;
  const receptorSonido = pc.addTransceiver('audio', { direction: 'recvonly' }).receiver;
  if ('jitterBufferTarget' in receptorSonido) receptorSonido.jitterBufferTarget = 60;
  pc.ontrack = (e) => {
    // Van en flujos separados para que el navegador no retrase la imagen esperando al sonido.
    (e.track.kind === 'audio' ? $('sonido') : video).srcObject = new MediaStream([e.track]);
  };
  pc.onconnectionstatechange = () => {
    if (!vigente()) return;
    if (conexion.connectionState === 'failed') sinCamino();
  };
  // Un camino distinto puede funcionar aunque este no: cada intento usa puertos nuevos.
  let avanzado = false; // el otro equipo ya contestó por el canal directo
  const sinCamino = () => {
    if (avanzado) terminar('Se perdió la conexión con el otro equipo.');
    else if (vez >= INTENTOS) terminar(SIN_CAMINO);
    else {
      terminar();
      conectar(pin, vez + 1).catch((error) => { if (yo + 2 === intento) terminar(error.message); });
    }
  };

  canal = pc.createDataChannel('control');
  portapapeles.abrir(pc.createDataChannel('datos'));
  archivos.abrir(pc.createDataChannel('archivos'));
  canal.onclose = () => { if (vigente()) terminar('Se cerró la conexión.'); };
  canal.onmessage = async (e) => {
    const m = JSON.parse(e.data);
    if (!vigente()) return;
    if (m.t === 'reto') {
      avanzado = true;
      $('estado').textContent = 'Comprobando el PIN…';
      try {
        const firma = await firmarReto(pin, m, oferta, respuesta);
        if (vigente()) canal.send(JSON.stringify({ t: 'pin', firma }));
      } catch (error) {
        if (vigente()) terminar(error.message);
      }
    } else if (m.t === 'espera') {
      $('estado').textContent = 'Esperando a que acepten en el otro equipo…';
    } else if (m.t === 'no') {
      terminar(m.motivo);
    } else if (m.t === 'listo') {
      empezar(m);
    } else if (m.t === 'aviso') {
      $('estado').textContent = m.texto;
    }
  };

  // Sin «stereo=1» el navegador mezcla el sonido en un solo canal.
  const inicial = await pc.createOffer();
  await pc.setLocalDescription({ type: 'offer', sdp: inicial.sdp.replace('useinbandfec=1', 'useinbandfec=1;stereo=1') });
  // Se manda todo en un solo mensaje, así que se espera a tener las rutas de red (3 s como mucho).
  const limiteRed = Date.now() + 3000;
  while (conexion.iceGatheringState !== 'complete' && Date.now() < limiteRed) await esperar(50);
  if (!vigente()) return;

  oferta = conexion.localDescription.sdp;
  const { id } = await api('solicitar', { equipo: Number(equipo), oferta });
  if (!vigente()) return;
  $('estado').textContent = 'Llamando al equipo…';

  const limite = Date.now() + 45000;
  while (Date.now() < limite) {
    await esperar(1000);
    if (!vigente()) return;
    const r = await api(`respuesta&id=${id}`);
    if (!vigente()) return;
    if (r.respuesta) {
      $('estado').textContent = 'Conectando…';
      respuesta = r.respuesta;
      await conexion.setRemoteDescription({ type: 'answer', sdp: respuesta });
      await esperar(12000);
      if (vigente() && conexion.connectionState !== 'connected') sinCamino();
      return;
    }
    if (r.estado === 'rechazada' || r.estado === 'terminada') throw new Error(r.detalle || 'El equipo rechazó la conexión.');
  }
  throw new Error('El equipo no respondió. Comprueba que esté encendido y con el agente abierto.');
}

function empezar({ monitores, funciones = [] }) {
  listo = true;
  portapapeles.disponible = funciones.includes('portapapeles'); // los agentes anteriores a la versión 6 no lo tienen
  archivos.disponible = funciones.includes('archivos'); // desde la versión 17
  $('pin').value = '';
  $('estado').textContent = 'Conectado';
  $('acceso').hidden = true;
  video.hidden = $('acciones').hidden = false;
  $('monitor').replaceChildren(...monitores.map((nombre, i) => new Option(nombre, i)));
  $('monitor').hidden = monitores.length < 2;
  ponerFlechas();
  teclado.mostrar(true);
  enviarImagen();
  enviarSonido();
  enviarCompartir();
  pulso = setInterval(() => enviar({ t: 'pulso' }), 3000);
  video.play().catch(() => {});
  video.focus();
  if (location.hash === '#archivos') archivos.abrirVentana(); // se llegó con el botón Archivos de la lista
}

$('acceso').addEventListener('submit', (e) => {
  e.preventDefault();
  const n = intento + 1;
  conectar($('pin').value).catch((error) => { if (n === intento) terminar(error.message); });
});

// --- Ratón ---

/** Convierte la posición del ratón a una fracción (0 a 1) de la pantalla remota, sin las franjas negras. */
function posicion(e) {
  const caja = video.getBoundingClientRect();
  const escala = Math.min(caja.width / video.videoWidth, caja.height / video.videoHeight);
  const ancho = video.videoWidth * escala;
  const alto = video.videoHeight * escala;
  const x = (e.clientX - caja.left - (caja.width - ancho) / 2) / ancho;
  const y = (e.clientY - caja.top - (caja.height - alto) / 2) / alto;
  if (!Number.isFinite(x) || !Number.isFinite(y)) return null;
  return { x: Math.min(1, Math.max(0, x)), y: Math.min(1, Math.max(0, y)) };
}

let ultimoMovimiento = null;
video.addEventListener('pointermove', (e) => {
  if (e.pointerType === 'touch') return; // de los dedos se encarga tactil.js
  const p = posicion(e);
  if (!p) return;
  if (!ultimoMovimiento) {
    requestAnimationFrame(() => {
      if (ultimoMovimiento) enviar({ t: 'mover', ...ultimoMovimiento });
      ultimoMovimiento = null;
    });
  }
  ultimoMovimiento = p;
});

function boton(e, abajo) {
  e.preventDefault();
  const p = posicion(e);
  if (!p) return;
  ultimoMovimiento = null;
  enviar({ t: 'boton', boton: e.button, abajo, ...p });
}
// Con el ratón, pulsar un segundo botón sin soltar el primero solo genera eventos "mouse", no "pointer".
video.addEventListener('mousedown', (e) => { video.focus(); boton(e, true); });
video.addEventListener('mouseup', (e) => boton(e, false));
video.addEventListener('pointerdown', (e) => { if (e.pointerType !== 'touch') video.setPointerCapture(e.pointerId); });
video.addEventListener('contextmenu', (e) => e.preventDefault());
video.addEventListener('wheel', (e) => {
  e.preventDefault();
  const unidad = e.deltaMode === 1 ? 40 : e.deltaMode === 2 ? 800 : 1.2;
  enviar({ t: 'rueda', dx: Math.round(e.deltaX * unidad), dy: Math.round(-e.deltaY * unidad) });
}, { passive: false });

// --- Teclado ---
// Se envía la tecla física, no la letra: el equipo remoto la interpreta con su propia distribución,
// y así funcionan las tildes, la ñ y AltGr.

video.addEventListener('keydown', (e) => {
  // Al pegar no se cancela la tecla: así el navegador entrega lo copiado aquí sin pedir permiso.
  if (portapapeles.empiezaPegado(e)) return;
  e.preventDefault();
  portapapeles.enOrden({ t: 'tecla', codigo: e.code, abajo: true });
});
video.addEventListener('keyup', (e) => {
  e.preventDefault();
  portapapeles.enOrden({ t: 'tecla', codigo: e.code, abajo: false });
});
video.addEventListener('blur', () => enviar({ t: 'soltar' }));
window.addEventListener('blur', () => enviar({ t: 'soltar' }));

// --- Calidad y cuadros por segundo ---

const imagen = () => ({
  fps: Number(document.querySelector('#imagen [name=fps]').value),
  calidad: document.querySelector('#imagen [name=calidad]').value,
});

function enviarImagen() {
  enviar({ t: 'video', ...imagen() });
}

$('imagen').addEventListener('change', () => {
  enviarImagen();
  api('imagen', { equipo: Number(equipo), ...imagen() })
    .catch((error) => { $('estado').textContent = `No se guardó el ajuste: ${error.message}`; });
  video.focus();
});

// --- Sonido y portapapeles: se recuerda en este navegador si están activados ---

function enviarSonido() {
  enviar({ t: 'sonido', activo: $('oir').checked });
  $('sonido').muted = !$('oir').checked;
  if ($('oir').checked) {
    $('sonido').play().catch((error) => {
      if (error.name === 'NotAllowedError') avisar('El navegador bloqueó el sonido. Desmarca y marca «Sonido».', 10);
    });
  }
}

function enviarCompartir() {
  enviar({ t: 'portapapeles', activo: $('compartir').checked });
  portapapeles.olvidar(); // mientras no se comparte, cualquiera de los dos equipos puede copiar otra cosa
  if ($('compartir').checked) portapapeles.llevar();
}

for (const [id, accion] of [['oir', enviarSonido], ['compartir', enviarCompartir]]) {
  $(id).checked = localStorage.getItem(id) !== 'no';
  $(id).addEventListener('change', () => {
    localStorage.setItem(id, $(id).checked ? 'si' : 'no');
    accion();
    video.focus();
  });
}

// --- Flechas para cambiar de monitor en pantalla completa ---
// Aparecen al acercar el ratón a un lado, para no tapar la imagen mientras se trabaja.

const flechas = [[$('anterior'), -1], [$('siguiente'), 1]];

/** Deja solo las que llevan a un monitor que existe. */
function ponerFlechas() {
  const { options, selectedIndex } = $('monitor');
  for (const [flecha, paso] of flechas) {
    const destino = options[selectedIndex + paso];
    flecha.hidden = !destino;
    flecha.title = destino ? destino.text : '';
  }
}

let ocultarFlechas = null;
function mostrarFlechas(cuales) {
  clearTimeout(ocultarFlechas);
  ocultarFlechas = null;
  for (const [flecha, paso] of flechas) flecha.classList.toggle('visible', cuales.includes(paso));
}

for (const [flecha, paso] of flechas) {
  flecha.addEventListener('mousedown', (e) => e.preventDefault()); // el teclado sigue en la pantalla remota
  flecha.addEventListener('click', () => verMonitor($('monitor').selectedIndex + paso));
}
document.querySelector('.lienzo').addEventListener('pointermove', (e) => {
  // Con un botón pulsado se está arrastrando algo en el otro equipo.
  if (!e.buttons) flechasSegun(e.clientX / window.innerWidth);
});

/** Muestra la flecha del lado en que está el cursor, de 0 (izquierda) a 1 (derecha). */
function flechasSegun(x) {
  if (x < 0.12) mostrarFlechas([-1]);
  else if (x > 0.88) mostrarFlechas([1]);
  else if (!ocultarFlechas) mostrarFlechas([]);
}
document.addEventListener('fullscreenchange', () => {
  // Al entrar se ven un momento, para que se sepa que están ahí.
  mostrarFlechas([-1, 1]);
  ocultarFlechas = setTimeout(() => mostrarFlechas([]), 3000);
});

// --- Botones ---

function verMonitor(indice) {
  $('monitor').selectedIndex = indice;
  enviar({ t: 'monitor', indice });
  ponerFlechas();
  video.focus();
}

$('monitor').addEventListener('change', (e) => verMonitor(e.target.selectedIndex));
$('tareas').addEventListener('click', () => {
  const teclas = ['ControlLeft', 'ShiftLeft', 'Escape'];
  for (const codigo of teclas) enviar({ t: 'tecla', codigo, abajo: true });
  for (const codigo of teclas.reverse()) enviar({ t: 'tecla', codigo, abajo: false });
  video.focus();
});
$('pegar').addEventListener('click', async () => {
  try {
    const texto = await navigator.clipboard.readText();
    if (texto.length > 10000) $('estado').textContent = 'El texto es muy largo: el máximo son 10 000 caracteres.';
    else if (texto) enviar({ t: 'texto', texto });
  } catch {
    $('estado').textContent = 'El navegador no dio permiso para leer lo copiado.';
  }
  video.focus();
});
$('completa').addEventListener('click', async () => {
  try {
    await document.querySelector('.lienzo').requestFullscreen();
    // Solo en pantalla completa el navegador deja capturar Alt+Tab, Ctrl+W o la tecla Windows.
    await navigator.keyboard?.lock?.();
    // En el teléfono la pantalla remota se ve mucho más grande en horizontal.
    if (matchMedia('(pointer: coarse)').matches) await screen.orientation?.lock?.('landscape');
  } catch { /* el navegador no lo permite */ }
  video.focus();
});
$('cortar').addEventListener('click', () => terminar());
window.addEventListener('pagehide', () => pc?.close());
