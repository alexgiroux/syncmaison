# SyncMaison

**[English](README.md) · [Français](README.fr.md) · Español**

**SyncMaison sincroniza tus PC Linux y tus dispositivos Android a través de una Raspberry Pi en casa.** No necesitas nube ni cuenta. La Pi guarda todo en su almacenamiento interno, en un disco USB o en tu NAS.

Es un OneDrive y una Copia de seguridad de Windows caseros, para Linux. Todo está escrito desde cero en Python (servidor y app de PC) y en Java (app Android), sin bibliotecas externas pesadas. El código es abierto: puedes leerlo y comprobarlo todo.

🌐 Página web: https://alexgiroux.github.io/syncmaison/

## Qué hace

| | |
|---|---|
| 📁 **Carpetas** | Escritorio, Documentos, Música, Imágenes, Vídeos y Descargas, iguales en todos tus dispositivos. |
| 🕘 **Copia de seguridad** | Cada versión anterior se guarda 60 días. Los archivos borrados se quedan 365 días en «Fichiers supprimés». Si hay un conflicto, no se pierde nada. |
| 👨‍👩‍👧 **Varios usuarios** | Cada persona tiene su carpeta, sus contactos, sus calendarios y su portapapeles, bien separados. |
| 📱 **Android** | Sincroniza las carpetas y las fotos de la cámara, los contactos y los calendarios. También comparte el Wi-Fi, el Bluetooth y el portapapeles con los PC. |
| 🧩 **Apps de Linux** | Una app instalada en un PC (apt, Snap, Flatpak, .deb) se sugiere en los demás. Nada se instala sin tu permiso. |
| 🎨 **Ajustes de GNOME, Wi-Fi, Bluetooth** | El tema, el fondo, los atajos y las redes Wi-Fi pasan de un PC a otro. Las contraseñas Wi-Fi van cifradas. |
| 📋 **Portapapeles compartido** | Copias en un dispositivo y pegas en otro. El contenido va cifrado de extremo a extremo. |
| 📇 **Contactos y calendarios** | Incluye un servidor CardDAV/CalDAV, así que no necesitas Radicale ni DAVx5. |
| 🗺️ **Clasificación de fotos** | La Pi ordena las fotos por país (o por país y región) según su ubicación GPS, sin Internet. Los vídeos van a Vídeos. |
| 🖥️ **Consola Pi** | Una página web para gestionarlo todo: dispositivos, usuarios, actualizaciones, Docker, servicios, archivos y memoria. |
| 🔒 **Seguridad** | HTTPS fuera de casa y dispositivos vinculados con un código de un solo uso (código QR). Los secretos se cifran en tus dispositivos con tu frase secreta, que el servidor nunca ve. |
| 🌍 **Idiomas** | Français, English, Español. Se elige en cada app. |

## Dispositivos probados

SyncMaison funciona a diario en este hardware:

| Función | Dispositivo | Sistema |
|---|---|---|
| Servidor | Raspberry Pi 5 | Linux (Debian), Python 3.11 o posterior |
| Almacenamiento | UniFi UNAS Pro (Ubiquiti), recurso SMB | — |
| PC de escritorio | Placa base Gigabyte X870 AORUS ELITE WIFI7 | Ubuntu, escritorio GNOME |
| Portátil | Samsung Galaxy Book (960QHA) | Ubuntu, escritorio GNOME |
| Teléfono | Samsung Galaxy S26 Ultra | Android (One UI) |
| Tableta | Samsung Galaxy Tab (SM-X920) | Android (One UI) |

**Confirmado en este hardware:** sincronización de carpetas (PC y Android), copia de seguridad y versiones, varios usuarios, vinculación por código y QR, contactos y calendarios (teléfono y GNOME), portapapeles compartido, Internet compartido desde el teléfono, Consola Pi, HTTPS fuera de casa.

**Aún no probado en hardware real:** el instalador con la elección interno/USB/red, las traducciones al inglés y al español, la copia de los contactos existentes de un teléfono, el ajuste de clasificación de fotos en la app.

**Qué necesitas:**
- **Servidor:** una Raspberry Pi 4 o 5 (u otro equipo Debian/Ubuntu) con Python 3.11 o posterior.
- **PC:** Linux con GNOME, GTK 4 y libadwaita 1.5 o posterior (Ubuntu 24.04 o más reciente).
- **Android:** Android 8 o posterior. Algunas opciones (la rutina que activa el punto de acceso) son propias de Samsung.

## Instalación

### 1. El servidor, en la Raspberry Pi

Abre un terminal en la Pi y pega:

