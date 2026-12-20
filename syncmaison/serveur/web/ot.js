// Transformation opérationnelle (même format que le serveur) : entier > 0 garder, texte insérer, entier < 0 effacer.
const OT = (() => {
  const estIns = c => typeof c === "string", estGarde = c => typeof c === "number" && c > 0, estEff = c => typeof c === "number" && c < 0;
  function norm(op) {
    const s = [];
    for (const c of op) {
      if (c === 0 || c === "") continue;
      if (estIns(c)) {
        if (s.length && estEff(s[s.length - 1])) {
          if (s.length >= 2 && estIns(s[s.length - 2])) s[s.length - 2] += c; else s.splice(s.length - 1, 0, c);
        } else if (s.length && estIns(s[s.length - 1])) s[s.length - 1] += c; else s.push(c);
      } else if (s.length && typeof s[s.length - 1] === "number" && (s[s.length - 1] > 0) === (c > 0)) s[s.length - 1] += c;
      else s.push(c);
    }
    return s;
  }
  function longueurs(op) {
    let a = 0, b = 0;
    for (const c of op) { if (estIns(c)) b += c.length; else if (c > 0) { a += c; b += c; } else a -= c; }
    return [a, b];
  }
  function appliquer(t, op) {
    if (longueurs(op)[0] !== t.length) throw new Error("longueur");
    let i = 0, s = "";
    for (const c of op) { if (estIns(c)) s += c; else if (c > 0) { s += t.slice(i, i + c); i += c; } else i -= c; }
    return s;
  }
  function transformer(a, b) {
    if (longueurs(a)[0] !== longueurs(b)[0]) throw new Error("incompatibles");
    const a1 = [], b1 = []; let ia = 0, ib = 0, ca = a[0], cb = b[0];
    while (ca !== undefined || cb !== undefined) {
      if (estIns(ca)) { a1.push(ca); b1.push(ca.length); ca = a[++ia]; continue; }
      if (estIns(cb)) { a1.push(cb.length); b1.push(cb); cb = b[++ib]; continue; }
      if (ca === undefined || cb === undefined) throw new Error("trop court");
      let m;
      if (ca > 0 && cb > 0) { m = Math.min(ca, cb); a1.push(m); b1.push(m); ca -= m; cb -= m; }
      else if (ca < 0 && cb < 0) { m = Math.min(-ca, -cb); ca += m; cb += m; }
      else if (ca < 0 && cb > 0) { m = Math.min(-ca, cb); a1.push(-m); ca += m; cb -= m; }
      else { m = Math.min(ca, -cb); b1.push(-m); ca -= m; cb += m; }
      if (ca === 0) ca = a[++ia];
      if (cb === 0) cb = b[++ib];
    }
    return [norm(a1), norm(b1)];
  }
  function composer(a, b) {
    if (longueurs(a)[1] !== longueurs(b)[0]) throw new Error("composer");
    const r = []; let i1 = 0, i2 = 0, o1 = a[0], o2 = b[0];
    while (o1 !== undefined || o2 !== undefined) {
      if (estEff(o1)) { r.push(o1); o1 = a[++i1]; continue; }
      if (estIns(o2)) { r.push(o2); o2 = b[++i2]; continue; }
      if (o1 === undefined || o2 === undefined) throw new Error("composer");
      if (estGarde(o1) && estGarde(o2)) {
        const m = Math.min(o1, o2); r.push(m); o1 -= m; o2 -= m;
        if (!o1) o1 = a[++i1]; if (!o2) o2 = b[++i2];
      } else if (estIns(o1) && estEff(o2)) {
        if (o1.length > -o2) { o1 = o1.slice(-o2); o2 = b[++i2]; }
        else if (o1.length === -o2) { o1 = a[++i1]; o2 = b[++i2]; }
        else { o2 += o1.length; o1 = a[++i1]; }
      } else if (estIns(o1) && estGarde(o2)) {
        if (o1.length > o2) { r.push(o1.slice(0, o2)); o1 = o1.slice(o2); o2 = b[++i2]; }
        else if (o1.length === o2) { r.push(o1); o1 = a[++i1]; o2 = b[++i2]; }
        else { r.push(o1); o2 -= o1.length; o1 = a[++i1]; }
      } else {  // garder / effacer
        if (o1 > -o2) { r.push(o2); o1 += o2; o2 = b[++i2]; }
        else if (o1 === -o2) { r.push(o2); o1 = a[++i1]; o2 = b[++i2]; }
        else { r.push(-o1); o2 += o1; o1 = a[++i1]; }
      }
    }
    return norm(r);
  }
  const haut = c => c >= 0xD800 && c <= 0xDBFF;
  function difference(avant, apres) {
    let p = 0; const n = avant.length, m = apres.length;
    while (p < n && p < m && avant.charCodeAt(p) === apres.charCodeAt(p)) p++;
    if (p > 0 && haut(avant.charCodeAt(p - 1))) p--;  // ne pas couper un émoji en deux
    let s = 0;
    while (s < n - p && s < m - p && avant.charCodeAt(n - 1 - s) === apres.charCodeAt(m - 1 - s)) s++;
    if (s > 0 && haut(avant.charCodeAt(n - s - 1)) && n - s - 1 >= p) s--;
    return norm([p, apres.slice(p, m - s), -(n - p - s), s]);
  }
  function position(op, pos) {  // où va le curseur après l'opération (texte inséré à sa place : il reste avant)
    let i = 0, d = 0;
    for (const c of op) {
      if (i > pos) break;
      if (estIns(c)) { if (i < pos) d += c.length; }
      else if (c > 0) i += c;
      else { const fin = i - c; if (i < pos) d -= Math.min(fin, pos) - i; i = fin; }
    }
    return pos + d;
  }
  return {norm, longueurs, appliquer, transformer, composer, difference, position};
})();
if (typeof module !== "undefined") module.exports = OT;
