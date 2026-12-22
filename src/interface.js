// Interface de Disparitor. Tout l'état est dans S ; les calculs lourds sont faits par travail.js dans un Web Worker.
import { scene } from './exemple.js';

const $ = (id) => document.getElementById(id), B = document.body;
const COULEURS = ['#c0392b', '#2563c9', '#0f8a5f', '#8e44ad', '#c2700a', '#0e7c91'];
const CLE = 'disparitor_v1';
const prefs = { outil: 'clic', taille: 40, marge: 6, margeVideo: 11, qualite: matchMedia('(pointer:coarse) and (max-width:860px)').matches ? 'rapide' : 'soigne', sortie: 'entiere', format: 'png' };
try { const p = JSON.parse(localStorage.getItem(CLE)); for (const k in prefs) if (p && typeof p[k] === typeof prefs[k]) prefs[k] = p[k]; } catch { /* stockage absent : valeurs par défaut */ }
const retenir = () => { try { localStorage.setItem(CLE, JSON.stringify(prefs)); } catch { /* idem */ } };

const S = { type: null, nom: '', W: 0, H: 0, mw: 0, mh: 0, objets: [], actif: 0, i: 0, a: 0, b: 0, ts: [], vue: { z: 1, x: 0, y: 0 }, hist: [], futur: [], occupe: false, resultat: null, split: 0.5, methode: 'temporel', version: 0, bmp: null };

/* ---------- Messages ---------- */
let minuteur;
function annoncer(t, duree = 7000) { const a = $('annonce'); a.firstElementChild.textContent = t; a.hidden = false; clearTimeout(minuteur); if (duree) minuteur = setTimeout(() => (a.hidden = true), duree); }
$('annonce').lastElementChild.onclick = () => ($('annonce').hidden = true);
function expliquer(e) {
  const m = String(e?.message || e);
  if (m === 'ANNULE') return 'Opération arrêtée. Votre sélection est conservée.';
  if (m.startsWith('CODEC')) return `Ce navigateur ne sait pas lire cette vidéo (format ${m.split(':')[1]}). Ouvrez Disparitor dans une version récente de Chrome, Edge ou Safari, ou convertissez la vidéo en MP4 H.264.`;
  if (/^LECTURE:|I\/O read|could not be read/i.test(m)) return "Le navigateur n'arrive pas à lire ce fichier. S'il est sur iCloud ou sur un disque externe, copiez-le d'abord sur le Bureau, puis rouvrez-le.";
  if (m === 'SANS_VIDEO') return "Ce fichier ne contient pas d'image vidéo.";
  if (m === 'RIEN') return "Rien n'est sélectionné sur ce passage. Désignez d'abord l'objet à effacer.";
  if (m === 'ENCODEUR') return 'Ce navigateur ne sait pas enregistrer de vidéo. Essayez avec Chrome ou Edge.';
  if (/VideoDecoder|unsupported or unrecognizable/i.test(m)) return "Cette vidéo n'est pas lisible ici. Essayez un fichier MP4, MOV ou WebM dans Chrome, Edge ou Safari récent.";
  if (/memory|alloc/i.test(m)) return 'La mémoire est insuffisante. Choisissez un passage plus court ou la qualité Rapide.';
  return `L'opération a échoué : ${m}`;
}

/* ---------- Fil de calcul ---------- */
let W, num = 0; const appels = new Map(); let surProgres = null;
function octetsDe(b64) {
  if (Uint8Array.fromBase64) return Uint8Array.fromBase64(b64);
  const s = atob(b64), u = new Uint8Array(s.length); for (let i = 0; i < s.length; i++) u[i] = s.charCodeAt(i); return u;
}
const chargee = new Promise((r) => (document.readyState === 'complete' ? r() : addEventListener('load', r)));
async function fournir(nom) {
  try {
    await chargee; let u;
    if (window.RESSOURCES?.[nom]) { // version en ligne : fichiers séparés
      const l = await Promise.all(window.RESSOURCES[nom].map(async (f) => { const r = await fetch(f); if (!r.ok) throw new Error(f); return new Uint8Array(await r.arrayBuffer()); }));
      u = new Uint8Array(l.reduce((n, x) => n + x.length, 0)); let p = 0; for (const x of l) { u.set(x, p); p += x.length; }
      if (u[0] !== 0x1f) u = octetsDe(new TextDecoder().decode(u).trim());
    } else u = octetsDe($('r-' + nom).textContent.trim());
    W.postMessage({ ressource: nom, octets: u }, [u.buffer]);
  } catch (e) { console.error(e); W.postMessage({ ressource: nom }); }
}
/** Lit un fichier ou décode une image pour le fil de calcul, quand le navigateur le lui interdit (WebKit en file://). */
async function servir({ n, genre, blob, debut, fin }) {
  try { const r = await (genre === 'image' ? createImageBitmap(blob) : blob.slice(debut, fin).arrayBuffer()); W.postMessage({ service: n, r }, [r]); }
  catch (e) { W.postMessage({ service: n, erreur: `LECTURE:${e.message || e}` }); }
}
function demarrer() {
  const code = URL.createObjectURL(new Blob([$('r-travail').textContent], { type: 'text/javascript' })); W = new Worker(code);
  W.onmessage = ({ data }) => {
    if (data.evt === 'besoin') fournir(data.nom);
    else if (data.evt === 'service') servir(data);
    else if (data.evt === 'aide') { const perdue = () => W.postMessage({ aidePerdue: true }); try { const A = new Worker(code, { name: 'aide' }); A.onerror = perdue; A.postMessage({ port: data.port }, [data.port]); } catch { perdue(); } }
    else if (data.evt === 'progres') surProgres?.(data);
    else if (data.id) { const a = appels.get(data.id); appels.delete(data.id); data.erreur ? a.ko(new Error(data.erreur)) : a.ok(data.r); }
  };
  W.onerror = (e) => { console.error(e.message); for (const a of appels.values()) a.ko(new Error(e.message || 'fil de calcul indisponible')); appels.clear(); };
}
const demander = (action, args, tr = []) => new Promise((ok, ko) => { const id = ++num; appels.set(id, { ok, ko }); W.postMessage({ id, action, args }, tr); });

