# SyncMaison

**English · [Français](README.fr.md) · [Español](README.es.md)**

### Your own cloud, at home. No subscription to pay. Your data never leaves your house.

SyncMaison replaces OneDrive, iCloud and Google Drive with a server you own: a Raspberry Pi, an old PC, your Windows computer or your Mac. Your files, photos, contacts and calendars stay **at home**, on your drive or your NAS, and sync across all your devices.

🌐 Web page: https://alexgiroux.github.io/syncmaison/

> ### 💡 You don't need a Raspberry Pi
> The SyncMaison **server** runs on **any computer that stays on**:
> - 🐧 a **Linux PC** (Ubuntu, Debian, Linux Mint…), even an old laptop;
> - 🪟 a **Windows 10 or 11** computer;
> - 🍎 a **Mac** (Apple chip or Intel);
> - 🍓 or a **Raspberry Pi 4 or 5**, small and cheap to run.
>
> You can even use the computer you already work on. Your files go on its drive, a USB drive or your NAS. [See installation](#step-1--the-server).

## Why SyncMaison?

- 💸 **No subscription.** No monthly fee for more space: your only limit is the size of your drive.
- 🏠 **Your data stays at home.** No company keeps your files. Nobody can read, analyse or sell them, or use them to train an artificial intelligence.
- 🙈 **No account, no ads, no tracking.** The SyncMaison server contacts no outside service: no telemetry, no statistics, no hidden "cloud".
- 🔓 **Open source (GPL-3.0).** Everything is here. Anyone can read and check what the software does.
- 🖥️ **All your devices.** Linux, Windows, macOS, Android, iPhone and iPad.

## Privacy and security

SyncMaison is built so that **nobody but you** can see your data, even on your own Wi-Fi:

| | |
|---|---|
| 🔐 **HTTPS everywhere, even at home** | The server creates its own certificate. Each device receives it when pairing and checks its **fingerprint** (hidden in the QR code). A rogue device pretending to be your server is rejected. |
| 🚫 **Nothing in clear text on the Internet** | Without HTTPS, the server refuses every connection that doesn't come from your home. |
| 🔑 **Safe pairing** | 8-character code, valid 15 minutes, single use. 10 wrong tries lock pairing for 10 minutes. |
| 🧱 **Anti-guessing** | Device keys are stored hashed (SHA-256). After 30 wrong keys, the address is blocked for 10 minutes. |
| 🕵️ **End-to-end encryption** | The clipboard, Wi-Fi passwords and Bluetooth are encrypted **on your devices** with your passphrase (AES-128 + HMAC-SHA256). The server never knows it. |
| 🗄️ **End-to-end encrypted vaults** | For your most sensitive papers: everything is encrypted **on your devices** before sending (AES-256-GCM, key derived from your passphrase with scrypt). The server and the NAS see neither the names, nor the content, nor the exact size of files. A **recovery code** reopens the vault if you forget the passphrase. |
| 💽 **Encrypted NAS** | In one click in the Pi Console, the whole SyncMaison folder on the NAS is encrypted (gocryptfs, AES-256, names included). If someone steals the NAS or its disks, they can't read anything. |
| 🔐 **Full encryption (optional, per user)** | One button encrypts **all** your files on your devices before they are sent, whatever the server (Pi, Linux PC, Windows, Mac) and the storage location. Only the devices you approve can read them: a new device shows a 6-digit code, and you confirm it on an already approved device (you get a notification). A **64-character recovery key (letters and digits)** lets you read everything again if you lose all your devices. Your contacts and calendars keep working everywhere: they are encrypted on the disk, but the server can read them (otherwise GNOME, iPhone and Mac couldn't show them). |
| 🛡️ **Protected administration** | The "Server" page only opens on the server computer itself. The Pi Console asks for a password and a two-factor code. |
| 🍪 **No cookies, no trackers** | Pages use no advertising cookies or outside scripts, and send strict security headers. |

💡 **Tip:** on Windows or Mac, also turn on disk encryption on your server (BitLocker on Windows, FileVault on Mac, LUKS on Linux) to protect your data if the device is stolen.

## What it does

| | |
|---|---|
| 📁 **Folders** | Desktop, Documents, Music, Pictures, Videos and Downloads, the same on all your devices. |
| 🕘 **Backup** | Every old version is kept 60 days. Deleted files stay 365 days in "Fichiers supprimés". On conflict, nothing is lost. |
| 👨‍👩‍👧 **Several users** | Each person has their own folder, contacts, calendars and clipboard, kept apart. |
| 📷 **Photos** | Phone photos go to the server on their own. It sorts them by country (or country and region) from their GPS position, offline. |
| 📋 **Shared clipboard** | Copy on one device, paste on another. The content is end-to-end encrypted. |
| 📇 **Contacts and calendars** | Built-in CardDAV/CalDAV server: no Google or Apple service needed. |
| 🧩 **Linux apps and settings** | An app installed on one Linux PC is offered on the others (with your OK). Theme, shortcuts and Wi-Fi networks follow too. |
| 👪 **Shared folders** | A folder common to several users (e.g. "Family"), created in the Pi Console. |
| 🔗 **Share links** | Send a file to someone without an account: expiry date, password and number of downloads of your choice. A vault file stays encrypted: the key is only in the link. |
| ☁️ **Files on demand** | A folder's files stay on the server; a small `.enligne` file replaces them. Open it and it downloads. "Free up space" does the reverse. |
| ⚡ **Block-level sync** | For big files, only the changed 1 MiB pieces travel. |
| ✍️ **Edit together** | Open a note or text file in the browser: members of a shared folder write in it at the same time. |
| 🌍 **Languages** | Français, English, Español. You choose in each app. |

### By device

| Feature | Linux (GNOME) | Windows | macOS | Android | iPhone / iPad |
|---|:-:|:-:|:-:|:-:|:-:|
| Synced folders | ✅ | ✅ | ✅ | ✅ | 📂 browse and download |
| Photo upload | — | — | — | ✅ automatic | ✅ when you pick them |
| Encrypted clipboard | ✅ | ✅ | ✅ | ✅ | ✅ (button) |
| Contacts and calendars | ✅ | — | ✅ (profile) | ✅ | ✅ (profile) |
| Apps, settings, Wi-Fi, Bluetooth | ✅ | — | — | Wi-Fi, Bluetooth | — |
| Vaults, links, shared folders | ✅ | ✅ | ✅ | ✅ | links, shared folders |
| Files on demand, block-level sync | ✅ | ✅ | ✅ | ✅ | — |
| Can be the **server** | ✅ (Raspberry Pi) | ✅ | ✅ (Apple silicon and Intel) | — | — |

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

**New, tested automatically but not yet on real hardware:** server and app on Windows and macOS, web app and profile for iPhone/iPad, home-made certificate, installer with storage choice, English and Spanish translations. Feedback is welcome in the [Issues](https://github.com/alexgiroux/syncmaison/issues).

**What you need:**
- **Server:** Raspberry Pi 4 or 5 (or a Debian/Ubuntu PC), Windows 10 or 11 (64-bit), or macOS 12 or later.
- **Linux PC:** GNOME, GTK 4 and libadwaita 1.5 or later (Ubuntu 24.04 or newer).
- **Android:** Android 8 or later. **iPhone and iPad:** iOS / iPadOS 16 or later, with Safari.

## Installation

There are two steps: **install the server** on one computer that stays on, then **link your devices**.

### Step 1 — The server

<details open><summary><b>🍓 On a Raspberry Pi (or a Linux PC)</b> — recommended, it stays on day and night</summary>

Open a terminal on the Pi and paste:

```bash
curl -fsSL https://raw.githubusercontent.com/alexgiroux/syncmaison/main/installer-en-ligne.sh | sudo bash
```

A menu guides you: the **language**, your **user name**, **where to keep files** (internal storage, a USB drive mounted automatically at boot, or SMB/NFS network storage such as a UniFi, Synology or QNAP NAS) and, if you want, your **Internet address**.

The Pi Console is installed next. Open the address shown at the end, for example `http://192.168.1.10:8780`, and choose your password.

> Rather not use `curl | sudo bash`? Download `installation-pi.zip` from the [latest release](https://github.com/alexgiroux/syncmaison/releases/latest), unzip it and run `sudo ./installer.sh`. If SyncMaison is already installed, the installer **keeps your configuration**.
</details>

<details><summary><b>🪟 On Windows 10 or 11</b></summary>

1. Download **[SyncMaison-Serveur-Windows.exe](https://github.com/alexgiroux/syncmaison/releases/latest/download/SyncMaison-Serveur-Windows.exe)**.
2. Double-click it. If Windows shows "Windows protected your PC", click **More info**, then **Run anyway** (the app isn't signed by Microsoft, which is normal for free software).
3. Answer the two questions: the **files folder** (Enter = `C:\Users\you\SyncMaison`, or another drive) and **start with the computer** (Enter = yes).
4. If the firewall asks for network access, tick **Private networks** and click **Allow**.
5. The **SyncMaison – Server** page opens in your browser. To open it again later, double-click the app again.

⚠️ The server only works while the computer is on: in **Settings › System › Power**, set sleep to **Never** when plugged in.
</details>

<details><summary><b>🍎 On macOS (Apple M1 to M4 chip, or Intel)</b></summary>

1. Check your Mac type:  › **About This Mac**. "Chip Apple M…" = Apple silicon; "Processor Intel" = Intel.
2. Download **[SyncMaison-Serveur-macOS-AppleSilicon.zip](https://github.com/alexgiroux/syncmaison/releases/latest/download/SyncMaison-Serveur-macOS-AppleSilicon.zip)** or **[SyncMaison-Serveur-macOS-Intel.zip](https://github.com/alexgiroux/syncmaison/releases/latest/download/SyncMaison-Serveur-macOS-Intel.zip)** and open the zip.
3. **Right-click** (or Control-click) `SyncMaison-Serveur` › **Open** › **Open**. If macOS refuses: **System Settings › Privacy & Security** › **Open Anyway**.
4. Terminal asks two questions (files folder and automatic start), then the **SyncMaison – Server** page opens.
5. If macOS asks to accept incoming connections, click **Allow**.

⚠️ For an always-available server: **System Settings › Energy** › prevent automatic sleeping when the display is off.
</details>

### Step 2 — Link your devices

On the server, open the **Pi Console** (SyncMaison page › Link a new device) or the **SyncMaison – Server** page (Windows/Mac). Name the device and click **Create a code**: a code and a **QR code** appear. They work for 15 minutes, once.

> 🔎 **At home, the app finds the server by itself** (on the same Wi-Fi): you only enter the code.

<details><summary><b>🐧 Linux PC (Ubuntu, GNOME)</b></summary>

In a terminal, **without sudo**:

```bash
curl -fsSL https://raw.githubusercontent.com/alexgiroux/syncmaison/main/installer-pc-en-ligne.sh | bash
```

Open the SyncMaison app, paste the **link** (under the QR code) or enter the **code**, then choose a **passphrase**. Use the same one on all your devices: it encrypts your Wi-Fi, Bluetooth and clipboard.
</details>

<details><summary><b>🪟 Windows PC</b></summary>

1. Download **[SyncMaison-Windows.exe](https://github.com/alexgiroux/syncmaison/releases/latest/download/SyncMaison-Windows.exe)** and open it (same warning as above: **More info › Run anyway**).
2. Paste the **link** under the QR code (or enter the code and the server address), add your **passphrase**, then click **Link**.
3. That's it: your Desktop, Documents, Pictures… folders sync, even with the window closed, and SyncMaison starts with Windows.
</details>

<details><summary><b>🍎 Mac</b></summary>

1. Download **[SyncMaison-macOS-AppleSilicon.zip](https://github.com/alexgiroux/syncmaison/releases/latest/download/SyncMaison-macOS-AppleSilicon.zip)** or **[SyncMaison-macOS-Intel.zip](https://github.com/alexgiroux/syncmaison/releases/latest/download/SyncMaison-macOS-Intel.zip)**, open the zip and drag **SyncMaison** to **Applications**.
2. **Right-click › Open** the first time (or **System Settings › Privacy & Security › Open Anyway**).
3. Paste the **link** under the QR code, add your **passphrase** and click **Link**.
4. For **contacts and calendars**: open `https://<server-address>:8770/app` in Safari, link it with another code, then **Settings › Install the profile**.
</details>

<details><summary><b>🤖 Android</b></summary>

1. Download **[SyncMaison.apk](https://github.com/alexgiroux/syncmaison/releases/latest/download/SyncMaison.apk)** on the phone and open it. Android asks you to allow installs from this source.
2. Scan the **QR code** with the camera, then tap **Open in the SyncMaison app** and **Link**.
</details>

<details><summary><b>📱 iPhone and iPad</b></summary>

Apple doesn't allow installing an app outside the App Store without a paid developer account. So SyncMaison uses a **web app** (like a real app on the Home Screen) and an Apple **profile** for contacts and calendars.

1. Scan the **QR code** with the Camera and tap **Open in the SyncMaison app**.
2. Safari may show "This Connection Is Not Private": it's your server's home-made certificate, not yet known by the iPhone. Tap **Show Details › visit this website**.
3. The web app links itself. Go to the **Settings** tab › **Install the profile**, tap **Allow**.
4. Open **Settings › Profile Downloaded › Install**.
5. If your server has no domain: **Settings › General › About › Certificate Trust Settings** and turn on **SyncMaison**.

The **SyncMaison** icon appears on your Home Screen. Your contacts and calendars are in the Contacts and Calendar apps. In the app: **Files** to browse and download, **Photos** to upload, **Clipboard** to exchange encrypted text.

ℹ️ iOS doesn't let a web app work in the background: photos are sent when you open the app and pick them.
</details>

### Step 3 — Away from home (optional)

At home, everything works without opening anything. To sync outside, two choices:

- **Simplest and most private: a VPN** such as [WireGuard](https://www.wireguard.com) or [Tailscale](https://tailscale.com). Your devices behave as if they were at home, with no port to open.
- **With an Internet address (Raspberry Pi)**: create a free address at [duckdns.org](https://www.duckdns.org), run `sudo ./activer-https.sh` in `syncmaison/serveur` to get a Let's Encrypt certificate, and **only then** forward TCP port **8770** on your router to the server.

⚠️ Never open port 8770 before HTTPS is active.

## Full encryption of your files

**Turn on:** in the app (Linux, Windows, Mac or Android) › *Full encryption* › **Turn on**. Your files on the server are copied again, encrypted, then the app shows your **recovery key** (64 letters and digits): write it on paper. Each user chooses for themselves.

**Your other devices:** they show "waiting for approval" with a 6-digit code, and their folders pause (nothing is deleted). On an already approved device, a notification arrives: check that the code is the same, then **Approve**. You can also use your recovery key.

**When everything is checked:** *Full encryption* › **Erase the old** removes the unencrypted copies from the server (files, old versions, deleted files). Nothing is erased while even one file is missing its encrypted copy.

**What changes:** photo sorting is done on the phone before sending (accept the "photo location" permission). Browser editing and the iPhone app can't open encrypted files (shared folders stay available). If a device is stolen, remove it in the Console: it can no longer talk to the server at all. (The encryption key itself does not change.)

## Vaults and NAS encryption

**Vault:** in the app (Linux, Windows, Mac or Android) › *Encrypted vaults* › **Create a vault**. Choose a long passphrase you don't use anywhere else, then **write the recovery code on paper**: without the passphrase OR that code, nobody (not even you) can reopen the vault. On your other devices: *Encrypted vaults* › **Open**. The folder appears in `Coffres/<name>`.

**Encrypted NAS (Raspberry Pi):** Pi Console › SyncMaison › *NAS encryption* › **Encrypt the NAS** (or `sudo /opt/syncmaison/chiffrer-nas.sh`). Files are copied into an encrypted folder, then checked one by one; nothing is erased. At the end:

1. **Write down the master key** shown by the Console, then click "Noted". If the Pi's card dies, it's the only way to read your files again.
2. When everything works, delete the old `….avant-chiffrement` folder and empty the NAS trash and snapshots, so nothing remains unencrypted.

## Updates

- **Raspberry Pi:** put `syncmaison.zip` and `piadmin.zip` in *Documents › Mises à jour Pi*, then **Pi Console › Updates** (update the Console first). With full encryption turned on, use *Shared folders › Mises à jour Pi* instead (created automatically): the Pi can no longer read your Documents.
- **Linux and Android apps:** **Updates** button in each app.
- **Windows and Mac:** download the new version and replace the old one. Your settings are kept.

## Check the code

All the code is here, nothing hidden:

| Folder | Contents |
|---|---|
| `syncmaison/serveur/` | Server (`syncmaison_serveur.py`, standard Python), photo sorting (`tri.py`), Server page and iPhone web app (`web/`) |
| `syncmaison/client/` | PC app: GNOME window (`fenetre.py`) and Windows/macOS window (`fenetre_simple.py`) |
| `syncmaison/android/` | Android app (Java, without Android Studio) |
| `piadmin/` | Pi Console (admin web page) |
| `syncmaison/tests/`, `piadmin/tests/` | Automatic tests |
| `.github/workflows/versions.yml` | Builds the Windows and macOS apps, done by GitHub from this code |

**Run the tests:**
```bash
(cd syncmaison && python3 -m unittest discover -s tests)
python3 -m unittest discover -s piadmin/tests
```

**Build the APK yourself** (on Ubuntu, without Android Studio):
```bash
sudo apt install aapt apksigner zipalign dalvik-exchange openjdk-21-jdk-headless
ANDROID_JAR=/path/to/android.jar ./syncmaison/android/construire.sh
```
The Windows and Mac apps are built by GitHub Actions straight from this code (the build log is public, **Actions** tab). To check a downloaded file, compare its fingerprint with `SHA256SUMS.txt`:
```bash
sha256sum -c SHA256SUMS.txt
```

**What the server never sees:** your passphrase, your Wi-Fi passwords and your clipboard in clear text. All of that is encrypted on your devices (Fernet: AES-128 + HMAC-SHA256). Device keys are stored hashed (SHA-256).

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
