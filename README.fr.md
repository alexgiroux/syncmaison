# SyncMaison

**[English](README.md) · Français · [Español](README.es.md)**

### Ton propre nuage, chez toi. Aucun abonnement à payer. Tes données ne quittent jamais ta maison.

SyncMaison remplace OneDrive, iCloud et Google Drive par un serveur qui t'appartient : un Raspberry Pi, un vieux PC, ton ordinateur Windows ou ton Mac. Tes fichiers, tes photos, tes contacts et tes calendriers restent **chez toi**, sur ton disque ou ton NAS, et se synchronisent entre tous tes appareils.

🌐 Page web : https://alexgiroux.github.io/syncmaison/

> ### 💡 Pas besoin d'un Raspberry Pi
> Le **serveur** SyncMaison marche sur **n'importe quel ordinateur qui reste allumé** :
> - 🐧 un **PC Linux** (Ubuntu, Debian, Linux Mint…), même un vieux portable ;
> - 🪟 un ordinateur **Windows 10 ou 11** ;
> - 🍎 un **Mac** (puce Apple ou Intel) ;
> - 🍓 ou un **Raspberry Pi 4 ou 5**, petit et économique.
>
> Tu peux même utiliser l'ordinateur sur lequel tu travailles déjà. Tes fichiers vont sur son disque, sur un disque USB ou sur ton NAS. [Voir l'installation](#étape-1--le-serveur).

## Pourquoi SyncMaison ?

- 💸 **Aucun abonnement.** Pas de frais par mois pour plus d'espace : ta seule limite est la taille de ton disque.
- 🏠 **Tes données restent à la maison.** Aucune entreprise ne garde tes fichiers. Personne ne peut les lire, les analyser, les vendre ou s'en servir pour entraîner une intelligence artificielle.
- 🙈 **Aucun compte, aucune pub, aucun pistage.** Le serveur SyncMaison ne contacte aucun service extérieur : pas de télémétrie, pas de statistiques, pas de « nuage » caché.
- 🔓 **Code ouvert (GPL-3.0).** Tout est ici. N'importe qui peut lire et vérifier ce que fait le logiciel.
- 🖥️ **Tous tes appareils.** Linux, Windows, macOS, Android, iPhone et iPad.

## Vie privée et sécurité

SyncMaison est conçu pour qu'**aucune autre personne** que toi ne puisse voir tes données, même sur ton propre Wi-Fi :

| | |
|---|---|
| 🔐 **HTTPS partout, même à la maison** | Le serveur crée son propre certificat. Chaque appareil le reçoit au jumelage et vérifie son **empreinte** (cachée dans le code QR). Un appareil pirate qui se ferait passer pour ton serveur est refusé. |
| 🚫 **Rien en clair sur Internet** | Sans HTTPS, le serveur refuse toute connexion qui ne vient pas de ta maison. |
| 🔑 **Jumelage sûr** | Code de 8 caractères, valide 15 minutes, une seule fois. 10 mauvais essais bloquent le jumelage 10 minutes. |
| 🧱 **Anti-devinette** | Les clés des appareils sont gardées hachées (SHA-256). Après 30 mauvaises clés, l'adresse est bloquée 10 minutes. |
| 🕵️ **Chiffrement de bout en bout** | Le presse-papier, les mots de passe Wi-Fi et le Bluetooth sont chiffrés **sur tes appareils** avec ta phrase secrète (AES-128 + HMAC-SHA256). Le serveur ne la connaît jamais. |
| 🗄️ **Coffres chiffrés de bout en bout** | Pour tes papiers les plus sensibles : tout est chiffré **sur tes appareils** avant l'envoi (AES-256-GCM, clé tirée de ta phrase par scrypt). Le serveur et le NAS ne voient ni les noms, ni le contenu, ni la taille exacte des fichiers. Un **code de secours** permet de rouvrir le coffre si tu oublies la phrase. |
| 💽 **NAS chiffré** | En un clic dans la Console Pi, tout le dossier de SyncMaison sur le NAS est chiffré (gocryptfs, AES-256, noms compris). Si quelqu'un vole le NAS ou ses disques, il ne peut rien lire. |
| 🔐 **Chiffrement complet (au choix, par utilisateur)** | Un bouton chiffre **tous** tes fichiers sur tes appareils avant l'envoi, quel que soit le serveur (Pi, PC Linux, Windows, Mac) et l'emplacement de stockage. Seuls les appareils que tu approuves peuvent les lire : un nouvel appareil affiche un code à 6 chiffres, et tu le confirmes sur un appareil déjà approuvé (tu reçois une notification). Une **clé de secours de 64 lettres et chiffres** te permet de tout relire si tu perds tous tes appareils. Tes contacts et calendriers continuent de marcher partout : ils sont chiffrés sur le disque, mais le serveur peut les lire (sinon GNOME, l'iPhone et le Mac ne pourraient plus les afficher). |
| 🛡️ **Administration protégée** | La page « Serveur » ne s'ouvre que sur l'ordinateur du serveur lui-même. La Console Pi demande un mot de passe et un code à deux facteurs. |
| 🍪 **Aucun témoin, aucun traceur** | Les pages n'utilisent ni cookies publicitaires ni scripts externes, et envoient des en-têtes de sécurité stricts. |

💡 **Conseil :** sur Windows ou Mac, active aussi le chiffrement du disque de ton serveur (BitLocker sur Windows, FileVault sur Mac, LUKS sur Linux) pour protéger tes données si l'appareil est volé.

## Ce que ça fait

| | |
|---|---|
| 📁 **Dossiers** | Bureau, Documents, Musique, Images, Vidéos et Téléchargements, pareils sur tous tes appareils. |
| 🕘 **Sauvegarde** | Chaque ancienne version est gardée 60 jours. Les fichiers supprimés restent 365 jours dans « Fichiers supprimés ». En cas de conflit, rien n'est perdu. |
| 👨‍👩‍👧 **Plusieurs utilisateurs** | Chaque personne a son dossier, ses contacts, ses calendriers et son presse-papier, bien séparés. |
| 📷 **Photos** | Les photos du téléphone vont toutes seules sur le serveur. Il les range par pays (ou par pays et région) grâce au GPS, sans Internet. |
| 📋 **Presse-papier partagé** | Tu copies sur un appareil et tu colles sur un autre. Le contenu est chiffré de bout en bout. |
| 📇 **Contacts et calendriers** | Serveur CardDAV/CalDAV intégré : aucun service de Google ou d'Apple nécessaire. |
| 🧩 **Applications et réglages Linux** | Une app installée sur un PC Linux est proposée sur les autres (avec ton accord). Le thème, les raccourcis et les réseaux Wi-Fi suivent aussi. |
| 👪 **Dossiers partagés** | Un dossier commun à plusieurs utilisateurs (ex. « Famille »), créé dans la Console Pi. |
| 🔗 **Liens de partage** | Envoie un fichier à quelqu'un sans compte : date d'expiration, mot de passe et nombre de téléchargements au choix. Un fichier de coffre reste chiffré : la clé n'est que dans le lien. |
| ☁️ **Fichiers à la demande** | Les fichiers d'un dossier restent sur le serveur ; un petit fichier `.enligne` les remplace. Tu l'ouvres, il se télécharge. « Libérer de l'espace » fait l'inverse. |
| ⚡ **Synchro par morceaux** | Pour les gros fichiers, seuls les morceaux de 1 Mio qui ont changé voyagent. |
| ✍️ **Modifier à plusieurs** | Ouvre une note ou un fichier texte dans le navigateur : les membres d'un dossier partagé l'écrivent en même temps. |
| 🌍 **Langues** | Français, English, Español. Le choix se fait dans chaque app. |

### Selon l'appareil

| Fonction | Linux (GNOME) | Windows | macOS | Android | iPhone / iPad |
|---|:-:|:-:|:-:|:-:|:-:|
| Dossiers synchronisés | ✅ | ✅ | ✅ | ✅ | 📂 voir et télécharger |
| Envoi des photos | — | — | — | ✅ automatique | ✅ quand tu les choisis |
| Presse-papier chiffré | ✅ | ✅ | ✅ | ✅ | ✅ (bouton) |
| Contacts et calendriers | ✅ | — | ✅ (profil) | ✅ | ✅ (profil) |
| Apps, réglages, Wi-Fi, Bluetooth | ✅ | — | — | Wi-Fi, Bluetooth | — |
| Coffres, liens, dossiers partagés | ✅ | ✅ | ✅ | ✅ | liens, dossiers partagés |
| Fichiers à la demande, synchro par morceaux | ✅ | ✅ | ✅ | ✅ | — |
| **Serveur** possible | ✅ (Raspberry Pi) | ✅ | ✅ (puces Apple et Intel) | — | — |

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

**Nouveau, testé automatiquement mais pas encore sur du vrai matériel :** serveur et app sur Windows et macOS, app web et profil pour iPhone/iPad, certificat maison, installeur avec choix du stockage, traductions anglaise et espagnole. Tes retours sont les bienvenus dans les [Issues](https://github.com/alexgiroux/syncmaison/issues).

**Ce qu'il faut :**
- **Serveur :** Raspberry Pi 4 ou 5 (ou PC Debian/Ubuntu), Windows 10 ou 11 (64 bits), ou macOS 12 ou plus récent.
- **PC Linux :** GNOME, GTK 4 et libadwaita 1.5 ou plus (Ubuntu 24.04 ou plus récent).
- **Android :** Android 8 ou plus. **iPhone et iPad :** iOS / iPadOS 16 ou plus, avec Safari.

## Installation

Il y a deux étapes : **installer le serveur** sur un seul ordinateur qui reste allumé, puis **relier tes appareils**.

### Étape 1 — Le serveur

<details open><summary><b>🍓 Sur un Raspberry Pi (ou un PC Linux)</b> — recommandé, il reste allumé jour et nuit</summary>

Ouvre un terminal sur le Pi et colle :

```bash
curl -fsSL https://raw.githubusercontent.com/alexgiroux/syncmaison/main/installer-en-ligne.sh | sudo bash
```

Un menu te guide : la **langue**, ton **nom d'utilisateur**, **où ranger les fichiers** (stockage interne, disque USB monté tout seul au démarrage, ou stockage réseau SMB/NFS comme un NAS UniFi, Synology ou QNAP) et, si tu veux, ton **adresse Internet**.

La Console Pi s'installe ensuite. Ouvre l'adresse affichée à la fin, par exemple `http://192.168.1.10:8780`, et choisis ton mot de passe.

> Tu préfères sans `curl | sudo bash` ? Télécharge `installation-pi.zip` de la [dernière version](https://github.com/alexgiroux/syncmaison/releases/latest), décompresse-le et lance `sudo ./installer.sh`. Si SyncMaison est déjà installé, l'installeur **garde ta configuration**.
</details>

<details><summary><b>🪟 Sur Windows 10 ou 11</b></summary>

1. Télécharge **[SyncMaison-Serveur-Windows.exe](https://github.com/alexgiroux/syncmaison/releases/latest/download/SyncMaison-Serveur-Windows.exe)**.
2. Double-clique dessus. Si Windows affiche « Windows a protégé votre ordinateur », clique **Informations complémentaires**, puis **Exécuter quand même** (l'appli n'est pas signée par Microsoft, c'est normal pour un logiciel libre).
3. Réponds aux deux questions : le **dossier des fichiers** (Entrée = `C:\Users\toi\SyncMaison`, ou un autre disque) et **démarrer avec l'ordinateur** (Entrée = oui).
4. Si le pare-feu demande l'accès au réseau, coche **Réseaux privés** et clique **Autoriser**.
5. La page **SyncMaison – Serveur** s'ouvre dans ton navigateur. Pour la rouvrir plus tard, double-clique encore sur l'appli.

⚠️ Le serveur ne marche que si l'ordinateur est allumé : dans **Paramètres › Système › Alimentation**, mets la mise en veille sur **Jamais** quand il est branché.
</details>

<details><summary><b>🍎 Sur macOS (puce Apple M1 à M4, ou Intel)</b></summary>

1. Vérifie ton type de Mac :  › **À propos de ce Mac**. « Puce Apple M… » = Apple Silicon ; « Processeur Intel » = Intel.
2. Télécharge **[SyncMaison-Serveur-macOS-AppleSilicon.zip](https://github.com/alexgiroux/syncmaison/releases/latest/download/SyncMaison-Serveur-macOS-AppleSilicon.zip)** ou **[SyncMaison-Serveur-macOS-Intel.zip](https://github.com/alexgiroux/syncmaison/releases/latest/download/SyncMaison-Serveur-macOS-Intel.zip)** et ouvre le zip.
3. Fais un **clic droit** (ou Contrôle-clic) sur `SyncMaison-Serveur` › **Ouvrir** › **Ouvrir**. Si macOS refuse : **Réglages Système › Confidentialité et sécurité** › **Ouvrir quand même**.
4. Le Terminal pose deux questions (dossier des fichiers et démarrage automatique), puis la page **SyncMaison – Serveur** s'ouvre.
5. Si macOS demande d'accepter les connexions entrantes, clique **Autoriser**.

⚠️ Pour un serveur toujours disponible : **Réglages Système › Énergie** › empêcher la suspension automatique quand l'écran est éteint.
</details>

### Étape 2 — Relier tes appareils

Sur le serveur, ouvre la **Console Pi** (page SyncMaison › Relier un nouvel appareil) ou la page **SyncMaison – Serveur** (Windows/Mac). Donne un nom à l'appareil et clique **Créer un code** : un code et un **code QR** apparaissent. Ils marchent 15 minutes, une seule fois.

> 🔎 **À la maison, l'app trouve le serveur toute seule** (sur le même Wi-Fi) : tu n'as qu'à entrer le code.

<details><summary><b>🐧 PC Linux (Ubuntu, GNOME)</b></summary>

Dans un terminal, **sans sudo** :

```bash
curl -fsSL https://raw.githubusercontent.com/alexgiroux/syncmaison/main/installer-pc-en-ligne.sh | bash
```

Ouvre l'app SyncMaison, colle le **lien** (sous le code QR) ou entre le **code**, puis choisis une **phrase secrète**. Mets la même sur tous tes appareils : elle chiffre tes Wi-Fi, ton Bluetooth et ton presse-papier.
</details>

<details><summary><b>🪟 PC Windows</b></summary>

1. Télécharge **[SyncMaison-Windows.exe](https://github.com/alexgiroux/syncmaison/releases/latest/download/SyncMaison-Windows.exe)** et ouvre-le (même avertissement que plus haut : **Informations complémentaires › Exécuter quand même**).
2. Colle le **lien** sous le code QR (ou entre le code et l'adresse du serveur), ajoute ta **phrase secrète**, puis clique **Relier**.
3. C'est tout : tes dossiers Bureau, Documents, Images… se synchronisent, même fenêtre fermée, et SyncMaison démarre avec Windows.
</details>

<details><summary><b>🍎 Mac</b></summary>

1. Télécharge **[SyncMaison-macOS-AppleSilicon.zip](https://github.com/alexgiroux/syncmaison/releases/latest/download/SyncMaison-macOS-AppleSilicon.zip)** ou **[SyncMaison-macOS-Intel.zip](https://github.com/alexgiroux/syncmaison/releases/latest/download/SyncMaison-macOS-Intel.zip)**, ouvre le zip et glisse **SyncMaison** dans **Applications**.
2. **Clic droit › Ouvrir** la première fois (ou **Réglages Système › Confidentialité et sécurité › Ouvrir quand même**).
3. Colle le **lien** sous le code QR, ajoute ta **phrase secrète** et clique **Relier**.
4. Pour les **contacts et calendriers** : ouvre `https://<adresse-du-serveur>:8770/app` dans Safari, relie-la avec un autre code, puis **Réglages › Installer le profil**.
</details>

<details><summary><b>🤖 Android</b></summary>

1. Télécharge **[SyncMaison.apk](https://github.com/alexgiroux/syncmaison/releases/latest/download/SyncMaison.apk)** sur le téléphone et ouvre-le. Android demande d'autoriser l'installation depuis cette source.
2. Scanne le **code QR** avec l'appareil photo, puis touche **Ouvrir dans l'app SyncMaison** et **Relier**.
</details>

<details><summary><b>📱 iPhone et iPad</b></summary>

Apple ne permet pas d'installer une app hors de l'App Store sans compte développeur payant. SyncMaison utilise donc une **app web** (comme une vraie app sur l'écran d'accueil) et un **profil** Apple pour les contacts et calendriers.

1. Scanne le **code QR** avec l'appareil photo et touche **Ouvrir dans l'app SyncMaison**.
2. Safari peut afficher « Cette connexion n'est pas privée » : c'est le certificat maison de ton serveur, pas encore connu de l'iPhone. Touche **Afficher les détails › consulter ce site web**.
3. L'app web se relie toute seule. Va dans l'onglet **Réglages › Installer le profil**, touche **Autoriser**.
4. Ouvre **Réglages › Profil téléchargé › Installer**.
5. Si ton serveur n'a pas de domaine : **Réglages › Général › Informations › Réglages des certificats** et active **SyncMaison**.

L'icône **SyncMaison** apparaît sur l'écran d'accueil. Tes contacts et calendriers sont dans les apps Contacts et Calendrier. Dans l'app : **Fichiers** pour voir et télécharger, **Photos** pour envoyer, **Presse-papier** pour échanger du texte chiffré.

ℹ️ iOS ne laisse pas une app web travailler en arrière-plan : les photos partent quand tu ouvres l'app et que tu les choisis.
</details>

### Étape 3 — Hors de la maison (facultatif)

À la maison, tout marche sans rien ouvrir. Pour synchroniser à l'extérieur, deux choix :

- **Le plus simple et le plus privé : un VPN** comme [WireGuard](https://www.wireguard.com) ou [Tailscale](https://tailscale.com). Tes appareils se comportent comme s'ils étaient à la maison, sans ouvrir de port.
- **Avec une adresse Internet (Raspberry Pi)** : crée une adresse gratuite sur [duckdns.org](https://www.duckdns.org), lance `sudo ./activer-https.sh` dans `syncmaison/serveur` pour obtenir un certificat Let's Encrypt, et **seulement ensuite** redirige le port TCP **8770** de ton routeur vers le serveur.

⚠️ N'ouvre jamais le port 8770 tant que le HTTPS n'est pas actif.

## Chiffrement complet de tes fichiers

**Activer :** dans l'app (Linux, Windows, Mac ou Android) › *Chiffrement complet* › **Activer**. Tes fichiers du serveur sont recopiés chiffrés, puis l'app affiche ta **clé de secours** (64 lettres et chiffres) : écris-la sur papier. Chaque utilisateur choisit pour lui-même.

**Tes autres appareils :** ils affichent « en attente d'approbation » avec un code à 6 chiffres, et leurs dossiers se mettent en pause (rien n'est supprimé). Sur un appareil déjà approuvé, une notification arrive : vérifie que le code est le même, puis **Approuver**. Tu peux aussi utiliser ta clé de secours.

**Quand tout est vérifié :** *Chiffrement complet* › **Effacer l'ancien** retire du serveur les copies non chiffrées (fichiers, anciennes versions, fichiers supprimés). Rien n'est effacé tant qu'un seul fichier n'a pas sa copie chiffrée.

**Ce qui change :** le tri des photos se fait sur le téléphone avant l'envoi (il faut accepter la permission « position des photos »). L'édition dans le navigateur et l'app iPhone ne peuvent pas ouvrir les fichiers chiffrés (les dossiers partagés restent disponibles). Si un appareil est volé, retire-le dans la Console : il ne peut plus du tout parler au serveur. (La clé de chiffrement, elle, ne change pas.)

## Coffres et chiffrement du NAS

**Coffre :** dans l'app (Linux, Windows, Mac ou Android) › *Coffres chiffrés* › **Créer un coffre**. Choisis une phrase longue que tu n'utilises nulle part ailleurs, puis **note le code de secours sur papier** : sans la phrase NI ce code, personne (pas même toi) ne pourra rouvrir le coffre. Sur tes autres appareils : *Coffres chiffrés* › **Ouvrir**. Le dossier apparaît dans `Coffres/<nom>`.

**NAS chiffré (Raspberry Pi) :** Console Pi › SyncMaison › *Chiffrement du NAS* › **Chiffrer le NAS** (ou `sudo /opt/syncmaison/chiffrer-nas.sh`). Les fichiers sont copiés dans un dossier chiffré puis vérifiés un par un ; rien n'est effacé. À la fin :

1. **Note la clé maîtresse** que la Console affiche, puis clique « C'est noté ». Si la carte du Pi meurt, c'est le seul moyen de relire tes fichiers.
2. Quand tout fonctionne, supprime l'ancien dossier `….avant-chiffrement` et vide la corbeille et les instantanés du NAS, pour qu'il ne reste rien en clair.

## Mises à jour

- **Raspberry Pi :** dépose `syncmaison.zip` et `piadmin.zip` dans *Documents › Mises à jour Pi*, puis **Console Pi › Mises à jour** (mets la Console à jour en premier). Si le chiffrement complet est activé, utilise plutôt *Dossiers partagés › Mises à jour Pi* (créé tout seul) : le Pi ne peut plus lire tes Documents.
- **Apps Linux et Android :** bouton **Mises à jour** dans chaque app.
- **Windows et Mac :** télécharge la nouvelle version et remplace l'ancienne. Tes réglages sont gardés.

## Vérifier le code

Tout le code est ici, sans partie cachée :

| Dossier | Contenu |
|---|---|
| `syncmaison/serveur/` | Serveur (`syncmaison_serveur.py`, Python standard), tri des photos (`tri.py`), page Serveur et app web iPhone (`web/`) |
| `syncmaison/client/` | App PC : fenêtre GNOME (`fenetre.py`) et Windows/macOS (`fenetre_simple.py`) |
| `syncmaison/android/` | App Android (Java, sans Android Studio) |
| `piadmin/` | Console Pi (page web d'administration) |
| `syncmaison/tests/`, `piadmin/tests/` | Tests automatiques |
| `.github/workflows/versions.yml` | Construction des applis Windows et macOS, faite par GitHub à partir de ce code |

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
Les applis Windows et Mac sont construites par GitHub Actions directement depuis ce code (le journal de construction est public, onglet **Actions**). Pour vérifier un fichier téléchargé, compare son empreinte avec `SHA256SUMS.txt` :
```bash
sha256sum -c SHA256SUMS.txt
```

**Ce que le serveur ne voit jamais :** ta phrase secrète, tes mots de passe Wi-Fi et ton presse-papier en clair. Tout ça est chiffré sur tes appareils (Fernet : AES-128 + HMAC-SHA256). Les clés des appareils sont gardées hachées (SHA-256).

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
