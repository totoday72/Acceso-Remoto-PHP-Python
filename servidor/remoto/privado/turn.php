<?php
// Servidor TURN de Cloudflare: retransmite la conexión, ya cifrada, cuando las redes no permiten un camino directo.
//
// La clave está en privado/.env y no sale del hosting. Con ella se piden a Cloudflare credenciales que caducan, y esas son
// las que reciben el navegador y el agente.
declare(strict_types=1);

const TURN_DURA = 86400;       // segundos que sirven las credenciales
const TURN_MARGEN = 46800;     // se renuevan cuando les quedan 13 h, para que cubran la sesión más larga
const TURN_REINTENTO = 300;    // segundos sin volver a preguntar tras un fallo, para no frenar cada conexión

/** Los servidores de config.php y, si está configurado, el TURN de Cloudflare. */
function servidores_ice(): array
{
    $servidores = (array) config('servidores_ice');
    $turn = estado_turn()['servidor'];
    return $turn ? array_merge($servidores, [$turn]) : $servidores;
}

/** Devuelve servidor (o null) y problema (''=ninguno, null=sin configurar). */
function estado_turn(): array
{
    $id = valor_env('TURN_ID');
    $secreto = valor_env('TURN_SECRETO');
    if ($id === '' && $secreto === '') {
        return ['servidor' => null, 'problema' => null];
    }
    if (!preg_match('/^[\w-]{8,100}$/D', $id) || !preg_match('/^[\x21-\x7e]{8,300}$/D', $secreto)) {
        return ['servidor' => null, 'problema' => 'TURN_ID o TURN_SECRETO está incompleto en privado/.env'];
    }
    $huella = hash('sha256', "$id\n$secreto"); // al cambiar la clave, lo guardado deja de valer
    $guardado = consultar('SELECT * FROM turn WHERE huella = ?', [$huella])->fetch()
        ?: ['servidor' => '', 'caduca' => 0, 'fallo' => 0, 'problema' => ''];
    $servidor = $guardado['caduca'] > time() ? json_decode($guardado['servidor'], true) : null;
    if ($guardado['caduca'] < time() + TURN_MARGEN && $guardado['fallo'] < time() - TURN_REINTENTO) {
        try {
            $servidor = pedir_turn($id, $secreto);
            $guardado = ['servidor' => json_encode($servidor), 'caduca' => time() + TURN_DURA, 'fallo' => 0, 'problema' => ''];
        } catch (RuntimeException $error) {
            $guardado['fallo'] = time();
            $guardado['problema'] = $error->getMessage();
        }
        consultar('DELETE FROM turn WHERE huella <> ?', [$huella]);
        consultar('INSERT OR REPLACE INTO turn (huella, servidor, caduca, fallo, problema) VALUES (?, ?, ?, ?, ?)',
            [$huella, $guardado['servidor'], $guardado['caduca'], $guardado['fallo'], $guardado['problema']]);
    }
    return ['servidor' => $servidor, 'problema' => $servidor ? '' : $guardado['problema']];
}

function pedir_turn(string $id, string $secreto): array
{
    [$codigo, $texto] = pedir("https://rtc.live.cloudflare.com/v1/turn/keys/$id/credentials/generate-ice-servers",
        ["Authorization: Bearer $secreto", 'Content-Type: application/json'], 6, (string) json_encode(['ttl' => TURN_DURA]));
    if (in_array($codigo, [400, 401, 403, 404], true)) {
        throw new RuntimeException('Cloudflare no acepta la clave. Revisa TURN_ID y TURN_SECRETO en privado/.env');
    }
    if ($codigo !== 200 && $codigo !== 201) {
        throw new RuntimeException($codigo ? "Cloudflare respondió con el error $codigo" : 'no se pudo conectar con Cloudflare');
    }
    foreach ((array) (json_decode($texto, true)['iceServers'] ?? []) as $servidor) {
        if (is_array($servidor) && is_string($servidor['username'] ?? null) && is_string($servidor['credential'] ?? null)) {
            $direcciones = array_values(array_filter((array) ($servidor['urls'] ?? []),
                static function ($url): bool { return is_string($url) && preg_match('/^turns?:/', $url) === 1; }));
            if ($direcciones) {
                return ['urls' => $direcciones, 'username' => $servidor['username'], 'credential' => $servidor['credential']];
            }
        }
    }
    throw new RuntimeException('Cloudflare respondió algo que el portal no entiende');
}
