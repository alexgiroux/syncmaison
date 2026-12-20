"use strict";
// Console Pi : tout le code de la page (aucune bibliothèque externe).

let CSRF = "";
let pageCourante = "";
let minuteur = null;

const $ = (s, r = document) => r.querySelector(s);
const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

// ---------------------------------------------------------------- langues
// Le texte français sert de clé : /langues/<code>.json = {"français": "traduction"}. Une clé peut contenir {}
// pour une partie qui change. La page est écrite en français, puis chaque texte affiché est traduit.
const LANGUES = { fr: "Français", en: "English", es: "Español" };
let CATALOGUE = null, MOTIFS = [];
const normaliser = (t) => t.replace(/\s+/g, " ").trim();
function langueChoisie() {
  const l = localStorage.getItem("langue") || (navigator.language || "fr").slice(0, 2).toLowerCase();
  return LANGUES[l] ? l : "fr";
}
async function chargerLangue() {
  const code = langueChoisie();
  document.documentElement.lang = code;
  if (code === "fr") return;
  try {
    const r = await fetch(`/langues/${code}.json`, { credentials: "same-origin" });
    if (!r.ok) return;
    const d = await r.json();
    CATALOGUE = new Map();
    for (const [k, v] of Object.entries(d)) {
      if (!v) continue;
      const cle = normaliser(k);
      CATALOGUE.set(cle, v);
      if (cle.includes("{}")) {
        const rx = cle.split("{}").map((m) => m.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("([\\s\\S]*?)");
        MOTIFS.push([new RegExp("^" + rx + "$"), v, cle.replace(/\{\}/g, "").length]);
      }
    }
    MOTIFS.sort((a, b) => b[2] - a[2]);  // les motifs les plus précis d'abord
  } catch { CATALOGUE = null; }
}
function T(texte) {
  if (!CATALOGUE || typeof texte !== "string") return texte;
  const m = texte.match(/^(\s*)([\s\S]*?)(\s*)$/);
  const coeur = normaliser(m[2]);
  if (!coeur) return texte;
  let r = CATALOGUE.get(coeur);
  if (r === undefined) {
    for (const [rx, trad] of MOTIFS) {
      const x = coeur.match(rx);
      if (x) {
        let i = 0;
        r = trad.replace(/\{(\d*)\}/g, (_, n) => x[(n === "" ? i++ : +n) + 1] ?? "");
        break;
      }
    }
  }
  return r === undefined ? texte : m[1] + r + m[3];
}
const SANS_TRADUCTION = new Set(["PRE", "CODE", "TEXTAREA", "SCRIPT", "STYLE", "OPTION"]);
function traduire(racine) {
  if (!CATALOGUE || !racine) return;
  if (racine.nodeType === Node.TEXT_NODE) {
    const p = racine.parentElement;
    if (p && !SANS_TRADUCTION.has(p.tagName) && !p.closest("[data-brut]")) {
      const t = T(racine.nodeValue);
      if (t !== racine.nodeValue) racine.nodeValue = t;
    }
    return;
  }
  if (racine.nodeType !== Node.ELEMENT_NODE || SANS_TRADUCTION.has(racine.tagName) || racine.closest("[data-brut]")) return;
  for (const a of ["placeholder", "title", "aria-label"]) {
    if (racine.hasAttribute(a)) {
      const t = T(racine.getAttribute(a));
      if (t !== racine.getAttribute(a)) racine.setAttribute(a, t);
    }
  }
  for (const e of racine.childNodes) traduire(e);
}
function surveillerTraductions() {
  if (!CATALOGUE) return;
  traduire(document.body);
  new MutationObserver((liste) => {
    for (const m of liste) {
      if (m.type === "characterData") traduire(m.target);
      else if (m.type === "attributes") traduire(m.target);
      else m.addedNodes.forEach(traduire);
    }
  }).observe(document.body, { subtree: true, childList: true, characterData: true, attributes: true,
    attributeFilter: ["placeholder", "title", "aria-label"] });
}
function menuLangue() {
  for (const s of document.querySelectorAll("select.langue")) remplirMenuLangue(s);
}
function remplirMenuLangue(s) {
  const actuelle = localStorage.getItem("langue") || "";
  s.innerHTML = `<option value="">🌐 Auto</option>` +
    Object.entries(LANGUES).map(([c, n]) => `<option value="${c}">${n}</option>`).join("");
  s.value = actuelle;
  s.addEventListener("change", () => {
    if (s.value) localStorage.setItem("langue", s.value); else localStorage.removeItem("langue");
    location.reload();
  });
}

function octets(n) {
  if (n == null) return "?";
  const u = ["o", "Ko", "Mo", "Go", "To"];
  let i = 0;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return (i ? n.toFixed(n < 10 ? 1 : 0) : n) + " " + u[i];
}
function debit(octetsParSeconde) {
  const bits = (octetsParSeconde || 0) * 8;
  if (bits >= 1e9) return (bits / 1e9).toFixed(2) + " Gbit/s";
  if (bits >= 1e6) return (bits / 1e6).toFixed(bits >= 1e8 ? 0 : 1) + " Mbit/s";
  return Math.round(bits / 1e3) + " kbit/s";
}
function ilya(t) {
  if (!t) return "jamais";
  const s = Date.now() / 1000 - t;
  if (s < 60) return "à l'instant";
  if (s < 3600) return `il y a ${Math.round(s / 60)} min`;
  if (s < 86400) return `il y a ${Math.round(s / 3600)} h`;
  return `il y a ${Math.round(s / 86400)} jours`;
}
function duree(s) {
  const j = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
  return j ? `${j} j ${h} h` : h ? `${h} h ${m} min` : `${m} min`;
}
function toast(texte, erreur = false) {
  const t = document.createElement("div");
  t.className = "toast" + (erreur ? " erreur" : "");
  t.textContent = texte;
  $("#toasts").append(t);
  setTimeout(() => t.remove(), erreur ? 6000 : 3500);
}

async function api(chemin, corps) {
  const options = corps === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json", "X-CSRF": CSRF }, body: JSON.stringify(corps),
  };
  const r = await fetch("/api/" + chemin, { credentials: "same-origin", ...options });
  let d = {};
  try { d = await r.json(); } catch { /* vide */ }
  if (r.status === 401 && chemin !== "connexion") { afficherConnexion(); throw new Error("connexion requise"); }
  if (!r.ok) throw new Error(d.erreur || `erreur ${r.status}`);
  return d;
}

// ---------------------------------------------------------------- connexion
function afficherConnexion() {
  $("#app").hidden = true;
  $("#connexion").hidden = false;
  $("#mdp").focus();
  fetch("/api/infos-connexion").then((r) => r.json()).then((d) => {
    $("#code").hidden = !d.double_auth;
    $("#code").required = !!d.double_auth;
  }).catch(() => {});
}
$("#form-connexion").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("#erreur-connexion").textContent = "";
  try {
    const d = await api("connexion", { motdepasse: $("#mdp").value, code: $("#code").value });
    CSRF = d.csrf;
    $("#mdp").value = "";
    $("#code").value = "";
    demarrer();
  } catch (err) { $("#erreur-connexion").textContent = err.message; }
});
$("#deconnexion").addEventListener("click", async () => {
  await api("deconnexion", {}).catch(() => {});
  afficherConnexion();
});

async function demarrer() {
  $("#connexion").hidden = true;
  $("#app").hidden = false;
  naviguer();
  api("systeme").then((d) => { $("#version").textContent = "Console Pi " + d.version; }).catch(() => {});
}

// ---------------------------------------------------------------- dialogue
function ouvrirDialogue(titre, html) {
  $("#dialogue-titre").textContent = titre;
  $("#dialogue-corps").innerHTML = html;
  if (!$("#dialogue").open) $("#dialogue").showModal();
}
$("#dialogue-fermer").addEventListener("click", () => {
  if (reponseConfirmation) return repondre(false);
  $("#dialogue").close();
  rafraichir();
});
$("#dialogue").addEventListener("cancel", () => { if (reponseConfirmation) setTimeout(() => repondre(false)); });

function secret(valeur) {
  return `<div class="secret"><code>${esc(valeur)}</code><button class="plat" data-act="copier" data-valeur="${esc(valeur)}">Copier</button></div>`;
}

// ---------------------------------------------------------------- navigation
const PAGES = { accueil, syncmaison, plex, tmm, radicale, obsidian, conteneurs, services, majs, memoire, fichiers };

function naviguer() {
  const nom = (location.hash || "#accueil").slice(1);
  pageCourante = PAGES[nom] ? nom : "accueil";
  document.querySelectorAll(".barre a").forEach((a) => a.classList.toggle("actif", a.dataset.page === pageCourante));
  $("#contenu").innerHTML = '<p class="discret">Chargement…</p>';
  dernierHtml = "";
  rafraichir();
  clearInterval(minuteur);
  minuteur = setInterval(() => {
    if (pageCourante === "fichiers") return; // on garde la sélection
    if (pageCourante === "majs" && aptEnCours) return rafraichir("auto"); // suivre l'installation de près
    if (!$("#dialogue").open && !document.hidden && !document.activeElement.matches("input")) rafraichir("auto");
  }, 5000);
}
window.addEventListener("hashchange", naviguer);

