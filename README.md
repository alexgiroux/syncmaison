# SyncMaison

**English · [Français](README.fr.md) · [Español](README.es.md)**

**SyncMaison keeps your Linux PCs and Android devices in sync through a Raspberry Pi at home.** You don't need a cloud or an account. The Pi stores everything on its internal storage, on a USB drive or on your NAS.

It's a home-made OneDrive plus Windows Backup, for Linux. Everything is written from scratch in Python (server and PC app) and Java (Android app), with no heavy external libraries. The code is open, so you can read and check all of it.

🌐 Web page: https://alexgiroux.github.io/syncmaison/

## What it does

| | |
|---|---|
| 📁 **Folders** | Desktop, Documents, Music, Pictures, Videos and Downloads, the same on all your devices. |
| 🕘 **Backup** | Every old version is kept for 60 days. Deleted files stay in “Fichiers supprimés” for 365 days. If there's a conflict, nothing is lost. |
| 👨‍👩‍👧 **Several users** | Each person has their own folder, contacts, calendars and clipboard, kept fully separate. |
| 📱 **Android** | Syncs folders and camera photos, contacts and calendars. It also shares Wi-Fi, Bluetooth and the clipboard with your PCs. |
| 🧩 **Linux apps** | An app installed on one PC (apt, Snap, Flatpak, .deb) is suggested on the others. Nothing is installed without your approval. |
| 🎨 **GNOME settings, Wi-Fi, Bluetooth** | Theme, wallpaper, shortcuts and Wi-Fi networks follow you from PC to PC. Wi-Fi passwords are encrypted. |
| 📋 **Shared clipboard** | Copy on one device and paste on another. The content is end-to-end encrypted. |
| 📇 **Contacts and calendars** | A CardDAV/CalDAV server is built in, so you don't need Radicale or DAVx5. |
| 🗺️ **Photo sorting** | The Pi sorts photos by country (or by country and region) from their GPS location, offline. Videos go to Videos. |
| 🖥️ **Pi Console** | A web page to manage everything: devices, users, updates, Docker, services, files and memory. |
| 🔒 **Security** | HTTPS away from home, and devices are linked with a one-time code (QR code). Secrets are encrypted on your devices with your passphrase, which the server never sees. |
| 🌍 **Languages** | Français, English, Español. You choose in each app. |

## Tested devices

SyncMaison runs every day on this hardware:

| Role | Device | System |
|---|---|---|
| Server | Raspberry Pi 5 | Linux (Debian), Python 3.11 or later |
| Storage | UniFi UNAS Pro (Ubiquiti), SMB share | — |
| Desktop PC | Gigabyte X870 AORUS ELITE WIFI7 motherboard | Ubuntu, GNOME desktop |
| Laptop | Samsung Galaxy Book (960QHA) | Ubuntu, GNOME desktop |
| Phone | Samsung Galaxy S26 Ultra | Android (One UI) |
| Tablet | Samsung Galaxy Tab (SM-X920) | Android (One UI) |

**Confirmed on this hardware:** folder sync (PC and Android), backup and versions, several users, pairing by code and QR, contacts and calendars (phone and GNOME), shared clipboard, phone Internet sharing, Pi Console, HTTPS away from home.

**Not tried on real hardware yet:** the installer with the internal/USB/network choice, the English and Spanish translations, copying a phone's existing contacts, the photo-sorting setting in the app.

**What you need:**
- **Server:** a Raspberry Pi 4 or 5 (or any Debian/Ubuntu machine) with Python 3.11 or later.
- **PC:** Linux with GNOME, GTK 4 and libadwaita 1.5 or later (Ubuntu 24.04 or newer).
- **Android:** Android 8 or later. A few options (the routine that turns on the hotspot) are Samsung-specific.

## Installation

### 1. The server, on the Raspberry Pi

Open a terminal on the Pi and paste:

```bash
curl -fsSL https://raw.githubusercontent.com/alexgiroux/syncmaison/main/installer-en-ligne.sh | sudo bash
```

A menu guides you through:
1. **the language**;
2. **your user name**: your folder gets this name;
3. **where to store the files**:
   - the Pi's **internal storage** (SD card or SSD);
   - a **USB stick or drive**, picked from a list and mounted automatically at startup;
   - **network storage**: an SMB share (UniFi, Synology, QNAP, Windows…), NFS, or a share that's already mounted;
