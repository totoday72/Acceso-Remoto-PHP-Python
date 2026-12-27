<?php
// Mensajería entre el navegador y el agente. Solo intercambia la "oferta" y la "respuesta" de WebRTC:
// la imagen, el ratón y el teclado van cifrados directamente entre los dos equipos.
declare(strict_types=1);
require __DIR__ . '/privado/lib.php';

exigir_https(true);
$accion = $_GET['a'] ?? '';
$es_post = $_SERVER['REQUEST_METHOD'] === 'POST';

function agente_actual(): int
{
    $id = (int) ($_SERVER['HTTP_X_EQUIPO'] ?? 0);
    $token = (string) ($_SERVER['HTTP_X_TOKEN'] ?? '');
    $fila = consultar('SELECT token, visto FROM equipos WHERE id = ?', [$id])->fetch();
    if (!$fila || !hash_equals($fila['token'], hash('sha256', $token))) {
        responder(['error' => 'Equipo no autorizado'], 401);
    }
    if (time() - (int) $fila['visto'] >= 15) {
        consultar('UPDATE equipos SET visto = ? WHERE id = ?', [time(), $id]);
    }
    return $id;
}

function texto($valor, int $maximo): string
{
    if (!is_string($valor) || $valor === '' || strlen($valor) > $maximo) {
        responder(['error' => 'Petición no válida'], 400);
    }
    return $valor;
}

// ----- Peticiones del agente -----

if ($accion === 'agente_consultar' && $es_post) {
    $id = agente_actual();
    $datos = cuerpo_json();
    if (is_int($datos['registro'] ?? null)) {
        consultar('UPDATE equipos SET registro = ? WHERE id = ? AND registro <> ?',
            [$datos['registro'], $id, $datos['registro']]);
    }
    $borrar = (int) consultar('SELECT borrar_registro FROM equipos WHERE id = ?', [$id])->fetchColumn();
    if ($borrar && ($datos['borrado'] ?? null) === $borrar) {
        consultar('UPDATE equipos SET borrar_registro = 0 WHERE id = ? AND borrar_registro = ?', [$id, $borrar]);
        $borrar = 0;
    }
    $respuesta = ['esperar' => max(2, (int) config('segundos_consulta')), 'solicitud' => null,
        'borrar_registro' => $borrar];
    // Para que el equipo mande borrar la imagen guardada si en él se desactivó la vista previa.
    $respuesta['vista'] = (bool) consultar('SELECT 1 FROM vistas WHERE equipo_id = ?', [$id])->fetchColumn();
    $fila = consultar(
        "SELECT id, oferta, ip FROM sesiones WHERE equipo_id = ? AND estado = 'pendiente' AND creado > ?
         ORDER BY creado DESC LIMIT 1",
        [$id, time() - VIDA_SOLICITUD]
    )->fetch();
    if ($fila && consultar(
        "UPDATE sesiones SET estado = 'tomada', oferta = NULL WHERE id = ? AND estado = 'pendiente'",
        [$fila['id']]
    )->rowCount() === 1) {
        $fila['ice'] = config('servidores_ice');
        $respuesta['solicitud'] = $fila;
    }
    confirmar_version();
    actualizar_si_toca();
    responder($respuesta);
}

if ($accion === 'agente_vista' && $es_post) {
    $id = agente_actual();
    $imagen = cuerpo_json()['imagen'] ?? null;
    if ($imagen === '') { // se desactivó la vista previa en el equipo
        consultar('DELETE FROM vistas WHERE equipo_id = ?', [$id]);
        responder(['ok' => true]);
    }
    $imagen = texto($imagen, 150000);
    if (strncmp((string) base64_decode($imagen, true), "\xFF\xD8\xFF", 3) !== 0) {
        responder(['error' => 'La imagen no es válida'], 400);
    }
    consultar('INSERT OR REPLACE INTO vistas (equipo_id, imagen, momento) VALUES (?, ?, ?)', [$id, $imagen, time()]);
    responder(['ok' => true]);
}

// Solo permite leer el código. El agente lo descarga directamente de GitHub: este portal no interviene.
if ($accion === 'agente_actualizaciones' && $es_post) {
    agente_actual();
    responder(['clave' => valor_env('GITHUB_CLAVE')]);
}

if ($accion === 'agente_responder' && $es_post) {
    $id = agente_actual();
    $datos = cuerpo_json();
    $hecho = consultar(
        "UPDATE sesiones SET estado = 'respondida', respuesta = ? WHERE id = ? AND equipo_id = ? AND estado = 'tomada'",
        [texto($datos['respuesta'] ?? null, 100000), texto($datos['id'] ?? null, 64), $id]
    )->rowCount();
    responder(['ok' => $hecho === 1]);
}