let dernierHtml = "";
let dernierAppui = 0;
document.addEventListener("pointerdown", () => { dernierAppui = Date.now(); }, true);

async function rafraichir() {
  if (arguments[0] === "auto" && Date.now() - dernierAppui < 1500) {
    // l'utilisateur est en train de cliquer : on ne remplace pas la page sous son doigt
    return;
  }
  const page = pageCourante;
  try {
    const html = await PAGES[page]();
    if (page === pageCourante && html !== dernierHtml) {
      dernierHtml = html;
      $("#contenu").innerHTML = html;
      const jd = $("#journal-docker");
      if (jd) jd.scrollTop = jd.scrollHeight;
      const j = $("#journal-apt");
      if (j) j.scrollTop = j.scrollHeight;
    }
  } catch (err) {
    if (err.message === "pas-maintenant") return;
    if (page === pageCourante && err.message !== "connexion requise")
      $("#contenu").innerHTML = `<h1>Oups</h1><div class="avertissement">${esc(err.message)}</div>`;
  }
}

// ---------------------------------------------------------------- morceaux communs
function pastilleEtat(actif) {
  if (actif === "active" || actif === "running") return '<span class="pastille ok">En marche</span>';
  if (["activating", "reloading", "restarting", "deactivating"].includes(actif)) return '<span class="pastille attente">Change…</span>';
  if (actif === "failed" || actif === "dead") return '<span class="pastille ko">En panne</span>';
  return '<span class="pastille ko">Arrêté</span>';
}
function boutonsMarche(type, id, enMarche) {
  return `<div class="actions">
    ${enMarche ? `<button data-act="${type}" data-id="${esc(id)}" data-action="restart">Redémarrer</button>
                  <button data-act="${type}" data-id="${esc(id)}" data-action="stop">Arrêter</button>`
               : `<button class="suggere" data-act="${type}" data-id="${esc(id)}" data-action="start">Démarrer</button>`}
    <button class="plat" data-act="journal-${type}" data-id="${esc(id)}">Journal</button></div>`;
}
function ligneService(s) {
  return `<div class="ligne"><div class="texte"><h3>${esc(s.description || s.nom)}</h3>
    <div class="sous mono">${esc(s.nom)}${s.version ? " · version " + esc(s.version) : ""}${s.demarrage_auto === "enabled" ? " · démarre avec le Pi" : ""}</div></div>
    ${s.nouvelle_version ? `<button class="suggere" data-act="paquet-maj" data-paquet="${esc(s.paquet)}" data-version="${esc(s.nouvelle_version)}">⬆️ Mettre à jour vers ${esc(s.nouvelle_version)}</button>` : ""}
    ${pastilleEtat(s.actif)}${boutonsMarche("service", s.nom, s.actif === "active")}</div>`;
}
let versionsDocker = {};
async function chargerVersions(forcer = false) {
  versionsDocker = await (forcer ? api("docker-versions", {}) : api("docker-versions")).catch(() => versionsDocker);
}
function ligneConteneur(c) {
  const v = versionsDocker[c.nom];
  return `<div class="ligne"><div class="texte"><h3>${esc(c.nom)}</h3>
    <div class="sous">${v ? `<b>version ${esc(v.version)}</b> · ` : ""}${esc(c.statut)} · <span class="mono">${esc(v?.ref || c.image)}</span>${c.ports.length ? " · ports " + esc(c.ports.join(", ")) : ""}</div></div>
    ${v?.maj ? '<span class="pastille attente">Nouvelle version</span>' : v && v.maj === false ? '<span class="pastille ok">À jour</span>' : ""}
    ${c.lien ? `<a class="bouton" href="${esc(c.lien)}" target="_blank" rel="noopener">Ouvrir ↗</a>` : ""}
    ${pastilleEtat(c.etat)}${boutonsMarche("conteneur", c.nom, c.etat === "running")}</div>`;
}
const DESCRIPTIONS = {
  immich: ["📷", "Immich", "Tes photos"], nextcloud: ["☁️", "Nextcloud", "Fichiers en ligne"],
  netdata: ["📈", "Netdata", "Surveillance détaillée"], tinymediamanager: ["🎞️", "tinyMediaManager", "Films et séries"],
};
function serviceParNom(liste, nom) { return liste.find((s) => s.nom === nom); }

// ---------------------------------------------------------------- compteur « allumé depuis »
let demarrageDuPi = null;
function compteur(s) {
  s = Math.max(0, Math.floor(s));
  const j = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  const deux = (n) => String(n).padStart(2, "0");
  return `${j ? j + " j " : ""}${deux(h)}:${deux(m)}:${deux(sec)}`;
}
setInterval(() => {
  const el = document.getElementById("compteur-uptime");
  if (el && demarrageDuPi) el.textContent = compteur(Date.now() / 1000 - demarrageDuPi);
}, 1000);

// ---------------------------------------------------------------- pages
async function accueil() {
  const [sys, srv, dock, maj] = await Promise.all([api("systeme"), api("services"), api("docker").catch(() => []),
    api("mises-a-jour").catch(() => null)]);
  if (maj) $("#badge-maj").hidden = !(maj.console.nouvelle || maj.syncmaison.nouvelle);
  const memUtil = sys.memoire.total - sys.memoire.disponible;
  const pct = (a, b) => (b ? Math.round((100 * a) / b) : 0);
  const jauge = (p) => `<div class="jauge"><div class="${p > 90 ? "plein" : p > 75 ? "chaud" : ""}" style="width:${p}%"></div></div>`;
  demarrageDuPi = Date.now() / 1000 - sys.depuis;
  const tuiles = [
    `<div class="carte tuile"><div class="discret">Allumé depuis</div><div class="grand compteur" id="compteur-uptime">${compteur(sys.depuis)}</div><div class="sous discret">depuis le ${dateCourte(demarrageDuPi)}</div></div>`,
    `<div class="carte tuile"><div class="discret">Température</div><div class="grand">${sys.temperature != null ? sys.temperature.toFixed(0) + " °C" : "?"}</div>${jauge(pct(sys.temperature || 0, 85))}</div>`,
    `<div class="carte tuile"><div class="discret">Processeur</div><div class="grand">${sys.cpu != null ? Math.round(sys.cpu) + " %" : "?"}</div><div class="sous discret">utilisé sur ${sys.coeurs} cœurs · charge ${sys.charge[0].toFixed(2)}</div>${jauge(Math.round(sys.cpu || 0))}</div>`,
    sys.reseau ? `<div class="carte tuile"><div class="discret">Réseau (${esc(sys.reseau.interfaces.join(", ") || "?")})</div>
      <div class="grand compteur">↓ ${debit(sys.reseau.recu)}</div><div class="grand compteur" style="font-size:17px">↑ ${debit(sys.reseau.envoye)}</div>
      <div class="sous discret">depuis le démarrage : ↓ ${octets(sys.reseau.total_recu)} · ↑ ${octets(sys.reseau.total_envoye)}</div></div>` : "",
    `<div class="carte tuile"><div class="discret">Mémoire</div><div class="grand">${octets(memUtil)}</div><div class="sous discret">sur ${octets(sys.memoire.total)}</div>${jauge(pct(memUtil, sys.memoire.total))}</div>`,
    ...sys.disques.map((d) => d.total
      ? `<div class="carte tuile"><div class="discret">${d.chemin === "/" ? "Carte du Pi" : esc(d.chemin)}</div><div class="grand">${octets(d.libre)}</div><div class="sous discret">libres sur ${octets(d.total)}${d.monte ? "" : " · ⚠ pas monté"}</div>${jauge(pct(d.utilise, d.total))}</div>`
      : `<div class="carte tuile"><div class="discret">${esc(d.chemin)}</div><div class="grand">⚠</div><div class="sous">Pas monté</div></div>`),
  ];
  const enPanne = [...srv.filter((s) => s.actif !== "active").map((s) => s.description || s.nom),
                   ...dock.filter((c) => c.etat !== "running").map((c) => c.nom)];
  const ip = location.hostname.match(/^[\d.]+$/) ? location.hostname : null;
  const liens = [];
  if (serviceParNom(srv, "plexmediaserver")) liens.push(["🎬", "Plex", "Films et musique", "#plex", false]);
  for (const c of dock) {
    for (const [cle, [emoji, nom, sous]] of Object.entries(DESCRIPTIONS))
      if (c.nom === cle || c.nom === cle + "_server") if (c.lien) liens.push([emoji, nom, sous, c.lien, true]);
  }
  if (serviceParNom(srv, "glances")) liens.push(["🌡️", "Glances", "Surveillance simple", `http://${ip || location.hostname}:61208`, true]);
  return `<h1>Bonjour 👋</h1>
    <p class="discret">${esc(sys.modele || sys.nom)} · Console ${esc(sys.version)}</p>
    ${enPanne.length ? `<div class="avertissement">⚠ Arrêté ou en panne : <b>${enPanne.map(esc).join(", ")}</b>. Va dans « Services du Pi » ou « Conteneurs Docker » pour le relancer.</div>` : ""}
    ${maj && (maj.console.nouvelle || maj.syncmaison.nouvelle) ? `<div class="avertissement">⬆️ Une mise à jour est prête. <a href="#majs">Voir les mises à jour</a></div>` : ""}
    <div class="grille">${tuiles.join("")}</div>
    <h2>Mes applications</h2>
    <div class="liens">${liens.map(([e, n, s, h, ext]) => `<a class="carte lien-app" href="${esc(h)}" ${ext ? 'target="_blank" rel="noopener"' : ""}><span class="emoji">${e}</span><span><b>${esc(n)}</b><br><span class="discret">${esc(s)}</span></span></a>`).join("")}</div>`;
}