```bash
curl -fsSL https://raw.githubusercontent.com/alexgiroux/syncmaison/main/installer-en-ligne.sh | sudo bash
```

Un menú te guía:
1. **el idioma**;
2. **tu nombre de usuario**: tu carpeta llevará ese nombre;
3. **dónde guardar los archivos**:
   - el **almacenamiento interno** de la Pi (tarjeta SD o SSD);
   - una **memoria o disco USB**, elegido de una lista y montado automáticamente al arrancar;
   - un **almacenamiento en red**: recurso SMB (UniFi, Synology, QNAP, Windows…), NFS, o un recurso ya montado;
4. **tu dirección de Internet** (opcional, por ejemplo una dirección DuckDNS gratuita) para sincronizar fuera de casa.

Después se instala la Consola Pi. Abre la dirección que aparece al final, por ejemplo `http://192.168.1.10:8780`, y elige tu contraseña.

> ¿Prefieres no usar `curl | sudo bash`? Descarga el zip de la [última versión](https://github.com/alexgiroux/syncmaison/releases/latest), descomprímelo y ejecuta `sudo ./installer.sh`. Puedes leer el script antes de ejecutarlo.

Si SyncMaison ya está instalado, el instalador **conserva tu configuración** y solo actualiza el programa.

### 2. La app en cada PC Linux

En un terminal, **sin sudo**:

```bash
curl -fsSL https://raw.githubusercontent.com/alexgiroux/syncmaison/main/installer-pc-en-ligne.sh | bash
```

Luego, en la Consola Pi: **SyncMaison › Vincular un dispositivo nuevo › Linux**. Introduce el código mostrado en la app SyncMaison del PC (funciona 15 minutos, un solo uso). Después elige una **frase secreta** y usa la misma en todos tus dispositivos: cifra tu Wi-Fi, tu Bluetooth y tu portapapeles.

### 3. La app en Android

1. Descarga **[SyncMaison.apk](https://github.com/alexgiroux/syncmaison/releases/latest/download/SyncMaison.apk)** en el teléfono y ábrelo. Android pide permitir la instalación desde esta fuente.
2. En la Consola Pi: **SyncMaison › Vincular un dispositivo nuevo › Teléfono o tableta Android**.
3. Escanea el **código QR** con la cámara y toca «Abrir en la app SyncMaison» y luego «Vincular».

Las actualizaciones siguientes se hacen con el botón **Actualizaciones** de cada app.

### 4. Fuera de casa (opcional)

En casa todo funciona sin abrir nada. Para sincronizar desde fuera:
1. Crea una dirección gratuita en [duckdns.org](https://www.duckdns.org).
2. En la Pi, ejecuta `sudo ./activer-https.sh` en la carpeta `syncmaison/serveur`. El script obtiene un certificado Let's Encrypt sin abrir ningún puerto.
3. **Solo después**, redirige el puerto TCP **8770** de tu router a la Pi.

⚠️ Nunca abras el puerto 8770 antes de que el HTTPS esté activo.

## Comprobar el código

Todo el código está aquí, sin partes ocultas:

| Carpeta | Contenido |
|---|---|
| `syncmaison/serveur/` | Servidor de la Pi (`syncmaison_serveur.py`, solo Python estándar) y clasificación de fotos (`tri.py`) |
| `syncmaison/client/` | App de PC (GTK 4 + libadwaita) y su instalador |
| `syncmaison/android/` | App Android (Java, sin Android Studio) |
| `piadmin/` | Consola Pi (página web de administración) |
| `syncmaison/tests/`, `piadmin/tests/` | Pruebas automáticas |
| `installer.sh`, `installer-en-ligne.sh` | Instalación de la Pi |

**Ejecutar las pruebas:**
```bash
(cd syncmaison && python3 -m unittest discover -s tests)
python3 -m unittest discover -s piadmin/tests
```

**Compilar el APK tú mismo** (en Ubuntu, sin Android Studio):
```bash
sudo apt install aapt apksigner zipalign dalvik-exchange openjdk-21-jdk-headless
ANDROID_JAR=/ruta/a/android.jar ./syncmaison/android/construire.sh
```
Tu APK irá firmado con tu propia clave. El de la página de versiones está firmado con la clave del proyecto. Para comprobar un archivo descargado, compara su huella con `SHA256SUMS.txt`:
```bash
sha256sum -c SHA256SUMS.txt
```

**Lo que el servidor nunca ve:** tu frase secreta, ni tus contraseñas Wi-Fi ni tu portapapeles en claro. Todo eso se cifra en tus dispositivos (Fernet: AES-128 + HMAC-SHA256). Las claves de los dispositivos se guardan como hash (SHA-256) en la Pi.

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
