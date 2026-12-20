# SyncMaison

**[English](README.md) · Français · [Español](README.es.md)**

**SyncMaison synchronise tes PC Linux et tes appareils Android avec un Raspberry Pi, chez toi.** Tu n'as besoin ni de nuage ni de compte. Le Pi range tout sur son stockage interne, sur un disque USB ou sur ton NAS.

C'est l'équivalent maison de OneDrive et de la Sauvegarde Windows, pour Linux. Tout est codé de zéro en Python (serveur et app PC) et en Java (app Android), sans bibliothèque externe lourde. Le code est ouvert : tu peux tout lire et tout vérifier.

🌐 Page web : https://alexgiroux.github.io/syncmaison/

## Ce que ça fait

| | |
|---|---|
| 📁 **Dossiers** | Bureau, Documents, Musique, Images, Vidéos et Téléchargements, pareils sur tous tes appareils. |
| 🕘 **Sauvegarde** | Chaque ancienne version est gardée 60 jours. Les fichiers supprimés restent 365 jours dans « Fichiers supprimés ». En cas de conflit, rien n'est perdu. |
| 👨‍👩‍👧 **Plusieurs utilisateurs** | Chaque personne a son dossier, ses contacts, ses calendriers et son presse-papier, bien séparés. |
| 📱 **Android** | Synchronise les dossiers et les photos de l'appareil photo, les contacts et les calendriers. Partage aussi le Wi-Fi, le Bluetooth et le presse-papier avec les PC. |
| 🧩 **Applications Linux** | Une app installée sur un PC (apt, Snap, Flatpak, .deb) est proposée sur les autres. Rien ne s'installe sans ton accord. |
| 🎨 **Réglages GNOME, Wi-Fi, Bluetooth** | Le thème, le fond d'écran, les raccourcis et les réseaux Wi-Fi passent d'un PC à l'autre. Les mots de passe Wi-Fi sont chiffrés. |
| 📋 **Presse-papier partagé** | Tu copies sur un appareil et tu colles sur un autre. Le contenu est chiffré de bout en bout. |
| 📇 **Contacts et calendriers** | Un serveur CardDAV/CalDAV est intégré, donc pas besoin de Radicale ni de DAVx5. |
| 🗺️ **Tri des photos** | Le Pi range les photos par pays (ou par pays et région) grâce à leur position GPS, sans Internet. Les vidéos vont dans Vidéos. |
| 🖥️ **Console Pi** | Une page web pour tout gérer : appareils, utilisateurs, mises à jour, Docker, services, fichiers, mémoire. |
| 🔒 **Sécurité** | HTTPS hors de la maison et appareils reliés par un code à usage unique (QR code). Les secrets sont chiffrés sur tes appareils avec ta phrase secrète, que le serveur ne voit jamais. |
| 🌍 **Langues** | Français, English, Español. Le choix se fait dans chaque app. |

## Appareils testés

SyncMaison tourne tous les jours sur ce matériel :

| Rôle | Appareil | Système |
|---|---|---|
| Serveur | Raspberry Pi 5 | Linux (Debian), Python 3.11 ou plus |
| Stockage | UniFi UNAS Pro (Ubiquiti), partage SMB | — |
| PC de bureau | Carte mère Gigabyte X870 AORUS ELITE WIFI7 | Ubuntu, bureau GNOME |
| PC portable | Samsung Galaxy Book (960QHA) | Ubuntu, bureau GNOME |
| Téléphone | Samsung Galaxy S26 Ultra | Android (One UI) |
| Tablette | Samsung Galaxy Tab (SM-X920) | Android (One UI) |

**Confirmé sur ce matériel :** synchro des dossiers (PC et Android), sauvegarde et versions, plusieurs utilisateurs, jumelage par code et QR, contacts et calendriers (téléphone et GNOME), presse-papier partagé, partage Internet du téléphone, Console Pi, HTTPS hors de la maison.

**Pas encore essayé sur du vrai matériel :** l'installeur avec le choix interne/USB/réseau, les traductions anglaise et espagnole, la copie des contacts existants d'un téléphone, le réglage du tri des photos dans l'app.