const ETAPES = { lecture: 'Lecture du passage', suivi: "Suivi de l'objet", camera: 'Analyse du mouvement de caméra', fond: 'Reconstruction du décor', ecriture: 'Écriture de la vidéo', effacement: 'Reconstruction du décor' };
const duree = (s) => (s < 60 ? `${Math.max(1, Math.round(s))} s` : `${Math.floor(s / 60)} min ${String(Math.round(s % 60)).padStart(2, '0')}`);
async function occuper(titre, f) {
  if (S.occupe) return; S.occupe = true; pause(); W.postMessage({ reprendre: true });
  const b = $('t-barre'); $('t-titre').textContent = titre; $('t-detail').textContent = ''; b.removeAttribute('value'); $('apercu').hidden = true; $('t-stop').disabled = false; $('travail').hidden = false; actualiser();
  surProgres = (d) => {
    $('t-titre').textContent = ETAPES[d.etape] || titre; if (d.part > 0) b.value = d.part; else b.removeAttribute('value');
    $('t-detail').textContent = d.restant > 1 && d.part > 0.02 ? `encore ${duree(d.restant)} environ` : d.part > 0 ? `${Math.round(d.part * 100)} %` : d.etape === 'effacement' && S.gpu === false && prefs.qualite === 'soigne' ? 'Sans accélération graphique, comptez une dizaine de secondes' : '';
    if (d.apercu) { const c = $('apercu'); c.width = d.apercu.width; c.height = d.apercu.height; c.getContext('2d').drawImage(d.apercu, 0, 0); c.hidden = false; }
  };
  try { return await f(); } catch (e) { annoncer(expliquer(e)); } finally { S.occupe = false; surProgres = null; $('travail').hidden = true; actualiser(); }
}
$('t-stop').onclick = () => { W.postMessage({ annuler: true }); $('t-stop').disabled = true; $('t-detail').textContent = 'Arrêt en cours'; };

/* ---------- Masques ---------- */
const objet = () => S.objets[S.actif];
function masqueDe(o, i) {
  if (o.cles.has(i)) return o.cles.get(i);
  if (S.type === 'image') return null;
  if (i < S.a || i > S.b) return null;
  if (o.fixe) { let m = null; for (const k of [...o.cles.keys()].sort((p, q) => p - q)) if (!m || k <= i) m = o.cles.get(k); return m; }
  const p = o.piste; if (!p || i < p.a || i > p.b) return null; const e = p.l[i - p.a]; if (!e) return null;
  const m = new Uint8Array(S.mw * S.mh), sx = p.w / S.mw, sy = p.h / S.mh;
  for (let y = Math.floor(e.y / sy); y < Math.min(S.mh, (e.y + e.h) / sy); y++) for (let x = Math.floor(e.x / sx); x < Math.min(S.mw, (e.x + e.w) / sx); x++) { const u = ((x + 0.5) * sx | 0) - e.x, v = ((y + 0.5) * sy | 0) - e.y; if (u >= 0 && v >= 0 && u < e.w && v < e.h && e.d[v * e.w + u]) m[y * S.mw + x] = 1; }
  return m;
}
const nonVide = (m) => !!m && m.includes(1);
const calques = new Map(); // un canevas par objet pour l'image affichée
function toileDe(w, h) { const c = document.createElement('canvas'); c.width = w; c.height = h; return c; }
function versCalque(m) {
  const c = toileDe(S.mw, S.mh); if (!m) return c; const x = c.getContext('2d', { willReadFrequently: true }), d = x.createImageData(S.mw, S.mh);
  for (let i = 0; i < m.length; i++) if (m[i]) d.data[i * 4 + 3] = 255; x.putImageData(d, 0, 0); return c;
}
function depuisCalque(c) { const d = c.getContext('2d', { willReadFrequently: true }).getImageData(0, 0, S.mw, S.mh).data, m = new Uint8Array(S.mw * S.mh); for (let i = 0; i < m.length; i++) m[i] = d[i * 4 + 3] > 127 ? 1 : 0; return m; }
function refaireCalques() { calques.clear(); for (const o of S.objets) calques.set(o.id, versCalque(masqueDe(o, S.i))); teintes.clear(); dessiner(); }
function hachure(coul) { const c = toileDe(12, 12), x = c.getContext('2d'); x.fillStyle = coul + '80'; x.fillRect(0, 0, 12, 12); x.strokeStyle = '#ffffff80'; x.lineWidth = 2; for (const d of [-12, 0, 12]) { x.beginPath(); x.moveTo(d, 12); x.lineTo(d + 12, 0); x.stroke(); } return c; }
const motifs = new Map(), teintes = new Map();
function teinte(o) {
  if (teintes.has(o.id)) return teintes.get(o.id);
  const c = toileDe(S.mw, S.mh), x = c.getContext('2d'); x.drawImage(calques.get(o.id), 0, 0); x.globalCompositeOperation = 'source-in';
  if (!motifs.has(o.couleur)) motifs.set(o.couleur, hachure(o.couleur)); x.fillStyle = x.createPattern(motifs.get(o.couleur), 'repeat'); x.fillRect(0, 0, S.mw, S.mh); teintes.set(o.id, c); return c;
}
function poserMasque(m, avant = masqueBrut()) { // enregistre une modification de la sélection de l'objet actif
  const o = objet(), i = S.i; pousser({ genre: 'sel', id: o.id, i, avant, apres: m });
  appliquerSel(o, i, m);
}
const masqueBrut = () => objet().cles.get(S.i) || null;
function appliquerSel(o, i, m) { if (m) o.cles.set(i, m); else o.cles.delete(i); o.aJour = false; if (!o.cles.size) o.piste = null; refaireCalques(); actualiser(); }
function pousser(e) { S.hist.push(e); if (S.hist.length > 40) S.hist.shift(); S.futur = []; }
async function voyager(de, vers, sens) {
  if (S.occupe || !de.length) return; const e = de.pop(); vers.push(e); $('tailles').hidden = true;
  if (e.genre === 'sel') { const o = S.objets.find((x) => x.id === e.id); if (!o) return actualiser(); S.actif = S.objets.indexOf(o); if (S.type === 'video' && S.i !== e.i) await aller(e.i); appliquerSel(o, e.i, sens < 0 ? e.avant : e.apres); }
  else { S.base.getContext('2d').putImageData(sens < 0 ? e.avant : e.apres, e.x, e.y); S.version++; appliquerSel(objet(), 0, sens < 0 ? e.sel : null); S.modifie += sens; actualiser(); }
}
const annuler = () => voyager(S.hist, S.futur, -1), refaire = () => voyager(S.futur, S.hist, 1);
$('b-annuler').onclick = annuler; $('b-refaire').onclick = refaire;

