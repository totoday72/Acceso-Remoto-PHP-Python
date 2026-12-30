<?php
declare(strict_types=1);

require_once __DIR__ . '/actualizar.php';
require_once __DIR__ . '/turn.php';

const VERSION_COMPLETA = '19.1.0.0'; // se sube con cada cambio del portal; el README explica cada número
const VERSION_PORTAL = 19;      // no cambiar ni quitar: el actualizador de la versión 19 solo entiende este número

const MAX_FALLOS_IP = 5;        // intentos fallidos por IP, o por navegador si ya entró antes
const MAX_FALLOS_TOTAL = 30;    // intentos fallidos entre todas las IP, sin contar los navegadores conocidos
const VENTANA_FALLOS = 900;     // en 15 minutos
const INACTIVIDAD = 3600;       // segundos sin usar el portal antes de pedir la contraseña
const VIDA_SESION = 12 * 3600;  // aunque se use sin parar
const VIDA_ENLACE = 60;         // segundos que sirve un enlace de entrada desde otra app
const VIDA_SOLICITUD = 60;      // segundos que una solicitud espera al equipo

// Opciones de imagen. Deben coincidir con las de video.py en el agente.
const CUADROS = [5, 10, 15, 20, 30];
const CALIDADES = ['baja' => 'Baja', 'media' => 'Media', 'alta' => 'Alta', 'maxima' => 'Máxima'];

function config(string $clave)
{
    static $config = null;
    if ($config === null) {
        $config = require __DIR__ . '/config.php';
    }
    return $config[$clave] ?? null;
}

function es_local(): bool
{
    return in_array($_SERVER['REMOTE_ADDR'] ?? '', ['127.0.0.1', '::1'], true)
        && preg_match('/^(localhost|127\.0\.0\.1)(:\d+)?$/', $_SERVER['HTTP_HOST'] ?? '') === 1;
}

function es_https(): bool
{
    if (!empty($_SERVER['HTTPS']) && strtolower((string) $_SERVER['HTTPS']) !== 'off') {
        return true;
    }
    return config('confiar_en_proxy_https')
        && strtolower($_SERVER['HTTP_X_FORWARDED_PROTO'] ?? '') === 'https';
}

function cabeceras_seguras(): void
{
    header("Content-Security-Policy: default-src 'none'; script-src 'self'; style-src 'self'; "
        . "img-src 'self' data:; connect-src 'self'; media-src 'self' blob:; form-action 'self'; "
        . "base-uri 'none'; frame-ancestors 'none'");
    header('X-Content-Type-Options: nosniff');
    header('X-Frame-Options: DENY');
    header('Referrer-Policy: no-referrer');
    header('Cache-Control: no-store');
}

/** Corta la petición si no va cifrada. Solo se permite HTTP en el propio equipo, para pruebas. */
function exigir_https(bool $api = false): void
{
    ini_set('display_errors', '0'); // un error no debe mostrar rutas ni datos del servidor
    header_remove('X-Powered-By');
    cabeceras_seguras();
    if (is_file(rtrim((string) config('carpeta_datos'), '/') . '/actualizacion/en-prueba.json')) {
        deshacer_abandonada();
    }
    if (es_https()) {
        header('Strict-Transport-Security: max-age=31536000');
        return;
    }
    if (es_local()) {
        return;
    }
    if ($api) {
        responder(['error' => 'Se requiere HTTPS'], 403);
    }
    http_response_code(403);
    exit('Este portal solo funciona con HTTPS. Activa el certificado SSL gratuito en el panel de tu hosting '
        . 'y entra con https://');
}

