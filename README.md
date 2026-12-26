# Acceso remoto personal (PHP + Python)

Controla tus equipos Windows desde el navegador, pasando por tu propio hosting.

- `servidor/remoto/`: el portal en PHP. Se sube al hosting.
- `agente/` (pendiente): el programa en Python que se instala en cada equipo que quieras controlar.

El hosting solo pone en contacto a los dos equipos. La imagen, el ratón y el teclado van cifrados
directamente de uno a otro con WebRTC y no pasan por el hosting.

## 1. Subir el portal al hosting

Necesitas PHP 7.4 o posterior con SQLite (`pdo_sqlite`) y **HTTPS activado**.

1. Copia `servidor/remoto/privado/config.ejemplo.php` con el nombre `config.php`, en la misma carpeta, y escribe una frase larga e inventada en `clave_instalacion`.
   No la cambies después: el nombre de la base de datos depende de ella. Git ignora `config.php` para que tus claves
   no acaben en el repositorio.
2. Sube la carpeta `remoto` a `public_html`.
3. Entra en `https://TU-DOMINIO/remoto/` y crea tu usuario. Necesitas una app de códigos en el teléfono,
   como Google Authenticator.
4. Comprueba que la carpeta privada está cerrada: `https://TU-DOMINIO/remoto/privado/config.php` debe dar
   error 403. Si no lo da, pon en `carpeta_datos` una ruta fuera de `public_html`.

## 2. Agente para Windows

Todavía no está en el repositorio.

## Cambios

- **Versión 1:** portal en PHP con contraseña, código del teléfono y visor en el navegador.