/* ---------- Dessin de la scène ---------- */
const T = $('toile'), tx = T.getContext('2d'); let prevu = false, curseur = null, trace = null;
function dessiner() { if (!prevu) { prevu = true; requestAnimationFrame(peindre); } }
const comparer = () => $('comparer').checked && (S.type === 'image' ? S.modifie > 0 : S.resultat);
function imageCourante() { if (S.type === 'image') return S.base; if (S.resultat) return VR; return lecture.actif && !VO.error ? VO : S.bmp; }
function originale() { if (S.type === 'image') return S.orig; return lecture.actif && !VO.error ? VO : S.bmp; }
function peindre() {
  prevu = false; const r = devicePixelRatio || 1, w = Math.round(T.clientWidth * r), h = Math.round(T.clientHeight * r);
  if (!w || !S.type) return; if (T.width !== w || T.height !== h) { T.width = w; T.height = h; }
  tx.setTransform(1, 0, 0, 1, 0, 0); tx.clearRect(0, 0, w, h);
  const { z, x, y } = S.vue; tx.setTransform(z * r, 0, 0, z * r, x * r, y * r); tx.imageSmoothingEnabled = z < 3; tx.imageSmoothingQuality = 'high';
  const im = imageCourante(); try { if (im) tx.drawImage(im, 0, 0, S.W, S.H); } catch { /* image vidéo pas encore prête */ }
  if (comparer()) {
    const o = originale(), l = S.W * S.split; tx.save(); tx.beginPath(); tx.rect(0, 0, l, S.H); tx.clip(); try { if (o) tx.drawImage(o, 0, 0, S.W, S.H); } catch { /* idem */ } tx.restore();
    tx.fillStyle = '#fff'; tx.fillRect(l - 1.5 / z, 0, 3 / z, S.H); const cy = Math.min(Math.max((T.clientHeight / 2 - y) / z, 0), S.H);
    tx.beginPath(); tx.arc(l, cy, 20 / z, 0, 7); tx.fill(); tx.strokeStyle = '#1e3a5f'; tx.lineWidth = 2.5 / z; tx.lineCap = tx.lineJoin = 'round'; const u = 1 / z;
    for (const s of [-1, 1]) { tx.beginPath(); tx.moveTo(l + s * 5 * u, cy - 6 * u); tx.lineTo(l + s * 11 * u, cy); tx.lineTo(l + s * 5 * u, cy + 6 * u); tx.stroke(); }
    tx.font = `700 ${14 / z}px "DM Sans",sans-serif`; tx.textBaseline = 'top';
    for (const [t, px, al] of [['Avant', l - 14 / z, 'right'], ['Après', l + 14 / z, 'left']]) { tx.textAlign = al; tx.lineWidth = 4 / z; tx.strokeStyle = '#1e3a5fcc'; tx.strokeText(t, px, 12 / z); tx.fillStyle = '#fff'; tx.fillText(t, px, 12 / z); }
  }
  if (!S.resultat) for (const o of S.objets) if (calques.has(o.id)) { tx.globalAlpha = o === objet() ? 1 : 0.6; tx.drawImage(teinte(o), 0, 0, S.W, S.H); tx.globalAlpha = 1; }
  if (trace?.genre === 'rect' || trace?.genre === 'lasso') {
    tx.lineWidth = 2 / z; tx.beginPath();
    if (trace.genre === 'rect') { const [p, q] = [trace.pts[0], trace.pts[trace.pts.length - 1]]; tx.rect(p[0], p[1], q[0] - p[0], q[1] - p[1]); } else { trace.pts.forEach((p, i) => (i ? tx.lineTo(p[0], p[1]) : tx.moveTo(p[0], p[1]))); }
    tx.strokeStyle = '#fff'; tx.stroke(); tx.setLineDash([6 / z, 5 / z]); tx.strokeStyle = objet().couleur; tx.stroke(); tx.setLineDash([]);
  }
  if (curseur && (prefs.outil === 'pinceau' || prefs.outil === 'gomme') && !S.resultat && !S.occupe) { const ra = prefs.taille / 2 / z; tx.beginPath(); tx.arc(curseur[0], curseur[1], ra, 0, 7); tx.lineWidth = 3 / z; tx.strokeStyle = '#1e3a5f'; tx.stroke(); tx.lineWidth = 1.2 / z; tx.strokeStyle = '#fff'; tx.stroke(); }
  $('z-ajuster').textContent = `${Math.round(z * 100)} %`;
}
function ajuster() { const w = T.clientWidth, h = T.clientHeight, m = innerWidth < 860 ? 10 : 28, z = Math.min((w - m * 2) / S.W, (h - m * 2) / S.H, 4); S.vue = { z, x: (w - S.W * z) / 2, y: (h - S.H * z) / 2, auto: true }; dessiner(); }
function zoomer(f, cx = T.clientWidth / 2, cy = T.clientHeight / 2) { const v = S.vue, z = Math.min(16, Math.max(0.02, v.z * f)); v.x = cx - ((cx - v.x) * z) / v.z; v.y = cy - ((cy - v.y) * z) / v.z; v.z = z; v.auto = false; dessiner(); }
new ResizeObserver(() => S.type && (S.vue.auto ? ajuster() : dessiner())).observe($('scene'));
$('z-plus').onclick = () => zoomer(1.3); $('z-moins').onclick = () => zoomer(1 / 1.3); $('z-ajuster').onclick = ajuster;
T.addEventListener('wheel', (e) => { e.preventDefault(); const r = T.getBoundingClientRect(); if (e.ctrlKey || !e.shiftKey) zoomer(Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.0015)), e.clientX - r.left, e.clientY - r.top); }, { passive: false });

