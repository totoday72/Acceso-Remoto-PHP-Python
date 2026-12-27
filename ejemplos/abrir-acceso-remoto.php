<?php
// Abre el portal de acceso remoto sin contraseña ni código. Copia este archivo en tu otra app (por ejemplo, el
// índice de proyectos), ajusta las tres partes de abajo y enlázalo: <a href="abrir-acceso-remoto.php">Acceso remoto</a>
declare(strict_types=1);

// 1. La dirección de tu portal, terminada en /
const PORTAL = 'https://TU-DOMINIO/remoto/';

// 2. Dónde está el .env del portal en el hosting. Así la clave se guarda en un solo sitio.
const ARCHIVO_ENV = __DIR__ . '/remoto/privado/.env';

// 3. Quién puede usarlo. IMPORTANTE: quien pase esta comprobación entra a tu portal.
//    Cambia 'usuario' por el dato que tu app guarda en la sesión cuando alguien termina de entrar. Si tu app pide un
//    código del teléfono, tiene que ser un dato que solo exista después de ponerlo, no solo la contraseña.
function ha_entrado(): bool
{
    session_start();
    return !empty($_SESSION['usuario']);
}

// ----- De aquí para abajo no hay que cambiar nada -----

header('Cache-Control: no-store');
header('Referrer-Policy: no-referrer');
if (!ha_entrado()) {
    http_response_code(403);
    exit('Primero entra en esta app.');
}
$env = (string) @file_get_contents(ARCHIVO_ENV);
if (!preg_match('/^(?:\xEF\xBB\xBF)?\s*ACCESO_CLAVE\s*=(.*)$/m', $env, $partes)
    || strlen($clave = trim($partes[1], " \t\r\"'")) < 32) {
    http_response_code(500);
    exit('No se encontró una ACCESO_CLAVE de 32 caracteres o más. Revisa ARCHIVO_ENV.');
}
// El enlace caduca en 45 segundos y sirve una sola vez. La clave no viaja en él, solo la firma.
$caduca = time() + 45;
$numero = bin2hex(random_bytes(16));
$firma = hash_hmac('sha256', "acceso-remoto\n$caduca\n$numero", $clave);
header('Location: ' . PORTAL . "acceso.php?e=$caduca.$numero.$firma");
