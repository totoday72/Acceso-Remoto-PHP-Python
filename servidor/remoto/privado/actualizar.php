<?php
// El portal se actualiza solo con lo que haya en GitHub.
//
// Cada hora, aprovechando la consulta de un agente, compara la rama main con la última que instaló. Si hay cambios,
// descarga todo, lo comprueba y cambia los archivos uno a uno. Después se llama a sí mismo para ver si la versión nueva
// responde; si no, repone la anterior. Si el hosting corta el proceso a la mitad, la siguiente visita lo deshace.
//
// Nunca toca config.php, .env ni la base de datos, y respeta un .htaccess que tenga cambios propios.
declare(strict_types=1);

const REPOSITORIO = 'totoday72/Acceso-Remoto-PHP-Python';
const CARPETA_PORTAL = 'servidor/remoto/';
const REVISAR_CADA = 3600;    // segundos entre una comprobación y la siguiente
const PLAZO_PRUEBA = 40;      // segundos para que la versión nueva responda
const PLAZO_ABANDONO = 180;   // pasado este tiempo, el proceso que actualizaba ya no existe
const MAX_DESCARGA = 30 * 1024 * 1024;

function raiz_portal(): string
{
    return dirname(__DIR__) . '/';
}

/** Un archivo de la carpeta donde se guarda cómo va la actualización, junto a la base de datos. */
function ruta_actualizacion(string $nombre): string
{
    $carpeta = rtrim((string) config('carpeta_datos'), '/') . '/actualizacion';
    if (!is_dir($carpeta) && !@mkdir($carpeta, 0700) && !is_dir($carpeta)) {
        throw new RuntimeException('el hosting no deja escribir en la carpeta de datos');
    }
    return "$carpeta/$nombre";
}

function leer_json(string $ruta): array
{
    $datos = json_decode((string) @file_get_contents($ruta), true);
    return is_array($datos) ? $datos : [];
}

/** Escribe el archivo entero o no lo toca. */
function escribir(string $ruta, string $contenido): void
{
    $temporal = "$ruta.nuevo";
    if (@file_put_contents($temporal, $contenido) !== strlen($contenido) || !@rename($temporal, $ruta)) {
        @unlink($temporal);
        throw new RuntimeException('el hosting no deja escribir ' . basename($ruta));
    }
}

/** Lo último que pasó: revisado, resultado, aviso, commit, version, archivos (con su huella) y fallida. */
function estado_actualizacion(): array
{
    return leer_json(ruta_actualizacion('estado.json')) + ['revisado' => 0, 'resultado' => 'sin comprobar todavía',
        'aviso' => '', 'commit' => '', 'version' => '', 'archivos' => [], 'fallida' => []];
}

function guardar_estado(array $estado): void
{
    escribir(ruta_actualizacion('estado.json'), (string) json_encode($estado, JSON_UNESCAPED_UNICODE));
}

function actualizacion_activada(): bool
{
    return !is_file(ruta_actualizacion('apagada'));
}

function activar_actualizacion(bool $activada): void
{
    if ($activada) {
        @unlink(ruta_actualizacion('apagada'));
    } else {
        escribir(ruta_actualizacion('apagada'), '');
    }
}

/** Si ya pasó una hora, comprueba si hay versión nueva después de contestar a quien hizo esta petición. */
function actualizar_si_toca(): void
{
    try {
        if (!actualizacion_activada() || time() - estado_actualizacion()['revisado'] < REVISAR_CADA) {
            return;
        }
    } catch (RuntimeException $error) {
        return; // sin permiso para escribir; el panel lo explica
    }
    register_shutdown_function(static function (): void {
        if (function_exists('fastcgi_finish_request')) {
            fastcgi_finish_request();
        } elseif (function_exists('litespeed_finish_request')) {
            litespeed_finish_request();
        } else {
            while (ob_get_level() > 0) {
                ob_end_flush();
            }
            flush();
        }
        buscar_actualizacion(false);
    });
}

