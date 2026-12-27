<?php
declare(strict_types=1);
require __DIR__ . '/privado/lib.php';

exigir_https();
limpiar_direccion();
iniciar_sesion_php();
exigir_usuario();
$equipo = consultar('SELECT id, nombre, fps, calidad FROM equipos WHERE id = ?', [(int) ($_GET['id'] ?? 0)])->fetch();
if (!$equipo) {
    header('Location: ' . enlace('index'));
    exit;
}
cabecera($equipo['nombre'], 'visor'); ?>
<header class="barra" id="visor" data-equipo="<?= (int) $equipo['id'] ?>" data-csrf="<?= h($_SESSION['csrf']) ?>">
  <a class="boton" href="<?= enlace('index') ?>">Volver</a>
  <strong><?= h($equipo['nombre']) ?></strong>
  <span id="estado" role="status"></span>
  <span class="acciones" id="acciones" hidden>
    <select id="monitor" aria-label="Monitor" hidden></select>
    <span class="imagen" id="imagen"><?= campos_imagen($equipo) ?></span>
    <label class="casilla"><input type="checkbox" id="compartir" checked> Portapapeles</label>
    <label class="casilla"><input type="checkbox" id="oir" checked> Sonido</label>
    <button id="descargar" class="principal" hidden></button>
    <button id="pegar" title="Escribe en el otro equipo el texto que tienes copiado aquí">Escribir lo copiado</button>
    <button id="tareas">Administrador de tareas</button>
    <button id="archivos">Archivos</button>
    <button id="completa">Pantalla completa</button>
    <button id="cortar" class="peligro">Desconectar</button>
  </span>
</header>
<main class="lienzo">
  <video id="pantalla" autoplay playsinline muted tabindex="0" hidden></video>
  <audio id="sonido" autoplay hidden></audio>
  <span id="cursor" aria-hidden="true" hidden><svg viewBox="0 0 16 24"><path d="M1 1v18l4.5-4 3 7 3-1.3-3-6.7H15z"/></svg></span>
  <button class="flecha anterior" id="anterior" tabindex="-1" aria-label="Monitor anterior" hidden>
    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15 4l-8 8 8 8"/></svg></button>
  <button class="flecha siguiente" id="siguiente" tabindex="-1" aria-label="Monitor siguiente" hidden>
    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 4l8 8-8 8"/></svg></button>
  <textarea id="teclado" tabindex="-1" aria-label="Escribir en el otro equipo" autocapitalize="off" autocomplete="off"
    autocorrect="off" spellcheck="false"></textarea>
  <button id="abrir-teclado" tabindex="-1" aria-label="Teclado" aria-pressed="false" hidden>
    <svg viewBox="0 0 24 24" aria-hidden="true"><rect x="2" y="5" width="20" height="14" rx="2"/><path d="M6 9h.01M10 9h.01M14 9h.01M18 9h.01M6 12.5h.01M10 12.5h.01M14 12.5h.01M18 12.5h.01M8 16h8"/></svg></button>
  <form class="tarjeta" id="acceso">
    <label>PIN de este equipo <small>el que elegiste al instalar el agente</small>
      <input type="password" id="pin" autocomplete="off" required autofocus></label>
    <button class="principal" id="conectar">Conectar</button>
    <p class="aviso error" id="error" role="alert" hidden></p>
  </form>
</main>
<dialog class="explorador" id="explorador" aria-labelledby="explorador-titulo">
  <div class="cabecera">
    <h2 id="explorador-titulo">Archivos de «<?= h($equipo['nombre']) ?>»</h2>
    <button class="principal" id="explorador-enviar" title="Llegan a la carpeta Descargas del otro equipo">Enviar archivos</button>
    <button id="explorador-cerrar">Cerrar</button>
    <input type="file" id="explorador-elegir" multiple hidden>
  </div>
  <nav class="camino" id="explorador-camino" aria-label="Carpeta"></nav>
  <div class="lista">
    <table><thead><tr><th>Nombre</th><th>Modificado</th><th>Tamaño</th></tr></thead><tbody id="explorador-filas"></tbody></table>
    <p id="explorador-mensaje" role="status"></p>
  </div>
  <ul class="envios" id="explorador-envios"></ul>
</dialog>
<script src="<?= estatico('visor.js') ?>"></script>
<script src="<?= estatico('portapapeles.js') ?>"></script>
<script src="<?= estatico('archivos.js') ?>"></script>
<script src="<?= estatico('tactil.js') ?>"></script>
<script src="<?= estatico('teclado.js') ?>"></script>
</body></html>
