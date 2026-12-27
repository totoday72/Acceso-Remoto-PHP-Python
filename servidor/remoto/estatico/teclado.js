'use strict';
// Teclado del teléfono: un cuadro de texto invisible recibe lo que se escribe y se manda al otro equipo.
// Los teclados de los móviles no avisan de cada tecla y además corrigen palabras ya escritas. Por eso se compara
// lo que había con lo que hay: lo que falta se borra allá y lo nuevo se escribe.
// Usa $ y enviar de visor.js, y tactil.js.

const teclado = (() => {
  // Con el cuadro vacío, la tecla de borrar no avisaría. Este relleno le da siempre algo que borrar.
  const RELLENO = `${'·'.repeat(30)} `;
  const LARGO_MAXIMO = 300;
  const TECLAS = new Set(['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Tab', 'Escape', 'Home', 'End',
    'PageUp', 'PageDown', 'Delete']);

  const cuadro = $('teclado');
  const boton = $('abrir-teclado');
  let anterior = RELLENO;
  let base = RELLENO.length; // letras del relleno que siguen intactas
  let componiendo = false; // el teclado todavía puede cambiar la palabra que se está escribiendo

  function reiniciar() {
    if (cuadro.value !== RELLENO) cuadro.value = RELLENO;
    anterior = RELLENO;
    base = RELLENO.length;
    cuadro.setSelectionRange(RELLENO.length, RELLENO.length);
  }

  function pulsar(codigo, veces = 1) {
    for (let i = 0; i < veces; i++) {
      enviar({ t: 'tecla', codigo, abajo: true });
      enviar({ t: 'tecla', codigo, abajo: false });
    }
  }

  cuadro.addEventListener('input', () => {
    const antes = [...anterior]; // por letras completas: un emoji ocupa dos posiciones
    const ahora = [...cuadro.value];
    let iguales = 0;
    while (iguales < antes.length && iguales < ahora.length && antes[iguales] === ahora[iguales]) iguales++;
    // Al mantener pulsado borrar, algunos teclados se llevan varias letras del relleno: cuentan como una.
    pulsar('Backspace', antes.length - Math.max(iguales, base) + (iguales < base ? 1 : 0));
    base = Math.min(base, iguales);
    const nuevo = ahora.slice(iguales);
    for (let i = 0; i < nuevo.length; i += 5000) enviar({ t: 'texto', texto: nuevo.slice(i, i + 5000).join('') });
    anterior = cuadro.value;
    if (nuevo.includes('\n') || (!componiendo && (base < 10 || ahora.length > LARGO_MAXIMO))) reiniciar();
  });
  cuadro.addEventListener('compositionstart', () => { componiendo = true; });
  cuadro.addEventListener('compositionend', () => { componiendo = false; });
  cuadro.addEventListener('keydown', (e) => {
    if (!TECLAS.has(e.key)) return;
    e.preventDefault();
    pulsar(e.key);
  });

  let altoLibre = 0;   // alto a la vista antes de abrir el teclado
  let visto = false;   // el teclado ya ocupó su sitio
  cuadro.addEventListener('focus', () => {
    altoLibre = window.visualViewport?.height ?? 0;
    visto = false;
    reiniciar();
    boton.setAttribute('aria-pressed', 'true');
    tactil.dibujar();
  });
  cuadro.addEventListener('blur', () => {
    componiendo = false;
    boton.setAttribute('aria-pressed', 'false');
    tactil.dibujar();
  });

  // El botón Atrás del móvil esconde el teclado sin avisar: se nota porque la vista recupera su alto.
  window.visualViewport?.addEventListener('resize', () => {
    if (document.activeElement !== cuadro) return;
    const alto = window.visualViewport.height;
    if (alto < altoLibre * 0.8) visto = true;
    else if (visto) cuadro.blur();
  });

  boton.addEventListener('mousedown', (e) => e.preventDefault()); // no quita el teclado antes de tiempo
  boton.addEventListener('click', () => {
    const abierto = document.activeElement === cuadro;
    cuadro.blur();
    if (!abierto) cuadro.focus({ preventScroll: true });
  });

  return {
    abierto: () => document.activeElement === cuadro,
    /** Al hacer clic en otro sitio, lo escrito antes ya no se puede corregir. */
    olvidar() { if (document.activeElement === cuadro) reiniciar(); },
    mostrar(si) {
      boton.hidden = !si;
      if (!si) cuadro.blur();
    },
  };
})();