/* ---------- Gestes ---------- */
const doigts = new Map(); let espace = false, geste = null;
const point = (e) => { const r = T.getBoundingClientRect(); return [(e.clientX - r.left - S.vue.x) / S.vue.z, (e.clientY - r.top - S.vue.y) / S.vue.z]; };
const versMasque = (p) => [(p[0] * S.mw) / S.W, (p[1] * S.mh) / S.H];
T.addEventListener('pointerdown', (e) => {
  if (S.occupe) return; document.activeElement?.blur(); T.setPointerCapture(e.pointerId); doigts.set(e.pointerId, [e.clientX, e.clientY]);
  if (doigts.size === 2) { if (trace?.calque) refaireCalques(); trace = null; const [a, b] = [...doigts.values()]; geste = { genre: 'pince', d: Math.hypot(a[0] - b[0], a[1] - b[1]), c: [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2] }; return; }
  const p = point(e);
  if (comparer() && Math.abs(p[0] - S.W * S.split) * S.vue.z < 26) { geste = { genre: 'split' }; return; }
  if (S.resultat || espace || prefs.outil === 'main' || e.button === 1) { geste = { genre: 'vue', p: [e.clientX, e.clientY] }; T.style.cursor = 'grabbing'; return; }
  if (S.type === 'video') { pause(); if (S.i < S.a || S.i > S.b) return annoncer("Cette image est hors du passage choisi. Élargissez le passage, ou placez le curseur entre les deux poignées rouges."); }
  $('tailles').hidden = true; const o = prefs.outil;
  if (o === 'pinceau' || o === 'gomme') { const c = calques.get(objet().id); trace = { genre: o, pts: [p], calque: c, avant: masqueBrut() }; coup(p, p); }
  else trace = { genre: o === 'lasso' ? 'lasso' : o === 'rect' ? 'rect' : 'clic', pts: [p], ex: e.clientX, ey: e.clientY };
  dessiner();
});
function coup(a, b) {
  const x = trace.calque.getContext('2d'), p = versMasque(a), q = versMasque(b); x.globalCompositeOperation = trace.genre === 'gomme' ? 'destination-out' : 'source-over';
  x.lineCap = x.lineJoin = 'round'; x.lineWidth = Math.max(1, (prefs.taille / S.vue.z) * (S.mw / S.W)); x.beginPath(); x.moveTo(p[0], p[1]); x.lineTo(q[0] + 0.01, q[1]); x.stroke(); teintes.delete(objet().id);
}
T.addEventListener('pointermove', (e) => {
  const p = point(e); curseur = e.pointerType === 'touch' ? null : p;
  if (doigts.has(e.pointerId)) doigts.set(e.pointerId, [e.clientX, e.clientY]);
  if (geste?.genre === 'pince' && doigts.size === 2) { const [a, b] = [...doigts.values()], d = Math.hypot(a[0] - b[0], a[1] - b[1]), c = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2], r = T.getBoundingClientRect(); S.vue.x += c[0] - geste.c[0]; S.vue.y += c[1] - geste.c[1]; zoomer(d / geste.d, c[0] - r.left, c[1] - r.top); geste.d = d; geste.c = c; return; }
  if (geste?.genre === 'split') { S.split = Math.min(1, Math.max(0, p[0] / S.W)); return dessiner(); }
  if (geste?.genre === 'vue') { S.vue.x += e.clientX - geste.p[0]; S.vue.y += e.clientY - geste.p[1]; S.vue.auto = false; geste.p = [e.clientX, e.clientY]; return dessiner(); }
  if (trace) {
    if (trace.genre === 'clic' && Math.hypot(e.clientX - trace.ex, e.clientY - trace.ey) > 9) { trace.genre = 'rect'; trace.auto = true; }
    const l = trace.pts[trace.pts.length - 1]; if (trace.calque) coup(l, p); trace.pts.push(p);
  } else T.style.cursor = comparer() && Math.abs(p[0] - S.W * S.split) * S.vue.z < 26 ? 'ew-resize' : S.resultat || prefs.outil === 'main' || espace ? 'grab' : prefs.outil === 'pinceau' || prefs.outil === 'gomme' ? 'none' : 'crosshair';
  dessiner();
});
T.addEventListener('pointerleave', () => { curseur = null; dessiner(); });
const lever = (e) => {
  doigts.delete(e.pointerId); if (geste) { if (!doigts.size) { geste = null; T.style.cursor = ''; } return; }
  const t = trace; trace = null; if (!t) return;
  if (e.type === 'pointercancel') return refaireCalques();
  if (t.calque) return poserMasque(depuisCalque(t.calque), t.avant);
  if (t.genre === 'clic') return cliquer(t.pts[0]);
  if (t.auto) return encadrer(t.pts[0], t.pts[t.pts.length - 1]);
  if (t.pts.length < 2) return dessiner();
  const c = calques.get(objet().id), x = c.getContext('2d'); x.globalCompositeOperation = 'source-over'; x.beginPath();
  const l = t.pts.map(versMasque); if (t.genre === 'rect') { const p = l[0], q = l[l.length - 1]; x.rect(p[0], p[1], q[0] - p[0], q[1] - p[1]); } else l.forEach((p, i) => (i ? x.lineTo(p[0], p[1]) : x.moveTo(p[0], p[1])));
  x.fill(); poserMasque(depuisCalque(c));
};
T.addEventListener('pointerup', lever); T.addEventListener('pointercancel', lever);

/* ---------- Sélection au clic ---------- */
let candidats = null, enCours = false;
async function sourceIci() {
  const e = Math.min(1, 1024 / Math.max(S.W, S.H)), i = S.i, bitmap = await createImageBitmap(S.type === 'image' ? S.base : S.bmp, { resizeWidth: Math.round(S.W * e), resizeHeight: Math.round(S.H * e), resizeQuality: 'high' });
  return S.type === 'image' ? { type: 'image', cle: 'p' + S.version + S.nom, w: S.W, h: S.H, bitmap } : { type: 'video', i, bitmap };
}
// L'image affichée est analysée d'avance : au premier clic, le contour arrive presque tout de suite.
let attenteIA = 0;
function anticiper(delai = 700, loin = true) {
  clearTimeout(attenteIA); if (!S.type || !pretIA) return;
  attenteIA = setTimeout(async () => { if (S.occupe || S.resultat || lecture.actif || enCours || prefs.outil !== 'clic' || (S.type === 'video' && !S.bmp)) return; try { const source = await sourceIci(); await demander('preparer', { source: { ...source, loin } }, [source.bitmap]); } catch { /* le clic refera l'analyse */ } }, delai);
}
let pretIA = false;
async function segmenter(points, choisir) {
  if (enCours) return; enCours = true; aide('Je cherche les contours…'); const o = objet(), i = S.i, avant = masqueBrut(), depart = masqueDe(o, i);
  try {
    const source = await sourceIci(), l = await demander('selectionner', { source, points, W: S.mw, H: S.mh }, [source.bitmap]);
    if (S.i !== i || objet() !== o) return;
    candidats = { l, depart, avant }; const t = choisir(l); retenirCandidat(t, true); $('tailles').hidden = points.length > 1;
  } catch (e) { annoncer(expliquer(e)); } finally { enCours = false; actualiser(); }
}
function retenirCandidat(t, nouveau) {
  const { l, depart, avant } = candidats, m = l[t].masque.slice(); if (depart) for (let k = 0; k < m.length; k++) if (depart[k]) m[k] = 1;
  if (!nouveau) S.hist.pop(); poserMasque(m, avant); $('tailles').querySelectorAll('button').forEach((b, k) => b.setAttribute('aria-pressed', k === t));
}
$('tailles').onclick = (e) => { const b = e.target.closest('button'); if (b && candidats) retenirCandidat(+b.dataset.t, false); };
function cliquer(p) {
  if (p[0] < 0 || p[1] < 0 || p[0] >= S.W || p[1] >= S.H) return;
  const m = masqueDe(objet(), S.i), q = versMasque(p).map(Math.floor), s = q[1] * S.mw + q[0];
  if (m?.[s]) { // clic sur une zone déjà choisie : on la retire
    const n = m.slice(), pile = [s]; n[s] = 0;
    while (pile.length) { const k = pile.pop(), x = k % S.mw; for (const j of [x ? k - 1 : -1, x < S.mw - 1 ? k + 1 : -1, k - S.mw, k + S.mw]) if (n[j]) { n[j] = 0; pile.push(j); } }
    return poserMasque(nonVide(n) || S.type === 'video' && objet().piste ? n : null);
  }
  const tot = S.mw * S.mh;
  segmenter([[p[0], p[1], 1]], (l) => { let t = -1; l.forEach((c, k) => { if (c.score > 0.7 && c.aire < tot * 0.45 && c.aire > 0) t = k; }); return t >= 0 ? t : l.reduce((a, c, k) => (c.aire > 0 && c.aire < tot * 0.7 && c.score > (l[a]?.score || 0) ? k : a), 0); });
}
function encadrer(p, q) {
  const c = [Math.min(p[0], q[0]), Math.min(p[1], q[1]), Math.max(p[0], q[0]), Math.max(p[1], q[1])], a = (c[2] - c[0]) * (c[3] - c[1]) * (S.mw / S.W) ** 2;
  segmenter([[c[0], c[1], 2], [c[2], c[3], 3]], (l) => l.reduce((t, r, k) => { const n = (x) => x.score - (x.aire < a * 0.15 ? 0.4 : 0); return n(r) > n(l[t]) ? k : t; }, 0));
}