function dateCourte(t) {
  return new Date(t * 1000).toLocaleString("fr-CA", { dateStyle: "medium", timeStyle: "short" });
}

let aptEnCours = false;
let compteurMaj = 0;
async function majs() {
  if (!aptEnCours && compteurMaj++ % 3 !== 0 && $("#contenu h1")?.textContent === "Mises à jour") throw new Error("pas-maintenant");
  const [m, pi] = await Promise.all([api("mises-a-jour"), api("pi")]);
  aptEnCours = pi.en_cours;
  $("#badge-maj").hidden = !(m.console.nouvelle || m.syncmaison.nouvelle);
  const carte = (titre, type, x, extra) => `
    <div class="ligne"><div class="texte"><h3>${titre}</h3>
      <div class="sous">Installée : <b>${esc(x.installee || "inconnue")}</b>${x.zip ? ` · trouvée sur le NAS : <b>${esc(x.zip.version)}</b> (${esc(x.zip.nom)}, ${dateCourte(x.zip.date)})` : " · aucun zip trouvé"}</div>
      ${extra || ""}</div>
      ${x.nouvelle ? `<button class="suggere" data-act="maj" data-type="${type}" data-fichier="${esc(x.zip.fichier)}" data-version="${esc(x.zip.version)}">Mettre à jour vers ${esc(x.zip.version)}</button>`
                   : `<span class="pastille ok">À jour</span>`}</div>`;
  const z = m.syncmaison.zip;
  const extraSM = z ? `<div class="sous">Dans ce zip : app PC ${esc(z.pc || "?")}, app Android ${esc(z.android || "?")}. Ces deux-là se mettent à jour sur chaque appareil (voir plus bas).</div>` : "";
  const sectionPi = `
    <h2>Le Raspberry Pi (système et programmes)</h2>
    <div class="carte liste">
      <div class="ligne"><div class="texte"><h3>${pi.en_cours ? "Mise à jour en cours…" : pi.paquets.length ? `${pi.paquets.length} mise(s) à jour disponible(s)` : "Le Pi est à jour"}</h3>
        <div class="sous">Dernière vérification : ${pi.verifie ? dateCourte(pi.verifie) : "inconnue"}${pi.message ? " · ⚠ " + esc(pi.message) : ""}</div></div>
        ${pi.en_cours ? '<span class="pastille attente">En cours</span>' : `<button data-act="pi-verifier">Vérifier</button>
          ${pi.paquets.length ? `<button class="suggere" data-act="pi-installer" data-nb="${pi.paquets.length}">Installer</button>` : ""}`}</div>
      ${pi.paquets.length && !pi.en_cours ? `<div class="ligne"><details class="texte"><summary>Voir la liste</summary><table>${pi.paquets.map((x) => `<tr><td class="mono">${esc(x.nom)}</td><td class="discret mono">${esc(x.actuelle)} → ${esc(x.nouvelle)}</td></tr>`).join("")}</table></details></div>` : ""}
      ${pi.journal && (pi.en_cours || Date.now() / 1000 - (pi.journal_date || 0) < 3600) ? `<div class="ligne"><div class="texte"><div class="sous">Journal de l'installation</div><pre class="journal" id="journal-apt">${esc(pi.journal)}</pre></div></div>` : ""}
      <div class="ligne"><div class="texte"><h3>Redémarrer le Pi</h3><div class="sous">${pi.redemarrage_requis ? "⚠ Nécessaire pour finir la mise à jour." : "Utile après une mise à jour du noyau. Tout s'arrête environ 1 minute."}</div></div>
        <button class="${pi.redemarrage_requis ? "suggere" : ""}" data-act="pi-redemarrer" ${pi.en_cours ? "disabled" : ""}>Redémarrer</button></div>
      <div class="ligne"><div class="texte"><h3>Nettoyage rapide</h3><div class="sous">Vide le cache des paquets, efface les journaux de plus de 30 jours et les images Docker inutilisées.</div></div>
        <button data-act="pi-nettoyer">Nettoyer</button></div>
    </div>`;
  return `<h1>Mises à jour</h1>${sectionPi}
    <h2>Mes applications</h2>
    <p class="discret">Dépose le zip d'une nouvelle version dans un de ces dossiers du NAS, puis clique « Vérifier ».</p>
    <div class="carte liste">
      ${carte("Console Pi (cette page)", "console", m.console)}
      ${carte("Serveur SyncMaison (sur le Pi)", "syncmaison", m.syncmaison, extraSM)}
      <div class="ligne"><div class="texte discret">Avant chaque mise à jour, l'ancienne version est gardée. Si la nouvelle ne démarre pas, l'ancienne revient toute seule.</div><button data-act="verifier-maj">Vérifier</button></div>
    </div>
    <h2>Où déposer les zips</h2>
    <div class="carte liste">${m.dossiers.map((d, i) => `<div class="ligne"><div class="texte"><h3>${i === 0 ? "Sur ton PC : Documents › Mises à jour Pi" : "Sur ton PC : Téléchargements"}</h3>
      <div class="sous mono">${esc(d.chemin)}${d.existe ? "" : " (introuvable)"}</div></div></div>`).join("")}</div>
    <p class="discret">Ces dossiers sont synchronisés par SyncMaison : un zip téléchargé ou copié sur ton PC arrive sur le NAS en moins d'une minute.</p>
    <h2>Apps des PC et des téléphones</h2>
    <div class="carte tuile"><ol class="etapes">
      <li><b>PC Linux</b> : dans le dossier <code>client</code> du zip SyncMaison, lance <code>./installer-pc.sh</code>, puis <code>systemctl --user restart syncmaison</code>. Vérifie avec <code>~/.local/bin/syncmaison version</code>.</li>
      <li><b>Android</b> : ouvre le nouveau <code>SyncMaison.apk</code> sur le téléphone et installe-le par-dessus (tes réglages sont gardés).</li></ol></div>`;
}

async function memoire() {
  const m = await api("memoire");
  const utilisee = m.total - m.disponible;
  const max = Math.max(...m.apps.map((a) => a.octets), 1);
  const pct = (a, b) => (b ? Math.round((100 * a) / b) : 0);
  return `<h1>Mémoire</h1>
    <p class="discret">${octets(utilisee)} utilisés sur ${octets(m.total)} · ${octets(m.disponible)} disponibles${m.swap_total ? ` · swap ${octets(m.swap_total - m.swap_libre)} sur ${octets(m.swap_total)}` : ""}</p>
    <div class="carte tuile"><div class="jauge" style="height:12px"><div class="${pct(utilisee, m.total) > 90 ? "plein" : pct(utilisee, m.total) > 75 ? "chaud" : ""}" style="width:${pct(utilisee, m.total)}%"></div></div>
      <p class="discret" style="margin:8px 0 0">Linux garde aussi ${octets(m.cache)} de fichiers en cache : c'est normal, il les libère dès qu'une app en a besoin.</p></div>
    <h2>Par application</h2>
    <div class="carte liste">${m.apps.map((a) => `<div class="ligne"><div class="texte"><h3>${esc(a.nom)}</h3>
        <div class="sous">${a.processus.map(([n, o]) => `${esc(n)} ${octets(o)}`).join(" · ")}${a.swap > 1048576 ? ` · swap ${octets(a.swap)}` : ""}</div>
        <div class="jauge"><div style="width:${pct(a.octets, max)}%"></div></div></div>
        <div class="grand-chiffre">${octets(a.octets)}</div></div>`).join("")}</div>
    <p class="discret">🐳 = conteneur Docker. Les autres noms sont des services du Pi. Pour libérer de la mémoire, redémarre l'app dans « Services du Pi » ou « Conteneurs Docker ».</p>`;
}

const etatFichiers = { chemin: "/home", tailles: {}, tri: "nom", selection: new Set(), dernier: null };
const RACCOURCIS = [["🏠 Dossiers personnels", "/home"], ["📜 Journaux", "/var/log"], ["🗑️ Temporaires", "/tmp"],
  ["💾 Disques montés", "/mnt"], ["📦 Stockage interne", "/srv"]];

