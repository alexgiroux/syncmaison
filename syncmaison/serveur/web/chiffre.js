// Chiffrement de SyncMaison dans le navigateur (app iPhone/iPad) : mêmes formats que coffre.py et profil.py.
// - Coffres et chiffrement complet : noms HMAC-SHA256 (base32), méta AES-256-GCM, contenu « SMC1 »
//   (AES-256-GCM par morceaux de 64 Kio, construction STREAM, taille cachée par Padmé).
// - Chiffrement complet : clé K de l'utilisateur, sous-clé HKDF(K, « dossier:<nom> ») par dossier ;
//   cet appareil a une paire de clés P-256 (privée NON exportable, gardée dans IndexedDB) et reçoit K
//   d'un appareil déjà approuvé (ECDH + HKDF + AES-GCM), après comparaison d'un code à 6 chiffres.
// - Clé de secours et phrases des coffres : scrypt (fait ici, en JavaScript).
"use strict";
const SM = (() => {
  const enc = new TextEncoder(), dec = new TextDecoder();
  const SEL = enc.encode("syncmaison-coffre-v1"), MAGIQUE = enc.encode("SMC1"), MORCEAU = 65536, ENTETE = 71;

  // -- outils -----------------------------------------------------------------------------------
  function b64(b) {
    let s = "";
    for (let i = 0; i < b.length; i += 8192) s += String.fromCharCode.apply(null, b.subarray(i, i + 8192));
    return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  }
  function deb64(s) {
    s = s.replace(/-/g, "+").replace(/_/g, "/");
    while (s.length % 4) s += "=";
    return Uint8Array.from(atob(s), c => c.charCodeAt(0));
  }
  function concat(...l) {
    const t = new Uint8Array(l.reduce((n, a) => n + a.length, 0));
    let i = 0;
    for (const a of l) { t.set(a, i); i += a.length; }
    return t;
  }
  const B32 = "abcdefghijklmnopqrstuvwxyz234567";
  function base32(b) {
    let bits = 0, val = 0, s = "";
    for (const x of b) {
      val = (val << 8) | x; bits += 8;
      while (bits >= 5) { s += B32[(val >>> (bits - 5)) & 31]; bits -= 5; }
    }
    if (bits > 0) s += B32[(val << (5 - bits)) & 31];
    return s;
  }
  function debase32(t) {
    let bits = 0, val = 0;
    const sortie = [];
    for (const c of t.toLowerCase()) {
      const i = B32.indexOf(c);
      if (i < 0) throw new Error("base32");
      val = (val << 5) | i; bits += 5;
      if (bits >= 8) { sortie.push((val >>> (bits - 8)) & 255); bits -= 8; }
    }
    return new Uint8Array(sortie);
  }
  const hasard = n => crypto.getRandomValues(new Uint8Array(n));
  const nfc = s => s.normalize("NFC");
  const octets = x => typeof x === "string" ? enc.encode(x) : x;
  async function sha256(d) { return new Uint8Array(await crypto.subtle.digest("SHA-256", octets(d))); }
  async function hkdf(cle, info) {
    const k = await crypto.subtle.importKey("raw", cle, "HKDF", false, ["deriveBits"]);
    return new Uint8Array(await crypto.subtle.deriveBits({name: "HKDF", hash: "SHA-256", salt: SEL, info: octets(info)}, k, 256));
  }
  const cleAes = raw => crypto.subtle.importKey("raw", raw, "AES-GCM", false, ["encrypt", "decrypt"]);
  async function gcm(cle, nonce, donnees, aad) {
    const o = {name: "AES-GCM", iv: nonce};
    if (aad) o.additionalData = octets(aad);
    return new Uint8Array(await crypto.subtle.encrypt(o, cle, donnees));
  }
  async function degcm(cle, nonce, donnees, aad) {
    const o = {name: "AES-GCM", iv: nonce};
    if (aad) o.additionalData = octets(aad);
    return new Uint8Array(await crypto.subtle.decrypt(o, cle, donnees));
  }
  async function envelopper(kek, k, aad) {
    const n = hasard(12);
    return b64(concat(n, await gcm(await cleAes(kek), n, k, aad)));
  }
  async function desenvelopper(kek, s, aad) {
    const d = deb64(s);
    return degcm(await cleAes(kek), d.subarray(0, 12), d.subarray(12), aad);
  }

  // -- scrypt (RFC 7914) ----------------------------------------------------------------------
  async function pbkdf2(mdp, sel, longueur) {
    const k = await crypto.subtle.importKey("raw", mdp, "PBKDF2", false, ["deriveBits"]);
    return new Uint8Array(await crypto.subtle.deriveBits({name: "PBKDF2", hash: "SHA-256", salt: sel, iterations: 1}, k, longueur * 8));
  }
  const R = (a, b) => (a << b) | (a >>> (32 - b));
  function salsa(B, x) {
    x.set(B);
    for (let i = 0; i < 8; i += 2) {
      x[4] ^= R(x[0] + x[12], 7); x[8] ^= R(x[4] + x[0], 9); x[12] ^= R(x[8] + x[4], 13); x[0] ^= R(x[12] + x[8], 18);
      x[9] ^= R(x[5] + x[1], 7); x[13] ^= R(x[9] + x[5], 9); x[1] ^= R(x[13] + x[9], 13); x[5] ^= R(x[1] + x[13], 18);
      x[14] ^= R(x[10] + x[6], 7); x[2] ^= R(x[14] + x[10], 9); x[6] ^= R(x[2] + x[14], 13); x[10] ^= R(x[6] + x[2], 18);
      x[3] ^= R(x[15] + x[11], 7); x[7] ^= R(x[3] + x[15], 9); x[11] ^= R(x[7] + x[3], 13); x[15] ^= R(x[11] + x[7], 18);
      x[1] ^= R(x[0] + x[3], 7); x[2] ^= R(x[1] + x[0], 9); x[3] ^= R(x[2] + x[1], 13); x[0] ^= R(x[3] + x[2], 18);
      x[6] ^= R(x[5] + x[4], 7); x[7] ^= R(x[6] + x[5], 9); x[4] ^= R(x[7] + x[6], 13); x[5] ^= R(x[4] + x[7], 18);
      x[11] ^= R(x[10] + x[9], 7); x[8] ^= R(x[11] + x[10], 9); x[9] ^= R(x[8] + x[11], 13); x[10] ^= R(x[9] + x[8], 18);
      x[12] ^= R(x[15] + x[14], 7); x[13] ^= R(x[12] + x[15], 9); x[14] ^= R(x[13] + x[12], 13); x[15] ^= R(x[14] + x[13], 18);
    }
    for (let i = 0; i < 16; i++) B[i] = (B[i] + x[i]) | 0;
  }
  function blockMix(B, Y, r, X, t) {
    X.set(B.subarray((2 * r - 1) * 16, 2 * r * 16));
    for (let i = 0; i < 2 * r; i++) {
      for (let j = 0; j < 16; j++) X[j] ^= B[i * 16 + j];
      salsa(X, t);
      Y.set(X, ((i & 1) * r + (i >> 1)) * 16);  // Y0 Y2 Y4 … puis Y1 Y3 …
    }
  }
  async function scrypt(mdp, sel, N, r, p, attendre) {
    const mots = 32 * r;
    const B = await pbkdf2(mdp, sel, p * 128 * r);
    if (attendre) await attendre();
    const V = new Uint32Array(mots * N), X = new Uint32Array(mots), Y = new Uint32Array(mots);
    const T = new Uint32Array(16), S = new Uint32Array(16);
    for (let k = 0; k < p; k++) {
      const vue = new Uint32Array(B.buffer, k * 128 * r, mots);  // octets petit-boutistes (comme scrypt)
      X.set(vue);
      for (let i = 0; i < N; i++) { V.set(X, i * mots); blockMix(X, Y, r, T, S); X.set(Y); }
      for (let i = 0; i < N; i++) {
        const j = X[(2 * r - 1) * 16] & (N - 1);
        for (let m = 0; m < mots; m++) X[m] ^= V[j * mots + m];
        blockMix(X, Y, r, T, S); X.set(Y);
      }
      vue.set(X);
    }
    return pbkdf2(mdp, B, 32);
  }
  function verifierKdf(p) {
    if (p.algo !== "scrypt" || p.n > 2 ** 20 || p.r > 16 || p.p > 4) throw new Error("Réglages de chiffrement inconnus.");
  }

  // -- SHA-256 par morceaux (gros fichiers : le navigateur ne sait pas le faire petit à petit) -------
  const K256 = new Uint32Array([0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,
    0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,0xe49b69c1,0xefbe4786,
    0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,
    0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,
    0x81c2c92e,0x92722c85,0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,
    0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,0x748f82ee,0x78a5636f,
    0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2]);
  class Sha256 {
    constructor() {
      this.h = new Uint32Array([0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19]);
      this.tampon = new Uint8Array(64); this.n = 0; this.total = 0; this.w = new Uint32Array(64);
    }
    bloc(d, o) {
      const w = this.w, h = this.h;
      for (let i = 0; i < 16; i++) w[i] = (d[o + 4 * i] << 24) | (d[o + 4 * i + 1] << 16) | (d[o + 4 * i + 2] << 8) | d[o + 4 * i + 3];
      for (let i = 16; i < 64; i++) {
        const a = w[i - 15], b = w[i - 2];
        const s0 = ((a >>> 7) | (a << 25)) ^ ((a >>> 18) | (a << 14)) ^ (a >>> 3);
        const s1 = ((b >>> 17) | (b << 15)) ^ ((b >>> 19) | (b << 13)) ^ (b >>> 10);
        w[i] = (w[i - 16] + s0 + w[i - 7] + s1) | 0;
      }
      let [a, b, c, e, f, g, hh, dd] = [h[0], h[1], h[2], h[4], h[5], h[6], h[7], h[3]];
      for (let i = 0; i < 64; i++) {
        const S1 = ((e >>> 6) | (e << 26)) ^ ((e >>> 11) | (e << 21)) ^ ((e >>> 25) | (e << 7));
        const t1 = (hh + S1 + ((e & f) ^ (~e & g)) + K256[i] + w[i]) | 0;
        const S0 = ((a >>> 2) | (a << 30)) ^ ((a >>> 13) | (a << 19)) ^ ((a >>> 22) | (a << 10));
        const t2 = (S0 + ((a & b) ^ (a & c) ^ (b & c))) | 0;
        hh = g; g = f; f = e; e = (dd + t1) | 0; dd = c; c = b; b = a; a = (t1 + t2) | 0;
      }
      h[0] += a; h[1] += b; h[2] += c; h[3] += dd; h[4] += e; h[5] += f; h[6] += g; h[7] += hh;
    }
    ajouter(d) {
      let i = 0;
      this.total += d.length;
      if (this.n) {
        while (this.n < 64 && i < d.length) this.tampon[this.n++] = d[i++];
        if (this.n < 64) return;
        this.bloc(this.tampon, 0); this.n = 0;
      }
      for (; i + 64 <= d.length; i += 64) this.bloc(d, i);
      while (i < d.length) this.tampon[this.n++] = d[i++];
    }
    hex() {
      const bits = this.total * 8, fin = new Uint8Array(((this.n + 9 + 63) >> 6) * 64 - this.n);
      fin[0] = 0x80;
      const v = new DataView(fin.buffer);
      v.setUint32(fin.length - 8, Math.floor(bits / 2 ** 32)); v.setUint32(fin.length - 4, bits >>> 0);
      this.ajouter(fin);
      return Array.from(this.h, x => (x >>> 0).toString(16).padStart(8, "0")).join("");
    }
  }

  // -- coffre (format SMC1) -----------------------------------------------------------------------
  function padme(L) {
    if (L < 2) return L;
    const e = Math.floor(Math.log2(L)), s = e.toString(2).length, pas = 2 ** (e - s);
    return Math.ceil(L / pas) * pas;
  }
  class Cle {
    static async de(k) {
      const c = new Cle();
      c.contenu = await cleAes(await hkdf(k, "contenu"));
      c.noms = await crypto.subtle.importKey("raw", await hkdf(k, "noms"), {name: "HMAC", hash: "SHA-256"}, false, ["sign"]);
      c.meta = await cleAes(await hkdf(k, "meta"));
      return c;
    }
    async ident(chemin) {
      const d = new Uint8Array(await crypto.subtle.sign("HMAC", this.noms, enc.encode(nfc(chemin))));
      const t = base32(d.subarray(0, 20));
      return t.slice(0, 2) + "/" + t;
    }
    async chiffrerMeta(ident, meta) {
      const n = hasard(12);
      return b64(concat(n, await gcm(this.meta, n, enc.encode(JSON.stringify(meta)), "meta:" + ident)));
    }
    async dechiffrerMeta(ident, s) {
      const d = deb64(s);
      const m = JSON.parse(dec.decode(await degcm(this.meta, d.subarray(0, 12), d.subarray(12), "meta:" + ident)));
      if (await this.ident(m.c || "") !== ident) throw new Error("Méta déplacée.");
      return m;
    }
    async cleFichier(blob, ident) {
      const e = new Uint8Array(await blob.slice(0, ENTETE).arrayBuffer());
      if (e.length !== ENTETE || dec.decode(e.subarray(0, 4)) !== "SMC1") throw new Error("Fichier de coffre invalide.");
      return degcm(this.contenu, e.subarray(4, 16), e.subarray(16, 64), concat(MAGIQUE, enc.encode(ident)));
    }
    async dechiffrer(blob, ident, type) {
      return dechiffrerAvecCle(blob, await this.cleFichier(blob, ident), type);
    }
    // Rend {blob, hash (SHA-256 du clair), taille}. progres(x) de 0 à 1.
    async chiffrer(fichier, ident, progres) {
      const fk = hasard(32), n = hasard(12), prefixe = hasard(7);
      const enveloppe = await gcm(this.contenu, n, fk, concat(MAGIQUE, enc.encode(ident)));
      const aes = await cleAes(fk), longueur = fichier.size, total = padme(8 + longueur);
      const debut = new Uint8Array(8);
      new DataView(debut.buffer).setBigUint64(0, BigInt(longueur));
      const h = new Sha256(), parts = [concat(MAGIQUE, n, enveloppe, prefixe)];
      const nb = Math.ceil(total / MORCEAU);
      for (let i = 0; i < nb; i++) {
        const a = i * MORCEAU, b = Math.min(a + MORCEAU, total), clair = new Uint8Array(b - a);
        let pos = 0;
        if (a < 8) { clair.set(debut.subarray(a, Math.min(8, b))); pos = Math.min(8, b) - a; }
        const fa = Math.max(a, 8) - 8, fb = Math.min(b - 8, longueur);
        if (fb > fa) {
          const morceau = new Uint8Array(await fichier.slice(fa, fb).arrayBuffer());
          if (morceau.length !== fb - fa) throw new Error("Le fichier a changé pendant le chiffrement.");
          h.ajouter(morceau); clair.set(morceau, pos);
        }
        const nonce = concat(prefixe, new Uint8Array([i >>> 24, (i >>> 16) & 255, (i >>> 8) & 255, i & 255, i === nb - 1 ? 1 : 0]));
        parts.push(await gcm(aes, nonce, clair));
        if (progres && i % 16 === 0) progres(i / nb);
      }
      return {blob: new Blob(parts), hash: h.hex(), taille: longueur};
    }
  }
  async function dechiffrerAvecCle(blob, fk, type) {
    const aes = await cleAes(fk);
    const e = new Uint8Array(await blob.slice(0, ENTETE).arrayBuffer());
    if (e.length !== ENTETE || dec.decode(e.subarray(0, 4)) !== "SMC1") throw new Error("Fichier de coffre invalide.");
    const prefixe = e.subarray(64, 71), parts = [];
    let reste = null;
    for (let i = 0, o = ENTETE; o < blob.size || i === 0; i++, o += MORCEAU + 16) {
      const dernier = o + MORCEAU + 16 >= blob.size;
      const bloc = new Uint8Array(await blob.slice(o, o + MORCEAU + 16).arrayBuffer());
      const nonce = concat(prefixe, new Uint8Array([i >>> 24, (i >>> 16) & 255, (i >>> 8) & 255, i & 255, dernier ? 1 : 0]));
      let clair;
      try { clair = await degcm(aes, nonce, bloc); } catch (x) { throw new Error("Fichier de coffre abîmé ou modifié."); }
      if (i === 0) { reste = Number(new DataView(clair.buffer).getBigUint64(0)); clair = clair.subarray(8); }
      const garder = clair.subarray(0, Math.min(clair.length, reste));
      parts.push(garder); reste -= garder.length;
      if (dernier) break;
    }
    if (reste) throw new Error("Fichier de coffre tronqué.");
    return new Blob(parts, type ? {type} : {});
  }

  async function ouvrirCoffre(ident, objet, phrase, secours, attendre) {
    const o = JSON.parse(objet), aad = "coffre:" + ident;
    try {
      if (phrase != null) {
        verifierKdf(o.kdf);
        const kek = await scrypt(enc.encode(nfc(phrase)), deb64(o.kdf.sel), o.kdf.n, o.kdf.r, o.kdf.p, attendre);
        return await desenvelopper(kek, o.cle_phrase, aad);
      }
      let t = secours.toUpperCase().replace(/[^A-Z0-9]/g, "").replace(/0/g, "O").replace(/1/g, "I").replace(/8/g, "B");
      return await desenvelopper(await hkdf(debase32(t), "secours"), o.cle_secours, aad);
    } catch (x) {
      if (x.message === "Réglages de chiffrement inconnus.") throw x;
      throw new Error("Phrase ou code de secours incorrect.");
    }
  }
  async function nomCoffre(ident, objet, k) {
    return dec.decode(await desenvelopper(await hkdf(k, "nom-coffre"), JSON.parse(objet).nom, "coffre:" + ident));
  }
  async function creerCoffre(nom, phrase, attendre) {
    if (phrase.length < 10) throw new Error("La phrase du coffre doit avoir au moins 10 caractères.");
    const ident = "coffre-" + base32(hasard(10)), k = hasard(32), secret = hasard(20), sel = hasard(16), aad = "coffre:" + ident;
    const kdf = {algo: "scrypt", n: 2 ** 17, r: 8, p: 1, sel: b64(sel)};
    const objet = {v: 1, kdf,
      cle_phrase: await envelopper(await scrypt(enc.encode(nfc(phrase)), sel, kdf.n, kdf.r, kdf.p, attendre), k, aad),
      cle_secours: await envelopper(await hkdf(secret, "secours"), k, aad),
      nom: await envelopper(await hkdf(k, "nom-coffre"), enc.encode(nfc(nom)), aad)};
    const t = base32(secret).toUpperCase();
    return {ident, objet: JSON.stringify(objet), k, code: t.match(/.{1,4}/g).join("-")};
  }

  // -- chiffrement complet : clé de l'utilisateur et appareils ---------------------------------------
  async function identAppareil(nom) { return base32(await sha256(nom)).slice(0, 26); }
  async function codeVerification(pub) {
    const d = await sha256(concat(enc.encode("syncmaison-code:"), pub));
    const n = (((d[0] << 24) >>> 0) + (d[1] << 16) + (d[2] << 8) + d[3]) % 1000000;
    return String(Math.floor(n / 1000)).padStart(3, "0") + " " + String(n % 1000).padStart(3, "0");
  }
  const P256 = {name: "ECDH", namedCurve: "P-256"};
  async function kekAppareil(secret, eph, pub, appareil) {
    return hkdf(new Uint8Array(secret), concat(enc.encode("profil-appareil:" + appareil), eph, pub));
  }
  async function cleAppareil() {
    let c = await lire("appareil");
    if (!c) {
      const paire = await crypto.subtle.generateKey(P256, false, ["deriveBits"]);  // privée non exportable
      c = {priv: paire.privateKey, pub: new Uint8Array(await crypto.subtle.exportKey("raw", paire.publicKey))};
      await ecrire("appareil", c);
    }
    return c;
  }
  async function desenvelopperAppareil(o, appareil) {
    const moi = await cleAppareil(), eph = deb64(o.eph);
    const autre = await crypto.subtle.importKey("raw", eph, P256, false, []);
    const secret = await crypto.subtle.deriveBits({name: "ECDH", public: autre}, moi.priv, 256);
    const d = deb64(o.cle);
    return degcm(await cleAes(await kekAppareil(secret, eph, moi.pub, appareil)), d.subarray(0, 12), d.subarray(12), appareil);
  }
  async function envelopperPour(k, pub, appareil) {
    const eph = await crypto.subtle.generateKey(P256, true, ["deriveBits"]);
    const e = new Uint8Array(await crypto.subtle.exportKey("raw", eph.publicKey));
    const autre = await crypto.subtle.importKey("raw", pub, P256, false, []);
    const secret = await crypto.subtle.deriveBits({name: "ECDH", public: autre}, eph.privateKey, 256);
    const n = hasard(12);
    return {v: 1, eph: b64(e), cle: b64(concat(n, await gcm(await cleAes(await kekAppareil(secret, e, pub, appareil)), n, k, appareil)))};
  }
  function normaliserSecours(t) { return t.toUpperCase().replace(/[^A-Z0-9]/g, ""); }
  async function ouvrirSecours(objet, secours, utilisateur, attendre) {
    const o = JSON.parse(objet), t = normaliserSecours(secours);
    verifierKdf(o.kdf);
    if (t.length < 50) throw new Error("La clé de secours doit avoir au moins 50 lettres et chiffres.");
    try {
      const kek = await scrypt(enc.encode(t), deb64(o.kdf.sel), o.kdf.n, o.kdf.r, o.kdf.p, attendre);
      return await desenvelopper(kek, o.cle, "profil:" + utilisateur);
    } catch (x) { throw new Error("Clé de secours incorrecte."); }
  }

  // -- IndexedDB : clés de cet appareil (jamais envoyées) -----------------------------------------
  let base = null;
  function ouvrirBase() {
    return base ||= new Promise((ok, ko) => {
      const r = indexedDB.open("syncmaison", 1);
      r.onupgradeneeded = () => r.result.createObjectStore("cles");
      r.onsuccess = () => ok(r.result);
      r.onerror = () => ko(r.error);
    });
  }
  async function operation(mode, f) {
    const db = await ouvrirBase();
    return new Promise((ok, ko) => {
      const t = db.transaction("cles", mode), r = f(t.objectStore("cles"));
      t.oncomplete = () => ok(r.result);
      t.onerror = () => ko(t.error);
    });
  }
  const lire = cle => operation("readonly", s => s.get(cle));
  const ecrire = (cle, v) => operation("readwrite", s => s.put(v, cle));
  const effacer = cle => operation("readwrite", s => s.delete(cle));
  async function effacerTout() { await operation("readwrite", s => s.clear()); }

  return {b64, deb64, base32, debase32, concat, hkdf, scrypt, padme, Sha256, Cle, dechiffrerAvecCle, ouvrirCoffre,
          nomCoffre, creerCoffre, identAppareil, codeVerification, cleAppareil, desenvelopperAppareil, envelopperPour,
          ouvrirSecours, lire, ecrire, effacer, effacerTout,
          cleDossier: (k, dossier) => hkdf(k, "dossier:" + dossier)};
})();
if (typeof module !== "undefined") module.exports = SM;