/** Comprueba GitHub e instala lo que haya. Lo que resulte queda en el estado. */
function buscar_actualizacion(bool $a_mano): void
{
    ignore_user_abort(true);
    @set_time_limit(PLAZO_ABANDONO - 30);
    $turno = null;
    try {
        $turno = tomar_turno();
        if (!$turno) {
            return; // otra petición ya se está encargando
        }
        $estado = estado_actualizacion();
        if (!$a_mano && time() - $estado['revisado'] < REVISAR_CADA) {
            return;
        }
        $estado['revisado'] = time();
        $estado['aviso'] = '';
        guardar_estado($estado); // antes de empezar, para no repetirlo en cada petición si algo lo corta
        try {
            $estado = instalar_ultima($estado, $a_mano);
        } catch (Throwable $error) {
            $estado = estado_actualizacion();
            $estado['resultado'] = 'no se actualizó: ' . $error->getMessage();
        }
        guardar_estado($estado);
    } catch (RuntimeException $error) {
        error_log('Acceso remoto: ' . $error->getMessage());
    } finally {
        if ($turno) {
            fclose($turno);
        }
    }
}

/** Solo una petición a la vez puede cambiar archivos. */
function tomar_turno()
{
    $archivo = @fopen(ruta_actualizacion('turno'), 'c');
    if (!$archivo) {
        throw new RuntimeException('el hosting no deja escribir en la carpeta de datos');
    }
    if (!flock($archivo, LOCK_EX | LOCK_NB)) {
        fclose($archivo);
        return null;
    }
    return $archivo;
}

function instalar_ultima(array $estado, bool $a_mano): array
{
    if (is_dir(dirname(raiz_portal(), 2) . '/.git')) {
        throw new RuntimeException('esta carpeta es una copia de trabajo de Git');
    }
    $commit = ultimo_commit();
    $sin_cambios = $commit === $estado['commit'] && VERSION_COMPLETA === $estado['version'];
    if ($sin_cambios && !$a_mano) {
        $estado['resultado'] = 'al día';
        return $estado;
    }
    if (!$a_mano && $commit === ($estado['fallida']['commit'] ?? '')
        && time() - $estado['fallida']['momento'] < 86400) {
        $estado['resultado'] = 'la última versión falló y se repuso la anterior';
        return $estado;
    }

    $nuevos = descargar_portal($commit);
    $version = revisar_portal($nuevos);
    $cambios = $huellas = [];
    foreach ($nuevos as $ruta => $contenido) {
        $actual = is_file(raiz_portal() . $ruta) ? (string) file_get_contents(raiz_portal() . $ruta) : null;
        if (basename($ruta) === '.htaccess' && $actual !== null && huella($actual) !== huella($contenido)
            && huella($actual) !== ($estado['archivos'][$ruta] ?? '')) {
            $estado['aviso'] = "$ruta tiene cambios tuyos, así que no se reemplazó.";
            continue;
        }
        $huellas[$ruta] = huella($contenido);
        if ($actual !== $contenido) {
            $cambios[$ruta] = $contenido;
        }
    }
    // Los que ya no existen en la versión nueva se quitan solo si los puso una actualización y nadie los cambió.
    $sobran = [];
    foreach ($estado['archivos'] as $ruta => $huella) {
        $completa = raiz_portal() . $ruta;
        if (!isset($nuevos[$ruta]) && is_file($completa) && huella((string) file_get_contents($completa)) === $huella) {
            $sobran[] = $ruta;
        }
    }

    if ($cambios || $sobran) {
        try {
            cambiar_archivos($cambios, $sobran, $version);
        } catch (Throwable $error) {
            $estado['fallida'] = ['commit' => $commit, 'momento' => time()];
            guardar_estado($estado);
            throw $error;
        }
    }
    return ['commit' => $commit, 'version' => $version, 'archivos' => $huellas, 'fallida' => [], 'resultado' => 'al día'] + $estado;
}

/** No distingue los finales de línea, que algunos programas de FTP cambian. */
function huella(string $contenido): string
{
    return hash('sha256', str_replace("\r\n", "\n", $contenido));
}

// --- Descarga ---