async function fichiers() {
  const e = etatFichiers;
  const d = await api("fichiers?chemin=" + encodeURIComponent(e.chemin));
  if (d.chemin !== e.dernier) { e.tailles = {}; e.selection.clear(); e.dernier = d.chemin; }
  e.chemin = d.chemin;
  const liste = d.entrees.map((x) => ({ ...x, t: x.dossier ? e.tailles[x.nom] : x.taille }));
  if (e.tri === "taille") liste.sort((a, b) => (b.t ?? -1) - (a.t ?? -1));
  else if (e.tri === "date") liste.sort((a, b) => a.date - b.date);
  const morceaux = d.chemin.split("/").filter(Boolean);
  const fil = [`<a href="#fichiers" data-act="ouvrir" data-chemin="/">/</a>`,
    ...morceaux.map((m, i) => `<a href="#fichiers" data-act="ouvrir" data-chemin="${esc("/" + morceaux.slice(0, i + 1).join("/"))}">${esc(m)}</a>`)].join(" › ");
  const unAn = Date.now() / 1000 - 365 * 86400;
  const joindre = (n) => (d.chemin === "/" ? "/" : d.chemin + "/") + n;
  return `<h1>Fichiers du Pi</h1>
    <p class="discret">Tu peux effacer seulement dans ${d.zones.map((z) => `<code>${esc(z)}</code>`).join(", ")}. Les fichiers de SyncMaison se gèrent depuis tes appareils.</p>
    <div class="actions" style="margin-bottom:12px">${RACCOURCIS.map(([n, c]) => `<button class="plat" data-act="ouvrir" data-chemin="${esc(c)}">${n}</button>`).join("")}</div>
    <div class="carte">
      <div class="formulaire" style="justify-content:space-between">
        <div class="mono">${fil}</div>
        <div class="actions">
          ${d.disque ? `<span class="discret">${octets(d.disque.libre)} libres</span>` : ""}
          <select id="tri-fichiers"><option value="nom">Par nom</option><option value="taille" ${e.tri === "taille" ? "selected" : ""}>Les plus gros</option><option value="date" ${e.tri === "date" ? "selected" : ""}>Les plus vieux</option></select>
          <button data-act="tailles">Calculer la taille des dossiers</button>
          <button class="danger" data-act="supprimer-selection" id="btn-suppr" ${e.selection.size ? "" : "disabled"}>Supprimer (${e.selection.size})</button>
        </div></div>
      <table><tr><th></th><th>Nom</th><th>Taille</th><th>Modifié</th></tr>
        ${d.parent ? `<tr><td></td><td><a href="#fichiers" data-act="ouvrir" data-chemin="${esc(d.parent)}">⬆️ ..</a></td><td></td><td></td></tr>` : ""}
        ${liste.map((x) => `<tr>
          <td><input type="checkbox" data-sel="${esc(joindre(x.nom))}" ${x.refus ? `disabled title="${esc(x.refus)}"` : ""} ${e.selection.has(joindre(x.nom)) ? "checked" : ""}></td>
          <td>${x.dossier ? `<a href="#fichiers" data-act="ouvrir" data-chemin="${esc(joindre(x.nom))}">📁 ${esc(x.nom)}</a>` : `${x.lien ? "🔗" : "📄"} ${esc(x.nom)}`}${x.refus ? ` <span class="discret" title="${esc(x.refus)}">🔒</span>` : ""}</td>
          <td>${x.t != null ? octets(x.t) : x.dossier ? '<span class="discret">—</span>' : ""}</td>
          <td>${dateCourte(x.date)}${x.date < unAn ? ' <span class="pastille attente">vieux</span>' : ""}</td></tr>`).join("") || '<tr><td colspan="4" class="discret">Dossier vide.</td></tr>'}
      </table></div>`;
}

async function services() {
  const liste = await api("services");
  return `<h1>Services du Pi</h1><p class="discret">Les programmes installés directement sur le Pi (pas dans Docker).</p>
    <div class="carte liste">${liste.map(ligneService).join("") || '<div class="vide">Aucun service trouvé.</div>'}</div>`;
}

async function blocMajDocker(projet, cs) {
  // projet docker compose, ou un conteneur seul (cs = [ce conteneur])
  const seul = !projet || !cs[0].dossier_compose;
  const cle = seul ? cs[0].nom : projet;
  const t = await api("docker-maj?projet=" + encodeURIComponent(cle)).catch(() => null);
  const nouvelle = cs.some((c) => versionsDocker[c.nom]?.maj);
  if (!nouvelle && !(t && t.journal && (t.en_cours || Date.now() / 1000 - t.date < 1800))) return "";
  const recent = t && t.journal && (t.en_cours || Date.now() / 1000 - t.date < 1800);
  const resultat = t && !t.en_cours && /== (Déjà à jour|Mis à jour|ÉCHEC)[^\n]*/.exec(t.journal || "");
  return `<div class="ligne"><div class="texte"><div class="sous">${seul && nouvelle ? "Une nouvelle version est publiée. La console la télécharge et recrée le conteneur avec les mêmes réglages (l'ancien est remis si ça ne démarre pas)." : cs.length > 1 ? "Tout le groupe se met à jour ensemble (les versions doivent rester pareilles)." : "Télécharge la nouvelle version et redémarre le conteneur. Tes réglages sont gardés."}</div>
      ${recent && resultat ? `<div class="sous"><b>${esc(resultat[0].replace("== ", ""))}</b> (${dateCourte(t.date)})</div>` : ""}
      ${recent && t.en_cours ? `<pre class="journal" id="journal-docker">${esc(t.journal)}</pre>` : ""}</div>
    ${t && t.en_cours ? '<span class="pastille attente">Mise à jour…</span>'
      : nouvelle ? `<button class="suggere" data-act="docker-maj" ${seul ? `data-conteneur="${esc(cle)}"` : ""} data-projet="${esc(cle)}">⬆️ Mettre à jour</button>` : ""}</div>`;
}

async function conteneurs() {
  const [liste] = await Promise.all([api("docker"), chargerVersions()]);
  const groupes = {};
  for (const c of liste) (groupes[c.projet || "Autres"] ??= []).push(c);
  const blocs = await Promise.all(Object.entries(groupes).map(async ([g, cs]) => {
    const lignes = g === "Autres" || !cs[0].dossier_compose
      ? (await Promise.all(cs.map(async (c) => ligneConteneur(c) + (await blocMajDocker("", [c]))))).join("")
      : cs.map(ligneConteneur).join("") + (await blocMajDocker(g, cs));
    return `<h2>${esc(g)}</h2><div class="carte liste">${lignes}</div>`;
  }));
  const nb = Object.values(versionsDocker).filter((v) => v.maj).length;
  const quand = Math.max(0, ...Object.values(versionsDocker).map((v) => v.verifie || 0));
  return `<h1>Conteneurs Docker</h1>
    <div class="ligne" style="padding:0 0 8px"><div class="texte discret">${liste.filter((c) => c.etat === "running").length} en marche sur ${liste.length} ·
      ${nb ? `<b>${nb} nouvelle(s) version(s)</b>` : Object.values(versionsDocker).some((v) => v.maj === false) ? "tout est à jour" : "vérification des versions en cours…"}${quand ? ` · vérifié ${ilya(quand)} (toutes les 6 h)` : ""}</div>
      <button data-act="docker-verifier">Vérifier maintenant</button></div>${blocs.join("")}`;
}

async function plex() {
  const srv = await api("services");
  const s = serviceParNom(srv, "plexmediaserver");
  let p = null, err = "";
  try { p = await api("plex"); } catch (e) { err = e.message; }
  return `<h1>Plex</h1>
    <p class="discret">${p ? `${esc(p.nom)} · version ${esc(p.version)}` : ""}</p>
    ${p ? `<p><a class="bouton suggere" href="${esc(p.lien)}" target="_blank" rel="noopener">Ouvrir Plex ↗</a></p>` : ""}
    ${s ? `<div class="carte liste">${ligneService(s)}</div>` : ""}
    ${err ? `<div class="avertissement">${esc(err)}</div>` : ""}
    ${p ? `<h2>En train de jouer</h2><div class="carte liste">${p.lectures.map((l) => `<div class="ligne"><div class="texte"><h3>${esc(l.titre)}</h3><div class="sous">${esc(l.utilisateur)} sur ${esc(l.appareil)}</div></div><span class="pastille ${l.etat === "playing" ? "ok" : "attente"}">${l.etat === "playing" ? "Lecture" : "Pause"}</span></div>`).join("") || '<div class="vide">Rien en ce moment.</div>'}</div>
    <h2>Bibliothèques</h2>
    <div class="carte liste">${p.bibliotheques.map((b) => `<div class="ligne"><div class="texte"><h3>${esc(b.titre)}</h3><div class="sous">${{ movie: "Films", show: "Séries", artist: "Musique", photo: "Photos" }[b.type] || esc(b.type)}</div></div>${b.en_cours ? '<span class="pastille attente">Analyse…</span>' : ""}<button data-act="plex-actualiser" data-cle="${esc(b.cle)}">Chercher les nouveautés</button></div>`).join("")}
      <div class="ligne"><div class="texte discret">Après avoir ajouté des films sur le NAS</div><button class="suggere" data-act="plex-actualiser" data-cle="all">Tout actualiser</button></div></div>` : ""}`;
}

