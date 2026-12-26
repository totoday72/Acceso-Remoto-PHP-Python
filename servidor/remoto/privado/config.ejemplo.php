<?php
// Configuración del portal. Cópialo como config.php y edita la copia.
return [
    // Escribe aquí una frase larga e inventada ANTES de subir los archivos.
    // Solo sirve para crear tu usuario la primera vez, en instalar.php.
    'clave_instalacion' => '',

    // Carpeta donde se guarda la base de datos SQLite. Si tu hosting te deja usar
    // una carpeta fuera de public_html, es más seguro: '/home/TU_USUARIO/remoto-datos'
    'carpeta_datos' => __DIR__,

    // Cada cuántos segundos pregunta cada equipo si alguien quiere conectarse.
    // Más bajo conecta antes; más alto gasta menos peticiones del hosting.
    'segundos_consulta' => 4,

    // Servidores que ayudan a que los dos equipos se encuentren en internet.
    // Si una red no permite la conexión directa, añade un servicio TURN externo:
    // ['urls' => 'turn:servidor:3478', 'username' => 'usuario', 'credential' => 'clave'],
    'servidores_ice' => [
        ['urls' => 'stun:stun.l.google.com:19302'],
    ],

    // Ponlo en true solo si usas un proxy delante (por ejemplo Cloudflare)
    // y el portal insiste en que no hay HTTPS aunque sí lo haya.
    'confiar_en_proxy_https' => false,
];
