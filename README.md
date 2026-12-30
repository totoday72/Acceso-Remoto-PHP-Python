# Acceso remoto personal (PHP + Python)

Controla tus equipos Windows desde el navegador, pasando por tu propio hosting.

- `servidor/remoto/`: el portal en PHP. Se sube al hosting.
- `agente/`: el programa en Python. Se instala en cada equipo que quieras controlar.

El hosting solo pone en contacto a los dos equipos. La imagen, el sonido, el teclado y lo que copias van cifrados
directamente de uno a otro con WebRTC y no pasan por el hosting. La única excepción es la [vista previa](#3-conectarte), que se
puede apagar.

![El navegador y el agente hablan con el portal para encontrarse; después la imagen y el control van directos entre los dos](imagenes/como-funciona.png)

Las capturas de esta guía son de un portal de ejemplo y de un equipo de prueba con Wine, así que en tu Windows el escritorio
y las ventanas se ven distintos. Los esquemas y el texto del instalador son dibujos.

## 1. Subir el portal al hosting

Necesitas PHP 7.4 o posterior con SQLite (`pdo_sqlite`) y **HTTPS activado**.

1. Copia `servidor/remoto/privado/config.ejemplo.php` con el nombre `config.php`, en la misma carpeta, y escribe una frase larga e inventada en `clave_instalacion`.
   No la cambies después: el nombre de la base de datos depende de ella. Git ignora `config.php` para que tus claves
   no acaben en el repositorio.
2. Sube la carpeta `remoto` a `public_html`.
3. Entra en `https://TU-DOMINIO/remoto/` y crea tu usuario. Necesitas una app de códigos en el teléfono,
   como Google Authenticator.

   <img src="imagenes/crear-usuario.png" alt="Formulario para crear el usuario, con la clave para la app de códigos" width="380">

4. Comprueba que la carpeta privada está cerrada: `https://TU-DOMINIO/remoto/privado/config.php` debe dar
   error 403. Si no lo da, pon en `carpeta_datos` una ruta fuera de `public_html`.

A partir de ahí, para entrar se piden el usuario, la contraseña y el código del teléfono:

<img src="imagenes/entrar.png" alt="Pantalla para entrar, con usuario, contraseña y código de 6 números" width="380">

## 2. Instalar el agente en cada equipo

1. Instala Python 3.12 o posterior (64 bits) desde <https://www.python.org/downloads/windows/>.
2. Copia la carpeta `agente` a un sitio fijo, por ejemplo dentro de Documentos. Si la mueves después,
   vuelve a abrir `instalar.bat`.
3. En el portal, escribe el nombre del equipo y pulsa **Obtener código**.

   ![El portal muestra una sola vez el código del equipo nuevo](imagenes/codigo-del-equipo.png)

4. Abre `instalar.bat` y responde: la dirección del portal, el código y un PIN para ese equipo.

   ![Preguntas del instalador: dirección, código, PIN y si hay que pedir permiso](imagenes/instalar-agente.png)

Queda un icono verde junto al reloj, que se pone rojo mientras alguien está conectado. Con el botón derecho
puedes ver la versión instalada, cortar la conexión o cerrar el agente. Se abre solo cuando inicias sesión en Windows.

<img src="imagenes/menu-del-icono.png" alt="Menú del icono: Desconectar ahora, Actualizar automáticamente, la versión instalada, Vista previa en el portal y Salir" width="450">

Una vez instalado ya no necesitas `instalar.bat`:

- `abrir-agente.bat` abre el agente sin preguntar nada. Si ya había uno abierto, lo reemplaza.
- `abrir-como-administrador.bat` lo abre con permisos de administrador, para poder controlar también las
  ventanas de administrador, como el Administrador de tareas. Si el agente ya estaba abierto, lo reemplaza.
  Hay que abrirlo estando delante de ese equipo, porque Windows pide confirmación. Al reiniciar vuelve al modo normal.

### Usar también la pantalla de inicio de sesión

Abre `instalar-servicio.bat` y acepta el permiso de administrador. Necesita el agente ya configurado con
`instalar.bat`. El agente pasa a ser un servicio que arranca con Windows, antes de iniciar sesión, y también
controla los avisos de administrador. Desde entonces no hace falta ningún otro `.bat`.

![El agente normal no controla el inicio de sesión ni los avisos de administrador; el servicio sí](imagenes/servicio.png)

- Tras cambiar el PIN o el código con `instalar.bat`, o al actualizar los archivos, abre otra vez `instalar-servicio.bat`.
- Al cerrar sesión en Windows la conexión se corta. Vuelve a conectarte pasados unos 10 segundos.
- Si elegiste pedir permiso en la pantalla, alguien tendrá que aceptarlo, también tras reiniciar.
- Para volver al agente normal, abre `quitar-servicio.bat`.

Con el servicio, el agente tiene permisos totales sobre ese equipo. Usa un PIN largo.

## 3. Conectarte

Entra al portal desde Chrome o Edge, pulsa **Conectar** y escribe el PIN del equipo. Tarda unos segundos,
porque cada equipo pregunta al portal cada 4 segundos.

![Lista de equipos, con la imagen de la última conexión, su estado y las últimas conexiones](imagenes/mis-equipos.png)

Junto a cada equipo se ve cómo quedó su pantalla en la última conexión, aunque ahora esté apagado. Tocar la imagen también
conecta. Necesita la versión 17 del agente y aparece después de la primera conexión.

Esa imagen es lo único de la pantalla que se guarda en el hosting: una por equipo, pequeña, que se reemplaza en cada
conexión y solo se ve con la sesión del portal abierta. Quien entre en tu hosting podría verla. Para no guardarla, desmarca
**Vista previa en el portal** en el icono de ese equipo: la que hubiera se borra. Si al instalar elegiste pedir permiso en
la pantalla, viene desmarcada.

<img src="imagenes/pin.png" alt="Petición del PIN del equipo" width="300">

Al conectar aparece la pantalla del equipo, con los controles arriba:

![Visor conectado: controles arriba y el escritorio remoto debajo](imagenes/conectado.png)

En pantalla completa también se envían Alt+Tab, Ctrl+W y la tecla Windows.
Para salir, mantén pulsada la tecla Esc.

Si el equipo tiene varios monitores, acerca el ratón al lado izquierdo o derecho de la pantalla completa: aparece una
flecha para pasar al monitor anterior o al siguiente.

![Pantalla completa con la flecha para pasar al monitor siguiente](imagenes/monitores.png)

### Copiar y pegar

Los dos equipos comparten el portapapeles mientras estás conectado: textos, imágenes y archivos.

- **De tu equipo al remoto:** copia como siempre, haz clic en la pantalla remota y pulsa Ctrl+V. También puedes arrastrar
  archivos hasta la pantalla remota y pegarlos después en la carpeta que quieras.
- **Del remoto a tu equipo:** copia allí el texto o la imagen y pégalo aquí. Si copias archivos, aparece arriba el botón
  **Descargar**, y llegan a tu carpeta de descargas. Varios archivos o una carpeta llegan juntos en un ZIP.

  ![Botón Descargar en la barra de arriba, con el nombre del archivo copiado](imagenes/descargar.png)

La primera vez, el navegador pregunta si la página puede ver el portapapeles. Acéptalo para poder pegar allí también con
el botón derecho. Si no lo aceptas, Ctrl+V sigue funcionando.

- Máximo por copia: 500 MB en archivos, 30 MB en imágenes y 5 MB en texto.
- Para enviar una carpeta de tu equipo, comprímela antes: el navegador no entrega carpetas.
- El texto llega sin negritas ni colores.
- Los archivos que envías se guardan en la carpeta `recibidos` del agente. Los de más de un día se borran
  al enviar otros.
- Para dejar de compartir, por ejemplo antes de copiar una contraseña, desmarca **Portapapeles** en la barra de arriba.

### Ver, descargar y enviar archivos

El botón **Archivos** abre el explorador del otro equipo: sus carpetas personales y todas sus unidades. Está en la lista de
equipos, donde primero pide el PIN, y en la barra de arriba durante la conexión. Necesita la versión 17 del agente.

![Explorador de archivos con una descarga terminada y un envío en marcha](imagenes/explorador.png)

- **Descargar:** pulsa un archivo y llega a tu carpeta de descargas. Con más de 200 MB, Chrome y Edge en computadora
  preguntan antes dónde guardarlo.
- **Enviar:** pulsa **Enviar archivos** o arrástralos hasta el explorador. Llegan a la carpeta Descargas del otro equipo.
  Si ya hay uno con ese nombre, el nuevo se llama «foto (1).jpg»; nunca reemplaza al que había.
- Puedes cerrar el explorador y seguir usando la pantalla mientras se copian. No cierres la página ni te desconectes hasta
  que terminen, porque lo que quede a medias se cancela.
- Las carpetas no se descargan ni se envían enteras: comprímelas antes.
- No borra, mueve ni cambia nada de lo que ya hay en el otro equipo.
- Los archivos van directos entre los dos equipos, sin pasar por el hosting. El registro del agente anota cuáles se copiaron.
- Con el servicio de Windows se ven también carpetas que solo abre un administrador, pero pueden faltar las unidades de red
  que conectó el usuario. Para enviar, alguien tiene que haber iniciado sesión en ese equipo.

### Sonido

Se oye lo que suena en el equipo remoto. Se apaga con la casilla **Sonido** de la barra de arriba. El equipo necesita una
salida de sonido activa, aunque no tenga altavoces encendidos.

### Desde el teléfono

La pantalla táctil funciona como el panel de un portátil: mueve un cursor virtual y todo ocurre donde está ese cursor.

![Los seis gestos con los dedos](imagenes/gestos.png)

| Gesto | Qué hace |
|---|---|
| Mover un dedo | Mueve el cursor. Despacio va más fino |
| Un toque | Clic |
| Dos toques | Doble clic |
| Mantener pulsado (0,3 s) | Clic derecho |
| Un toque y, enseguida, arrastrar | Arrastra con el botón izquierdo |
| Dos dedos arriba o abajo | Desplaza, como la rueda |

<img src="imagenes/telefono.png" alt="Visor en un teléfono en vertical, con el botón del teclado y el cursor virtual" width="260">
<img src="imagenes/telefono-horizontal.png" alt="Visor en un teléfono en horizontal y a pantalla completa" width="560">

Con **Pantalla completa** la imagen se ve más grande.

Para escribir, haz clic donde quieras el texto y toca el botón del teclado, arriba a la izquierda de la imagen. Funcionan
las tildes, los emojis, el autocorrector, borrar e Intro. Otro toque en el botón lo cierra.
Si el teclado tapa el cursor, la imagen sube sola.

## Entrar desde otra app

Si tienes otra app en PHP con su propio inicio de sesión, como un índice de proyectos, puede abrir el portal sin pedir
otra vez la contraseña ni el código del teléfono. El PIN de cada equipo se sigue pidiendo.

![Tu otra app firma un enlace de un solo uso y el portal lo comprueba](imagenes/otra-app.png)

1. En el hosting, copia `privado/.env.ejemplo` con el nombre `.env`, en la misma carpeta, y pon en `ACCESO_CLAVE` 32
   caracteres o más al azar.
2. Abre `https://TU-DOMINIO/remoto/privado/.env` en el navegador. Debe dar **error 403**. Si ves la clave, borra el
   archivo: tu hosting no protege esa carpeta.
3. Copia `ejemplos/abrir-acceso-remoto.php` en tu otra app, ajusta las tres partes del principio y enlázalo.

La clave no viaja por internet: tu app firma con ella un enlace que caduca en 45 segundos y sirve una sola vez. Quien pueda
entrar en tu otra app podrá entrar al portal. Para apagarlo, borra el `.env`; para anular la clave, cámbiala.

## Qué no puede hacer

- **Pantalla bloqueada o de inicio de sesión:** sin el servicio, no se ve ni se controla. Tras reiniciar, alguien tiene que
  iniciar sesión en ese equipo.
- **Avisos de administrador (UAC):** sin el servicio, no se controlan.
- **Programas abiertos como administrador:** mientras uno está delante, Windows ignora los clics y las teclas,
  aunque la imagen siga moviéndose. El portal lo avisa arriba. Se evita con `abrir-como-administrador.bat`.
- **Equipo suspendido o apagado:** no responde. Si lo quieres siempre disponible, desactiva la suspensión.
- No envía tu micrófono: el sonido va solo del equipo remoto hacia ti.

## Si dice que los equipos no lograron encontrarse

Desde la versión 18, el portal lo intenta hasta 3 veces por su cuenta. Si ninguna funciona, en un minuto aparece el motivo en
**Últimas conexiones**: dice si el problema está en la red de ese equipo o en la del navegador. Para averiguarlo, cada lado
pregunta su dirección pública a dos servidores STUN, uno de Google y otro de Cloudflare.

Algunas redes, sobre todo móviles o de empresa, no permiten la conexión directa. Hace falta un servidor TURN, que
retransmite los datos. Un hosting compartido no puede hacer esa función, así que se usa uno externo.

### Usar el servidor TURN de Cloudflare

Es gratis hasta 1,000 GB al mes; después cuesta 0.05 dólares por GB
([precio](https://developers.cloudflare.com/realtime/turn/faq/)). Solo se gasta en las conexiones que no encuentran un camino
directo. Cloudflare no puede ver tu pantalla: por ahí pasan los datos ya cifrados entre el navegador y el equipo.

1. En el panel de Cloudflare entra en **Realtime** y luego en **TURN Server**, y crea una clave. Te da un ID y un secreto. El
   secreto se muestra una sola vez.
2. En el hosting, abre `privado/.env`. Si no existe, copia `privado/.env.ejemplo` con ese nombre.
3. Pon el ID en `TURN_ID` y el secreto en `TURN_SECRETO`, y guarda.
4. Abre `https://TU-DOMINIO/remoto/privado/.env` en el navegador. Debe dar **error 403**.
5. Entra al portal. Abajo del todo, en la lista de equipos, debe decir que el servidor TURN está **listo**. Si algo falla,
   ahí mismo sale el motivo.

El secreto no sale del hosting. El portal pide con él credenciales que caducan a las 24 horas, y esas son las que reciben el
navegador y el equipo. Si Cloudflare no responde, el portal sigue funcionando como antes, solo con el camino directo.

Funciona con agentes anteriores, pero desde la 18.1 conecta antes y también sirve en redes que bloquean UDP.
En `agente.log` queda anotado si cada conexión fue directa o por el servidor TURN.

Para usar otro servicio TURN, añádelo en `servidores_ice`, dentro de `privado/config.php`.

## Seguridad

- Para entrar hacen falta la contraseña, el código del teléfono y, además, el PIN del equipo.
- El PIN no se guarda en el portal ni se envía. Tras 5 fallos, el equipo no acepta conexiones durante 15 minutos.
- Tras 5 intentos fallidos de entrar al portal hay que esperar 15 minutos. El navegador con el que ya entraste lleva su
  propia cuenta, así que los intentos de otra persona no te dejan fuera.
- La sesión del portal se cierra tras una hora sin usarlo, o 12 horas después de entrar.
- Aun así, quien controlara tu hosting podría cambiar la página para robarte el PIN la próxima vez que lo
  escribas. Usa una contraseña única en el hosting y activa allí la verificación en dos pasos.
- Si pierdes un equipo, pulsa **Quitar** en el portal y escribe `Delete`, con la D mayúscula, para confirmarlo.

  ![Ventana que pide escribir Delete antes de quitar un equipo](imagenes/quitar.png)

- Si pierdes el teléfono, borra el archivo `datos-….sqlite` del hosting, crea el usuario otra vez y vuelve a
  enlazar los equipos.

## Imagen y rendimiento

En el portal, abre **Imagen** en cada equipo para elegir la calidad y los cuadros por segundo. También se pueden
cambiar durante la conexión, en la barra de arriba, y quedan guardados.

![Calidad y cuadros por segundo de un equipo](imagenes/calidad.png)

- **Calidad:** Baja reduce la imagen a 1280 puntos de ancho; Media, Alta y Máxima dan un texto cada vez más nítido y
  usan más internet. Si la red pierde datos, el agente baja la calidad por su cuenta y la recupera después.
- **Cuadros:** es el máximo cuando hay movimiento. Con la pantalla quieta casi no se envía nada.

Si el equipo tiene gráficos Intel compatibles, el agente los usa para capturar, convertir los colores y codificar. Si algo de eso
no funciona, lo hace el procesador.
`medir-rendimiento.bat` muestra lo que admite cada equipo. El registro anota qué se está usando y, cada 30 segundos,
el consumo.

### Actualizar el portal

Desde la versión 19, el portal también se actualiza solo con lo que haya en la rama `main` de este repositorio. Abajo del
todo, en la lista de equipos, se ven su versión y el resultado de la última comprobación.

![Versión del portal, casilla para actualizar automáticamente y botón para buscar ahora](imagenes/version-del-portal.png)

- Lo comprueba una vez por hora, mientras haya algún equipo encendido con el agente abierto. **Buscar ahora** lo hace en ese
  momento, aunque la casilla esté apagada.
- Se apaga con la casilla **Actualizar automáticamente**. Viene activada.
- No toca `config.php`, `.env` ni la base de datos. Si cambiaste un `.htaccess`, lo respeta y lo avisa ahí mismo.
- Antes de cambiar nada comprueba la descarga entera. Después prueba la versión nueva y, si no responde bien, repone la
  anterior. También la repone si el hosting corta el cambio a la mitad.
- Necesita que el hosting deje a PHP escribir en la carpeta del portal y conectarse a GitHub. Si no lo permite, lo dice ahí
  y hay que subir los archivos a mano.

El portal y los agentes se actualizan por separado y cada uno tiene su número de versión. Pueden pasar hasta una hora con
versiones distintas, y no pasa nada: lo nuevo aparece cuando los dos lo tienen.

Desde la 19.0.0.1 del portal y la 18.0.0.1 del agente, las versiones llevan cuatro números: **cambio grande**, **función
nueva**, **corrección** y **ajuste menor**. Al subir uno, los de su derecha vuelven a cero. Sirven para saber qué está
instalado; lo que decide si hay que actualizar es el contenido de `main`.

#### A mano

Sube los archivos nuevos encima de los anteriores, menos `privado/config.php` y `privado/.env`, y no borres `datos-….sqlite`.
Sube también `.htaccess`, el archivo que quita «.php» de las direcciones; algunos programas lo ocultan porque empieza por
punto. Si en esa carpeta ya tenías un `.htaccess`, no lo reemplaces: añade estas líneas al final del tuyo.

Para pasar a la versión 7, actualiza **primero el portal** y después los equipos. El portal nuevo funciona con agentes
anteriores, pero un agente de la versión 7 con el portal viejo responde siempre «El PIN no es correcto».

## Actualizar los agentes

Desde la versión 15, cada agente busca cambios una vez por hora en la carpeta `agente` de la rama `main` de este
repositorio y los instala solo. Los descarga directamente de GitHub, no del portal.

![Pasos de la actualización: revisa, descarga, espera y cambia; si falla, vuelve la versión anterior](imagenes/actualizar-agentes.png)

- Se apaga y se enciende en cada equipo con el botón derecho sobre el icono junto al reloj: **Actualizar automáticamente**.
  Viene activada. Debajo se ven la versión instalada y el resultado de la última comprobación, y al volver a marcarla busca en ese momento.
- Si hay alguien conectado, espera a que se desconecte. El cambio tarda unos segundos.
- Comprueba cada archivo descargado. Si la versión nueva no arranca o no logra hablar con el portal en 2 minutos, repone
  la anterior y no la vuelve a probar hasta que haya otra o pase un día.
- Funciona igual con el servicio de Windows. Lo que hizo queda en `actualizacion\actualizar.log`, junto a `agente.log`.
- Una carpeta que sea una copia de trabajo de Git no se actualiza sola.

Todo lo que se suba a `main` acaba ejecutándose en tus equipos, y con el servicio, con permisos totales. También acaba en tu
portal, que es la página donde escribes los PIN. Quien pueda escribir en `main` podría controlarlo todo, así que protege tu
cuenta de GitHub con la verificación en dos pasos.

### Si el repositorio es privado

Los agentes necesitan una clave que solo permita leerlo. Si es público, no hace falta nada de esto.

1. Crea la clave en <https://github.com/settings/personal-access-tokens/new?name=Acceso+remoto&contents=read&expires_in=366>.
   En **Repository access** elige **Only select repositories** y solo este repositorio. En permisos, deja solo
   **Contents: Read-only**.
2. Ponla en `GITHUB_CLAVE`, en el archivo `privado/.env` del portal. Si no lo tienes, copia `.env.ejemplo` con ese nombre.
3. Abre `https://TU-DOMINIO/remoto/privado/.env` en el navegador. Debe dar **error 403**.

El portal la usa para actualizarse y se la entrega a tus agentes, que no la guardan. Cuando caduque, crea otra y cámbiala ahí.

## Problemas

El registro del agente está en `%LOCALAPPDATA%\AccesoRemoto\agente.log`, o en
`C:\Program Files\AccesoRemoto\datos` si usas el servicio. Anota dónde cae cada clic, pero no lo que escribes.
Al llegar a 100 MB se borra solo y empieza de nuevo. Para borrarlo antes, abre **Registro** en ese equipo, en el portal:
ahí se ve cuánto ocupa y está el botón **Borrar registro**.

![Tamaño del registro de un equipo y botón para borrarlo](imagenes/registro.png)

Para quitar el agente, abre `desinstalar.bat` y ciérralo desde el icono.

## Cambios

- **Versión 1:** portal en PHP con contraseña, código del teléfono y visor en el navegador.
- **Agente para Windows:** pantalla, ratón y teclado por WebRTC, con PIN por equipo y aviso si una ventana de administrador bloquea el control.
- **Versión 2:** `abrir-agente.bat` y `abrir-como-administrador.bat`.
- **Versión 3:** los clics ya no se bloquean al quedar solo el escritorio.
- **Versión 3:** servicio de Windows para la pantalla de inicio de sesión y los avisos de administrador.
- **Versión 4:** menos consumo, porque solo se codifica cuando la pantalla cambia.
- **Versión 4:** `medir-rendimiento.bat` para saber si el equipo puede usar la tarjeta gráfica.
- **Versión 5:** H.264, con captura y codificación en la gráfica Intel cuando está disponible.
- **Versión 5:** calidad y cuadros por segundo de cada equipo desde el portal.
- **Versión 6:** portapapeles compartido, con textos, imágenes y archivos de hasta 500 MB.
- **Versión 6:** sonido del equipo remoto en el navegador.
- **Versión 7:** el límite de intentos ya no se puede saltar con muchas peticiones a la vez, y un extraño no puede bloquear tu entrada.
- **Versión 7:** sesiones en una carpeta propia, que caducan a la hora sin uso o a las 12 horas.
- **Versión 7:** la comprobación del PIN detecta a quien intente ponerse en medio de la conexión.
- **Versión 7:** direcciones sin `.php` en el navegador.
- **Versión 8:** cada paquete enviado por la red gasta menos procesador.
- **Versión 8:** mover el ratón sin pulsar gasta cerca de la mitad con 30 cuadros por segundo.
- **Versión 8:** la tarjeta gráfica convierte los colores cuando puede y, si no, el procesador lo hace con menos trabajo.
- **Versión 9:** flechas para cambiar de monitor en pantalla completa.
- **Versión 10:** entrada desde otra app con un enlace firmado de un solo uso, sin contraseña ni código.
- **Versión 11:** control desde el teléfono con un cursor virtual.
- **Versión 12:** botón para escribir con el teclado del teléfono.
- **Versión 13:** el registro del agente se borra solo al llegar a 100 MB.
- **Versión 13:** tamaño del registro de cada equipo en el portal y botón para borrarlo.
- **Versión 14:** para quitar un equipo hay que escribir `Delete` en una ventana de confirmación.
- **Versión 15:** el agente se actualiza solo desde GitHub y repone la versión anterior si la nueva falla.
- **Versión 15:** casilla en el icono para activar o apagar las actualizaciones automáticas.
- **Versión 16:** «Desconectar ahora», en el menú del icono, ya se puede pulsar cuando hay alguien conectado.
- **Versión 17:** el menú del icono dice qué versión está instalada, junto al resultado de la última comprobación.
- **Versión 17:** el portal enseña cómo quedó la pantalla de cada equipo en la última conexión, y se puede apagar en el icono.
- **Versión 17:** explorador de archivos en el portal, para descargar de cualquier unidad y enviar a la carpeta Descargas.
- **Versión 18:** el agente espera a que llame el navegador, porque con algunos routers la conexión fallaba si empezaba antes.
- **Versión 18:** el portal reintenta solo la conexión hasta 3 veces y el historial dice qué red impide el camino directo.
- **Versión 19:** el portal muestra su versión, se actualiza solo desde GitHub y repone la anterior si la nueva falla.
- **Portal 19.0.0.1 y agente 18.0.0.1:** las versiones llevan cuatro números.
- **Portal 19.1.0.0:** usa el servidor TURN de Cloudflare cuando las redes no permiten la conexión directa.
- **Agente 18.1.0.0:** aprovecha el servidor TURN sin esperas, también en redes que bloquean UDP, y vuelve a estar disponible en segundos tras un corte del hosting.