/* ---------- Ouverture ---------- */
function vuAtelier() { B.dataset.vue = 'atelier'; B.dataset.type = S.type; delete B.dataset.etape; $('nom-fichier').textContent = S.nom; S.vue.auto = true; requestAnimationFrame(ajuster); }
function nouvelObjet(actif = true) { const id = (S.objets.at(-1)?.id || 0) + 1; S.objets.push({ id, nom: `Objet ${id}`, couleur: COULEURS[(id - 1) % COULEURS.length], fixe: false, cles: new Map(), piste: null, aJour: false }); if (actif) S.actif = S.objets.length - 1; }
function remettre(type, nom, w, h) {
  pause(); libererResultat(); if (S.url) URL.revokeObjectURL(S.url); S.url = null; S.jeton = (S.jeton || 0) + 1;
  const e = Math.min(1, (type === 'image' ? 1600 : 960) / Math.max(w, h));
  Object.assign(S, { type, nom, W: w, H: h, mw: Math.max(2, Math.round(w * e)), mh: Math.max(2, Math.round(h * e)), objets: [], actif: 0, i: 0, hist: [], futur: [], modifie: 0, version: S.version + 1, base: null, orig: null, bmp: null }); $('comparer').checked = false; nouvelObjet(); $('tailles').hidden = true;
}
async function ouvrir(f) {
  if (S.occupe) return; if (!f) return; $('annonce').hidden = true;
  const video = f.type.startsWith('video/') || /\.(mkv|mov|mp4|webm|m4v|ts|avi)$/i.test(f.name);
  if (video) return ouvrirVideo(f);
  let b; try { b = await createImageBitmap(f, { imageOrientation: 'from-image' }); } catch { return annoncer(/\.(heic|heif)$/i.test(f.name) ? "Ce navigateur ne lit pas les photos HEIC. Ouvrez Disparitor dans Safari, ou enregistrez la photo en JPEG." : "Ce fichier n'est ni une image ni une vidéo que je sais lire. Essayez un JPEG, un PNG, un MP4 ou un MOV."); }
  ouvrirImage(b, f.name || 'image collée');
}
function ouvrirImage(b, nom) {
  const e = Math.min(1, 8192 / Math.max(b.width, b.height)), w = Math.round(b.width * e), h = Math.round(b.height * e); demander('fermerVideo').catch(() => {});
  remettre('image', nom, w, h); S.base = toileDe(w, h); S.base.getContext('2d', { willReadFrequently: true }).drawImage(b, 0, 0, w, h); S.orig = toileDe(w, h); S.orig.getContext('2d').drawImage(S.base, 0, 0); vuAtelier(); refaireCalques(); actualiser(); chauffer();
}
const VO = document.createElement('video'), VR = document.createElement('video'); for (const v of [VO, VR]) { v.playsInline = true; v.preload = 'auto'; } VO.muted = false;
async function ouvrirVideo(f) {
  annoncer('Ouverture de la vidéo…', 0); let r;
  try { r = await demander('ouvrirVideo', { fichier: f }); } catch (e) { return annoncer(expliquer(e), 12000); }
  $('annonce').hidden = true; remettre('video', f.name, r.w, r.h); S.ts = r.ts; S.duree = r.duree; S.ips = r.ips; S.son = r.son; S.a = 0; S.b = Math.min(r.ts.length - 1, limite()); S.url = URL.createObjectURL(f); VO.src = S.url;
  $('l-son').hidden = !r.son; vuAtelier(); refaireCalques(); await aller(0); actualiser(); chauffer(); vignettes();
  if (S.b < r.ts.length - 1) annoncer(`Le passage à traiter est limité à ${duree(S.ts[S.b] - S.ts[0])} à la fois. Déplacez les poignées rouges pour choisir lequel.`, 9000);
}
const limite = () => 1500 - 1;
let chaud = false;
function chauffer() {
  if (chaud) return anticiper(50, false); chaud = true;
  demander('prechauffer', { noms: ['sam_dec', 'sam_enc'] }).then((r) => { S.gpu = r.gpu; pretIA = true; actualiser(); anticiper(0, false); return demander('prechauffer', { noms: [prefs.qualite === 'soigne' ? 'lama' : 'migan'] }); })
    .catch((e) => { chaud = false; annoncer(`Les modèles d'IA n'ont pas pu démarrer : ${e.message}`, 0); });
}
const choisir = () => { if (!S.occupe) { $('fichier').value = ''; $('fichier').click(); } };
$('depot').onclick = $('b-ouvrir').onclick = choisir; $('fichier').onchange = (e) => ouvrir(e.target.files[0]);
$('b-accueil').onclick = () => { if (!S.occupe) { pause(); delete B.dataset.type; B.dataset.vue = B.dataset.vue === 'accueil' && S.type ? 'atelier' : 'accueil'; if (B.dataset.vue === 'atelier') B.dataset.type = S.type; } };
let profondeur = 0; addEventListener('dragenter', (e) => { e.preventDefault(); profondeur++; $('survol').hidden = false; }); addEventListener('dragleave', () => { if (--profondeur <= 0) { profondeur = 0; $('survol').hidden = true; } }); addEventListener('dragover', (e) => e.preventDefault());
addEventListener('drop', (e) => { e.preventDefault(); profondeur = 0; $('survol').hidden = true; ouvrir(e.dataTransfer.files[0]); });
addEventListener('paste', (e) => { const f = [...(e.clipboardData?.files || [])][0]; if (f) ouvrir(f); });
addEventListener('beforeunload', (e) => { if (S.occupe) e.preventDefault(); });
$('b-exemple').onclick = () => { const i = new Image(); i.onload = () => { const c = toileDe(1200, 1000); c.getContext('2d').drawImage(i, 0, 0, 1200, 1000); ouvrirImage(c, 'exemple-plage.png'); }; i.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(scene(true).replace('<svg ', '<svg width="1200" height="1000" ')); };