4. **your Internet address** (optional, for example a free DuckDNS address) to sync away from home.

The Pi Console is installed next. Open the address shown at the end, for example `http://192.168.1.10:8780`, and choose your password.

> Rather not use `curl | sudo bash`? Download the zip of the [latest release](https://github.com/alexgiroux/syncmaison/releases/latest), unzip it and run `sudo ./installer.sh`. You can read the script before running it.

If SyncMaison is already installed, the installer **keeps your configuration** and only updates the program.

### 2. The app on each Linux PC

In a terminal, **without sudo**:

```bash
curl -fsSL https://raw.githubusercontent.com/alexgiroux/syncmaison/main/installer-pc-en-ligne.sh | bash
```

Then, in the Pi Console, go to **SyncMaison › Link a new device › Linux**. Enter the code shown into the SyncMaison app on the PC (it works for 15 minutes, one time only). Then choose a **passphrase** and use the same one on all your devices: it encrypts your Wi-Fi, Bluetooth and clipboard.

### 3. The app on Android

1. Download **[SyncMaison.apk](https://github.com/alexgiroux/syncmaison/releases/latest/download/SyncMaison.apk)** on the phone and open it. Android asks you to allow installs from this source.
2. In the Pi Console, go to **SyncMaison › Link a new device › Android phone or tablet**.
3. Scan the **QR code** with the camera, then tap “Open in the SyncMaison app” and “Link”.

Later updates go through the **Updates** button in each app.

### 4. Away from home (optional)

At home, everything works without opening anything. To sync from outside:
1. Create a free address on [duckdns.org](https://www.duckdns.org).
2. On the Pi, run `sudo ./activer-https.sh` in the `syncmaison/serveur` folder. The script gets a Let's Encrypt certificate without opening any port.
3. **Only after that**, forward TCP port **8770** on your router to the Pi.

⚠️ Never open port 8770 before HTTPS is active.

## Check the code

All the code is here, with nothing hidden:

| Folder | Contents |
|---|---|
| `syncmaison/serveur/` | Pi server (`syncmaison_serveur.py`, standard Python only) and photo sorting (`tri.py`) |
| `syncmaison/client/` | PC app (GTK 4 + libadwaita) and its installer |
| `syncmaison/android/` | Android app (Java, no Android Studio needed) |
| `piadmin/` | Pi Console (admin web page) |
| `syncmaison/tests/`, `piadmin/tests/` | Automated tests |
| `installer.sh`, `installer-en-ligne.sh` | Pi installation |

**Run the tests:**
```bash
(cd syncmaison && python3 -m unittest discover -s tests)
python3 -m unittest discover -s piadmin/tests
```

**Build the APK yourself** (on Ubuntu, no Android Studio needed):
```bash
sudo apt install aapt apksigner zipalign dalvik-exchange openjdk-21-jdk-headless
ANDROID_JAR=/path/to/android.jar ./syncmaison/android/construire.sh
```
Your APK will be signed with your own key. The one on the releases page is signed with the project key. To check a downloaded file, compare its fingerprint with `SHA256SUMS.txt`:
```bash
sha256sum -c SHA256SUMS.txt
```

**What the server never sees:** your passphrase, and your Wi-Fi passwords and clipboard in plain text. All of that is encrypted on your devices (Fernet: AES-128 + HMAC-SHA256). Device keys are stored hashed (SHA-256) on the Pi.

## Add a language

Texts are in French in the code, and each translation is a simple file:
- PC app: `syncmaison/client/syncmaison/langues/<code>.json`
- Android app: `syncmaison/android/langues/<code>.json`
- Pi Console: `piadmin/langues/<code>.json`
- installers: `langues/<code>.tsv`, `syncmaison/serveur/langues/`, `piadmin/langues/`, `syncmaison/client/langues/`

Copy the `en` file, translate the values and open a pull request. `{}` (or `%s`) marks the parts that change and must stay.

## Support the project

SyncMaison is free and will stay free. If you'd like to help me keep going, you can make a donation:

[☕ Ko-fi](https://ko-fi.com/alexgiroux) · [💙 PayPal](https://paypal.me/alexgiroux940)

Thank you! 🙏

## License

[GPL-3.0](LICENSE): you can use, study, change and share SyncMaison. A modified version you distribute must stay free, with its source code. Place data comes from [GeoNames](https://www.geonames.org) (CC BY 4.0).