function bd(): PDO
{
    static $pdo = null;
    if ($pdo !== null) {
        return $pdo;
    }
    $clave = (string) config('clave_instalacion');
    if (strlen($clave) < 16) {
        http_response_code(500);
        exit('Falta configurar "clave_instalacion" (16 caracteres o más) en privado/config.php');
    }
    // El nombre sale de la clave para que no se pueda adivinar si el servidor ignora .htaccess.
    $nombre = 'datos-' . substr(hash_hmac('sha256', 'base-de-datos', $clave), 0, 32) . '.sqlite';
    $pdo = new PDO('sqlite:' . rtrim((string) config('carpeta_datos'), '/') . '/' . $nombre);
    $pdo->setAttribute(PDO::ATTR_ERRMODE, PDO::ERRMODE_EXCEPTION);
    $pdo->setAttribute(PDO::ATTR_DEFAULT_FETCH_MODE, PDO::FETCH_ASSOC);
    $pdo->exec('PRAGMA busy_timeout = 5000');
    $pdo->exec('PRAGMA foreign_keys = ON');
    $pdo->exec('PRAGMA secure_delete = ON'); // lo borrado no queda en el archivo
    if ((int) $pdo->query('PRAGMA user_version')->fetchColumn() < 1) {
        $pdo->exec('
            CREATE TABLE IF NOT EXISTS usuarios (
                id INTEGER PRIMARY KEY, nombre TEXT UNIQUE NOT NULL, clave TEXT NOT NULL,
                totp TEXT NOT NULL, totp_ultimo INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS equipos (
                id INTEGER PRIMARY KEY AUTOINCREMENT, nombre TEXT NOT NULL, token TEXT NOT NULL,
                visto INTEGER NOT NULL DEFAULT 0, creado INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS sesiones (
                id TEXT PRIMARY KEY,
                equipo_id INTEGER NOT NULL REFERENCES equipos(id) ON DELETE CASCADE,
                estado TEXT NOT NULL, oferta TEXT, respuesta TEXT,
                ip TEXT NOT NULL, creado INTEGER NOT NULL, detalle TEXT NOT NULL DEFAULT \'\');
            CREATE INDEX IF NOT EXISTS sesiones_equipo ON sesiones (equipo_id, estado);
            CREATE TABLE IF NOT EXISTS fallos (ip TEXT NOT NULL, momento INTEGER NOT NULL);
            PRAGMA user_version = 1;');
    }
    if ((int) $pdo->query('PRAGMA user_version')->fetchColumn() < 2) {
        $pdo->exec('BEGIN IMMEDIATE');
        // Se comprueba otra vez: otra petición pudo actualizar la base mientras esta esperaba.
        if ((int) $pdo->query('PRAGMA user_version')->fetchColumn() < 2) {
            $pdo->exec("ALTER TABLE equipos ADD COLUMN fps INTEGER NOT NULL DEFAULT 15");
            $pdo->exec("ALTER TABLE equipos ADD COLUMN calidad TEXT NOT NULL DEFAULT 'alta'");
            $pdo->exec('PRAGMA user_version = 2');
        }
        $pdo->exec('COMMIT');
    }
    if ((int) $pdo->query('PRAGMA user_version')->fetchColumn() < 3) {
        $pdo->exec('
            CREATE TABLE IF NOT EXISTS enlaces_usados (numero TEXT PRIMARY KEY, caduca INTEGER NOT NULL);
            PRAGMA user_version = 3;');
    }
    if ((int) $pdo->query('PRAGMA user_version')->fetchColumn() < 4) {
        $pdo->exec('BEGIN IMMEDIATE');
        if ((int) $pdo->query('PRAGMA user_version')->fetchColumn() < 4) {
            // registro: bytes que ocupa agente.log, o -1 si el agente es anterior y no lo dice.
            $pdo->exec('ALTER TABLE equipos ADD COLUMN registro INTEGER NOT NULL DEFAULT -1');
            // borrar_registro: número de la petición de borrado que falta por cumplir, o 0.
            $pdo->exec('ALTER TABLE equipos ADD COLUMN borrar_registro INTEGER NOT NULL DEFAULT 0');
            $pdo->exec('PRAGMA user_version = 4');
        }
        $pdo->exec('COMMIT');
    }
    if ((int) $pdo->query('PRAGMA user_version')->fetchColumn() < 5) {
        // Una sola imagen por equipo: la de la última conexión.
        $pdo->exec('
            CREATE TABLE IF NOT EXISTS vistas (
                equipo_id INTEGER PRIMARY KEY REFERENCES equipos(id) ON DELETE CASCADE,
                imagen TEXT NOT NULL, momento INTEGER NOT NULL);
            PRAGMA user_version = 5;');
    }
    if ((int) $pdo->query('PRAGMA user_version')->fetchColumn() < 6) {
        $pdo->exec('
            CREATE TABLE IF NOT EXISTS turn (
                huella TEXT PRIMARY KEY, servidor TEXT NOT NULL, caduca INTEGER NOT NULL,
                fallo INTEGER NOT NULL, problema TEXT NOT NULL);
            PRAGMA user_version = 6;');
    }
    return $pdo;
}

function guardar_imagen(int $equipo, $fps, $calidad): bool
{
    if (!in_array((int) $fps, CUADROS, true) || !is_string($calidad) || !isset(CALIDADES[$calidad])) {
        return false;
    }
    consultar('UPDATE equipos SET fps = ?, calidad = ? WHERE id = ?', [(int) $fps, $calidad, $equipo]);
    return true;
}

/** Las dos listas para elegir cuadros por segundo y calidad. */
function campos_imagen(array $equipo): string
{
    $html = '<label>Calidad <select name="calidad">';
    foreach (CALIDADES as $valor => $texto) {
        $html .= '<option value="' . $valor . '"' . ($valor === $equipo['calidad'] ? ' selected' : '') . ">$texto</option>";
    }
    $html .= '</select></label> <label>Cuadros/s <select name="fps">';
    foreach (CUADROS as $valor) {
        $html .= "<option" . ($valor === (int) $equipo['fps'] ? ' selected' : '') . ">$valor</option>";
    }
    return $html . '</select></label>';
}

/** Dirección de una página, sin «.php» si el .htaccess está funcionando. */
function enlace(string $pagina, string $consulta = ''): string
{
    if (!direcciones_limpias()) {
        $pagina .= '.php';
    } elseif ($pagina === 'index') {
        $pagina = './';
    }
    return $pagina . ($consulta !== '' ? "?$consulta" : '');
}

function direcciones_limpias(): bool
{
    return ($_SERVER['DIRECCIONES_LIMPIAS'] ?? $_SERVER['REDIRECT_DIRECCIONES_LIMPIAS'] ?? '') === '1';
}

/** Si alguien abre la dirección antigua, terminada en .php, lo lleva a la nueva. */
function limpiar_direccion(): void
{
    [$ruta, $consulta] = explode('?', $_SERVER['REQUEST_URI'] ?? '', 2) + ['', ''];
    if ($_SERVER['REQUEST_METHOD'] === 'GET' && direcciones_limpias()
        && preg_match('~/(index|ver|instalar)\.php$~', $ruta, $partes)) {
        header('Location: ' . enlace($partes[1], $consulta));
        exit;
    }
}

/** Dirección de un archivo estático que cambia al actualizarlo, para que el navegador no use el viejo. */
function estatico(string $archivo): string
{
    return "estatico/$archivo?v=" . filemtime(__DIR__ . "/../estatico/$archivo");
}

function consultar(string $sql, array $valores = []): PDOStatement
{
    $consulta = bd()->prepare($sql);
    $consulta->execute($valores);
    return $consulta;
}

function hay_usuario(): bool
{
    return (bool) consultar('SELECT COUNT(*) FROM usuarios')->fetchColumn();
}

/** Con $cuenta en false, la petición no alarga la sesión: es la página la que pregunta sola, no la persona. */
function iniciar_sesion_php(bool $cuenta = true): void
{
    // En un hosting compartido, la carpeta de sesiones de PHP puede ser la misma para otros clientes.
    $carpeta = rtrim((string) config('carpeta_datos'), '/') . '/sesiones-'
        . substr(hash_hmac('sha256', 'sesiones', (string) config('clave_instalacion')), 0, 32);
    if (is_dir($carpeta) || @mkdir($carpeta, 0700) || is_dir($carpeta)) {
        session_save_path($carpeta);
        ini_set('session.gc_maxlifetime', (string) VIDA_SESION);
        ini_set('session.gc_probability', '1');
        ini_set('session.gc_divisor', '100');
    }
    session_name('remoto');
    session_set_cookie_params([
        'lifetime' => 0,
        'path' => rtrim(dirname($_SERVER['SCRIPT_NAME']), '/\\') . '/',
        'secure' => es_https(),
        'httponly' => true,
        'samesite' => 'Strict',
    ]);
    ini_set('session.use_strict_mode', '1');
    session_start();
    if (isset($_SESSION['usuario']) && (time() - ($_SESSION['actividad'] ?? 0) > INACTIVIDAD
        || time() - ($_SESSION['inicio'] ?? 0) > VIDA_SESION)) {
        $_SESSION = [];
        session_regenerate_id(true);
    }
    if ($cuenta) {
        $_SESSION['actividad'] = time();
    }
    if (empty($_SESSION['csrf'])) {
        $_SESSION['csrf'] = bin2hex(random_bytes(32));
    }
}

function exigir_usuario(bool $api = false): void
{
    if (!empty($_SESSION['usuario'])) {
        return;
    }
    if ($api) {
        responder(['error' => 'Tu sesión terminó. Vuelve a entrar.'], 401);
    }
    header('Location: ' . enlace('index'));
    exit;
}

function exigir_csrf(): void
{
    $enviado = $_POST['csrf'] ?? $_SERVER['HTTP_X_CSRF'] ?? '';
    if (!is_string($enviado) || !hash_equals($_SESSION['csrf'], $enviado)) {
        http_response_code(403);
        exit('La página caducó. Vuelve atrás y recárgala.');
    }
}

function campo(string $nombre): string
{
    $valor = $_POST[$nombre] ?? '';
    return is_string($valor) ? $valor : '';
}

function h(string $texto): string
{
    return htmlspecialchars($texto, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
}

function responder(array $datos, int $codigo = 200): void
{
    http_response_code($codigo);
    header('Content-Type: application/json; charset=utf-8');
    echo json_encode($datos, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_INVALID_UTF8_SUBSTITUTE);
    exit;
}

/** Lee el cuerpo JSON de la petición, con un tope de tamaño. */
function cuerpo_json(): array
{
    $texto = file_get_contents('php://input', false, null, 0, 200001);
    $datos = strlen((string) $texto) <= 200000 ? json_decode((string) $texto, true) : null;
    if (!is_array($datos)) {
        responder(['error' => 'Petición no válida'], 400);
    }
    return $datos;
}

function ip(): string
{
    return (string) ($_SERVER['REMOTE_ADDR'] ?? '');
}

/** Deja la sesión abierta para ese usuario, con identificadores nuevos. */
function abrir_sesion(int $usuario): void
{
    intento_correcto();
    session_regenerate_id(true);
    $_SESSION['usuario'] = $usuario;
    $_SESSION['inicio'] = $_SESSION['actividad'] = time();
    $_SESSION['csrf'] = bin2hex(random_bytes(32));
}

// --- Entrada desde otra app ---

/** Lee un valor de privado/.env. Devuelve '' si no está. */
function valor_env(string $nombre): string
{
    $lineas = @file(__DIR__ . '/.env', FILE_IGNORE_NEW_LINES) ?: [];
    foreach ($lineas as $linea) {
        // El Bloc de notas puede guardar una marca invisible al principio del archivo.
        if (preg_match('/^(?:\xEF\xBB\xBF)?\s*' . preg_quote($nombre, '/') . '\s*=(.*)$/', $linea, $partes)) {
            return trim($partes[1], " \t\r\"'");
        }
    }
    return '';
}

/** Comprueba un enlace «caduca.numero.firma» y lo gasta: cada uno sirve una sola vez. */
function enlace_valido(string $enlace, string $clave): bool
{
    if (!preg_match('/^(\d{10})\.([0-9a-f]{32})\.([0-9a-f]{64})$/D', $enlace, $partes)) {
        return false;
    }
    [, $caduca, $numero, $firma] = $partes;
    if (!hash_equals(hash_hmac('sha256', "acceso-remoto\n$caduca\n$numero", $clave), $firma)
        || $caduca < time() || $caduca > time() + VIDA_ENLACE) {
        return false;
    }
    consultar('DELETE FROM enlaces_usados WHERE caduca < ?', [time()]);
    return consultar('INSERT OR IGNORE INTO enlaces_usados (numero, caduca) VALUES (?, ?)', [$numero, $caduca])
        ->rowCount() === 1;
}

/** A quién se le cuentan los intentos: al navegador si ya entró antes, y si no, a su dirección de internet. */
function origen_intento(): string
{
    $partes = explode('.', is_string($_COOKIE['conocido'] ?? null) ? $_COOKIE['conocido'] : '');
    if (count($partes) === 2 && hash_equals(firma_navegador($partes[0]), $partes[1])) {
        return 'navegador:' . $partes[0];
    }
    $binaria = (string) @inet_pton(ip());
    // En IPv6 cada conexión doméstica tiene millones de direcciones: se cuenta la red entera.
    return strlen($binaria) === 16 ? 'red:' . bin2hex(substr($binaria, 0, 8)) : ip();
}

/** Depende de la contraseña: al crear el usuario de nuevo, los navegadores anteriores dejan de ser conocidos. */
function firma_navegador(string $numero): string
{
    $clave = (string) consultar('SELECT clave FROM usuarios LIMIT 1')->fetchColumn();
    return hash_hmac('sha256', "navegador\n$numero\n$clave", (string) config('clave_instalacion'));
}

/**
 * Reserva un intento de entrada, o devuelve false si ya hubo demasiados. Se anota antes de comprobar la
 * contraseña para que muchas peticiones a la vez no puedan pasarse del límite.
 */
function tomar_intento(): bool
{
    $origen = origen_intento();
    $conocido = strncmp($origen, 'navegador:', 10) === 0;
    bd()->exec('BEGIN IMMEDIATE');
    consultar('DELETE FROM fallos WHERE momento < ?', [time() - VENTANA_FALLOS]);
    $libre = consultar('SELECT COUNT(*) FROM fallos WHERE ip = ?', [$origen])->fetchColumn() < MAX_FALLOS_IP
        && ($conocido || consultar("SELECT COUNT(*) FROM fallos WHERE ip NOT LIKE 'navegador:%'")->fetchColumn()
            < MAX_FALLOS_TOTAL);
    if ($libre) {
        consultar('INSERT INTO fallos (ip, momento) VALUES (?, ?)', [$origen, time()]);
    }
    bd()->exec('COMMIT');
    return $libre;
}

function olvidar_fallos(): void
{
    consultar('DELETE FROM fallos WHERE ip = ?', [origen_intento()]);
}

/** Tras entrar bien: olvida los fallos y recuerda este navegador, para que nadie de fuera pueda bloquearlo. */
function intento_correcto(): void
{
    olvidar_fallos();
    $numero = bin2hex(random_bytes(16));
    setcookie('conocido', $numero . '.' . firma_navegador($numero), [
        'expires' => time() + 365 * 86400,
        'path' => rtrim(dirname($_SERVER['SCRIPT_NAME']), '/\\') . '/',
        'secure' => es_https(),
        'httponly' => true,
        'samesite' => 'Strict',
    ]);
}

// --- Verificación en dos pasos (TOTP, RFC 6238) ---

const BASE32 = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';

function totp_secreto(): string
{
    $secreto = '';
    for ($i = 0; $i < 32; $i++) {
        $secreto .= BASE32[random_int(0, 31)];
    }
    return $secreto;
}

function totp_codigo(string $secreto, int $paso): string
{
    $bits = '';
    foreach (str_split($secreto) as $letra) {
        $bits .= str_pad(decbin((int) strpos(BASE32, $letra)), 5, '0', STR_PAD_LEFT);
    }
    $clave = '';
    foreach (str_split($bits, 8) as $octeto) {
        if (strlen($octeto) === 8) {
            $clave .= chr((int) bindec($octeto));
        }
    }
    $hash = hash_hmac('sha1', pack('J', $paso), $clave, true);
    $inicio = ord($hash[19]) & 15;
    $numero = unpack('N', substr($hash, $inicio, 4))[1] & 0x7fffffff;
    return str_pad((string) ($numero % 1000000), 6, '0', STR_PAD_LEFT);
}

/** Devuelve el paso de tiempo que coincide, o 0. Un paso ya usado no vuelve a servir. */
function totp_verificar(string $secreto, string $codigo, int $ultimo = 0): int
{
    $codigo = preg_replace('/\s+/', '', $codigo);
    $actual = intdiv(time(), 30);
    foreach ([$actual, $actual - 1, $actual + 1] as $paso) {
        if ($paso > $ultimo && hash_equals(totp_codigo($secreto, $paso), (string) $codigo)) {
            return $paso;
        }
    }
    return 0;
}

// --- Páginas ---

function cabecera(string $titulo, string $clase = ''): void
{
    echo '<!doctype html><html lang="es"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<meta name="robots" content="noindex"><title>', h($titulo), '</title>',
        '<link rel="stylesheet" href="', estatico('estilo.css'), '"></head><body class="', h($clase), '">';
}

function campo_csrf(): string
{
    return '<input type="hidden" name="csrf" value="' . h($_SESSION['csrf']) . '">';
}