/* ---------- Vidéo : navigation ---------- */
const lecture = { actif: false }; let demande = null, enVol = false;
const etendue = () => (S.resultat?.sortie === 'extrait' ? [S.resultat.a, S.resultat.b] : [0, S.ts.length - 1]);
const indexA = (t) => { let a = 0, b = S.ts.length - 1; while (a < b) { const m = (a + b + 1) >> 1; if (S.ts[m] <= t + 1e-3) a = m; else b = m - 1; } return a; };
const heure = (t) => { t = Math.max(0, t); return `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, '0')},${Math.floor((t % 1) * 10)}`; };
async function aller(i) {
  const [p, q] = etendue(); S.i = i = Math.min(q, Math.max(p, i)); barreTemps(); if (S.resultat) VR.currentTime = S.ts[i] - S.resultat.t0 + 0.4 / S.ips;
  demande = i; if (enVol) return; enVol = true; const j = S.jeton;
  try { while (demande !== null) { const k = demande; demande = null; const r = await demander('imageVideo', { i: k, max: 1920 }); if (j !== S.jeton) return r.bitmap.close(); S.bmp?.close?.(); S.bmp = r.bitmap; if (k === S.i) { refaireCalques(); anticiper(); } else dessiner(); } } catch (e) { annoncer(expliquer(e)); } finally { enVol = false; }
}
VR.addEventListener('seeked', dessiner); VR.addEventListener('loadeddata', dessiner);
async function lire() {
  if (S.type !== 'video' || S.occupe) return; if (lecture.actif) return pause();
  const [p, q] = etendue(), fin = !S.resultat && S.i >= S.a && S.i < S.b ? S.b : q; if (S.i >= q) S.i = p; $('tailles').hidden = true;
  const V = S.resultat ? VR : VO, dt = S.resultat ? S.resultat.t0 : 0; VO.muted = !!S.resultat; VO.currentTime = S.ts[S.i] + 1e-3; if (S.resultat) VR.currentTime = S.ts[S.i] - dt + 1e-3;
  lecture.actif = true; actualiser();
  try { await V.play(); if (S.resultat) VO.play().catch(() => {}); } catch { lecture.actif = false; actualiser(); return annoncer('Ce navigateur ne peut pas lire ce format en continu. Utilisez les flèches pour avancer image par image.'); }
  const pas = () => { if (!lecture.actif) return; const t = V.currentTime + dt, i = indexA(t); if (S.resultat && Math.abs(VO.currentTime - t) > 0.07 && !VO.seeking) VO.currentTime = t + 0.02;
    if (i !== S.i) { S.i = i; barreTemps(); if (!S.resultat) refaireCalques(); } dessiner(); if (i >= fin || V.ended) return pause(); requestAnimationFrame(pas); };
  pas();
}
function pause() { if (!lecture.actif) return; lecture.actif = false; VO.pause(); VR.pause(); aller(S.i); actualiser(); }
$('b-lire').onclick = lire; $('b-prec').onclick = () => { pause(); aller(S.i - 1); }; $('b-suiv').onclick = () => { pause(); aller(S.i + 1); };
const pos = (i) => { const [p, q] = etendue(), t0 = S.ts[p], t1 = S.ts[q]; return t1 > t0 ? ((S.ts[i] - t0) / (t1 - t0)) * 100 : 0; };
function barreTemps() {
  if (S.type !== 'video') return; const [p, q] = etendue(); $('o-temps').textContent = `${heure(S.ts[S.i] - S.ts[p])} / ${heure(S.ts[q] - S.ts[p])}`; $('tete').style.left = pos(S.i) + '%'; if (S.resultat) return;
  const a = pos(S.a), b = pos(S.b); $('p-debut').style.left = a + '%'; $('p-fin').style.left = b + '%'; $('voile-g').style.width = a + '%'; $('voile-d').style.width = 100 - b + '%'; $('cadre').style.left = a + '%'; $('cadre').style.right = 100 - b + '%';
  $('o-passage').textContent = `Passage : ${duree(S.ts[S.b] - S.ts[S.a])}`; for (const [id, v] of [['p-debut', S.a], ['p-fin', S.b]]) { $(id).setAttribute('aria-valuemin', 0); $(id).setAttribute('aria-valuemax', S.ts.length - 1); $(id).setAttribute('aria-valuenow', v); $(id).setAttribute('aria-valuetext', heure(S.ts[v])); }
  $('reperes').replaceChildren(...S.objets.flatMap((o) => [...o.cles.keys()].map((k) => { const e = document.createElement('i'); e.style.left = pos(k) + '%'; e.style.background = o.couleur; return e; })));
}
function borner(quoi, i) {
  if (S.occupe || S.resultat) return; i = Math.min(S.ts.length - 1, Math.max(0, i));
  if (quoi === 'a') { S.a = Math.min(i, S.b); S.b = Math.min(S.b, S.a + limite()); } else { S.b = Math.max(i, S.a); S.a = Math.max(S.a, S.b - limite()); }
  for (const o of S.objets) o.aJour = false; barreTemps(); refaireCalques(); actualiser();
}
$('b-debut').onclick = () => borner('a', S.i); $('b-fin').onclick = () => borner('b', S.i);
{ const P = $('piste'); let prise = null; const idx = (e) => { const r = P.getBoundingClientRect(), [p, q] = etendue(); return indexA(S.ts[p] + Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)) * (S.ts[q] - S.ts[p]) + 0.4 / S.ips); };
  const bouge = (e) => { const i = idx(e); if (prise === 'tete') aller(i); else { borner(prise, i); aller(prise === 'a' ? S.a : S.b); } };
  P.addEventListener('pointerdown', (e) => { if (S.occupe) return; pause(); $('tailles').hidden = true; prise = e.target.id === 'p-debut' ? 'a' : e.target.id === 'p-fin' ? 'b' : 'tete'; P.setPointerCapture(e.pointerId); if (prise === 'tete') bouge(e); });
  P.addEventListener('pointermove', (e) => prise && bouge(e)); for (const t of ['pointerup', 'pointercancel']) P.addEventListener(t, () => (prise = null));
  for (const [id, q] of [['p-debut', 'a'], ['p-fin', 'b']]) $(id).addEventListener('keydown', (e) => { const d = { ArrowLeft: -1, ArrowRight: 1, PageDown: -10, PageUp: 10 }[e.key]; if (d) { e.preventDefault(); e.stopPropagation(); borner(q, S[q] + d); aller(S[q]); } }); }
