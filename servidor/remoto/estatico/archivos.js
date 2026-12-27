'use strict';
// Explorador de archivos del otro equipo. Usa las funciones de visor.js ($, avisar). Lo que se mandan los dos lados
// lo explica archivos.py. Los archivos van directos entre los dos equipos, sin pasar por el portal.

const archivos = (() => {
  const MB = 1024 * 1024;
  const TROZO = 16000;
  const GRANDE = 200 * MB; // desde aquí se escribe directo al disco, si el navegador puede

  const ventana = $('explorador');
  const filas = $('explorador-filas');
  const mensaje = $('explorador-mensaje');
  let canal = null;
  let ultimo = 0;          // número de la última petición
  let abierta = null;      // carpeta que se está viendo: {n, ruta, elementos}
  let bajada = null;       // descarga en curso
  let subida = null;       // envío en curso
  let turnoBajar = Promise.resolve();
  let turnoSubir = Promise.resolve();
  const enMarcha = new Set();

  const decir = (m) => { if (canal?.readyState === 'open') canal.send(JSON.stringify(m)); };
  const CERRADA = 'Se cerró la conexión.';

  function tamano(bytes) {
    const unidades = ['bytes', 'KB', 'MB', 'GB', 'TB'];
    let i = 0;
    let n = bytes;
    while (n >= 1000 && i < unidades.length - 1) { n /= 1024; i++; }
    return `${n.toLocaleString('es', { maximumFractionDigits: i > 1 && n < 100 ? 1 : 0 })} ${unidades[i]}`;
  }

  // --- Carpetas ---

  function abrirCarpeta(ruta) {
    abierta = { n: ++ultimo, ruta, elementos: [] };
    filas.replaceChildren();
    mensaje.textContent = 'Abriendo…';
    ponerCamino(ruta);
    decir({ t: 'listar', n: abierta.n, ruta });
  }

  /** Los botones de arriba: Equipo › C: › Usuarios › … */
  function ponerCamino(ruta) {
    const partes = ruta.split('\\').filter(Boolean);
    const pasos = [['Equipo', ''], ...partes.map((p, i) => [p, i ? partes.slice(0, i + 1).join('\\') : `${p}\\`])];
    $('explorador-camino').replaceChildren(...pasos.map(([nombre, destino], i) => {
      const paso = document.createElement('button');
      paso.type = 'button';
      paso.textContent = nombre;
      if (i === pasos.length - 1) paso.setAttribute('aria-current', 'true');
      paso.addEventListener('click', () => abrirCarpeta(destino));
      return paso;
    }));
    $('explorador-camino').scrollLeft = 1e6;
  }

  function fila(e) {
    const tr = document.createElement('tr');
    if (e.oculto) tr.className = 'oculto';
    const boton = document.createElement('button');
    boton.type = 'button';
    boton.className = e.unidad ? 'unidad' : e.carpeta ? 'carpeta' : 'archivo';
    boton.textContent = e.nombre;
    if (!e.carpeta) boton.title = 'Descargar';
    boton.addEventListener('click', () => (e.carpeta ? abrirCarpeta(e.ruta) : bajar(e)));
    const celdas = [boton, e.fecha ? new Date(e.fecha * 1000).toLocaleString('es', { dateStyle: 'short', timeStyle: 'short' }) : '',
      e.total ? `${tamano(e.libre)} libres de ${tamano(e.total)}` : e.carpeta ? '' : tamano(e.tam)];
    for (const celda of celdas) {
      const td = document.createElement('td');
      td.append(celda);
      tr.append(td);
    }
    return tr;
  }

  function llegoLista(m) {
    abierta.elementos.push(...m.elementos);
    filas.append(...m.elementos.map(fila));
    if (m.mas) return;
    mensaje.textContent = m.recortada ? 'Hay demasiados elementos y solo se muestra una parte.'
      : abierta.elementos.length ? '' : 'Esta carpeta está vacía.';
  }

  // --- Lista de envíos y descargas ---

  function anotar(texto, cancelar) {
    const li = document.createElement('li');
    const nombre = document.createElement('span');
    const estado = document.createElement('span');
    const boton = document.createElement('button');
    nombre.textContent = texto;
    estado.className = 'estado';
    estado.textContent = 'En espera';
    boton.type = 'button';
    boton.textContent = 'Cancelar';
    boton.addEventListener('click', () => { boton.disabled = true; cancelar(); });
    li.append(nombre, estado, boton);
    $('explorador-envios').prepend(li);
    let ultimaVez = 0;
    const nota = {
      avance(hecho, total) {
        if (Date.now() - ultimaVez < 200) return;
        ultimaVez = Date.now();
        const parte = total ? Math.floor((hecho / total) * 100) : 100;
        estado.textContent = `${parte} % de ${tamano(total)}`;
        $('archivos').textContent = `Archivos (${parte} %)`;
      },
      fin(resultado, fallo = false) {
        enMarcha.delete(nota);
        estado.textContent = resultado;
        li.classList.toggle('fallo', fallo);
        boton.remove();
        if (!enMarcha.size) $('archivos').textContent = 'Archivos';
        if (!ventana.open) avisar(`${texto}: ${resultado}`, 8);
      },
    };
    enMarcha.add(nota);
    return nota;
  }

  // --- Del otro equipo aquí ---

  async function bajar({ ruta, nombre, tam }) {
    const este = { n: 0, nombre, trozos: [], recibido: 0, tam, cancelado: false, disco: null, cola: Promise.resolve() };
    if (tam >= GRANDE && window.showSaveFilePicker) {
      try {
        este.disco = await (await window.showSaveFilePicker({ suggestedName: nombre })).createWritable();
      } catch (error) {
        if (error.name === 'AbortError') return;
      }
    }
    este.nota = anotar(`Descargar «${nombre}»`, () => {
      este.cancelado = true;
      if (bajada === este) decir({ t: 'cancelar', n: este.n });
    });
    turnoBajar = turnoBajar.then(() => bajarAhora(este, ruta));
  }

  async function bajarAhora(este, ruta) {
    try {
      if (este.cancelado) throw null;
      if (canal?.readyState !== 'open') throw new Error(CERRADA);
      bajada = este;
      este.n = ++ultimo;
      const llegada = new Promise((bien, mal) => Object.assign(este, { bien, mal }));
      decir({ t: 'bajar', n: este.n, ruta });
      await llegada;
      await este.cola.catch(() => {});
      if (este.cancelado) throw este.error || null;
      if (este.recibido !== este.tam) throw new Error('El archivo llegó incompleto.');
      if (este.disco) await este.disco.close();
      else guardar(new Blob(este.trozos), este.nombre);
      este.nota.fin(este.disco ? 'Guardado' : 'En tus descargas');
    } catch (error) {
      este.disco?.abort().catch(() => {});
      este.nota.fin(error ? error.message : 'Cancelado', Boolean(error));
    } finally {
      este.trozos = [];
      if (bajada === este) bajada = null;
    }
  }

  function guardar(blob, nombre) {
    const enlace = document.createElement('a');
    enlace.href = URL.createObjectURL(blob);
    enlace.download = nombre;
    enlace.click();
    setTimeout(() => URL.revokeObjectURL(enlace.href), 60000);
  }

  function llegoTrozo(datos) {
    const b = bajada;
    if (!b || b.cancelado) return;
    b.recibido += datos.byteLength;
    b.pendiente = (b.pendiente || 0) + datos.byteLength;
    b.trozos.push(datos);
    if (b.pendiente >= 4 * MB || b.recibido === b.tam) { // se juntan para no llenar la memoria ni escribir de poco en poco
      const junto = new Blob(b.trozos);
      b.pendiente = 0;
      if (b.disco) {
        b.trozos = [];
        b.cola = b.cola.then(() => b.disco.write(junto));
        b.cola.catch((error) => {
          if (b.error) return;
          b.error = new Error(`No se pudo guardar: ${error.message}`);
          b.cancelado = true; // termina cuando el otro equipo confirma que dejó de enviar
          decir({ t: 'cancelar', n: b.n });
        });
      } else {
        b.trozos = [junto];
      }
    }
    b.nota.avance(b.recibido, b.tam);
  }

  // --- De aquí a la carpeta Descargas del otro equipo ---

  function subir(lista) {
    for (const archivo of lista) {
      const este = { n: 0, cancelado: false };
      este.nota = anotar(`Enviar «${archivo.name}»`, () => {
        este.cancelado = true;
        if (subida === este) { decir({ t: 'cancelar', n: este.n }); este.bien(); }
      });
      turnoSubir = turnoSubir.then(() => subirAhora(este, archivo));
    }
  }

  async function subirAhora(este, archivo) {
    const respuesta = () => new Promise((bien, mal) => Object.assign(este, { bien, mal }));
    try {
      if (este.cancelado) throw null;
      try { await archivo.slice(0, 1).arrayBuffer(); } catch {
        throw new Error('No se puede leer. Si es una carpeta, comprímela primero.');
      }
      if (canal?.readyState !== 'open') throw new Error(CERRADA);
      const c = canal;
      subida = este;
      este.n = ++ultimo;
      const permiso = respuesta();
      decir({ t: 'subir', n: este.n, nombre: archivo.name, tam: archivo.size });
      await permiso;
      const final = respuesta();
      let fallo = false;
      final.catch(() => { fallo = true; });
      for (let i = 0; i < archivo.size && !fallo && !este.cancelado; i += MB) {
        const parte = await archivo.slice(i, i + MB).arrayBuffer();
        if (fallo || este.cancelado || c.readyState !== 'open') break;
        for (let j = 0; j < parte.byteLength; j += TROZO) c.send(parte.slice(j, j + TROZO));
        while (c.readyState === 'open' && c.bufferedAmount > 2 * MB) await new Promise((r) => setTimeout(r, 20));
        este.nota.avance(Math.max(0, i + parte.byteLength - c.bufferedAmount), archivo.size);
      }
      if (este.cancelado) throw null;
      if (!fallo) decir({ t: 'fin', n: este.n });
      const nombre = await final;
      if (este.cancelado) throw null;
      este.nota.fin(nombre === archivo.name ? 'En Descargas del otro equipo' : `En Descargas, como «${nombre}»`);
    } catch (error) {
      if (error && !este.cancelado) decir({ t: 'cancelar', n: este.n });
      este.nota.fin(error && !este.cancelado ? error.message : 'Cancelado', Boolean(error) && !este.cancelado);
    } finally {
      if (subida === este) subida = null;
    }
  }

  // --- Mensajes del otro equipo ---

  function recibir(e) {
    if (typeof e.data !== 'string') { llegoTrozo(e.data); return; }
    const m = JSON.parse(e.data);
    if (m.n === abierta?.n) {
      if (m.t === 'lista') llegoLista(m);
      else if (m.t === 'error') mensaje.textContent = m.motivo;
    } else if (m.n === bajada?.n) {
      if (m.t === 'archivo') bajada.tam = m.tam; // pudo cambiar desde que se abrió la carpeta
      else if (m.t === 'fin') bajada.bien();
      else if (m.t === 'error') bajada.mal(new Error(m.motivo));
    } else if (m.n === subida?.n) {
      if (m.t === 'error') subida.mal(new Error(m.motivo));
      else if (m.t === 'adelante' || m.t === 'guardado') subida.bien(m.nombre);
    }
  }

  // --- Ventana ---

  function abrirVentana() {
    if (!publico.disponible) {
      avisar('Para ver los archivos, ese equipo necesita la versión 17 del agente.', 10);
      return;
    }
    if (document.fullscreenElement) document.exitFullscreen();
    if (!ventana.open) ventana.showModal();
    if (!abierta) abrirCarpeta('');
  }

  $('archivos').addEventListener('click', abrirVentana);
  $('explorador-cerrar').addEventListener('click', () => ventana.close());
  $('explorador-enviar').addEventListener('click', () => $('explorador-elegir').click());
  $('explorador-elegir').addEventListener('change', (e) => {
    subir([...e.target.files]);
    e.target.value = '';
  });
  ventana.addEventListener('dragover', (e) => e.preventDefault());
  ventana.addEventListener('drop', (e) => {
    e.preventDefault();
    subir([...e.dataTransfer.files]);
  });
  window.addEventListener('beforeunload', (e) => { if (enMarcha.size) e.preventDefault(); });

  const publico = {
    disponible: false,
    abrirVentana,
    abrir(nuevo) {
      canal = nuevo;
      canal.binaryType = 'arraybuffer';
      canal.onmessage = recibir;
    },
    cerrar() {
      const error = new Error(CERRADA);
      bajada?.mal?.(error);
      subida?.mal?.(error);
      canal = abierta = null;
      publico.disponible = false;
      if (ventana.open) ventana.close();
    },
  };
  return publico;
})();