async function tmm() {
  const [liste] = await Promise.all([api("docker"), chargerVersions()]);
  const c = liste.find((x) => x.nom === "tinymediamanager" || x.image.includes("tinymediamanager"));
  if (!c) return `<h1>tinyMediaManager</h1><div class="avertissement">Pas de conteneur tinyMediaManager trouvé.</div>`;
  return `<h1>tinyMediaManager</h1>
    <p class="discret">Range tes films et séries (titres, affiches, résumés) avant que Plex les affiche.</p>
    ${c.lien ? `<p><a class="bouton suggere" href="${esc(c.lien)}" target="_blank" rel="noopener">Ouvrir tinyMediaManager ↗</a></p>` : ""}
    <div class="carte liste">${ligneConteneur(c)}${await blocMajDocker(c.projet, c.projet ? liste.filter((x) => x.projet === c.projet) : [c])}</div>
    <p class="discret">Son propre bouton « Mettre à jour » reste grisé dans Docker : c'est normal, utilise celui d'ici. Les réglages de tinyMediaManager (dossiers, langue, sources d'infos) se font dans sa propre interface. Après un gros classement, va dans Plex et clique « Tout actualiser ».</p>`;
}

async function radicale() {
  const r = await api("contacts");
  const plusieurs = r.utilisateurs.length > 1;
  const lignes = r.utilisateurs.flatMap((u) => u.collections.map((c) => ({ ...c, utilisateur: u.nom })));
  return `<h1>Contacts et calendriers</h1><p class="discret">Serveur intégré à SyncMaison · adresse : <b>${esc(r.adresse)}</b></p>
    <h2>Carnets d'adresses et calendriers</h2>
    <div class="carte"><table><tr><th>Nom</th>${plusieurs ? "<th>Utilisateur</th>" : ""}<th>Type</th><th>Éléments</th></tr>
      ${lignes.map((c) => `<tr><td>${c.couleur ? `<span class="pastille-couleur" style="background:${esc(c.couleur.slice(0, 7))}"></span>` : ""}${esc(c.nom)}</td>${plusieurs ? `<td>${esc(c.utilisateur)}</td>` : ""}<td>${c.type === "calendrier" ? "📅 Calendrier" : "📇 Contacts"}</td><td>${c.elements.toLocaleString("fr-CA")}</td></tr>`).join("") || `<tr><td colspan="4" class="discret">Aucun pour l'instant.</td></tr>`}</table></div>
    <h2>Relier un appareil</h2>
    <div class="carte tuile"><ol class="etapes">
      <li><b>Android</b> : app SyncMaison › carte « Contacts et calendriers » › <b>Activer</b>. Aucun mot de passe : la clé de l'appareil sert.</li>
      <li><b>PC Linux</b> : app SyncMaison › active l'option « Contacts et calendriers ». Le compte apparaît dans GNOME Contacts et Agenda.</li>
      <li>Chaque appareil voit seulement les contacts et calendriers de son utilisateur (page <a href="#syncmaison">SyncMaison</a>).</li></ol></div>
    ${r.radicale ? `<h2>Ancien serveur Radicale</h2>
    <div class="carte liste">${ligneService(r.radicale)}</div>
    <p class="discret">Tu ne t'en sers plus. Pour l'enlever : <code>sudo systemctl disable --now radicale</code> puis <code>sudo apt remove radicale</code>. Ses anciennes données restent sur le NAS.</p>` : ""}`;
}

async function obsidian() {
  const [liste] = await Promise.all([api("docker").catch(() => []), chargerVersions()]);
  const c = liste.find((x) => x.nom === "obsidian-couchdb");
  let o = null, err = "";
  try { o = await api("obsidian"); } catch (e) { err = e.message; }
  return `<h1>Notes Obsidian</h1>
    <p class="discret">Serveur CouchDB du module « Self-hosted LiveSync »${o ? " · version " + esc(o.version) : ""}</p>
    ${c ? `<div class="carte liste">${ligneConteneur(c)}${await blocMajDocker(c.dossier_compose ? c.projet : "", c.dossier_compose ? liste.filter((x) => x.projet === c.projet) : [c])}</div>` : ""}
    ${err ? `<div class="avertissement">${esc(err)}</div>` : ""}
    ${o ? `<h2>Coffres (bases de données)</h2>
    <div class="carte"><table><tr><th>Base</th><th>Documents</th><th>Taille sur le disque</th><th></th></tr>
      ${o.bases.map((b) => `<tr><td><b>${esc(b.nom)}</b></td><td>${b.documents}</td><td>${octets(b.taille)} <span class="discret">(${octets(b.donnees)} utiles)</span></td>
        <td>${b.compactage ? '<span class="pastille attente">Compactage…</span>' : `<button data-act="obsidian-compacter" data-base="${esc(b.nom)}" ${b.taille > b.donnees * 1.3 ? 'class="suggere"' : ""}>Compacter</button>`}</td></tr>`).join("") || '<tr><td colspan="4" class="discret">Aucune base pour l\'instant.</td></tr>'}</table></div>
    <p class="discret">« Compacter » libère la place prise par les vieilles versions des notes. Sans risque pour tes notes.</p>
    <h2>Relier Obsidian sur un nouvel appareil</h2>
    <div class="carte tuile"><ol class="etapes">
      <li>Dans Obsidian : Paramètres › Modules complémentaires › installe <b>Self-hosted LiveSync</b>.</li>
      <li>Adresse du serveur (URI) : ${secret(o.adresse_publique)}</li>
      <li>Nom d'utilisateur : ${o.utilisateur ? secret(o.utilisateur) : "<i>celui de CouchDB</i>"}</li>
      <li>Mot de passe : celui de CouchDB (variable <code>COUCHDB_PASSWORD</code> du conteneur).</li>
      <li>Nom de la base : ${o.bases.length ? o.bases.map((b) => `<code>${esc(b.nom)}</code>`).join(" ou ") : "celui de ton coffre"}, puis la même phrase de chiffrement que sur tes autres appareils.</li></ol></div>` : ""}`;
}

const NOMS_DOSSIERS = { bureau: "Bureau", documents: "Documents", musique: "Musique", images: "Images", videos: "Vidéos", telechargements: "Téléchargements", paquets: "Paquets .deb" };

let filtreSM = "";  // utilisateur affiché dans « Appareils reliés » ("" : tous)
async function syncmaison() {
  const [s, srv, ch] = await Promise.all([api("syncmaison"), api("services"), api("syncmaison/chiffrement").catch(() => null)]);
  const service = serviceParNom(srv, "syncmaison-serveur");
  infosSM = s;
  const enLigne = (t) => t && Date.now() / 1000 - t < 3600;
  return `<h1>SyncMaison</h1><p class="discret">Serveur ${esc(s.version || "version inconnue")} · stockage : ${esc(s.stockage)} · adresse : ${esc(s.adresse_publique)}</p>
    ${service ? `<div class="carte liste">${ligneService(service)}</div>` : ""}
    ${s.racine ? `<h2>Utilisateurs</h2>
    <p class="discret">Chacun a son propre dossier dans ${esc(s.racine)} : fichiers, contacts, calendriers et presse-papier séparés.</p>
    <div class="carte liste">
      ${s.utilisateurs.map((u) => `<div class="ligne"><div class="texte"><h3>${esc(u.nom)}${u.principal ? " (toi)" : ""}</h3>
        <div class="sous">${esc(u.dossier)} · ${u.appareils} appareil(s) · ${u.fichiers.toLocaleString("fr-CA")} fichiers · ${octets(u.octets)}</div></div></div>`).join("")}
      ${s.demenager ? `<div class="ligne"><div class="texte"><h3>Ton dossier n'est pas encore dans ${esc(s.racine)}</h3>
        <div class="sous">${esc(s.demenager.de)} → ${esc(s.demenager.vers)} (simple renommage sur le NAS, rien n'est copié ni effacé)</div></div>
        <button data-act="sm-demenager">Déplacer</button></div>` : ""}
      <form class="formulaire" data-form="sm-ajouter-utilisateur">
        <input type="text" name="nom" placeholder="Nouvel utilisateur (ex. marie)" required pattern="[A-Za-z0-9À-ÿ][A-Za-z0-9À-ÿ_\\-]*" maxlength="32">
        <button class="suggere">Ajouter</button></form>
    </div>` : ""}
    ${s.partages_possibles && s.utilisateurs.length ? `<h2>Dossiers partagés</h2>
    <p class="discret">Un dossier commun à plusieurs utilisateurs (ex. « Famille ») : il apparaît dans « Dossiers partagés » sur leurs appareils, et chacun peut y ajouter ou modifier des fichiers.</p>
    <div class="carte liste">
      ${s.partages.map((p) => `<div class="ligne"><div class="texte"><h3>${esc(p.nom)}</h3>
        <div class="sous">${p.membres.map(esc).join(", ") || "personne"} · ${esc(p.dossier)}</div></div>
        <div class="actions"><button class="plat" data-act="sm-partage-membres" data-id="${esc(p.id)}">Membres</button>
        <button class="plat" data-act="sm-partage-retirer" data-id="${esc(p.id)}">Retirer</button></div></div>`).join("") || '<div class="vide">Aucun dossier partagé.</div>'}
      <div class="ligne"><div class="texte"></div><button class="suggere" data-act="sm-partage-nouveau">Nouveau dossier partagé</button></div>
    </div>` : ""}
    ${ch && ch.disponible ? blocChiffrement(ch) : ""}
    <h2>Appareils reliés (clés d'accès)</h2>
    ${s.utilisateurs.length > 1 ? `<div class="filtre-sm"><label>Afficher : <select id="sm-filtre">
      <option value="">Tous les utilisateurs (${s.appareils.length})</option>
      ${s.utilisateurs.map((u) => `<option value="${esc(u.nom)}" ${filtreSM === u.nom ? "selected" : ""}>${esc(u.nom)} (${u.appareils})</option>`).join("")}
    </select></label></div>` : ""}
    <div class="carte liste">
      ${s.appareils.filter((a) => !filtreSM || a.utilisateur === filtreSM).map((a) => `<div class="ligne"><div class="texte"><h3>${esc(a.nom)}</h3><div class="sous">${a.utilisateur && s.utilisateurs.length > 1 ? `À ${esc(a.utilisateur)} · ` : ""}Dernière synchro : ${ilya(a.vu)}</div></div>
        <span class="pastille ${enLigne(a.vu) ? "ok" : "attente"}">${enLigne(a.vu) ? "Actif" : "Inactif"}</span>
        <div class="actions"><button class="plat" data-act="sm-renommer" data-nom="${esc(a.nom)}">Renommer</button>
        <button data-act="sm-nouveau-jeton" data-nom="${esc(a.nom)}">Nouvelle clé</button>
        <button class="plat" data-act="sm-retirer" data-nom="${esc(a.nom)}">Retirer</button></div></div>`).join("") || '<div class="vide">Aucun appareil.</div>'}
      ${s.codes.filter((c) => !filtreSM || !c.utilisateur || c.utilisateur === filtreSM).map((c) => `<div class="ligne"><div class="texte"><h3>${esc(c.nom)}</h3><div class="sous">${c.utilisateur && s.utilisateurs.length > 1 ? `À ${esc(c.utilisateur)} · ` : ""}Code de jumelage en attente · expire ${Math.max(0, Math.round((c.expire - Date.now() / 1000) / 60))} min</div></div>
        <span class="pastille attente">En attente</span><button class="plat" data-act="sm-annuler-code" data-nom="${esc(c.nom)}">Annuler</button></div>`).join("")}
    </div>
    <h2>Relier un nouvel appareil</h2>
    <div class="carte"><form class="formulaire" data-form="sm-ajouter">
      <input type="text" name="nom" placeholder="Nom (ex. téléphone de papa)" required maxlength="40">
      <select name="type"><option value="pc">Linux</option><option value="android">Téléphone ou tablette Android</option></select>
      ${s.utilisateurs.length > 1 ? `<select name="utilisateur">${s.utilisateurs.map((u) => `<option value="${esc(u.nom)}" ${filtreSM === u.nom ? "selected" : ""}>À ${esc(u.nom)}</option>`).join("")}</select>` : ""}
      <button class="suggere">Créer</button></form></div>
    <h2>Réglages du serveur</h2>
    <div class="carte liste">
      <div class="ligne"><div class="texte"><h3>Tri automatique</h3><div class="sous">Pour tout le monde. Chacun choisit dans l’app du téléphone : par pays, par pays et région, ou rien</div></div>
        <input type="checkbox" class="interrupteur" id="sm-tri" ${s.reglages.tri ? "checked" : ""}></div>
      <div class="ligne"><div class="texte"><h3>Garder les anciennes versions</h3><div class="sous">La « sauvegarde » : nombre de jours avant d'effacer une vieille version</div></div>
        <input type="number" id="sm-jours" min="1" max="3650" value="${s.reglages.jours_versions}" style="width:90px"> jours</div>
      <div class="ligne"><div class="texte discret">Enregistrer redémarre le serveur SyncMaison (quelques secondes).</div><button class="suggere" data-act="sm-reglages">Enregistrer</button></div>
    </div>
    <h2>Sur le NAS</h2>
    <div class="carte"><table><tr><th>Dossier</th><th>Fichiers</th><th>Taille</th></tr>
      ${Object.entries(s.dossiers).map(([d, v]) => `<tr><td>${esc(NOMS_DOSSIERS[d] || d)}</td><td>${v.fichiers.toLocaleString("fr-CA")}</td><td>${octets(v.octets)}</td></tr>`).join("")}</table></div>`;
}

function blocChiffrement(ch) {
  const etat = { "non-chiffre": ["attente", "Pas chiffré"], "chiffre-monte": ["ok", "Chiffré"], "chiffre-non-monte": ["erreur", "Chiffré mais pas ouvert"] }[ch.etat] || ["attente", "Inconnu"];
  return `<h2>Chiffrement du NAS</h2>
    <p class="discret">Chiffre tout le dossier de SyncMaison sur le NAS : si quelqu'un vole le NAS ou ses disques, il ne peut rien lire (ni les fichiers, ni leurs noms). Le Pi garde la clé et montre les fichiers déchiffrés au même endroit qu'avant. Pour les fichiers les plus sensibles, utilise en plus un <b>coffre</b> dans l'app : même le Pi ne peut pas le lire.</p>
    <div class="carte liste">
      <div class="ligne"><div class="texte"><h3>État</h3><div class="sous">${ch.en_cours ? "Chiffrement en cours… (la synchro est arrêtée pendant la copie)" : ch.etat === "non-chiffre" ? "Les fichiers sont en clair sur le NAS." : ch.etat === "chiffre-monte" ? "Les fichiers sont chiffrés sur le NAS." : "Le dossier chiffré n'est pas ouvert : redémarre le Pi ou regarde le journal."}</div></div>
        <span class="pastille ${ch.en_cours ? "attente" : etat[0]}">${ch.en_cours ? "En cours" : etat[1]}</span>
        ${!ch.en_cours && ch.etat === "non-chiffre" ? '<button class="suggere" data-act="sm-chiffrer">Chiffrer le NAS</button>' : ""}</div>
      ${ch.cle_maitre ? `<div class="ligne"><div class="texte"><h3>⚠️ Note ta clé maîtresse maintenant</h3>
        <div class="sous">Si la carte du Pi meurt, c'est le SEUL moyen de relire tes fichiers. Écris-la sur papier ou dans ton gestionnaire de mots de passe. Quand c'est fait, clique « C'est noté » : la copie gardée sur le Pi sera effacée.</div>
        ${secret(ch.cle_maitre)}</div><button class="suggere" data-act="sm-cle-notee">C'est noté</button></div>` : ""}
      ${ch.ancien && !ch.en_cours ? `<div class="ligne"><div class="texte"><h3>Ancien dossier en clair</h3>
        <div class="sous">${esc(ch.ancien)} est gardé par sécurité. Quand tout fonctionne, supprime-le (page Fichiers) et vide la corbeille et les instantanés du NAS.</div></div></div>` : ""}
      ${ch.journal ? `<details ${ch.en_cours ? "open" : ""}><summary>Journal</summary><pre class="journal">${esc(ch.journal)}</pre></details>` : ""}
    </div>`;
}

function dialoguePartage(titre, p) {
  const membres = new Set(p ? p.membres : []);
  ouvrirDialogue(titre, `<form class="formulaire" data-form="sm-partage" ${p ? `data-id="${esc(p.id)}"` : ""} style="padding:0;flex-direction:column;align-items:stretch">
    ${p ? "" : '<input type="text" name="nom" placeholder="Nom du dossier (ex. Famille)" required maxlength="60" autofocus>'}
    <p>Qui peut y accéder ?</p>
    ${infosSM.utilisateurs.map((u) => `<label><input type="checkbox" name="membres" value="${esc(u.nom)}" ${membres.has(u.nom) ? "checked" : ""}> ${esc(u.nom)}</label>`).join("")}
    <button class="suggere">${p ? "Enregistrer" : "Créer"}</button></form>
    <p class="discret">${p ? "Retirer quelqu'un ne supprime rien : ses fichiers locaux restent sur ses appareils, mais il ne reçoit plus les changements." : "Le dossier est créé sur le NAS, dans « Dossiers partagés »."}</p>`);
}

// ---------------------------------------------------------------- résultats SyncMaison
let infosSM = null;
function dialoguePC(nom, jeton, nouveau) {
  ouvrirDialogue(nouveau ? `Nouvelle clé pour ${nom}` : `${nom} est prêt`, `
    <p>${nouveau ? "L'ancienne clé ne marche plus. " : ""}Copie ces infos maintenant : <b>la clé ne sera plus jamais affichée</b>.</p>
    <p>Adresse publique</p>${secret(infosSM.adresse_publique)}
    <p>Adresse du Pi à la maison</p>${secret(infosSM.adresse_locale)}
    <p>Clé (jeton) de ce PC</p>${secret(jeton)}
    <ol class="etapes">
      ${nouveau ? "" : "<li>Sur le PC, installe SyncMaison : dans le dossier <code>client</code>, lance <code>./installer-pc.sh</code>.</li>"}
      <li>Ouvre l'app <b>SyncMaison</b> › section « Connexion ».</li>
      <li>Colle l'adresse publique, l'adresse du Pi et la clé, puis clique ✓.</li>
      ${nouveau ? "" : "<li>Mets la même phrase secrète que sur les autres appareils de cette personne (chaque utilisateur a la sienne).</li>"}</ol>`);
}
function dialogueCode(nom, d, nouveau) {
  ouvrirDialogue(nouveau ? `Nouvelle clé pour ${nom}` : `Relier ${nom}`, `
    <div class="qr">${d.qr}</div>
    <div class="code-geant">${esc(d.code)}</div>
    <p class="discret" style="text-align:center">Valide ${d.minutes} minutes, une seule fois. La clé va directement dans l'app : personne n'a à la voir ni à la copier.</p>
    <ol class="etapes">
      <li><b>Téléphone ou tablette</b> : scanne le code QR avec l'appareil photo, touche « Ouvrir dans l'app SyncMaison », puis « ${nouveau ? "Remplacer" : "Relier"} ».</li>
      <li><b>PC Linux</b> : ${nouveau ? "app SyncMaison › Connexion › « Nouvelle clé »" : "ouvre l'app SyncMaison"}, entre le code ci-dessus (ou colle ce lien) :</li></ol>
    ${secret(d.lien)}
    ${nouveau ? "<p class=\"discret\">L'ancienne clé arrête de marcher dès que le code est utilisé.</p>" : ""}`);
}
function dialogueAndroid(nom, code, minutes) {
  ouvrirDialogue(`Code pour ${nom}`, `
    <p>Dans l'app SyncMaison du téléphone ou de la tablette, entre ce code puis touche « Relier ».</p>
    <div class="code-geant">${esc(code)}</div>
    <p class="discret">Valide ${minutes} minutes, une seule fois. Si tu n'as pas encore l'app : installe <code>SyncMaison.apk</code> (il est dans tes Téléchargements synchronisés).</p>`);
}

// ---------------------------------------------------------------- actions (délégation)
// Confirmation dans la page (pas window.confirm : Firefox peut bloquer ces fenêtres sans rien dire).
let reponseConfirmation = null;
function confirmer(texte) {
  return new Promise((resolve) => {
    reponseConfirmation = resolve;
    ouvrirDialogue("Confirmer", `<p style="white-space:pre-line">${esc(texte)}</p>
      <div class="actions" style="justify-content:flex-end"><button data-act="conf-non">Annuler</button>
      <button class="suggere" data-act="conf-oui">Confirmer</button></div>`);
  });
}
function repondre(oui) {
  const f = reponseConfirmation;
  reponseConfirmation = null;
  $("#dialogue").close();
  if (f) f(oui);
}

document.addEventListener("click", async (e) => {
  const b = e.target.closest("[data-act]");
  if (!b) return;
  const { act, id, action, nom } = b.dataset;
  const bloquer = () => { b.disabled = true; };
  const finir = () => { b.disabled = false; };
  try {
    if (act === "conf-oui" || act === "conf-non") return repondre(act === "conf-oui");
    if (act === "copier") {
      await navigator.clipboard.writeText(b.dataset.valeur);
      return toast("Copié");
    }
    if (act === "service" || act === "conteneur") {
      if (action === "stop" && !(await confirmer(`Arrêter ${id} ?`))) return;
      bloquer();
      toast({ start: "Démarrage", stop: "Arrêt", restart: "Redémarrage" }[action] + " de " + id + "…");
      await api(`${act === "service" ? "services" : "docker"}/${encodeURIComponent(id)}/${action}`, {});
      toast("C'est fait");
    } else if (act === "journal-service" || act === "journal-conteneur") {
      const d = await api(`${act === "journal-service" ? "services" : "docker"}/${encodeURIComponent(id)}/journal`);
      ouvrirDialogue(`Journal de ${id}`, `<pre class="journal">${esc(d.texte || "(vide)")}</pre>`);
      const pre = $("#dialogue-corps pre");
      pre.scrollTop = pre.scrollHeight;
      return;
    } else if (act === "plex-actualiser") {
      bloquer();
      await api("plex/actualiser", { cle: b.dataset.cle });
      toast("Plex cherche les nouveautés");
    } else if (act === "radicale-mdp") {
      ouvrirDialogue(`Mot de passe de ${nom}`, `<form class="formulaire" data-form="radicale-mdp" data-nom="${esc(nom)}" style="padding:0">
        <input type="password" name="motdepasse" placeholder="Nouveau mot de passe (8 car. min.)" minlength="8" required autocomplete="new-password">
        <button class="suggere">Changer</button></form><p class="discret">Pense à le changer aussi dans DAVx⁵ et tes autres appareils.</p>`);
      return;
    } else if (act === "radicale-supprimer") {
      if (!(await confirmer(`Supprimer le compte « ${nom} » ? Ses contacts et calendriers restent sur le disque, mais plus personne ne pourra s'y connecter.`))) return;
      await api("radicale/supprimer", { nom });
      toast("Compte supprimé");
    } else if (act === "obsidian-compacter") {
      bloquer();
      await api("obsidian/compacter", { base: b.dataset.base });
      toast("Compactage lancé");
    } else if (act === "sm-retirer") {
      if (!(await confirmer(`Retirer « ${nom} » ? Sa clé ne marchera plus et il arrêtera de se synchroniser. Ses fichiers restent sur l'appareil et sur le NAS.`))) return;
      await api("syncmaison/retirer", { nom });
      toast(`${nom} retiré`);
    } else if (act === "sm-renommer") {
      ouvrirDialogue(`Renommer ${nom}`, `<form class="formulaire" data-form="sm-renommer" data-nom="${esc(nom)}" style="padding:0">
        <input type="text" name="nouveau" value="${esc(nom)}" required maxlength="40" autofocus>
        <button class="suggere">Renommer</button></form>
        <p class="discret">La clé ne change pas : l'appareil continue de se synchroniser sans rien faire. L'app garde son propre nom (pour ne rien déplacer, comme le dossier « Appareil photo »).</p>`);
      return;
    } else if (act === "sm-partage-nouveau") {
      return dialoguePartage("Nouveau dossier partagé", null);
    } else if (act === "sm-partage-membres") {
      const p = infosSM.partages.find((x) => x.id === id);
      return dialoguePartage(`Membres de « ${p.nom} »`, p);
    } else if (act === "sm-partage-retirer") {
      const p = infosSM.partages.find((x) => x.id === id);
      if (!(await confirmer(`Retirer le dossier partagé « ${p.nom} » ?\n\nIl ne sera plus synchronisé. Rien n'est effacé : les fichiers restent sur le NAS (${p.dossier}).`))) return;
      await api("syncmaison/partage/retirer", { id });
      toast(`« ${p.nom} » retiré`);
    } else if (act === "sm-chiffrer") {
      if (!(await confirmer("Chiffrer le dossier de SyncMaison sur le NAS ?\n\nTout est copié dans un dossier chiffré, puis vérifié. L'ancien dossier est gardé (pas effacé). La synchro est arrêtée pendant la copie : ça peut prendre des heures s'il y a beaucoup de fichiers.\n\nÀ la fin, tu devras noter une clé maîtresse."))) return;
      bloquer();
      await api("syncmaison/chiffrer-nas", {});
      toast("Chiffrement lancé");
    } else if (act === "sm-cle-notee") {
      if (!(await confirmer("As-tu bien noté la clé maîtresse en lieu sûr ?\n\nElle ne sera plus jamais affichée."))) return;
      await api("syncmaison/cle-notee", {});
      toast("Copie de la clé effacée du Pi");
    } else if (act === "sm-demenager") {
      if (!(await confirmer("Déplacer ton dossier SyncMaison dans le dossier des utilisateurs ?\n\nC'est un simple renommage sur le NAS : rien n'est copié ni effacé. La synchro s'arrête quelques secondes, et la console cherchera ensuite les mises à jour dans le nouveau dossier."))) return;
      bloquer();
      b.textContent = "Déplacement…";
      const d = await api("syncmaison/demenager", {});
      toast(`Dossier déplacé : ${d.dossier}`);
    } else if (act === "sm-nouveau-jeton") {
      if (!(await confirmer(`Donner une nouvelle clé à « ${nom} » ? Un code s'affichera : entre-le (ou scanne-le) sur cet appareil.`))) return;
      infosSM = await api("syncmaison");
      const d = await api("syncmaison/nouveau-jeton", { nom });
      if (d.qr) dialogueCode(nom, d, true);
      else dialoguePC(nom, d.jeton, true);
    } else if (act === "ouvrir") {
      e.preventDefault();
      etatFichiers.chemin = b.dataset.chemin;
      if (pageCourante !== "fichiers") location.hash = "#fichiers";
    } else if (act === "tailles") {
      bloquer();
      b.textContent = "Calcul…";
      const d = await api("fichiers/tailles?chemin=" + encodeURIComponent(etatFichiers.chemin));
      Object.assign(etatFichiers.tailles, d.tailles);
      etatFichiers.tri = "taille";
      if (!d.complet) toast("Trop long : certaines tailles manquent", true);
    } else if (act === "supprimer-selection") {
      const liste = [...etatFichiers.selection];
      if (!(await confirmer(`Supprimer définitivement ${liste.length} élément(s) ?\n\n${liste.slice(0, 12).join("\n")}${liste.length > 12 ? "\n…" : ""}\n\nIl n'y a pas de corbeille sur le Pi.`))) return;
      bloquer();
      const d = await api("fichiers/supprimer", { chemins: liste });
      etatFichiers.selection.clear();
      toast(`${d.supprimes} supprimé(s), ${octets(d.libere)} libérés` + (d.erreurs.length ? ` · ${d.erreurs.length} erreur(s)` : ""), d.erreurs.length > 0);
    } else if (act === "pi-verifier") {
      bloquer();
      b.textContent = "Vérification (jusqu'à 1 min)…";
      await api("pi/verifier", {});
      compteurMaj = 0;
    } else if (act === "pi-installer") {
      if (!(await confirmer(`Installer ${b.dataset.nb} mise(s) à jour sur le Pi ?\n\nÇa peut prendre plusieurs minutes. Tes services restent en marche pendant ce temps (certains redémarrent tout seuls).`))) return;
      bloquer();
      await api("pi/installer", {});
      aptEnCours = true;
      compteurMaj = 0;
      toast("Mise à jour lancée, tu peux suivre le journal ici");
    } else if (act === "pi-redemarrer") {
      if (!(await confirmer("Redémarrer le Raspberry Pi maintenant ?\n\nPlex, la synchro, tes contacts et cette page seront coupés environ 1 minute."))) return;
      await api("pi/redemarrer", {});
      toast("Le Pi redémarre. La page se rechargera dans 90 secondes.");
      setTimeout(() => location.reload(), 90000);
      return;
    } else if (act === "pi-nettoyer") {
      bloquer();
      b.textContent = "Nettoyage…";
      const d = await api("pi/nettoyer", {});
      toast(`${octets(d.libere)} libérés sur la carte`);
      ouvrirDialogue("Nettoyage terminé", `<ul>${d.resultats.map((x) => `<li>${esc(x)}</li>`).join("")}</ul><p><b>${octets(d.libere)}</b> libérés sur la carte du Pi.</p>`);
      return;
    } else if (act === "docker-verifier") {
      bloquer();
      b.textContent = "Vérification…";
      await chargerVersions(true);
      const nb = Object.values(versionsDocker).filter((v) => v.maj).length;
      toast(nb ? `${nb} nouvelle(s) version(s)` : "Tout est à jour");
    } else if (act === "paquet-maj") {
      if (!(await confirmer(`Mettre à jour ${b.dataset.paquet} vers ${b.dataset.version} ?\n\nLe service redémarre tout seul après (coupure de quelques secondes). Tu peux suivre le journal dans « Mises à jour ».`))) return;
      bloquer();
      await api("pi/installer", { paquets: [b.dataset.paquet] });
      toast("Mise à jour lancée : journal dans « Mises à jour »");
    } else if (act === "docker-maj") {
      if (!(await confirmer(`Mettre à jour « ${b.dataset.projet} » ?\n\nLa console télécharge la nouvelle version, puis redémarre le ou les conteneurs (coupure de quelques secondes). Tes réglages et tes données sont gardés.`))) return;
      bloquer();
      await api("docker-maj", b.dataset.conteneur ? { conteneur: b.dataset.conteneur } : { projet: b.dataset.projet });
      toast("Mise à jour lancée : le journal s'affiche ici");
    } else if (act === "verifier-maj") {
      compteurMaj = 0;
      toast("Vérification…");
    } else if (act === "maj") {
      const nom = b.dataset.type === "console" ? "la Console Pi" : "le serveur SyncMaison";
      if (!(await confirmer(`Mettre à jour ${nom} vers la version ${b.dataset.version} ?\n\nFichier : ${b.dataset.fichier}\n\nN'installe que des zips que tu as toi-même déposés.`))) return;
      bloquer();
      b.textContent = "Installation…";
      const d = await api("mises-a-jour/installer", { type: b.dataset.type, fichier: b.dataset.fichier });
      if (b.dataset.type === "console") {
        toast("Console mise à jour : elle redémarre, la page va se recharger…");
        setTimeout(() => location.reload(), 12000);
        return;
      }
      toast(`SyncMaison ${d.version} installé et redémarré`);
    } else if (act === "sm-annuler-code") {
      await api("syncmaison/annuler-code", { nom });
      toast("Code annulé");
    } else if (act === "sm-reglages") {
      bloquer();
      const d = await api("syncmaison/reglages", { tri: $("#sm-tri").checked, jours_versions: Number($("#sm-jours").value) });
      toast(d.redemarre ? "Réglages enregistrés, SyncMaison redémarré" : "Enregistré, mais le redémarrage a échoué : " + d.message, !d.redemarre);
    }
    rafraichir();
  } catch (err) {
    toast(err.message, true);
  } finally { finir(); }
});

