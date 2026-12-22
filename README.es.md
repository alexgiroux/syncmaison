# SyncMaison

**[English](README.md) · [Français](README.fr.md) · Español**

### Tu propia nube, en casa. Sin suscripción que pagar. Tus datos nunca salen de tu casa.

SyncMaison sustituye OneDrive, iCloud y Google Drive por un servidor que es tuyo: una Raspberry Pi, un PC viejo, tu ordenador Windows o tu Mac. Tus archivos, fotos, contactos y calendarios se quedan **en casa**, en tu disco o tu NAS, y se sincronizan entre todos tus dispositivos.

🌐 Página web: https://alexgiroux.github.io/syncmaison/

> ### 💡 No necesitas una Raspberry Pi
> El **servidor** SyncMaison funciona en **cualquier ordenador que quede encendido**:
> - 🐧 un **PC Linux** (Ubuntu, Debian, Linux Mint…), incluso un portátil viejo;
> - 🪟 un ordenador con **Windows 10 u 11**;
> - 🍎 un **Mac** (chip Apple o Intel);
> - 🍓 o una **Raspberry Pi 4 o 5**, pequeña y económica.
>
> Puedes incluso usar el ordenador con el que ya trabajas. Tus archivos van a su disco, a un disco USB o a tu NAS. [Ver la instalación](#paso-1--el-servidor).

## ¿Por qué SyncMaison?

- 💸 **Sin suscripción.** Sin cuota mensual por más espacio: tu único límite es el tamaño de tu disco.
- 🏠 **Tus datos se quedan en casa.** Ninguna empresa guarda tus archivos. Nadie puede leerlos, analizarlos, venderlos ni usarlos para entrenar una inteligencia artificial.
- 🙈 **Sin cuenta, sin anuncios, sin rastreo.** El servidor SyncMaison no contacta ningún servicio externo: sin telemetría, sin estadísticas, sin «nube» escondida.
- 🔓 **Código abierto (GPL-3.0).** Todo está aquí. Cualquiera puede leer y comprobar lo que hace el programa.
- 🖥️ **Todos tus dispositivos.** Linux, Windows, macOS, Android, iPhone y iPad.

## Privacidad y seguridad

SyncMaison está pensado para que **nadie más que tú** pueda ver tus datos, incluso en tu propio Wi-Fi:

| | |
|---|---|
| 🔐 **HTTPS en todas partes, también en casa** | El servidor crea su propio certificado. Cada dispositivo lo recibe al vincularse y comprueba su **huella** (escondida en el código QR). Un dispositivo pirata que se haga pasar por tu servidor es rechazado. |
| 🚫 **Nada en claro por Internet** | Sin HTTPS, el servidor rechaza toda conexión que no venga de tu casa. |
| 🔑 **Vinculación segura** | Código de 8 caracteres, válido 15 minutos, un solo uso. 10 intentos fallidos bloquean la vinculación 10 minutos. |
| 🧱 **Anti-adivinanza** | Las claves de los dispositivos se guardan cifradas con hash (SHA-256). Tras 30 claves erróneas, la dirección se bloquea 10 minutos. |
| 🕵️ **Cifrado de extremo a extremo** | El portapapeles, las contraseñas Wi-Fi y el Bluetooth se cifran **en tus dispositivos** con tu frase secreta (AES-128 + HMAC-SHA256). El servidor nunca la conoce. |
| 🗄️ **Cajas fuertes cifradas de extremo a extremo** | Para tus papeles más sensibles: todo se cifra **en tus dispositivos** antes del envío (AES-256-GCM, clave derivada de tu frase con scrypt). El servidor y el NAS no ven ni los nombres, ni el contenido, ni el tamaño exacto de los archivos. Un **código de recuperación** permite reabrir la caja si olvidas la frase. |
| 💽 **NAS cifrado** | Con un clic en la Consola Pi, toda la carpeta de SyncMaison en el NAS se cifra (gocryptfs, AES-256, nombres incluidos). Si alguien roba el NAS o sus discos, no puede leer nada. |
| 🔐 **Cifrado completo (opcional, por usuario)** | Un botón cifra **todos** tus archivos en tus dispositivos antes de enviarlos, sea cual sea el servidor (Pi, PC Linux, Windows, Mac) y el lugar de almacenamiento. Solo los dispositivos que apruebes pueden leerlos: un dispositivo nuevo muestra un código de 6 cifras y lo confirmas en un dispositivo ya aprobado (recibes una notificación). Una **clave de recuperación de 64 letras y números** te permite volver a leerlo todo si pierdes todos tus dispositivos. Tus contactos y calendarios siguen funcionando en todas partes: se cifran en el disco, pero el servidor puede leerlos (si no, GNOME, el iPhone y el Mac no podrían mostrarlos). |
| 🛡️ **Administración protegida** | La página «Servidor» solo se abre en el propio ordenador del servidor. La Consola Pi pide contraseña y código de doble factor. |
| 🍪 **Sin cookies, sin rastreadores** | Las páginas no usan cookies publicitarias ni scripts externos, y envían cabeceras de seguridad estrictas. |

💡 **Consejo:** en Windows o Mac, activa también el cifrado del disco de tu servidor (BitLocker en Windows, FileVault en Mac, LUKS en Linux) para proteger tus datos si roban el equipo.

## Qué hace

| | |
|---|---|
| 📁 **Carpetas** | Escritorio, Documentos, Música, Imágenes, Vídeos y Descargas, iguales en todos tus dispositivos. |
| 🕘 **Copia de seguridad** | Cada versión antigua se guarda 60 días. Los archivos borrados quedan 365 días en «Fichiers supprimés». En caso de conflicto, no se pierde nada. |
| 👨‍👩‍👧 **Varios usuarios** | Cada persona tiene su carpeta, sus contactos, sus calendarios y su portapapeles, bien separados. |
| 📷 **Fotos** | Las fotos del teléfono van solas al servidor. Las ordena por país (o país y región) gracias al GPS, sin Internet. |
| 📋 **Portapapeles compartido** | Copias en un dispositivo y pegas en otro. El contenido va cifrado de extremo a extremo. |
| 📇 **Contactos y calendarios** | Servidor CardDAV/CalDAV integrado: no hace falta ningún servicio de Google ni de Apple. |
| 🧩 **Apps y ajustes de Linux** | Una app instalada en un PC Linux se propone en los demás (con tu permiso). El tema, los atajos y las redes Wi-Fi también siguen. |
| 👪 **Carpetas compartidas** | Una carpeta común a varios usuarios (p. ej. «Familia»), creada en la Consola Pi. |
| 🔗 **Enlaces para compartir** | Envía un archivo a alguien sin cuenta: fecha de caducidad, contraseña y número de descargas a elegir. Un archivo de caja fuerte sigue cifrado: la clave solo está en el enlace. |
| ☁️ **Archivos a petición** | Los archivos de una carpeta se quedan en el servidor; un pequeño archivo `.enligne` los reemplaza. Lo abres y se descarga. «Liberar espacio» hace lo contrario. |
| ⚡ **Sincronización por bloques** | Para archivos grandes, solo viajan los trozos de 1 MiB que cambiaron. |
| ✍️ **Editar juntos** | Abre una nota o un archivo de texto en el navegador: los miembros de una carpeta compartida escriben al mismo tiempo. |
| 🌍 **Idiomas** | Français, English, Español. Se elige en cada app. |

### Según el dispositivo

| Función | Linux (GNOME) | Windows | macOS | Android | iPhone / iPad |
|---|:-:|:-:|:-:|:-:|:-:|
| Carpetas sincronizadas | ✅ | ✅ | ✅ | ✅ | 📂 ver y descargar |
| Envío de fotos | — | — | — | ✅ automático | ✅ cuando las eliges |
| Portapapeles cifrado | ✅ | ✅ | ✅ | ✅ | ✅ (botón) |
| Contactos y calendarios | ✅ | — | ✅ (perfil) | ✅ | ✅ (perfil) |
| Apps, ajustes, Wi-Fi, Bluetooth | ✅ | — | — | Wi-Fi, Bluetooth | — |
| Cajas fuertes, enlaces, carpetas compartidas | ✅ | ✅ | ✅ | ✅ | enlaces, carpetas compartidas |
| Archivos a petición, sincronización por bloques | ✅ | ✅ | ✅ | ✅ | — |
| Puede ser el **servidor** | ✅ (Raspberry Pi) | ✅ | ✅ (Apple silicon e Intel) | — | — |

## Dispositivos probados

SyncMaison funciona cada día en este equipo:

| Función | Dispositivo | Sistema |
|---|---|---|
| Servidor | Raspberry Pi 5 | Linux (Debian), Python 3.11 o superior |
| Almacenamiento | UniFi UNAS Pro (Ubiquiti), recurso SMB | — |
| PC de escritorio | Placa base Gigabyte X870 AORUS ELITE WIFI7 | Ubuntu, escritorio GNOME |
| Portátil | Samsung Galaxy Book (960QHA) | Ubuntu, escritorio GNOME |
| Teléfono | Samsung Galaxy S26 Ultra | Android (One UI) |
| Tableta | Samsung Galaxy Tab (SM-X920) | Android (One UI) |

**Confirmado en este equipo:** sincronización de carpetas (PC y Android), copias y versiones, varios usuarios, vinculación por código y QR, contactos y calendarios (teléfono y GNOME), portapapeles compartido, compartir Internet del teléfono, Consola Pi, HTTPS fuera de casa.

**Nuevo, probado automáticamente pero aún no en equipos reales:** servidor y app en Windows y macOS, app web y perfil para iPhone/iPad, certificado propio, instalador con elección de almacenamiento, traducciones al inglés y al español. Tus comentarios son bienvenidos en los [Issues](https://github.com/alexgiroux/syncmaison/issues).

**Qué necesitas:**
- **Servidor:** Raspberry Pi 4 o 5 (o un PC Debian/Ubuntu), Windows 10 u 11 (64 bits), o macOS 12 o posterior.
- **PC Linux:** GNOME, GTK 4 y libadwaita 1.5 o superior (Ubuntu 24.04 o más reciente).
- **Android:** Android 8 o superior. **iPhone y iPad:** iOS / iPadOS 16 o superior, con Safari.

## Instalación

Son dos pasos: **instalar el servidor** en un solo ordenador que quede encendido y luego **vincular tus dispositivos**.

### Paso 1 — El servidor

<details open><summary><b>🍓 En una Raspberry Pi (o un PC Linux)</b> — recomendado, queda encendida día y noche</summary>

Abre un terminal en la Pi y pega:

```bash
curl -fsSL https://raw.githubusercontent.com/alexgiroux/syncmaison/main/installer-en-ligne.sh | sudo bash
```

Un menú te guía: el **idioma**, tu **nombre de usuario**, **dónde guardar los archivos** (almacenamiento interno, un disco USB montado solo al arrancar, o almacenamiento en red SMB/NFS como un NAS UniFi, Synology o QNAP) y, si quieres, tu **dirección de Internet**.

Después se instala la Consola Pi. Abre la dirección que aparece al final, por ejemplo `http://192.168.1.10:8780`, y elige tu contraseña.

> ¿Prefieres no usar `curl | sudo bash`? Descarga `installation-pi.zip` de la [última versión](https://github.com/alexgiroux/syncmaison/releases/latest), descomprímelo y ejecuta `sudo ./installer.sh`. Si SyncMaison ya está instalado, el instalador **conserva tu configuración**.
</details>

<details><summary><b>🪟 En Windows 10 u 11</b></summary>

1. Descarga **[SyncMaison-Serveur-Windows.exe](https://github.com/alexgiroux/syncmaison/releases/latest/download/SyncMaison-Serveur-Windows.exe)**.
2. Haz doble clic. Si Windows muestra «Windows protegió su PC», haz clic en **Más información** y luego en **Ejecutar de todas formas** (la app no está firmada por Microsoft, algo normal en software libre).
3. Responde las dos preguntas: la **carpeta de archivos** (Intro = `C:\Users\tú\SyncMaison`, u otro disco) e **iniciar con el ordenador** (Intro = sí).
4. Si el cortafuegos pide acceso a la red, marca **Redes privadas** y haz clic en **Permitir**.
5. La página **SyncMaison – Servidor** se abre en tu navegador. Para volver a abrirla, haz doble clic otra vez en la app.

⚠️ El servidor solo funciona con el ordenador encendido: en **Configuración › Sistema › Energía**, pon la suspensión en **Nunca** cuando esté enchufado.
</details>

<details><summary><b>🍎 En macOS (chip Apple M1 a M4, o Intel)</b></summary>

1. Comprueba tu tipo de Mac:  › **Acerca de este Mac**. «Chip Apple M…» = Apple silicon; «Procesador Intel» = Intel.
2. Descarga **[SyncMaison-Serveur-macOS-AppleSilicon.zip](https://github.com/alexgiroux/syncmaison/releases/latest/download/SyncMaison-Serveur-macOS-AppleSilicon.zip)** o **[SyncMaison-Serveur-macOS-Intel.zip](https://github.com/alexgiroux/syncmaison/releases/latest/download/SyncMaison-Serveur-macOS-Intel.zip)** y abre el zip.
3. Haz **clic derecho** (o Control-clic) en `SyncMaison-Serveur` › **Abrir** › **Abrir**. Si macOS se niega: **Ajustes del Sistema › Privacidad y seguridad** › **Abrir igualmente**.
4. El Terminal hace dos preguntas (carpeta de archivos e inicio automático) y luego se abre la página **SyncMaison – Servidor**.
5. Si macOS pide aceptar conexiones entrantes, haz clic en **Permitir**.

⚠️ Para un servidor siempre disponible: **Ajustes del Sistema › Energía** › evitar el reposo automático con la pantalla apagada.
</details>

### Paso 2 — Vincular tus dispositivos

En el servidor, abre la **Consola Pi** (página SyncMaison › Vincular un dispositivo nuevo) o la página **SyncMaison – Servidor** (Windows/Mac). Pon un nombre al dispositivo y haz clic en **Crear un código**: aparecen un código y un **código QR**. Sirven 15 minutos, una sola vez.

> 🔎 **En casa, la app encuentra el servidor sola** (en la misma red Wi-Fi): solo tienes que escribir el código.

<details><summary><b>🐧 PC Linux (Ubuntu, GNOME)</b></summary>

En un terminal, **sin sudo**:

```bash
curl -fsSL https://raw.githubusercontent.com/alexgiroux/syncmaison/main/installer-pc-en-ligne.sh | bash
```

Abre la app SyncMaison, pega el **enlace** (bajo el código QR) o introduce el **código**, y elige una **frase secreta**. Usa la misma en todos tus dispositivos: cifra tu Wi-Fi, tu Bluetooth y tu portapapeles.
</details>

<details><summary><b>🪟 PC Windows</b></summary>

1. Descarga **[SyncMaison-Windows.exe](https://github.com/alexgiroux/syncmaison/releases/latest/download/SyncMaison-Windows.exe)** y ábrelo (mismo aviso que antes: **Más información › Ejecutar de todas formas**).
2. Pega el **enlace** bajo el código QR (o introduce el código y la dirección del servidor), añade tu **frase secreta** y haz clic en **Vincular**.
3. Listo: tus carpetas Escritorio, Documentos, Imágenes… se sincronizan, incluso con la ventana cerrada, y SyncMaison arranca con Windows.
</details>

<details><summary><b>🍎 Mac</b></summary>

1. Descarga **[SyncMaison-macOS-AppleSilicon.zip](https://github.com/alexgiroux/syncmaison/releases/latest/download/SyncMaison-macOS-AppleSilicon.zip)** o **[SyncMaison-macOS-Intel.zip](https://github.com/alexgiroux/syncmaison/releases/latest/download/SyncMaison-macOS-Intel.zip)**, abre el zip y arrastra **SyncMaison** a **Aplicaciones**.
2. **Clic derecho › Abrir** la primera vez (o **Ajustes del Sistema › Privacidad y seguridad › Abrir igualmente**).
3. Pega el **enlace** bajo el código QR, añade tu **frase secreta** y haz clic en **Vincular**.
4. Para **contactos y calendarios**: abre `https://<dirección-del-servidor>:8770/app` en Safari, vincúlala con otro código y luego **Ajustes › Instalar el perfil**.
</details>

<details><summary><b>🤖 Android</b></summary>

1. Descarga **[SyncMaison.apk](https://github.com/alexgiroux/syncmaison/releases/latest/download/SyncMaison.apk)** en el teléfono y ábrelo. Android pide permitir instalaciones de este origen.
2. Escanea el **código QR** con la cámara y toca **Abrir en la app SyncMaison** y **Vincular**.
</details>

<details><summary><b>📱 iPhone y iPad</b></summary>

Apple no permite instalar una app fuera del App Store sin una cuenta de desarrollador de pago. Por eso SyncMaison usa una **app web** (como una app de verdad en la pantalla de inicio) y un **perfil** de Apple para contactos y calendarios.

1. Escanea el **código QR** con la Cámara y toca **Abrir en la app SyncMaison**.
2. Safari puede mostrar «Esta conexión no es privada»: es el certificado propio de tu servidor, que el iPhone aún no conoce. Toca **Mostrar detalles › visitar este sitio web**.
3. La app web se vincula sola. Ve a la pestaña **Ajustes › Instalar el perfil** y toca **Permitir**.
4. Abre **Ajustes › Perfil descargado › Instalar**.
5. Si tu servidor no tiene dominio: **Ajustes › General › Información › Ajustes de confianza de certificados** y activa **SyncMaison**.

El icono **SyncMaison** aparece en la pantalla de inicio. Tus contactos y calendarios están en las apps Contactos y Calendario. En la app: **Archivos** para ver y descargar, **Fotos** para enviar, **Portapapeles** para intercambiar texto cifrado.

ℹ️ iOS no deja que una app web trabaje en segundo plano: las fotos se envían cuando abres la app y las eliges.
</details>

### Paso 3 — Fuera de casa (opcional)

En casa todo funciona sin abrir nada. Para sincronizar fuera, dos opciones:

- **Lo más sencillo y privado: una VPN** como [WireGuard](https://www.wireguard.com) o [Tailscale](https://tailscale.com). Tus dispositivos se comportan como si estuvieran en casa, sin abrir ningún puerto.
- **Con una dirección de Internet (Raspberry Pi)**: crea una dirección gratuita en [duckdns.org](https://www.duckdns.org), ejecuta `sudo ./activer-https.sh` en `syncmaison/serveur` para obtener un certificado Let's Encrypt y **solo después** redirige el puerto TCP **8770** de tu router al servidor.

⚠️ No abras nunca el puerto 8770 mientras HTTPS no esté activo.

## Cifrado completo de tus archivos

**Activar:** en la app (Linux, Windows, Mac o Android) › *Cifrado completo* › **Activar**. Tus archivos del servidor se copian de nuevo cifrados y la app muestra tu **clave de recuperación** (64 letras y números): escríbela en papel. Cada usuario elige por sí mismo.

**Tus otros dispositivos:** muestran «esperando aprobación» con un código de 6 cifras y sus carpetas se ponen en pausa (no se borra nada). En un dispositivo ya aprobado llega una notificación: comprueba que el código es el mismo y pulsa **Aprobar**. También puedes usar tu clave de recuperación.

**Cuando todo esté comprobado:** *Cifrado completo* › **Borrar lo antiguo** quita del servidor las copias sin cifrar (archivos, versiones antiguas, archivos eliminados). No se borra nada mientras un solo archivo no tenga su copia cifrada.

**Qué cambia:** la clasificación de fotos se hace en el teléfono antes de enviarlas (acepta el permiso «ubicación de las fotos»). La edición en el navegador y la app de iPhone no pueden abrir archivos cifrados (las carpetas compartidas siguen disponibles). Si te roban un dispositivo, quítalo en la Consola: ya no podrá comunicarse con el servidor. (La clave de cifrado en sí no cambia.)

## Cajas fuertes y cifrado del NAS

**Caja fuerte:** en la app (Linux, Windows, Mac o Android) › *Cajas fuertes cifradas* › **Crear una caja fuerte**. Elige una frase larga que no uses en ningún otro lugar y **anota el código de recuperación en papel**: sin la frase NI ese código, nadie (ni siquiera tú) podrá reabrirla. En tus otros dispositivos: *Cajas fuertes cifradas* › **Abrir**. La carpeta aparece en `Coffres/<nombre>`.

**NAS cifrado (Raspberry Pi):** Consola Pi › SyncMaison › *Cifrado del NAS* › **Cifrar el NAS** (o `sudo /opt/syncmaison/chiffrer-nas.sh`). Los archivos se copian en una carpeta cifrada y se verifican uno por uno; no se borra nada. Al final:

1. **Anota la clave maestra** que muestra la Consola y haz clic en «Anotada». Si la tarjeta del Pi muere, es la única forma de volver a leer tus archivos.
2. Cuando todo funcione, borra la carpeta antigua `….avant-chiffrement` y vacía la papelera y las instantáneas del NAS, para que no quede nada sin cifrar.

## Actualizaciones

- **Raspberry Pi:** deja `syncmaison.zip` y `piadmin.zip` en *Documents › Mises à jour Pi* y luego **Consola Pi › Actualizaciones** (actualiza primero la Consola). Con el cifrado completo activado, usa *Carpetas compartidas › Mises à jour Pi* (se crea sola): el Pi ya no puede leer tus Documentos.
- **Apps Linux y Android:** botón **Actualizaciones** en cada app.
- **Windows y Mac:** descarga la versión nueva y reemplaza la anterior. Tus ajustes se conservan.

## Comprobar el código

Todo el código está aquí, sin partes ocultas:

| Carpeta | Contenido |
|---|---|
| `syncmaison/serveur/` | Servidor (`syncmaison_serveur.py`, Python estándar), orden de fotos (`tri.py`), página Servidor y app web de iPhone (`web/`) |
| `syncmaison/client/` | App de PC: ventana GNOME (`fenetre.py`) y Windows/macOS (`fenetre_simple.py`) |
| `syncmaison/android/` | App Android (Java, sin Android Studio) |
| `piadmin/` | Consola Pi (página web de administración) |
| `syncmaison/tests/`, `piadmin/tests/` | Pruebas automáticas |
| `.github/workflows/versions.yml` | Construcción de las apps de Windows y macOS, hecha por GitHub a partir de este código |

**Ejecutar las pruebas:**
```bash
(cd syncmaison && python3 -m unittest discover -s tests)
python3 -m unittest discover -s piadmin/tests
```

**Construir el APK tú mismo** (en Ubuntu, sin Android Studio):
```bash
sudo apt install aapt apksigner zipalign dalvik-exchange openjdk-21-jdk-headless
ANDROID_JAR=/ruta/a/android.jar ./syncmaison/android/construire.sh
```
Las apps de Windows y Mac las construye GitHub Actions directamente desde este código (el registro de construcción es público, pestaña **Actions**). Para comprobar un archivo descargado, compara su huella con `SHA256SUMS.txt`:
```bash
sha256sum -c SHA256SUMS.txt
```

**Lo que el servidor nunca ve:** tu frase secreta, tus contraseñas Wi-Fi y tu portapapeles en claro. Todo eso se cifra en tus dispositivos (Fernet: AES-128 + HMAC-SHA256). Las claves de los dispositivos se guardan con hash (SHA-256).

## Añadir un idioma

Los textos están en francés en el código, y cada traducción es un archivo sencillo:
- app de PC: `syncmaison/client/syncmaison/langues/<código>.json`
- app Android: `syncmaison/android/langues/<código>.json`
- Consola Pi: `piadmin/langues/<código>.json`
- instaladores: `langues/<código>.tsv`, `syncmaison/serveur/langues/`, `piadmin/langues/`, `syncmaison/client/langues/`

Copia el archivo `en`, traduce los valores y abre una *pull request*. Los `{}` (o `%s`) marcan las partes que cambian y deben quedarse.

## Apoyar el proyecto

SyncMaison es gratis y lo seguirá siendo. Si quieres ayudarme a continuar, puedes hacer una donación:

[☕ Ko-fi](https://ko-fi.com/alexgiroux) · [💙 PayPal](https://paypal.me/alexgiroux940)

¡Gracias! 🙏

## Licencia

[GPL-3.0](LICENSE): puedes usar, estudiar, modificar y compartir SyncMaison. Una versión modificada que distribuyas debe seguir siendo libre, con su código. Los datos de lugares vienen de [GeoNames](https://www.geonames.org) (CC BY 4.0).