/** Con $cuerpo, lo envía por POST. Devuelve [código, contenido]. El código es 0 si no se pudo conectar. */
function pedir(string $url, array $cabeceras = [], int $segundos = 30, ?string $cuerpo = null): array
{
    $cabeceras[] = 'User-Agent: acceso-remoto';
    if (function_exists('curl_init')) {
        $recibido = '';
        $curl = curl_init($url);
        curl_setopt_array($curl, [CURLOPT_HTTPHEADER => $cabeceras, CURLOPT_FOLLOWLOCATION => true,
            CURLOPT_MAXREDIRS => 3, CURLOPT_TIMEOUT => $segundos, CURLOPT_CONNECTTIMEOUT => 10,
            CURLOPT_WRITEFUNCTION => static function ($curl, string $trozo) use (&$recibido): int {
                $recibido .= $trozo;
                return strlen($recibido) > MAX_DESCARGA ? 0 : strlen($trozo);
            }]);
        if ($cuerpo !== null) {
            curl_setopt($curl, CURLOPT_POSTFIELDS, $cuerpo);
        }
        $bien = curl_exec($curl);
        return [$bien ? (int) curl_getinfo($curl, CURLINFO_RESPONSE_CODE) : 0, $recibido];
    }
    $envio = $cuerpo === null ? [] : ['method' => 'POST', 'content' => $cuerpo];
    $contexto = stream_context_create(['http' => $envio + ['header' => implode("\r\n", $cabeceras), 'timeout' => $segundos,
        'ignore_errors' => true, 'max_redirects' => 4]]);
    $recibido = @file_get_contents($url, false, $contexto, 0, MAX_DESCARGA);
    $lineas = preg_grep('~^HTTP/\S+ \d+~', $http_response_header ?? []);
    $codigo = $lineas ? (int) explode(' ', (string) end($lineas))[1] : 0;
    return $recibido === false ? [0, ''] : [$codigo, $recibido];
}

function pedir_a_github(string $url, array $cabeceras = []): string
{
    [$codigo, $contenido] = pedir($url, $cabeceras);
    if ($codigo !== 200) {
        throw new RuntimeException($codigo ? "GitHub respondió con el error $codigo" : 'no se pudo conectar con GitHub');
    }
    return $contenido;
}

/** Pregunta como lo hace Git, porque la API limita las consultas de todo el hosting a 60 por hora. */
function ultimo_commit(): string
{
    $clave = valor_env('GITHUB_CLAVE');
    $refs = pedir_a_github('https://github.com/' . REPOSITORIO . '.git/info/refs?service=git-upload-pack',
        $clave === '' ? [] : ['Authorization: Basic ' . base64_encode("x-access-token:$clave")]);
    if (!preg_match('~([0-9a-f]{40}) refs/heads/main\n~', $refs, $partes)) {
        throw new RuntimeException('GitHub no dijo cuál es la última versión');
    }
    return $partes[1];
}

/** Los archivos del portal en esa versión: [ruta => contenido]. */
function descargar_portal(string $commit): array
{
    $clave = valor_env('GITHUB_CLAVE');
    $comprimido = $clave === ''
        ? pedir_a_github('https://codeload.github.com/' . REPOSITORIO . "/tar.gz/$commit")
        : pedir_a_github('https://api.github.com/repos/' . REPOSITORIO . "/tarball/$commit", ["Authorization: Bearer $clave"]);
    $tar = function_exists('gzdecode') ? @gzdecode($comprimido, 2 * MAX_DESCARGA) : false;
    if ($tar === false) {
        throw new RuntimeException('la descarga llegó dañada');
    }
    return leer_tar($tar);
}

function leer_tar(string $tar): array
{
    $archivos = [];
    $larga = null;
    for ($i = 0; $i + 512 <= strlen($tar) && $tar[$i] !== "\0"; $i += 512 + (int) ceil($tam / 512) * 512) {
        $ficha = unpack('a100nombre/x24/a12tam/x20/a1tipo/x188/a155prefijo', substr($tar, $i, 512));
        $tam = (int) octdec(trim($ficha['tam'], " \0"));
        $contenido = substr($tar, $i + 512, $tam);
        if (strlen($contenido) !== $tam) {
            throw new RuntimeException('la descarga llegó incompleta');
        }
        if ($ficha['tipo'] === 'x') { // trae la ruta completa del siguiente archivo cuando no cabe en su ficha
            $larga = preg_match('/^\d+ path=(.*)$/m', $contenido, $partes) ? $partes[1] : null;
            continue;
        }
        $prefijo = rtrim($ficha['prefijo'], "\0");
        $ruta = $larga ?? ($prefijo === '' ? '' : "$prefijo/") . rtrim($ficha['nombre'], "\0");
        $larga = null;
        $ruta = (string) substr((string) strstr($ruta, '/'), 1); // sin la carpeta que añade GitHub
        if (in_array($ficha['tipo'], ['0', "\0", ''], true) && strpos($ruta, CARPETA_PORTAL) === 0) {
            $archivos[substr($ruta, strlen(CARPETA_PORTAL))] = $contenido;
        }
    }
    return $archivos;
}

