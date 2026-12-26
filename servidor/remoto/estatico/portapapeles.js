"use strict";
// Portapapeles compartido. Usa las funciones de visor.js ($, enviar, avisar, video, pulsadas).
// Cada envío es: {t: "inicio"}, el contenido en trozos binarios y {t: "fin"}. Lo explica transferencia.py.

const portapapeles = (() => {
  const MB = 1024 * 1024;
  const TOPES = { texto: 5 * MB, imagen: 30 * MB, archivos: 500 * MB };
  const TROZO = 16000;

  let datos = null;        // canal de datos
  let entrada = null;      // lo que se está recibiendo
  let contestar = null;    // resuelve el envío en curso
  let turno = Promise.resolve();
  let ultimo = null;       // lo último que ya tienen los dos equipos, para no mandarlo otra vez
  let porEscribir = null;  // recibido, a la espera de que el navegador deje escribirlo
  let pegado = null;       // pegado en curso: {codigo, teclas}
  let retenidas = null;    // teclas pulsadas mientras viaja lo que se pega

  const activo = () => publico.disponible && $('compartir').checked && datos?.readyState === 'open';
  const tamano = (n) => (n < MB ? `${Math.ceil(n / 1024)} KB` : `${(n / MB).toFixed(1)} MB`);

  // --- De aquí al otro equipo ---

  function mandar(clase, trozos, archivos) {
    const envio = turno.then(() => mandarAhora(clase, trozos, archivos));
    turno = envio.catch(() => {});
    return envio;
  }

  async function mandarAhora(clase, trozos, archivos) {
    const canal = datos;
    const tam = trozos.reduce((n, t) => n + t.size, 0);
    if (tam > TOPES[clase]) throw new Error(`Lo copiado pasa de ${TOPES[clase] / MB} MB.`);
    const respuesta = new Promise((bien, mal) => { contestar = { bien, mal }; });
    let fallo = false;
    respuesta.catch(() => { fallo = true; });
    canal.send(JSON.stringify({ t: 'inicio', clase, tam, archivos }));
    let enviado = 0;
    let avisado = 0;
    for (const blob of trozos) {
      for (let i = 0; i < blob.size && !fallo; i += MB) {
        const parte = await blob.slice(i, i + MB).arrayBuffer();
        for (let j = 0; j < parte.byteLength; j += TROZO) canal.send(parte.slice(j, j + TROZO));
        enviado += parte.byteLength;
        while (canal.readyState === 'open' && canal.bufferedAmount > 2 * MB) await new Promise((r) => setTimeout(r, 20));
        if (canal.readyState !== 'open') throw new Error('Se cerró la conexión.');
        if (tam > 2 * MB && Date.now() - avisado > 300) {
          avisado = Date.now();
          avisar(`Enviando ${Math.floor(((enviado - canal.bufferedAmount) / tam) * 100)} % de ${tamano(tam)}…`, 30);
        }
      }
    }
    if (!fallo) canal.send(JSON.stringify({ t: 'fin' }));
    const limite = setTimeout(() => contestar?.mal(new Error('El otro equipo no contestó al pegar.')), 60000);
    await respuesta.finally(() => clearTimeout(limite));
    if (tam > 2 * MB) avisar(clase === 'archivos' ? 'Archivos enviados' : 'Enviado');
  }

  const marcaTexto = (texto) => `texto:${texto.replaceAll('\r\n', '\n')}`; // Windows cambia los saltos de línea

  async function mandarTexto(texto) {
    if (!texto || marcaTexto(texto) === ultimo) return;
    await mandar('texto', [new Blob([texto])]);
    ultimo = marcaTexto(texto);
  }

  async function mandarImagen(blob) {
    await mandar('imagen', [blob]);
    ultimo = null;
  }

  async function mandarArchivos(archivos) {
    const marca = `archivos:${JSON.stringify(archivos.map((a) => [a.name, a.size, a.lastModified]))}`;
    if (marca === ultimo) return; // se pegan los mismos en otra carpeta
    await mandar('archivos', archivos, archivos.map((a) => ({ nombre: a.name, tam: a.size })));
    ultimo = marca;
  }

  /** Lleva el texto copiado aquí, para poder pegarlo allá también con el botón derecho. */
  async function llevar() {
    if (!activo() || !document.hasFocus()) return;
    if (porEscribir) { await escribir(); return; }
    try {
      const permiso = await navigator.permissions.query({ name: 'clipboard-read' });
      if (permiso.state === 'denied') return;
      await mandarTexto(await navigator.clipboard.readText());
    } catch { /* sin permiso o sin texto: sigue funcionando Ctrl+V */ }
  }

  // --- Pegar con el teclado ---

  function empiezaPegado(e) {
    const ctrlV = e.code === 'KeyV' && e.ctrlKey && !e.altKey && !e.metaKey;
    const mayusInsert = e.code === 'Insert' && e.shiftKey && !e.ctrlKey && !e.altKey;
    if (!(ctrlV || mayusInsert) || !activo()) return false;
    if (e.repeat || pegado) { e.preventDefault(); return true; }
    const teclas = [];
    if (e.ctrlKey) teclas.push('ControlLeft');
    if (e.shiftKey) teclas.push('ShiftLeft');
    const este = pegado = { codigo: e.code, teclas };
    retenidas = [];
    setTimeout(() => { if (pegado === este && !este.recibido) terminarPegado(); }, 300); // no había nada que pegar
    return true;
  }

  function enOrden(mensaje) {
    if (retenidas) retenidas.push(mensaje);
    else enviar(mensaje);
  }

  function soltarRetenidas() {
    const lista = retenidas || [];
    retenidas = null;
    lista.forEach(enviar);
  }

  function terminarPegado(pulsar = true) {
    const { codigo, teclas } = pegado;
    pegado = null;
    if (pulsar) {
      const lado = (t) => [t, t.replace('Left', 'Right')];
      const faltan = teclas.filter((t) => !lado(t).some((x) => pulsadas.has(x)));
      for (const t of faltan) enviar({ t: 'tecla', codigo: t, abajo: true });
      enviar({ t: 'tecla', codigo, abajo: true });
      enviar({ t: 'tecla', codigo, abajo: false });
      for (const t of faltan.reverse()) enviar({ t: 'tecla', codigo: t, abajo: false });
    }
    soltarRetenidas();
  }

  document.addEventListener('paste', async (e) => {
    if (!pegado || pegado.recibido) return;
    e.preventDefault();
    pegado.recibido = true;
    const texto = e.clipboardData.getData('text/plain');
    const archivos = [...e.clipboardData.files];
    try {
      if (texto) {
        // Word o Excel ofrecen también una imagen de lo copiado; el texto es lo que se espera pegar.
        await mandarTexto(texto);
      } else if (archivos.length === 1 && archivos[0].type === 'image/png' && archivos[0].name === 'image.png') {
        await mandarImagen(archivos[0]); // así entrega el navegador las capturas y las imágenes copiadas
      } else if (archivos.length) {
        soltarRetenidas(); // puede tardar: mientras tanto se puede seguir trabajando
        await comprobarArchivos(archivos);
        await mandarArchivos(archivos);
      }
      if (pegado) terminarPegado();
    } catch (error) {
      avisar(error.message, 8);
      if (pegado) terminarPegado(false);
    }
  });

  async function comprobarArchivos(archivos) {
    for (const a of archivos) {
      try { await a.slice(0, 1).arrayBuffer(); } catch {
        throw new Error(`«${a.name}» no se puede leer. Si es una carpeta, comprímela primero.`);
      }
    }
  }

  // --- Arrastrar archivos hasta la pantalla ---

  video.addEventListener('dragover', (e) => { if (activo()) e.preventDefault(); });
  video.addEventListener('drop', async (e) => {
    e.preventDefault();
    const archivos = [...e.dataTransfer.files];
    if (!activo() || !archivos.length) return;
    try {
      await comprobarArchivos(archivos);
      await mandarArchivos(archivos);
      avisar('Listo: pégalos en la carpeta que quieras del otro equipo.', 10);
    } catch (error) { avisar(error.message, 8); }
  });

  // --- Del otro equipo aquí ---

  function recibir(e) {
    if (typeof e.data !== 'string') {
      if (!entrada) return;
      entrada.trozos.push(e.data);
      entrada.recibido += e.data.byteLength;
      if (entrada.trozos.length >= 256) entrada.trozos = [new Blob(entrada.trozos)]; // no llena la memoria
      if (entrada.clase === 'archivos' && Date.now() - entrada.avisado > 300) {
        entrada.avisado = Date.now();
        avisar(`Descargando ${Math.floor((entrada.recibido / entrada.tam) * 100)} % de ${tamano(entrada.tam)}…`, 30);
      }
      return;
    }
    const m = JSON.parse(e.data);
    if (m.t === 'inicio') entrada = { ...m, trozos: [], recibido: 0, avisado: 0 };
    else if (m.t === 'fin') completar();
    else if (m.t === 'listo') { contestar?.bien(); contestar = null; }
    else if (m.t === 'aviso') avisar(m.texto, 60);
    else if (m.t === 'archivos') ofrecer(m);
    else if (m.t === 'error') {
      entrada = null;
      if (contestar) { contestar.mal(new Error(m.motivo)); contestar = null; } else avisar(m.motivo, 8);
      $('descargar').disabled = false;
    }
  }

  async function completar() {
    const { clase, trozos, nombre, recibido, tam } = entrada;
    entrada = null;
    if (recibido !== tam) return;
    if (clase === 'archivos') {
      const enlace = document.createElement('a');
      enlace.href = URL.createObjectURL(new Blob(trozos));
      enlace.download = nombre;
      enlace.click();
      setTimeout(() => URL.revokeObjectURL(enlace.href), 60000);
      $('descargar').hidden = true;
      avisar(`«${nombre}» está en tus descargas`, 10);
      return;
    }
    $('descargar').hidden = true;
    if (clase === 'texto') {
      porEscribir = { 'text/plain': new Blob(trozos, { type: 'text/plain' }) };
      ultimo = marcaTexto(await porEscribir['text/plain'].text());
    } else {
      porEscribir = { 'image/png': new Blob(trozos, { type: 'image/png' }) };
      ultimo = null;
    }
    await escribir();
  }

  /** Pone lo recibido en el portapapeles de aquí. El navegador solo lo permite con la página delante. */
  async function escribir() {
    const contenido = porEscribir;
    if (!contenido || !document.hasFocus()) return;
    try {
      await navigator.clipboard.write([new ClipboardItem(contenido)]);
      if (porEscribir === contenido) porEscribir = null;
    } catch { /* se intenta otra vez con el siguiente clic o tecla */ }
  }

  function ofrecer({ nombres, cuantos }) {
    $('descargar').textContent = cuantos === 1 ? `Descargar «${nombres[0]}»` : `Descargar ${cuantos} archivos`;
    $('descargar').title = nombres.join('\n');
    $('descargar').hidden = false;
    $('descargar').disabled = false;
    // Sin esto, Ctrl+V mandaría lo último copiado aquí y no se podrían pegar allá los archivos recién copiados allá.
    const lista = nombres.join('\n');
    porEscribir = { 'text/plain': new Blob([lista], { type: 'text/plain' }) };
    ultimo = marcaTexto(lista);
    escribir();
  }

  $('descargar').addEventListener('click', () => {
    $('descargar').disabled = true;
    datos?.send(JSON.stringify({ t: 'pedir_archivos' }));
    video.focus();
  });

  window.addEventListener('focus', llevar);
  for (const tipo of ['pointerup', 'keyup']) window.addEventListener(tipo, () => { if (porEscribir) escribir(); });

  const publico = {
    disponible: false,
    empiezaPegado,
    enOrden,
    llevar,
    olvidar() { ultimo = null; },
    abrir(canal) {
      datos = canal;
      canal.binaryType = 'arraybuffer';
      canal.onmessage = recibir;
      canal.onclose = () => { contestar?.mal(new Error('Se cerró la conexión.')); contestar = null; };
    },
    cerrar() {
      contestar?.mal(new Error('Se cerró la conexión.'));
      datos = entrada = contestar = ultimo = porEscribir = pegado = retenidas = null;
      turno = Promise.resolve();
      $('descargar').hidden = true;
    },
  };
  return publico;
})();
