<?php
// Entrada desde otra app: abre la sesión con un enlace firmado, sin contraseña ni código del teléfono.
// La otra app lo crea con la clave de privado/.env (mira ejemplos/abrir-acceso-remoto.php).
declare(strict_types=1);
require __DIR__ . '/privado/lib.php';

const CLAVE_MINIMA = 32;

exigir_https();
$clave = valor_env('ACCESO_CLAVE');
$enlace = $_GET['e'] ?? '';
$error = '';
if ($clave === '') {
    $error = 'La entrada desde otra app está apagada. Se activa con ACCESO_CLAVE en privado/.env.';
} elseif (strlen($clave) < CLAVE_MINIMA) {
    $error = 'ACCESO_CLAVE debe tener ' . CLAVE_MINIMA . ' caracteres o más.';
} elseif (!hay_usuario()) {
    $error = 'Primero crea tu usuario en el portal.';
} elseif (!is_string($enlace) || !enlace_valido($enlace, $clave)) {
    $error = 'Este enlace ya se usó o caducó. Vuelve a abrir el portal desde tu otra app.';
}

if ($error !== '') {
    http_response_code(403);
    cabecera('Entrar', 'centrada');
    echo '<main class="tarjeta"><p class="aviso error" role="alert">', h($error), '</p>',
        '<a class="boton" href="', enlace('index'), '">Entrar con contraseña</a></main></body></html>';
    exit;
}

iniciar_sesion_php();
abrir_sesion((int) consultar('SELECT id FROM usuarios LIMIT 1')->fetchColumn());
// No se redirige con Location: viniendo de otro sitio, el navegador no enviaría la cookie de la sesión.
header('Refresh: 0; url=' . enlace('index'));
cabecera('Entrando', 'centrada');
echo '<main class="tarjeta"><p>Entrando…</p><a class="boton" href="', enlace('index'), '">Continuar</a></main></body></html>';
