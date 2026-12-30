<?php
declare(strict_types=1);
require __DIR__ . '/privado/lib.php';

exigir_https();
limpiar_direccion();
iniciar_sesion_php();
if (!hay_usuario()) {
    header('Location: ' . enlace('instalar'));
    exit;
}

const PALABRA_QUITAR = 'Delete'; // hay que escribirla tal cual para quitar un equipo

$error = '';
$vinculo = null;
$accion = campo('accion');

if ($_SERVER['REQUEST_METHOD'] === 'POST') {
    exigir_csrf();

    if ($accion === 'entrar') {
        $fila = consultar('SELECT * FROM usuarios WHERE nombre = ?', [trim(campo('usuario'))])->fetch();
        if (!tomar_intento()) {
            $error = 'Demasiados intentos. Espera 15 minutos.';
        } else {
            // Se comprueba siempre un hash real, para que la espera no revele si el usuario existe.
            $hash = $fila['clave'] ?? (string) consultar('SELECT clave FROM usuarios LIMIT 1')->fetchColumn();
            $clave_ok = password_verify(campo('clave'), $hash);
            $paso = $fila ? totp_verificar($fila['totp'], campo('codigo'), (int) $fila['totp_ultimo']) : 0;
            // El UPDATE condicionado evita que dos peticiones usen a la vez el mismo código.
            if ($fila && $clave_ok && $paso && consultar(
                'UPDATE usuarios SET totp_ultimo = ? WHERE id = ? AND totp_ultimo < ?',
                [$paso, $fila['id'], $paso]
            )->rowCount() === 1) {
                abrir_sesion((int) $fila['id']);
                header('Location: ' . enlace('index'));
                exit;
            }
            $error = 'Los datos no son correctos. Si ya usaste ese código, espera al siguiente.';
        }
    } else {
        exigir_usuario();
        if ($accion === 'salir') {
            $_SESSION = [];
            session_destroy();
            header('Location: ' . enlace('index'));
            exit;
        }
        if ($accion === 'agregar' && trim(campo('nombre')) !== '') {
            $token = bin2hex(random_bytes(32));
            $nombre = substr(trim(campo('nombre')), 0, 80);
            consultar(
                'INSERT INTO equipos (nombre, token, creado) VALUES (?, ?, ?)',
                [$nombre, hash('sha256', $token), time()]
            );
            $vinculo = ['nombre' => $nombre, 'codigo' => bd()->lastInsertId() . '.' . $token];
        }
        if ($accion === 'imagen') {
            guardar_imagen((int) campo('id'), campo('fps'), campo('calidad'));
            header('Location: ' . enlace('index'));
            exit;
        }
        if ($accion === 'borrar_registro') {
            // El agente lo borra en su próxima consulta. El número distingue esta petición de las anteriores.
            consultar('UPDATE equipos SET borrar_registro = ? WHERE id = ? AND registro >= 0',
                [random_int(1, 2147483647), (int) campo('id')]);
            header('Location: ' . enlace('index', 'registro=' . (int) campo('id')));
            exit;
        }
        if ($accion === 'actualizar') {
            try {
                activar_actualizacion(isset($_POST['automatica']));
                if (isset($_POST['buscar'])) {
                    session_write_close(); // puede tardar; así no bloquea otras páginas abiertas
                    buscar_actualizacion(true);
                }
            } catch (RuntimeException $fallo) {
                // el panel ya dice que no se puede escribir
            }
            header('Location: ' . enlace('index') . '#portal');
            exit;
        }
        if ($accion === 'quitar') {
            if (campo('confirmar') === PALABRA_QUITAR) {
                consultar('DELETE FROM equipos WHERE id = ?', [(int) campo('id')]);
            }
            header('Location: ' . enlace('index'));
            exit;
        }
    }
}

if (empty($_SESSION['usuario'])) {
    cabecera('Entrar', 'centrada'); ?>
<main class="tarjeta">
  <h1>Acceso remoto</h1>
  <?php if ($error): ?><p class="aviso error" role="alert"><?= h($error) ?></p><?php endif ?>
  <form method="post">
    <?= campo_csrf() ?><input type="hidden" name="accion" value="entrar">
    <label>Usuario <input name="usuario" autocomplete="username" required autofocus></label>
    <label>Contraseña <input type="password" name="clave" autocomplete="current-password" required></label>
    <label>Código de 6 números
      <input name="codigo" inputmode="numeric" maxlength="7" autocomplete="one-time-code" required></label>
    <button class="principal">Entrar</button>
  </form>
</main>
</body></html>
<?php
    exit;
}