/** Comprueba que la descarga sea un portal completo y sin errores de sintaxis. Devuelve su versión. */
function revisar_portal(array $archivos): string
{
    foreach (['index.php', 'ver.php', 'api.php', 'privado/lib.php', 'privado/actualizar.php'] as $ruta) {
        if (!isset($archivos[$ruta])) {
            throw new RuntimeException("a la versión nueva le falta $ruta");
        }
    }
    foreach ($archivos as $ruta => $contenido) {
        if (!preg_match('~^[\w./-]+$~D', $ruta) || strpos($ruta, '..') !== false
            || preg_match('~(^|/)(config\.php|\.env|.*\.sqlite.*)$~', $ruta) || strpos($ruta, 'privado/actualizacion/') === 0) {
            throw new RuntimeException("la versión nueva trae un archivo que no debería: $ruta");
        }
        if (substr($ruta, -4) === '.php' && function_exists('token_get_all')) {
            try {
                token_get_all($contenido, TOKEN_PARSE);
            } catch (ParseError $error) {
                throw new RuntimeException("$ruta no funciona con PHP " . PHP_VERSION);
            }
        }
    }
    if (!preg_match('/^const VERSION_COMPLETA = \'(\d+(?:\.\d+){3})\';/m', $archivos['privado/lib.php'], $partes)) {
        throw new RuntimeException('la versión nueva no dice su número');
    }
    return $partes[1];
}

// --- Cambio de archivos ---

function cambiar_archivos(array $cambios, array $sobran, string $version): void
{
    $raiz = raiz_portal();
    $preparados = [];
    try { // se dejan todos al lado de los actuales; hasta aquí no cambia nada
        foreach ($cambios as $ruta => $contenido) {
            $carpeta = dirname($raiz . $ruta);
            if (!is_dir($carpeta) && !@mkdir($carpeta, 0755, true)) {
                throw new RuntimeException("el hosting no deja crear la carpeta $carpeta");
            }
            $preparados[] = "$raiz$ruta.nuevo";
            if (@file_put_contents("$raiz$ruta.nuevo", $contenido) !== strlen($contenido)) {
                throw new RuntimeException("el hosting no deja escribir $ruta");
            }
            @chmod("$raiz$ruta.nuevo", is_file($raiz . $ruta) ? fileperms($raiz . $ruta) & 0777 : 0644);
        }
        $prueba = guardar_anteriores(array_merge(array_keys($cambios), $sobran), $version);
    } catch (Throwable $error) {
        array_map('unlink', array_filter($preparados, 'is_file'));
        throw $error;
    }

    try {
        foreach (array_keys($cambios) as $ruta) {
            if (!@rename("$raiz$ruta.nuevo", $raiz . $ruta)) {
                throw new RuntimeException("el hosting no deja reemplazar $ruta");
            }
            olvidar_compilado($raiz . $ruta);
        }
        foreach ($sobran as $ruta) {
            @unlink($raiz . $ruta);
        }
        probar_portal($version, $prueba['clave']);
    } catch (Throwable $error) {
        reponer_anteriores();
        array_map('unlink', array_filter($preparados, 'is_file'));
        throw new RuntimeException($error->getMessage() . '; se repuso la anterior');
    }
    unlink(ruta_actualizacion('en-prueba.json'));
}

/** Copia lo que se va a cambiar y anota que hay un cambio en marcha. Con esa nota se puede deshacer. */
function guardar_anteriores(array $rutas, string $version): array
{
    $prueba = ['inicio' => time(), 'version' => $version, 'clave' => bin2hex(random_bytes(16)), 'copias' => [], 'eran_nuevos' => []];
    @unlink(ruta_actualizacion('confirmada'));
    foreach ($rutas as $i => $ruta) {
        if (!is_file(raiz_portal() . $ruta)) {
            $prueba['eran_nuevos'][] = $ruta;
            continue;
        }
        escribir(ruta_actualizacion("anterior-$i"), (string) file_get_contents(raiz_portal() . $ruta));
        $prueba['copias'][$ruta] = "anterior-$i";
    }
    escribir(ruta_actualizacion('en-prueba.json'), (string) json_encode($prueba));
    return $prueba;
}