document.addEventListener("change", (e) => {
  const c = e.target.closest("[data-sel]");
  if (c) {
    c.checked ? etatFichiers.selection.add(c.dataset.sel) : etatFichiers.selection.delete(c.dataset.sel);
    const b = $("#btn-suppr");
    b.textContent = `Supprimer (${etatFichiers.selection.size})`;
    b.disabled = !etatFichiers.selection.size;
  }
  if (e.target.id === "tri-fichiers") { etatFichiers.tri = e.target.value; rafraichir(); }
  if (e.target.id === "sm-filtre") { filtreSM = e.target.value; rafraichir(); }
});

document.addEventListener("submit", async (e) => {
  const f = e.target.closest("[data-form]");
  if (!f) return;
  e.preventDefault();
  const v = Object.fromEntries(new FormData(f));
  try {
    if (f.dataset.form === "radicale-ajouter") {
      await api("radicale/motdepasse", v);
      toast(`Compte ${v.nom} créé`);
      f.reset();
    } else if (f.dataset.form === "radicale-mdp") {
      await api("radicale/motdepasse", { nom: f.dataset.nom, motdepasse: v.motdepasse });
      $("#dialogue").close();
      toast("Mot de passe changé");
    } else if (f.dataset.form === "sm-renommer") {
      await api("syncmaison/renommer", { nom: f.dataset.nom, nouveau: v.nouveau });
      $("#dialogue").close();
      toast(`Renommé en ${v.nouveau}`);
    } else if (f.dataset.form === "sm-partage") {
      const membres = new FormData(f).getAll("membres");
      if (f.dataset.id) await api("syncmaison/partage/membres", { id: f.dataset.id, membres });
      else await api("syncmaison/partage/creer", { nom: v.nom, membres });
      $("#dialogue").close();
      toast(f.dataset.id ? "Membres enregistrés" : `Dossier « ${v.nom} » créé`);
    } else if (f.dataset.form === "sm-ajouter-utilisateur") {
      const d = await api("syncmaison/ajouter-utilisateur", v);
      f.reset();
      toast(`Utilisateur ${v.nom} créé : ${d.dossier}`);
    } else if (f.dataset.form === "sm-ajouter") {
      infosSM = await api("syncmaison");
      const d = await api("syncmaison/ajouter", v);
      f.reset();
      if (d.qr) dialogueCode(v.nom, d, false);
      else if (d.code) dialogueAndroid(v.nom, d.code, d.minutes);
      else dialoguePC(v.nom, d.jeton, false);
      return;
    }
    rafraichir();
  } catch (err) { toast(err.message, true); }
});

// ---------------------------------------------------------------- départ
(async () => {
  await chargerLangue();
  surveillerTraductions();
  menuLangue();
  try {
    const d = await api("session");
    CSRF = d.csrf;
    demarrer();
  } catch { afficherConnexion(); }
})();