async function vignettes() {
  const v = $('vignettes'), j = S.jeton, [a, b] = etendue(); v.replaceChildren(); const nb = Math.max(4, Math.round(v.clientWidth / Math.max(30, (60 * S.W) / S.H)));
  try { const l = await demander('vignettes', { nb, h: 60, a, b }); if (j !== S.jeton) return; v.replaceChildren(...l.map((m) => { const c = toileDe(m?.width || 1, 60); if (m) c.getContext('2d').drawImage(m, 0, 0); return c; })); } catch (e) { console.warn(e); }
}

/* ---------- Actions ---------- */
async function suivreObjets() {
  const objets = S.objets.filter((o) => [...o.cles.values()].some(nonVide)); if (!objets.length) throw new Error('RIEN');
  const hors = objets.find((o) => ![...o.cles.keys()].some((k) => k >= S.a && k <= S.b)); if (hors) throw new Error(`${hors.nom} n'est désigné sur aucune image du passage.`);
  const faire = objets.filter((o) => !o.aJour || !o.piste);
  if (faire.length) { const r = await demander('suivre', { a: S.a, b: S.b, objets: faire.map((o) => ({ fixe: o.fixe, pas: S.pas, cles: [...o.cles].map(([i, m]) => ({ i, m, w: S.mw, h: S.mh })) })) }); faire.forEach((o, k) => { o.piste = { a: S.a, b: S.b, w: r.w, h: r.h, l: r.masques[k] }; o.aJour = true; }); refaireCalques(); }
  return objets;
}
$('b-suivre').onclick = () => occuper("Suivi de l'objet", async () => { await suivreObjets(); setTimeout(() => annoncer("Suivi prêt. Lancez la lecture : si la zone colorée décroche, arrêtez-vous et corrigez-la au pinceau, puis relancez le suivi.", 10000)); });
$('b-effacer').onclick = effacer;
function effacer() {
  if (S.occupe || $('b-effacer').disabled) return; $('tailles').hidden = true;
  if (S.type === 'image') return occuper('Reconstruction du décor', async () => {
    const m = objet().cles.get(0), x = S.base.getContext('2d', { willReadFrequently: true }), px = x.getImageData(0, 0, S.W, S.H).data.buffer;
    const r = await demander('effacer', { px, w: S.W, h: S.H, masque: m, mw: S.mw, mh: S.mh, marge: (prefs.marge * S.mw) / 1000, qualite: prefs.qualite }, [px]);
    const avant = x.getImageData(r.x, r.y, r.w, r.h), apres = new ImageData(r.px, r.w, r.h); x.putImageData(apres, r.x, r.y); pousser({ genre: 'img', avant, apres, x: r.x, y: r.y, sel: m }); S.modifie++; S.version++; appliquerSel(objet(), 0, null);
  });
  occuper('Préparation', async () => {
    const o = await suivreObjets(), p = o[0].piste;
    const r = await demander('rendre', { a: S.a, b: S.b, masques: o.map((x) => x.piste.l), marge: (prefs.margeVideo * p.w) / 1000, methode: S.methode, qualite: prefs.qualite, sortie: prefs.sortie, sonGarde: $('son').checked });
    libererResultat(); S.resultat = { ...r, url: URL.createObjectURL(r.blob), sortie: prefs.sortie, a: S.a, b: S.b }; VR.src = S.resultat.url; B.dataset.etape = 'resultat'; $('comparer').checked = true; S.split = 0.5;
    $('r-texte').textContent = `Vidéo ${r.ext.toUpperCase()} de ${(r.blob.size / 1e6).toFixed(1).replace('.', ',')} Mo, ${S.W} × ${S.H}. Lancez la lecture et faites glisser la ligne pour comparer.${r.sonPerdu ? " Le son n'a pas pu être conservé dans ce format." : ''}`;
    await aller(S.a); vignettes(); requestAnimationFrame(ajuster);
  });
}
function libererResultat() { if (S.resultat) { VR.removeAttribute('src'); VR.load(); URL.revokeObjectURL(S.resultat.url); } S.resultat = null; delete B.dataset.etape; }
$('b-retour').onclick = () => { pause(); libererResultat(); $('comparer').checked = false; barreTemps(); refaireCalques(); vignettes(); actualiser(); requestAnimationFrame(ajuster); };
$('b-telecharger').onclick = async () => {
  let blob, ext; if (S.type === 'video') ({ blob, ext } = S.resultat); else { ext = prefs.format; let c = S.base; if (ext === 'jpg') { c = toileDe(S.W, S.H); const x = c.getContext('2d'); x.fillStyle = '#fff'; x.fillRect(0, 0, S.W, S.H); x.drawImage(S.base, 0, 0); } blob = await new Promise((r) => c.toBlob(r, ext === 'jpg' ? 'image/jpeg' : 'image/png', 0.95)); }
  const nom = `${S.nom.replace(/\.[^.]+$/, '')}-disparitor.${ext}`;
  if (window.claude?.use) { try { const d = await window.claude.use('downloads'); if (!d) throw new Error('indisponible ici'); await d.save({ filename: nom, data: blob }); } catch (e) { annoncer(`Le fichier n'a pas été enregistré : ${e.message || e}`); } return; }
  const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = nom; document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 60000); annoncer(`${nom} est dans vos téléchargements.`);
};
$('b-vider').onclick = () => { const o = objet(); if (S.type === 'video') { o.cles.clear(); o.piste = null; o.aJour = false; S.hist = S.hist.filter((e) => e.id !== o.id); S.futur = []; $('tailles').hidden = true; refaireCalques(); actualiser(); } else if (masqueBrut()) { $('tailles').hidden = true; poserMasque(null); } };
$('b-objet').onclick = () => { nouvelObjet(); $('tailles').hidden = true; refaireCalques(); actualiser(); };