$equipos = consultar('SELECT * FROM equipos ORDER BY nombre')->fetchAll();
try {
    $actualizacion = estado_actualizacion();
    $automatica = actualizacion_activada();
} catch (RuntimeException $fallo) {
    $actualizacion = ['revisado' => 0, 'resultado' => $fallo->getMessage(), 'aviso' => ''];
    $automatica = false;
}
$turn = estado_turn();
$historial = consultar('SELECT s.*, e.nombre FROM sesiones s JOIN equipos e ON e.id = s.equipo_id
    ORDER BY s.creado DESC LIMIT 15')->fetchAll();
$estados = ['pendiente' => 'Sin respuesta', 'tomada' => 'Sin respuesta', 'respondida' => 'Sin confirmar',
    'activa' => 'Conectada', 'rechazada' => 'Rechazada', 'terminada' => 'Terminada'];

cabecera('Mis equipos'); ?>
<header class="barra">
  <h1>Mis equipos</h1>
  <form method="post"><?= campo_csrf() ?><input type="hidden" name="accion" value="salir">
    <button>Salir</button></form>
</header>
<main class="pagina" id="panel">
  <?php if ($vinculo): ?>
  <section class="aviso">
    <h2>Código de «<?= h($vinculo['nombre']) ?>»</h2>
    <p>Pégalo en ese equipo cuando el instalador lo pida. No se vuelve a mostrar.</p>
    <p class="codigo"><?= h($vinculo['codigo']) ?></p>
  </section>
  <?php endif ?>

  <?php if (!$equipos): ?>
  <p>Todavía no hay equipos. Agrega el primero aquí abajo.</p>
  <?php endif ?>
  <ul class="equipos">
    <?php foreach ($equipos as $equipo): ?>
    <li data-equipo="<?= (int) $equipo['id'] ?>">
      <a class="vista" href="<?= enlace('ver', 'id=' . (int) $equipo['id']) ?>" title="Así quedó la pantalla en la última conexión" hidden><img alt="Pantalla en la última conexión"></a>
      <span class="nombre"><?= h($equipo['nombre']) ?></span>
      <span class="estado">Comprobando…</span>
      <a class="boton principal" href="<?= enlace('ver', 'id=' . (int) $equipo['id']) ?>">Conectar</a>
      <a class="boton" href="<?= enlace('ver', 'id=' . (int) $equipo['id']) ?>#archivos">Archivos</a>
      <details><summary>Imagen</summary>
        <form method="post" class="linea"><?= campo_csrf() ?>
          <input type="hidden" name="accion" value="imagen">
          <input type="hidden" name="id" value="<?= (int) $equipo['id'] ?>">
          <?= campos_imagen($equipo) ?>
          <button>Guardar</button></form>
      </details>
      <details<?= (int) ($_GET['registro'] ?? 0) === (int) $equipo['id'] ? ' open' : '' ?>><summary>Registro</summary>
        <form method="post" class="linea"><?= campo_csrf() ?>
          <input type="hidden" name="accion" value="borrar_registro">
          <input type="hidden" name="id" value="<?= (int) $equipo['id'] ?>">
          <span class="registro" role="status">Comprobando…</span>
          <button disabled>Borrar registro</button></form>
      </details>
      <button class="peligro quitar" type="button">Quitar</button>
    </li>
    <?php endforeach ?>
  </ul>

  <form method="post" class="linea"><?= campo_csrf() ?>
    <input type="hidden" name="accion" value="agregar">
    <label>Agregar equipo <input name="nombre" maxlength="80" placeholder="Laptop de la sala" required></label>
    <button>Obtener código</button>
  </form>

  <?php if ($historial): ?>
  <h2>Últimas conexiones</h2>
  <div class="desplazable"><table>
    <thead><tr><th>Fecha</th><th>Equipo</th><th>Desde</th><th>Resultado</th></tr></thead>
    <tbody>
    <?php foreach ($historial as $s): ?>
      <tr><td><time data-momento="<?= (int) $s['creado'] ?>"><?= h(gmdate('Y-m-d H:i', (int) $s['creado'])) ?> UTC</time></td>
        <td><?= h($s['nombre']) ?></td><td><?= h($s['ip']) ?></td>
        <td><?= h($estados[$s['estado']] ?? $s['estado']) ?><?= $s['detalle'] !== '' ? ': ' . h($s['detalle']) : '' ?></td></tr>
    <?php endforeach ?>
    </tbody></table></div>
  <?php endif ?>

  <h2 id="portal">Versión del portal</h2>
  <p>Versión <?= VERSION_COMPLETA ?>: <?= h($actualizacion['resultado']) ?><?php if ($actualizacion['revisado']): ?>,
    comprobado el <time data-momento="<?= (int) $actualizacion['revisado'] ?>"><?= h(gmdate('Y-m-d H:i', (int) $actualizacion['revisado'])) ?> UTC</time><?php endif ?>.
    <?= h($actualizacion['aviso']) ?></p>
  <form method="post" class="linea" id="actualizar"><?= campo_csrf() ?>
    <input type="hidden" name="accion" value="actualizar">
    <label class="casilla"><input type="checkbox" name="automatica"<?= $automatica ? ' checked' : '' ?>> Actualizar automáticamente</label>
    <button name="buscar">Buscar ahora</button>
  </form>
  <p>Servidor TURN, para redes que no permiten la conexión directa: <?= $turn['problema'] === null ? 'sin configurar'
    : ($turn['problema'] === '' ? 'listo' : h($turn['problema'])) ?>.</p>
</main>
<dialog id="quitar" aria-labelledby="quitar-titulo">
  <form method="post"><?= campo_csrf() ?>
    <input type="hidden" name="accion" value="quitar">
    <input type="hidden" name="id">
    <h2 id="quitar-titulo">Quitar «<span id="quitar-nombre"></span>»</h2>
    <p>Ya no podrás conectarte a este equipo y se borrará su historial de conexiones. No se puede deshacer.</p>
    <label>Escribe <strong><?= PALABRA_QUITAR ?></strong> para confirmar <small>con la D mayúscula</small>
      <input name="confirmar" pattern="<?= PALABRA_QUITAR ?>" required autocomplete="off" autocapitalize="off"
        autocorrect="off" spellcheck="false"></label>
    <div class="botones"><button type="button" id="quitar-cancelar">Cancelar</button>
      <button class="peligro" id="quitar-aceptar" disabled>Quitar equipo</button></div>
  </form>
</dialog>
<script src="<?= estatico('panel.js') ?>"></script>
</body></html>
