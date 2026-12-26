<?php
declare(strict_types=1);
require __DIR__ . '/privado/lib.php';

exigir_https();
limpiar_direccion();
iniciar_sesion_php();
if (hay_usuario()) {
    header('Location: ' . enlace('index'));
    exit;
}

$_SESSION['totp_nuevo'] = $_SESSION['totp_nuevo'] ?? totp_secreto();
$secreto = $_SESSION['totp_nuevo'];
$error = '';
$usuario = trim(campo('usuario'));

if ($_SERVER['REQUEST_METHOD'] === 'POST') {
    exigir_csrf();
    if (!tomar_intento()) {
        $error = 'Demasiados intentos. Espera 15 minutos.';
    } elseif (!hash_equals((string) config('clave_instalacion'), campo('clave_instalacion'))) {
        $error = 'La clave de instalación no coincide con la de privado/config.php.';
    } else {
        olvidar_fallos(); // la clave es buena: los demás errores del formulario no cuentan como ataque
        if ($usuario === '' || strlen(campo('clave')) < 12) {
            $error = 'Escribe un usuario y una contraseña de 12 caracteres o más.';
        } elseif (strlen(campo('clave')) > 72) {
            $error = 'La contraseña no puede pasar de 72 caracteres.';
        } elseif (campo('clave') !== campo('clave2')) {
            $error = 'Las dos contraseñas no son iguales.';
        } elseif (!($paso = totp_verificar($secreto, campo('codigo')))) {
            $error = 'El código de 6 números no es correcto. Revisa que la hora del teléfono sea automática.';
        } else {
            consultar(
                'INSERT INTO usuarios (id, nombre, clave, totp, totp_ultimo) VALUES (1, ?, ?, ?, ?)',
                [$usuario, password_hash(campo('clave'), PASSWORD_DEFAULT), $secreto, $paso]
            );
            intento_correcto();
            unset($_SESSION['totp_nuevo']);
            header('Location: ' . enlace('index'));
            exit;
        }
    }
}

cabecera('Instalar acceso remoto', 'centrada');
?>
<main class="tarjeta">
  <h1>Crear tu usuario</h1>
  <?php if ($error): ?><p class="aviso error" role="alert"><?= h($error) ?></p><?php endif ?>
  <form method="post" autocomplete="off">
    <?= campo_csrf() ?>
    <label>Clave de instalación <small>la que pusiste en privado/config.php</small>
      <input type="password" name="clave_instalacion" required></label>
    <label>Usuario <input name="usuario" value="<?= h($usuario) ?>" autocomplete="username" required></label>
    <label>Contraseña <small>12 caracteres o más</small>
      <input type="password" name="clave" minlength="12" autocomplete="new-password" required></label>
    <label>Repite la contraseña
      <input type="password" name="clave2" minlength="12" autocomplete="new-password" required></label>
    <p>En Google Authenticator u otra app parecida, elige <b>Ingresar clave de configuración</b>,
      tipo <b>Basada en tiempo</b>, y escribe:</p>
    <p class="codigo"><?= h(trim(chunk_split($secreto, 4, ' '))) ?></p>
    <label>Código de 6 números que muestra la app
      <input name="codigo" inputmode="numeric" maxlength="7" autocomplete="one-time-code" required></label>
    <button class="principal">Crear usuario</button>
  </form>
</main>
</body></html>