/* ---------- Réglages et affichage ---------- */
const segment = (id, lire1, ecrire) => { const s = $(id); s.addEventListener('click', (e) => { const b = e.target.closest('button'); if (b && !S.occupe) { ecrire(b.dataset.v); actualiser(); } }); s.addEventListener('keydown', (e) => { if (/Arrow/.test(e.key)) { e.preventDefault(); e.stopPropagation(); const l = [...s.children], b = l[(l.indexOf(document.activeElement) + (/Right|Down/.test(e.key) ? 1 : l.length - 1)) % l.length]; b.focus(); b.click(); } }); segments.push([s, lire1]); };
const segments = [];
segment('mouvement', () => (objet()?.fixe ? 'fixe' : 'suivi'), (v) => { const o = objet(); o.fixe = v === 'fixe'; o.aJour = false; o.piste = null; refaireCalques(); });
segment('qualite', () => prefs.qualite, (v) => { prefs.qualite = v; retenir(); });
segment('sortie', () => prefs.sortie, (v) => { prefs.sortie = v; retenir(); });
$('taille').oninput = (e) => { prefs.taille = +e.target.value; retenir(); actualiser(); }; const cleMarge = () => (S.type === 'video' ? 'margeVideo' : 'marge'); $('marge').oninput = (e) => { prefs[cleMarge()] = +e.target.value; retenir(); actualiser(); };
$('methode').onchange = (e) => (S.methode = e.target.value); $('format').value = prefs.format; $('format').onchange = (e) => { prefs.format = e.target.value; retenir(); }; $('comparer').onchange = dessiner;
$('outils').onclick = (e) => { const b = e.target.closest('button'); if (b) outil(b.dataset.outil); };
function outil(o) { prefs.outil = o; retenir(); $('tailles').hidden = true; actualiser(); }
function aide(t) { $('aide').textContent = t; }
function actualiser() {
  if (!S.type) return; const v = S.type === 'video', o = objet(), sel = S.objets.some((x) => [...x.cles.values()].some(nonVide)), occ = S.occupe;
  document.querySelectorAll('[data-outil]').forEach((b) => { b.setAttribute('aria-pressed', b.dataset.outil === prefs.outil); b.disabled = occ; });
  for (const [s, f] of segments) for (const b of s.children) { b.setAttribute('aria-checked', b.dataset.v === f()); b.tabIndex = b.dataset.v === f() ? 0 : -1; }
  $('b-annuler').disabled = occ || !S.hist.length || !!S.resultat; $('b-refaire').disabled = occ || !S.futur.length || !!S.resultat; $('b-effacer').disabled = occ || !sel; $('b-suivre').disabled = occ || !sel; $('b-suivre').hidden = !v || S.objets.every((x) => x.fixe); $('b-ouvrir').disabled = occ; $('b-vider').hidden = !sel;
  $('b-effacer').textContent = v ? "Effacer dans la vidéo" : 'Effacer';
  document.querySelector('[data-si=taille]').hidden = !['pinceau', 'gomme'].includes(prefs.outil); $('taille').value = prefs.taille; $('o-taille').textContent = `${prefs.taille} px`; $('marge').value = $('o-marge').textContent = prefs[cleMarge()];
  if (!v) { $('telecharger').hidden = $('l-comparer').hidden = !S.modifie; } else $('telecharger').hidden = $('l-comparer').hidden = false;
  $('u-lire').setAttribute('href', lecture.actif ? '#i-pause' : '#i-play'); $('b-lire').setAttribute('aria-label', lecture.actif ? 'Pause' : 'Lire');
  if (v) {
    $('objets').replaceChildren(...S.objets.map((x, k) => { const li = document.createElement('li'), b = document.createElement('button'), i = document.createElement('i'), n = document.createElement('span'), s = document.createElement('small'); li.className = x === o ? 'actif' : ''; b.className = 'nom'; b.type = 'button'; b.setAttribute('aria-pressed', x === o); i.style.background = x.couleur; n.textContent = x.nom; s.textContent = !x.cles.size ? 'à désigner' : x.fixe ? 'fixe' : x.aJour ? 'suivi prêt' : 'désigné'; b.append(i, n, s); b.onclick = () => { S.actif = k; $('tailles').hidden = true; dessiner(); actualiser(); }; li.append(b);
      if (S.objets.length > 1) { const c = document.createElement('button'); c.type = 'button'; c.className = 'ico'; c.setAttribute('aria-label', `Retirer ${x.nom}`); c.innerHTML = '<svg><use href="#i-croix"/></svg>'; c.onclick = () => { S.objets.splice(k, 1); S.actif = Math.max(0, Math.min(S.actif, S.objets.length - 1)); S.hist = S.hist.filter((h) => h.id !== x.id); S.futur = []; refaireCalques(); actualiser(); }; li.append(c); } return li; })); barreTemps();
  }
  if (!enCours) aide(S.resultat || occ || lecture.actif || prefs.outil === 'main' ? '' : sel && o.cles.size ? (S.hist.length < 4 && prefs.outil === 'clic' ? "Pensez à inclure l'ombre de l'objet" : '') : S.type === 'image' && S.modifie ? '' : { clic: "Cliquez sur l'objet à effacer, ou encadrez-le", pinceau: "Peignez l'objet à effacer", gomme: 'La gomme corrige une sélection existante', rect: 'Tracez un cadre à effacer', lasso: "Entourez l'objet à effacer" }[prefs.outil]);
  dessiner();
}
addEventListener('keydown', (e) => {
  if (B.dataset.vue !== 'atelier' || /INPUT|SELECT|TEXTAREA/.test(e.target.tagName) && e.target.type !== 'range' && e.target.type !== 'checkbox') return; const k = e.key.toLowerCase();
  if ((e.ctrlKey || e.metaKey) && k === 'z') { e.preventDefault(); return e.shiftKey ? refaire() : annuler(); } if ((e.ctrlKey || e.metaKey) && k === 'y') { e.preventDefault(); return refaire(); } if (e.ctrlKey || e.metaKey || e.altKey) return;
  const surBouton = e.target.tagName === 'BUTTON' || e.target.tagName === 'INPUT';
  if (k === ' ' && !surBouton) { e.preventDefault(); if (S.type === 'video') { if (!e.repeat) lire(); } else espace = true; return; }
  if (S.type === 'video' && !e.target.closest?.('[role=radiogroup],input')) { const p = { arrowleft: -1, arrowright: 1 }[k]; if (p) { e.preventDefault(); pause(); return aller(S.i + p * (e.shiftKey ? 10 : 1)); } if (k === 'i') return borner('a', S.i); if (k === 'o') return borner('b', S.i); }
  if (k === 'enter' && !surBouton && !S.resultat) return effacer(); if (k === '0') return ajuster(); if (k === '+' || k === '=') return zoomer(1.3); if (k === '-') return zoomer(1 / 1.3);
  if (k === '[' || k === ']') { prefs.taille = Math.min(200, Math.max(4, Math.round(prefs.taille * (k === ']' ? 1.2 : 1 / 1.2)))); retenir(); return actualiser(); }
  const o = { s: 'clic', b: 'pinceau', e: 'gomme', r: 'rect', l: 'lasso', h: 'main' }[k]; if (o && !S.resultat && !S.occupe) outil(o);
});
addEventListener('keyup', (e) => { if (e.key === ' ') espace = false; });

/* ---------- Démarrage ---------- */
$('demo-apres').innerHTML = scene(false); $('demo-avant').innerHTML = scene(true);
const demo = () => { const v = $('demo-curseur').value; $('demo-avant').style.clipPath = `inset(0 ${100 - v}% 0 0)`; $('demo-trait').style.left = v + '%'; }; $('demo-curseur').oninput = demo; demo();
window.App = { etat: S, ouvrir, effacer, aller, demander };
addEventListener('DOMContentLoaded', () => { try { demarrer(); } catch (e) { annoncer(`Ce navigateur est trop ancien pour Disparitor : ${e.message}`, 0); } });
