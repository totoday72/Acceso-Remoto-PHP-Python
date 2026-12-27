'use strict';

for (const t of document.querySelectorAll('time[data-momento]')) {
  t.textContent = new Date(t.dataset.momento * 1000).toLocaleString('es', { dateStyle: 'medium', timeStyle: 'short' });
}

function tamano(bytes) {
  const [valor, unidad] = bytes < 1e6 ? [bytes / 1e3, 'KB'] : [bytes / 1e6, 'MB'];
  return `${valor.toLocaleString('es', { maximumFractionDigits: 1 })} ${unidad}`;
}

function textoRegistro(e) {
  if (e.registro < 0) return 'Para verlo y borrarlo desde aquí, instala en ese equipo la versión 13 del agente.';
  if (e.borrando) return e.conectado ? 'Borrando…' : 'Se borrará cuando el equipo vuelva a estar en línea.';
  return `Ocupa ${tamano(e.registro)}. Se borra solo al llegar a 100 MB.`;
}

let pronto = null;
async function actualizar() {
  clearTimeout(pronto);
  if (document.hidden) return;
  try {
    const r = await fetch('api.php?a=equipos');
    if (r.status === 401) { location.reload(); return; }
    const { equipos } = await r.json();
    clearTimeout(pronto);
    if (equipos.some((e) => e.borrando && e.conectado)) pronto = setTimeout(actualizar, 2000);
    for (const e of equipos) {
      const fila = document.querySelector(`[data-equipo="${e.id}"]`);
      if (!fila) continue;
      fila.classList.toggle('en-linea', e.conectado);
      fila.querySelector('.estado').textContent = e.conectado ? 'En línea'
        : e.visto ? 'Apagado o sin internet' : 'Falta instalar el agente';
      const vista = fila.querySelector('.vista');
      if (e.vista && vista.dataset.momento !== String(e.vista)) {
        vista.dataset.momento = e.vista;
        vista.firstElementChild.src = `api.php?a=vista&id=${e.id}&m=${e.vista}`;
      }
      vista.hidden = !e.vista;
      const registro = fila.querySelector('.registro');
      const texto = textoRegistro(e);
      if (registro.textContent !== texto) registro.textContent = texto;
      registro.nextElementSibling.disabled = e.registro < 0 || e.borrando;
    }
  } catch { /* sin red: se reintenta en la próxima vuelta */ }
}
actualizar();
setInterval(actualizar, 10000);
document.addEventListener('visibilitychange', actualizar);

// --- Quitar un equipo: hay que escribir la palabra exacta ---

const ventana = document.getElementById('quitar');
if (ventana) {
  const formulario = ventana.querySelector('form');
  const aceptar = document.getElementById('quitar-aceptar');
  const revisar = () => { aceptar.disabled = !formulario.checkValidity(); };

  for (const boton of document.querySelectorAll('button.quitar')) {
    boton.addEventListener('click', () => {
      const fila = boton.closest('[data-equipo]');
      formulario.elements.id.value = fila.dataset.equipo;
      formulario.elements.confirmar.value = '';
      document.getElementById('quitar-nombre').textContent = fila.querySelector('.nombre').textContent;
      revisar();
      ventana.showModal();
      formulario.elements.confirmar.focus();
    });
  }
  formulario.elements.confirmar.addEventListener('input', revisar);
  document.getElementById('quitar-cancelar').addEventListener('click', () => ventana.close());
}

// --- Versión del portal ---

const version = document.getElementById('actualizar');
version.elements.automatica.addEventListener('change', () => version.submit());
version.addEventListener('submit', () => {
  // Después de enviar: un botón desactivado antes no llegaría al portal.
  setTimeout(() => { version.elements.buscar.disabled = true; version.elements.buscar.textContent = 'Buscando…'; });
});
