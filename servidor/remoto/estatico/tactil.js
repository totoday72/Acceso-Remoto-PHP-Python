'use strict';
// Control con los dedos: la pantalla táctil funciona como el panel de un portátil y mueve un cursor virtual.
// Usa las funciones de visor.js ($, enviar, video, listo, flechasSegun) y de teclado.js.
//
//   un dedo que se mueve           mueve el cursor
//   un toque / dos toques          clic / doble clic, donde está el cursor
//   mantener pulsado               clic derecho
//   toque y, enseguida, arrastrar  arrastra con el botón izquierdo
//   dos dedos                      desplazan, como la rueda

const tactil = (() => {
  const PULSACION_LARGA = 300; // ms sin mover el dedo para hacer clic derecho
  const TEMBLOR = 10;          // píxeles que se puede mover el dedo sin dejar de ser un toque
  const ENTRE_TOQUES = 350;    // ms entre un toque y el dedo que vuelve para arrastrar
  const GIRO = 4;              // unidades de rueda por píxel

  const lienzo = document.querySelector('.lienzo');
  const cursor = $('cursor');
  const punto = { x: 0.5, y: 0.5 }; // fracción de la pantalla remota
  const dedos = new Map();
  let gesto = null; // 'toque', 'mover', 'arrastrar', 'rueda' o 'nada' hasta levantar todos los dedos
  let espera = null;
  let ultimoToque = 0;
  let trasToque = false;
  let porEnviar = null;
  let giro = { x: 0, y: 0 };
  let subida = 0; // píxeles que sube la imagen para que el teclado no tape el cursor

  /** Rectángulo que ocupa la imagen dentro del vídeo, sin las franjas negras. */
  function imagen() {
    const caja = video.getBoundingClientRect();
    const escala = Math.min(caja.width / video.videoWidth, caja.height / video.videoHeight);
    const ancho = video.videoWidth * escala;
    const alto = video.videoHeight * escala;
    return { ancho, alto, x: caja.left + (caja.width - ancho) / 2, y: caja.top + (caja.height - alto) / 2 };
  }

  /** Con el teclado abierto, sube la imagen lo justo para que el cursor quede en la parte que sigue a la vista. */
  function subirImagen() {
    const vista = window.visualViewport;
    if (!vista || !video.videoWidth) return;
    let nueva = 0;
    const abajo = vista.offsetTop + vista.height;
    const caja = lienzo.getBoundingClientRect();
    if (teclado.abierto() && abajo < caja.bottom - 1) {
      const { y, alto } = imagen();
      const arriba = Math.max(caja.top, vista.offsetTop);
      const sinSubir = y + subida;
      const centrada = sinSubir + punto.y * alto - (arriba + abajo) / 2;
      nueva = Math.max(0, Math.min(centrada, sinSubir + alto - abajo));
    }
    if (nueva === subida) return;
    subida = nueva;
    video.style.translate = `0 ${-subida}px`;
  }

  function dibujar() {
    subirImagen();
    if (cursor.hidden || !video.videoWidth) return;
    const { x, y, ancho, alto } = imagen();
    cursor.style.left = `${x + punto.x * ancho}px`;
    cursor.style.top = `${y + punto.y * alto}px`;
  }

  /** Junta los movimientos de cada cuadro en un solo mensaje. */
  function programar() {
    if (porEnviar) return;
    porEnviar = requestAnimationFrame(() => {
      porEnviar = null;
      if (gesto === 'rueda') {
        const dx = Math.round(-giro.x * GIRO);
        const dy = Math.round(giro.y * GIRO);
        giro = { x: 0, y: 0 };
        if (dx || dy) enviar({ t: 'rueda', dx, dy });
      } else {
        enviar({ t: 'mover', ...punto });
      }
    });
  }

  function mover(dx, dy, ms) {
    const { ancho, alto } = imagen();
    if (!ancho || !alto) return;
    // Despacio afina, para acertar en botones pequeños; deprisa cruza la pantalla de un solo gesto.
    const factor = Math.min(2.5, 0.6 + Math.hypot(dx, dy) / Math.max(ms, 1));
    punto.x = Math.min(1, Math.max(0, punto.x + (dx * factor) / ancho));
    punto.y = Math.min(1, Math.max(0, punto.y + (dy * factor) / alto));
    dibujar();
    flechasSegun(punto.x);
    programar();
  }

  function boton(numero, abajo) {
    enviar({ t: 'boton', boton: numero, abajo, ...punto });
  }

  function clic(numero) {
    teclado.olvidar();
    boton(numero, true);
    boton(numero, false);
    cursor.classList.remove('pulso');
    void cursor.offsetWidth; // reinicia la animación
    cursor.classList.add('pulso');
  }

  function soltar() {
    clearTimeout(espera);
    if (gesto === 'arrastrar') boton(0, false);
  }

  const esTactil = (e) => listo && e.pointerType === 'touch' && (dedos.has(e.pointerId) || !e.target.closest('button'));

  lienzo.addEventListener('pointerdown', (e) => {
    if (!esTactil(e)) return;
    e.preventDefault(); // evita que el navegador lo repita como un clic de ratón en el sitio del dedo
    lienzo.setPointerCapture(e.pointerId);
    dedos.set(e.pointerId, { x: e.clientX, y: e.clientY, ms: e.timeStamp });
    if (cursor.hidden) {
      cursor.hidden = false;
      dibujar();
    }
    if (dedos.size === 1) {
      gesto = 'toque';
      trasToque = e.timeStamp - ultimoToque < ENTRE_TOQUES;
      if (!trasToque) {
        espera = setTimeout(() => {
          gesto = 'nada';
          clic(2);
          navigator.vibrate?.(20);
        }, PULSACION_LARGA);
      }
    } else {
      soltar();
      gesto = dedos.size === 2 && gesto !== 'nada' ? 'rueda' : 'nada';
      giro = { x: 0, y: 0 };
    }
  });

  lienzo.addEventListener('pointermove', (e) => {
    const dedo = dedos.get(e.pointerId);
    if (!dedo) return;
    const dx = e.clientX - dedo.x;
    const dy = e.clientY - dedo.y;
    if (gesto === 'toque') {
      if (Math.hypot(dx, dy) < TEMBLOR) return;
      clearTimeout(espera);
      gesto = trasToque ? 'arrastrar' : 'mover';
      if (trasToque) boton(0, true);
    } else if (gesto === 'rueda') {
      giro.x += dx / dedos.size;
      giro.y += dy / dedos.size;
      programar();
    } else if (gesto !== 'nada') {
      mover(dx, dy, e.timeStamp - dedo.ms);
    }
    Object.assign(dedo, { x: e.clientX, y: e.clientY, ms: e.timeStamp });
  });

  function levantar(e) {
    if (!dedos.delete(e.pointerId)) return;
    if (dedos.size) { // queda otro dedo: ya no cuenta hasta empezar de nuevo
      gesto = 'nada';
      return;
    }
    soltar();
    ultimoToque = 0;
    if (gesto === 'toque' && e.type === 'pointerup') {
      clic(0);
      ultimoToque = e.timeStamp;
    }
    gesto = null;
  }
  lienzo.addEventListener('pointerup', levantar);
  lienzo.addEventListener('pointercancel', levantar);
  lienzo.addEventListener('contextmenu', (e) => { if (listo) e.preventDefault(); });

  // Al volver a usar un ratón de verdad, el cursor virtual sobra.
  video.addEventListener('pointermove', (e) => { if (e.pointerType === 'mouse') cursor.hidden = true; });
  video.addEventListener('resize', dibujar);
  new ResizeObserver(dibujar).observe(video);
  window.visualViewport?.addEventListener('resize', dibujar);
  window.visualViewport?.addEventListener('scroll', dibujar);

  return {
    dibujar,
    cerrar() {
      clearTimeout(espera);
      cancelAnimationFrame(porEnviar);
      dedos.clear();
      gesto = porEnviar = null;
      ultimoToque = 0;
      cursor.hidden = true;
      punto.x = punto.y = 0.5;
      dibujar();
    },
  };
})();