if ($accion === 'agente_estado' && $es_post) {
    $id = agente_actual();
    $datos = cuerpo_json();
    $estado = texto($datos['estado'] ?? null, 20);
    if (!in_array($estado, ['activa', 'rechazada', 'terminada'], true)) {
        responder(['error' => 'Petición no válida'], 400);
    }
    $detalle = is_string($datos['detalle'] ?? null) ? substr($datos['detalle'], 0, 200) : '';
    consultar(
        'UPDATE sesiones SET estado = ?, detalle = ? WHERE id = ? AND equipo_id = ?',
        [$estado, $detalle, texto($datos['id'] ?? null, 64), $id]
    );
    responder(['ok' => true]);
}

// ----- Prueba de una versión nueva del portal -----

if ($accion === 'salud') {
    salud();
}

// ----- Peticiones del navegador -----

iniciar_sesion_php(!in_array($accion, ['equipos', 'vista'], true));
exigir_usuario(true);
$sesion_csrf = $_SESSION['csrf'];
session_write_close(); // libera el archivo de sesión para no bloquear otras peticiones

if ($accion === 'equipos') {
    $limite = max(2, (int) config('segundos_consulta')) + 30;
    $lista = [];
    foreach (consultar('SELECT id, visto, registro, borrar_registro, momento AS vista
        FROM equipos LEFT JOIN vistas ON equipo_id = id') as $fila) {
        $lista[] = ['id' => (int) $fila['id'], 'visto' => (int) $fila['visto'],
            'conectado' => time() - (int) $fila['visto'] < $limite,
            'registro' => (int) $fila['registro'], 'borrando' => (bool) $fila['borrar_registro'],
            'vista' => (int) $fila['vista']];
    }
    responder(['equipos' => $lista]);
}

if ($accion === 'vista') {
    $imagen = consultar('SELECT imagen FROM vistas WHERE equipo_id = ?', [(int) ($_GET['id'] ?? 0)])->fetchColumn();
    if (!$imagen) {
        responder(['error' => 'No hay vista previa'], 404);
    }
    header('Content-Type: image/jpeg');
    header('X-Content-Type-Options: nosniff');
    header('Cache-Control: no-store');
    exit(base64_decode($imagen));
}

if ($accion === 'ice') {
    responder(['ice' => config('servidores_ice')]);
}

if (in_array($accion, ['solicitar', 'imagen'], true) && $es_post) {
    if (!hash_equals($sesion_csrf, (string) ($_SERVER['HTTP_X_CSRF'] ?? ''))) {
        responder(['error' => 'La página caducó. Recárgala.'], 403);
    }
    $datos = cuerpo_json();
    $equipo = (int) ($datos['equipo'] ?? 0);
    if ($accion === 'imagen') {
        $hecho = guardar_imagen($equipo, $datos['fps'] ?? null, $datos['calidad'] ?? null);
        responder($hecho ? ['ok' => true] : ['error' => 'Ajuste no válido'], $hecho ? 200 : 400);
    }
    if (!consultar('SELECT 1 FROM equipos WHERE id = ?', [$equipo])->fetchColumn()) {
        responder(['error' => 'Ese equipo ya no existe'], 404);
    }
    $id = bin2hex(random_bytes(16));
    // Una solicitud nueva reemplaza a la que siguiera esperando, y se conservan 90 días de historial.
    consultar("UPDATE sesiones SET estado = 'terminada', oferta = NULL, detalle = 'reemplazada'
        WHERE equipo_id = ? AND estado = 'pendiente'", [$equipo]);
    consultar('DELETE FROM sesiones WHERE creado < ?', [time() - 90 * 86400]);
    consultar(
        "INSERT INTO sesiones (id, equipo_id, estado, oferta, ip, creado) VALUES (?, ?, 'pendiente', ?, ?, ?)",
        [$id, $equipo, texto($datos['oferta'] ?? null, 100000), ip(), time()]
    );
    responder(['id' => $id]);
}

if ($accion === 'respuesta') {
    $fila = consultar(
        'SELECT estado, respuesta, detalle FROM sesiones WHERE id = ?',
        [is_string($_GET['id'] ?? null) ? $_GET['id'] : '']
    )->fetch();
    if (!$fila) {
        responder(['error' => 'Esa conexión ya no existe'], 404);
    }
    responder($fila);
}

responder(['error' => 'Acción desconocida'], 404);
