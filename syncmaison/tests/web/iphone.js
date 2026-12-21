// Joue l'app iPhone dans Chromium (Playwright) : approbation, lecture d'un fichier chiffré, envoi d'une photo
// chiffrée, ouverture d'un coffre. Utilisé par tests/test_app_iphone.py.
const {chromium} = require("playwright");
const [url, jeton, phraseCoffre] = process.argv.slice(2);
let page, sortie = {};
(async () => {
  const navigateur = await chromium.launch();
  page = await navigateur.newPage({acceptDownloads: true, viewport: {width: 390, height: 844}, locale: "fr-CA"});
  page.on("pageerror", e => { sortie.erreurs = (sortie.erreurs || []).concat(String(e)); });
  await page.goto(url + "/app#j=" + jeton);
  await page.waitForSelector("#nav:not([hidden])");
  // 1. Demander l'accès et attendre l'approbation (faite par le PC dans le test Python).
  await page.click('nav button[data-v="reglages"]');
  await page.click('#chiffrement button:has-text("Demander")', {timeout: 15000});
  await page.waitForSelector("#chiffrement b", {timeout: 15000});
  sortie.code = await page.textContent("#chiffrement b");
  await page.waitForSelector('#chiffrement:has-text("cet appareil a la clé")', {timeout: 30000});
  // 2. Lire un fichier chiffré de Documents.
  await page.click('nav button[data-v="fichiers"]');
  await page.selectOption("#dossier", "documents");
  await page.click('#liste li:has-text("Banque")', {timeout: 15000});
  await page.click('#liste li:has-text("relevé.txt")');
  await page.click('#apercu button:has-text("Ouvrir")');
  await page.waitForSelector("#apercu a.bouton", {timeout: 15000});
  const [telechargement] = await Promise.all([page.waitForEvent("download"), page.click("#apercu a.bouton")]);
  sortie.contenu = require("fs").readFileSync(await telechargement.path(), "utf8");
  // 3. Envoyer une photo (chiffrée ici).
  await page.click('nav button[data-v="photos"]');
  await page.setInputFiles("#photos", {name: "Été.jpg", mimeType: "image/jpeg", buffer: Buffer.alloc(150000, 7)});
  await page.waitForSelector('#etat-photos:has-text("1")', {timeout: 30000});
  sortie.photos = await page.textContent("#etat-photos");
  // 4. Ouvrir un coffre avec sa phrase et voir son fichier.
  await page.click('nav button[data-v="reglages"]');
  await page.click('#coffres button:has-text("Ouvrir")', {timeout: 15000});
  await page.fill("#coffre-form input", phraseCoffre);
  await page.click('#coffre-form button:has-text("Ouvrir")');
  await page.waitForSelector('#coffres:has-text("Mes papiers")', {timeout: 60000});
  await page.click('nav button[data-v="fichiers"]');
  const id = await page.evaluate(() => [...document.querySelectorAll("#dossier option")].find(o => o.textContent.includes("Mes papiers")).value);
  await page.selectOption("#dossier", id);
  await page.waitForSelector('#liste li:has-text("passeport.txt")', {timeout: 15000});
  sortie.coffre = true;
  // 5. Langue.
  await page.click('nav button[data-v="reglages"]');
  await page.selectOption("#langue", "en");
  await page.waitForSelector('nav button:has-text("Settings")', {timeout: 15000});
  sortie.langue = true;
  console.log(JSON.stringify(sortie));
  await navigateur.close();
})().catch(async e => {
  console.error(e, JSON.stringify(sortie));
  if (page) console.error("ÉCRAN :", await page.evaluate(() => document.querySelector("main").innerText).catch(() => ""));
  process.exit(1);
});
