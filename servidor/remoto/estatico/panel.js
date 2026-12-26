'use strict';

for (const t of document.querySelectorAll('time[data-momento]')) {
  t.textContent = new Date(t.dataset.momento * 1000).toLocaleString('es', { dateStyle: 'medium', timeStyle: 'short' });
}

async function actualizar() {
  if (document.hidden) return;
  try {
    const r = await fetch('api.php?a=equipos');
    if (r.status === 401) { location.reload(); return; }
    for (const e of (await r.json()).equipos) {
      const fila = document.querySelector(`[data-equipo="${e.id}"]`);
      if (!fila) continue;
      fila.classList.toggle('en-linea', e.conectado);
      fila.querySelector('.estado').textContent = e.conectado ? 'En línea'
        : e.visto ? 'Apagado o sin internet' : 'Falta instalar el agente';
    }
  } catch { /* sin red: se reintenta en la próxima vuelta */ }
}
actualizar();
setInterval(actualizar, 10000);
document.addEventListener('visibilitychange', actualizar);