**Ce qu'il faut :**
- **Serveur :** un Raspberry Pi 4 ou 5 (ou un autre PC Debian/Ubuntu) avec Python 3.11 ou plus.
- **PC :** Linux avec GNOME, GTK 4 et libadwaita 1.5 ou plus (Ubuntu 24.04 ou plus récent).
- **Android :** Android 8 ou plus. Certaines options (routine qui allume le point d'accès) sont propres à Samsung.

## Installation

### 1. Le serveur, sur le Raspberry Pi

Ouvre un terminal sur le Pi et colle :

```bash
curl -fsSL https://raw.githubusercontent.com/alexgiroux/syncmaison/main/installer-en-ligne.sh | sudo bash
```

Un menu te guide :
1. **la langue** ;
2. **ton nom d'utilisateur** : ton dossier portera ce nom ;
3. **où ranger les fichiers** :
   - le **stockage interne** du Pi (carte SD ou SSD) ;
   - une **clé ou un disque USB**, choisi dans une liste et monté tout seul au démarrage ;
   - un **stockage réseau** : partage SMB (UniFi, Synology, QNAP, Windows…), NFS, ou un partage déjà monté ;
4. **ton adresse Internet** (facultatif, par exemple une adresse DuckDNS gratuite) pour synchroniser hors de la maison.

La Console Pi s'installe ensuite. Ouvre l'adresse affichée à la fin, par exemple `http://192.168.1.10:8780`, et choisis ton mot de passe.

> Tu préfères sans `curl | sudo bash` ? Télécharge le zip de la [dernière version](https://github.com/alexgiroux/syncmaison/releases/latest), décompresse-le et lance `sudo ./installer.sh`. Tu peux lire le script avant de le lancer.

Si SyncMaison est déjà installé, l'installeur **garde ta configuration** et ne met à jour que le programme.

### 2. L'app sur chaque PC Linux

Dans un terminal, **sans sudo** :

```bash
curl -fsSL https://raw.githubusercontent.com/alexgiroux/syncmaison/main/installer-pc-en-ligne.sh | bash
```

Puis, dans la Console Pi : **SyncMaison › Relier un nouvel appareil › Linux**. Entre le code affiché dans l'app SyncMaison du PC (il marche 15 minutes, une seule fois). Choisis ensuite une **phrase secrète** et mets la même sur tous tes appareils : elle chiffre tes Wi-Fi, ton Bluetooth et ton presse-papier.

### 3. L'app sur Android

1. Télécharge **[SyncMaison.apk](https://github.com/alexgiroux/syncmaison/releases/latest/download/SyncMaison.apk)** sur le téléphone et ouvre-le. Android demande d'autoriser l'installation depuis cette source.
2. Dans la Console Pi : **SyncMaison › Relier un nouvel appareil › Téléphone ou tablette Android**.
3. Scanne le **code QR** avec l'appareil photo, puis touche « Ouvrir dans l'app SyncMaison » et « Relier ».

Les mises à jour suivantes passent par le bouton **Mises à jour** de chaque app.

### 4. Hors de la maison (facultatif)

À la maison, tout marche sans rien ouvrir. Pour synchroniser à l'extérieur :
1. Crée une adresse gratuite sur [duckdns.org](https://www.duckdns.org).
2. Sur le Pi, lance `sudo ./activer-https.sh` dans le dossier `syncmaison/serveur`. Le script obtient un certificat Let's Encrypt sans ouvrir de port.
3. **Seulement ensuite**, redirige le port TCP **8770** de ton routeur vers le Pi.

⚠️ N'ouvre jamais le port 8770 tant que le HTTPS n'est pas actif.

## Vérifier le code

Tout le code est ici, sans partie cachée :

| Dossier | Contenu |
|---|---|
| `syncmaison/serveur/` | Serveur du Pi (`syncmaison_serveur.py`, Python standard seulement) et tri des photos (`tri.py`) |
| `syncmaison/client/` | App PC (GTK 4 + libadwaita) et son installeur |
| `syncmaison/android/` | App Android (Java, sans Android Studio) |
| `piadmin/` | Console Pi (page web d'administration) |
| `syncmaison/tests/`, `piadmin/tests/` | Tests automatiques |
| `installer.sh`, `installer-en-ligne.sh` | Installation du Pi |

**Lancer les tests :**
```bash
(cd syncmaison && python3 -m unittest discover -s tests)
python3 -m unittest discover -s piadmin/tests
```

**Construire l'APK toi-même** (sur Ubuntu, sans Android Studio) :
```bash
sudo apt install aapt apksigner zipalign dalvik-exchange openjdk-21-jdk-headless
ANDROID_JAR=/chemin/vers/android.jar ./syncmaison/android/construire.sh
```
Ton APK sera signé avec ta propre clé. Celui de la page des versions est signé avec la clé du projet. Pour vérifier un fichier téléchargé, compare son empreinte avec `SHA256SUMS.txt` :
```bash
sha256sum -c SHA256SUMS.txt
```

**Ce que le serveur ne voit jamais :** ta phrase secrète, tes mots de passe Wi-Fi et ton presse-papier en clair. Tout ça est chiffré sur tes appareils (Fernet : AES-128 + HMAC-SHA256). Les clés des appareils sont gardées hachées (SHA-256) sur le Pi.

## Ajouter une langue

Les textes sont en français dans le code, et chaque traduction est un simple fichier :
- app PC : `syncmaison/client/syncmaison/langues/<code>.json`
- app Android : `syncmaison/android/langues/<code>.json`
- Console Pi : `piadmin/langues/<code>.json`
- installeurs : `langues/<code>.tsv`, `syncmaison/serveur/langues/`, `piadmin/langues/`, `syncmaison/client/langues/`

Copie le fichier `en`, traduis les valeurs et propose une *pull request*. Les `{}` (ou `%s`) marquent les parties qui changent et doivent rester.

## Soutenir le projet

SyncMaison est gratuit et le restera. Si tu veux m'aider à continuer, tu peux faire un don :

[☕ Ko-fi](https://ko-fi.com/alexgiroux) · [💙 PayPal](https://paypal.me/alexgiroux940)

Merci ! 🙏

## Licence

[GPL-3.0](LICENSE) : tu peux utiliser, étudier, modifier et partager SyncMaison. Une version modifiée que tu distribues doit rester libre, avec son code. Les données de lieux viennent de [GeoNames](https://www.geonames.org) (CC BY 4.0).
