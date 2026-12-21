#!/bin/bash
# Construit SyncMaison.apk sans Android Studio (outils des paquets Ubuntu).
#   sudo apt install aapt apksigner zipalign dalvik-exchange openjdk-21-jdk-headless
# ANDROID_JAR : android.jar (API 34) ou android-all de Robolectric (Maven Central).
set -euo pipefail
ICI="$(cd "$(dirname "$0")" && pwd)"
ANDROID_JAR="${ANDROID_JAR:-$HOME/outils/aa.jar}"
CLE="${CLE:-$ICI/cle-signature.jks}"
SORTIE="${SORTIE:-$ICI/SyncMaison.apk}"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
# Shizuku (dev.rikka.shizuku 13.1.5 : api, provider, aidl, shared ; Maven Central, licence MIT).
SHIZUKU="${SHIZUKU:-$ICI/libs/shizuku-13.1.5.jar}"

aapt2 compile --dir "$ICI/res" -o "$T/res.zip"
# Données du tri des photos (GeoNames, CC BY 4.0), les mêmes que sur le serveur.
mkdir -p "$T/assets"
cp "$ICI/../serveur/donnees/lieux.csv.gz" "$ICI/../serveur/donnees/pays_fr.json" "$ICI/../serveur/donnees/regions_fr.json" "$T/assets/"
cp "$ICI/../client/syncmaison/equivalents-apps.json" "$T/assets/"
aapt2 link -I "$ANDROID_JAR" --manifest "$ICI/AndroidManifest.xml" -o "$T/base.apk" --java "$T/gen" \
  --min-sdk-version 26 --target-sdk-version 34 -A "$T/assets" "$T/res.zip"
# Traductions : android/langues/*.json -> Langues.java
python3 "$ICI/langues/vers_java.py" "$T/gen"
mkdir -p "$T/classes"
(cd "$T/classes" && unzip -qo "$SHIZUKU")
javac -Xlint:-options --release 8 -encoding UTF-8 -cp "$ANDROID_JAR:$SHIZUKU" -d "$T/classes" \
  $(find "$T/gen" "$ICI/src" -name '*.java')
dalvik-exchange --dex --min-sdk-version=26 --output="$T/classes.dex" "$T/classes"
cp "$T/base.apk" "$T/non-signe.apk"
(cd "$T" && zip -q non-signe.apk classes.dex)
zipalign -f 4 "$T/non-signe.apk" "$T/aligne.apk"
if [ ! -f "$CLE" ]; then
  keytool -genkeypair -keystore "$CLE" -storepass syncmaison -keypass syncmaison -alias syncmaison \
    -keyalg RSA -keysize 3072 -validity 20000 -dname "CN=SyncMaison" >/dev/null
fi
apksigner sign --ks "$CLE" --ks-pass pass:syncmaison --ks-key-alias syncmaison --out "$SORTIE" "$T/aligne.apk"
apksigner verify "$SORTIE"
echo "APK : $SORTIE"