function reponer_anteriores(): void
{
    $prueba = leer_json(ruta_actualizacion('en-prueba.json'));
    foreach ($prueba['copias'] ?? [] as $ruta => $copia) {
        escribir(raiz_portal() . $ruta, (string) file_get_contents(ruta_actualizacion($copia)));
        olvidar_compilado(raiz_portal() . $ruta);
    }
    foreach ($prueba['eran_nuevos'] ?? [] as $ruta) {
        @unlink(raiz_portal() . $ruta);
    }
    @unlink(ruta_actualizacion('en-prueba.json'));
}

/** PHP guarda los archivos ya compilados y podría seguir usando los viejos. */
function olvidar_compilado(string $ruta): void
{
    clearstatcache(true, $ruta);
    if (substr($ruta, -4) === '.php' && function_exists('opcache_invalidate')) {
        @opcache_invalidate($ruta, true);
    }
}

/** Espera a que la versión nueva responda. Sirve la llamada que hace el portal a sí mismo o la consulta de un agente. */
function probar_portal(string $version, string $clave): void
{
    $base = (es_https() ? 'https://' : 'http://') . ($_SERVER['HTTP_HOST'] ?? '')
        . rtrim(dirname($_SERVER['SCRIPT_NAME']), '/\\') . '/';
    $fallos = 0;
    $limite = time() + PLAZO_PRUEBA;
    do {
        [$codigo, $texto] = pedir($base . 'api.php?a=salud', ["X-Salud: $clave"], 10);
        $respuesta = json_decode($texto, true);
        if ($codigo === 200 && ($respuesta['completa'] ?? null) === $version) {
            if (pedir($base . 'index.php', [], 10)[0] < 500) {
                return;
            }
            $codigo = 500;
        }
        if ($codigo >= 500 && ++$fallos >= 3) {
            throw new RuntimeException("la versión $version da error");
        }
        clearstatcache();
        if ($codigo < 500 && @file_get_contents(ruta_actualizacion('confirmada')) === $version) {
            return;
        }
        sleep(1);
    } while (time() < $limite);
    throw new RuntimeException("la versión $version no respondió");
}

/** Lo llama la versión nueva cuando atiende bien a un agente, por si el hosting no deja que el portal se llame a sí mismo. */
function confirmar_version(): void
{
    try {
        if (is_file(ruta_actualizacion('en-prueba.json')) && !is_file(ruta_actualizacion('confirmada'))) {
            // Si quien actualiza es la versión 19, no anota la que espera y compara con el número entero.
            $anota = isset(leer_json(ruta_actualizacion('en-prueba.json'))['version']);
            escribir(ruta_actualizacion('confirmada'), $anota ? VERSION_COMPLETA : (string) VERSION_PORTAL);
        }
    } catch (RuntimeException $error) {
        // la prueba seguirá con la otra comprobación
    }
}

/** Contesta a la prueba del portal nuevo. Llega hasta aquí solo si la configuración y la base de datos funcionan. */
function salud(): void
{
    $clave = (string) (leer_json(ruta_actualizacion('en-prueba.json'))['clave'] ?? '');
    if ($clave === '' || !hash_equals($clave, (string) ($_SERVER['HTTP_X_SALUD'] ?? ''))) {
        responder(['error' => 'Acción desconocida'], 404);
    }
    hay_usuario();
    responder(['version' => VERSION_PORTAL, 'completa' => VERSION_COMPLETA]);
}

/** Si el hosting cortó una actualización a la mitad, vuelve a la versión anterior. */
function deshacer_abandonada(): void
{
    $prueba = leer_json(ruta_actualizacion('en-prueba.json'));
    if (time() - ($prueba['inicio'] ?? 0) < PLAZO_ABANDONO) {
        return;
    }
    $turno = tomar_turno();
    if (!$turno) {
        return;
    }
    if (is_file(ruta_actualizacion('en-prueba.json'))) {
        reponer_anteriores();
        $estado = estado_actualizacion();
        $estado['resultado'] = 'no se actualizó: el hosting cortó el cambio a la mitad; se repuso la anterior';
        guardar_estado($estado);
    }
    fclose($turno);
    http_response_code(503);
    header('Retry-After: 2');
    header('Refresh: 2');
    exit('Un momento…');
}
