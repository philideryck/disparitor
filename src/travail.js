// Fil de calcul de Disparitor (Web Worker) : modèles d'IA, lecture, suivi et reconstruction des vidéos.
import * as ortGpu from 'onnxruntime-web/webgpu';
import * as ortCpu from 'onnxruntime-web/wasm';
import * as mb from 'mediabunny';
import * as M from './moteur.js';

const AIDE = self.name === 'aide'; // le même script sert aussi au fil qui occupe le second cœur
const etat = { image: null, video: null, empreintes: new Map(), annule: false, gpu: false };
let emettre = (m, tr = []) => postMessage(m, tr); // le second fil répond, lui, par le canal reçu de la page
class Annulation extends Error {}
const verifier = () => { if (etat.annule) throw new Annulation('annulé'); };
const souffler = () => new Promise((r) => setTimeout(r, 0)); // laisse passer les messages (annulation, aperçus)
const progres = (etape, part, extra) => postMessage({ evt: 'progres', etape, part, ...extra });

// Safari, DuckDuckGo et les autres navigateurs WebKit interdisent à ce fil de lire un fichier ou un Blob, même le sien,
// quand la page est ouverte par double-clic. La page, elle, en a le droit : elle lit alors à sa place.
let essaiBlob = null;
const blobLisible = () => (essaiBlob ??= new Blob([new Uint8Array(8)]).arrayBuffer().then(() => true, () => false));
const services = new Map(); let numService = 0;
const demanderPage = (genre, args) => new Promise((ok, ko) => { const n = ++numService; services.set(n, { ok, ko }); postMessage({ evt: 'service', n, genre, ...args }); });
const imageDeBlob = async (blob) => (await blobLisible() ? createImageBitmap(blob) : demanderPage('image', { blob }));
const sourceDe = async (fichier) => (await blobLisible() ? new mb.BlobSource(fichier)
  : new mb.CustomSource({ getSize: () => fichier.size, read: async (debut, fin) => new Uint8Array(await demanderPage('octets', { blob: fichier, debut, fin })), maxCacheSize: 32 * 2 ** 20, prefetchProfile: 'fileSystem' }));

/* ---------- Modèles ---------- */

const attentes = new Map();
function ressource(nom) {
  return new Promise((ok, ko) => { if (!attentes.has(nom)) attentes.set(nom, []); attentes.get(nom).push({ ok, ko }); emettre({ evt: 'besoin', nom }); });
}
async function degonfler(octets) {
  const d = new DecompressionStream('gzip'), w = d.writable.getWriter(); w.write(octets).catch(() => {}); w.close().catch(() => {}); // sans Blob : voir blobLisible
  return new Uint8Array(await new Response(d.readable).arrayBuffer());
}
// Format « .pack » : en-tête JSON, graphe ONNX, poids en 8 bits avec une échelle par canal (voir outils/preparer_modeles.py).
function deballer(u) {
  const lh = new DataView(u.buffer, u.byteOffset).getUint32(0, true), e = JSON.parse(new TextDecoder().decode(u.subarray(4, 4 + lh)));
  const g0 = 4 + lh, graphes = {}; let g = g0;
  for (const [t, n] of Object.entries(e.graphes)) { graphes[t] = u.slice(g, g + n); g += n; }
  const b0 = u.byteOffset + g + ((4 - ((g - g0) % 4)) % 4);
  const poids = new Float32Array(e.total / 4); let p = 0;
  for (const t of e.t) {
    if (t.m === 'f32') poids.set(new Float32Array(u.buffer.slice(b0 + t.o, b0 + t.o + t.n * 4)), p);
    else {
      const s = new Float32Array(u.buffer.slice(b0 + t.o, b0 + t.o + t.r * 4)), q = new Int8Array(u.buffer, b0 + t.o + t.r * 4, t.n), l = t.n / t.r;
      for (let r = 0, i = 0; r < t.r; r++) for (let k = 0; k < l; k++, i++) poids[p + i] = q[i] * s[r];
    }
    p += t.n;
  }
  return { graphes, poids: new Uint8Array(poids.buffer) };
}

// Deux moteurs d'IA : l'un pour la carte graphique, l'autre, bien plus léger, pour le processeur seul.
// WebKit met une quarantaine de secondes à optimiser le premier : il reçoit toujours le second.
let moteurPret = null, ort = ortCpu;
const WEBKIT = /AppleWebKit/.test(navigator.userAgent) && !/Chrome|Chromium|Edg/.test(navigator.userAgent);
function preparerOrt() {
  return (moteurPret ??= (async () => {
    try { etat.gpu = !!(!AIDE && !WEBKIT && navigator.gpu && await navigator.gpu.requestAdapter()); } catch { etat.gpu = false; }
    if (etat.gpu) ort = ortGpu;
    ort.env.logLevel = 'error';
    ort.env.wasm.numThreads = self.crossOriginIsolated ? Math.min(8, navigator.hardwareConcurrency || 4) : 1;
    ort.env.wasm.wasmBinary = (await degonfler(await ressource(etat.gpu ? 'ort' : 'ortcpu'))).buffer;
  })());
}
const sessions = new Map(), paquets = new Map();
const TAILLES = { lama: 256, migan: 512, sam_dec: 0 };
function session(nom, taille = TAILLES[nom], forcerCpu = false) {
  const cle = nom + taille;
  if (!sessions.has(cle)) sessions.set(cle, (async () => {
    await preparerOrt();
    if (!paquets.has(nom)) { const p = ressource(nom).then(degonfler).then(deballer); paquets.set(nom, p); p.catch(() => paquets.delete(nom)); }
    const { graphes, poids } = await paquets.get(nom); if (nom !== 'sam_enc') paquets.delete(nom); // seul SlimSAM sert en plusieurs tailles
    const creer = (ep) => ort.InferenceSession.create(graphes[taille], { executionProviders: ep, externalData: [{ path: 'w.bin', data: poids }], graphOptimizationLevel: 'all' });
    const gpu = etat.gpu && !forcerCpu && nom !== 'sam_dec';
    if (gpu) { try { const s = await creer(['webgpu', 'wasm']); s.gpu = true; return s; } catch (e) { console.warn('WebGPU indisponible pour', nom, e); } }
    return creer(['wasm']);
  })().catch((e) => { sessions.delete(cle); throw e; }));
  return sessions.get(cle);
}

// Sans carte graphique, un second fil calcule en même temps que celui-ci : les deux cœurs travaillent.
// (Les fils partagés de WebAssembly sont interdits à une page ouverte par double-clic.)
let aide = null;
function second() {
  if (AIDE || etat.gpu || (navigator.hardwareConcurrency || 1) < 2) return null;
  if (aide === null) {
    // C'est la page qui crée ce fil (un fil n'a pas le droit d'en créer un autre en file://) ; on lui parle par un canal direct.
    const { port1: w, port2 } = new MessageChannel(), att = new Map(); let num = 0;
    w.onmessage = ({ data }) => {
      if (data.evt === 'besoin') ressource(data.nom).then((o) => w.postMessage({ ressource: data.nom, octets: o }, [o.buffer]), () => w.postMessage({ ressource: data.nom }));
      else if (data.id) { const a = att.get(data.id); att.delete(data.id); if (data.erreur) a?.ko(new Error(data.erreur)); else a?.ok(data.r); }
    };
    aide = { perdue() { aide = false; for (const a of att.values()) a.ko(new Error('AIDE')); att.clear(); }, demander: (action, args) => new Promise((ok, ko) => { const id = ++num; att.set(id, { ok, ko }); w.postMessage({ id, action, args }); }) };
    postMessage({ evt: 'aide', port: port2 }, [port2]);
  }
  return aide || null;
}

// Lance un modèle, ici ou sur le second fil. flux : { nom: [type, données, dimensions] }.
let tour = Promise.resolve();
async function executer(nom, taille, flux, loin = false) {
  const a = loin && second();
  if (a) try { return await a.demander('executer', { nom, taille, flux }); } catch (e) { console.warn('second fil', e); }
  const s = await session(nom, taille);
  const lancer = async () => {
    const e = {}; for (const [k, v] of Object.entries(flux)) e[k] = new ort.Tensor(...v);
    const r = await s.run(e), o = { gpu: !!s.gpu }; for (const k of s.outputNames) { o[k] = { d: await r[k].getData(), dims: [...r[k].dims] }; r[k].dispose?.(); } return o;
  };
  const p = tour.then(lancer, lancer); tour = p.catch(() => {}); return p; // un seul calcul à la fois par fil
}

/* ---------- Effacement par IA ---------- */

// img : RGB flottant T x T, trou : Uint8Array T x T. Renvoie du RGB flottant T x T.
async function peindre(img, trou, nom) {
  const T = TAILLES[nom], n = T * T; let flux, correct = false, sortie, gpu = false;
  if (nom === 'lama') {
    const e = new Float32Array(n * 3); for (let i = 0; i < n; i++) for (let c = 0; c < 3; c++) e[c * n + i] = img[i * 3 + c] / 255;
    flux = { image: ['float32', e, [1, 3, T, T]], mask: ['float32', Float32Array.from(trou), [1, 1, T, T]] };
  } else {
    const e = new Uint8Array(n * 3), m = new Uint8Array(n);
    for (let i = 0; i < n; i++) { m[i] = trou[i] ? 0 : 255; for (let c = 0; c < 3; c++) e[c * n + i] = img[i * 3 + c]; }
    flux = { image: ['uint8', e, [1, 3, T, T]], mask: ['uint8', m, [1, 1, T, T]] };
  }
  try {
    const r = await executer(nom, T, flux, true); gpu = r.gpu; const d = Object.values(r).find((v) => v.d).d; sortie = new Float32Array(n * 3);
    let ecart = 0, k = 0;
    for (let i = 0; i < n; i++) for (let c = 0; c < 3; c++) { const v = Math.min(255, Math.max(0, d[c * n + i])); sortie[i * 3 + c] = v; if (!trou[i]) { ecart += Math.abs(v - img[i * 3 + c]); k++; } }
    correct = Number.isFinite(ecart) && (!k || ecart / k < 30);
  } catch (e) { gpu = !!(await session(nom)).gpu; if (!gpu) throw e; console.warn(e); }
  if (!correct && gpu) { // certaines cartes graphiques calculent faux : on repasse alors sur le processeur
    const s = await session(nom); sessions.delete(nom + T); try { await s.release(); } catch { /* sans gravité */ }
    await session(nom, T, true); return peindre(img, trou, nom);
  }
  return sortie;
}

/** Efface `trou` dans px (RGBA, w x h), sur place. Traite par fenêtres carrées adaptées à l'épaisseur du trou. */
async function effacerDans(px, w, h, trou, qualite, avance = () => {}) {
  const nom = qualite === 'soigne' ? 'lama' : 'migan', T = TAILLES[nom];
  const reste = trou.slice(), dedans = M.distanceAuMasque(trou, w, h, true);
  const { liste } = M.composantes(M.dilater(trou, w, h, 12), w, h);
  const taches = [];
  for (const c of liste) {
    let ep = 0; for (let y = c.y; y < c.y + c.h; y++) for (let x = c.x; x < c.x + c.w; x++) { const v = dedans[y * w + x]; if (v < 1e5 && v > ep) ep = v; }
    const grand = Math.max(c.w, c.h);
    let S = Math.max(T === 256 ? 256 : 320, Math.round(Math.min(grand * 2, Math.max(512, ep * 7))));
    if (grand * 1.6 <= S) { taches.push({ x: c.x + c.w / 2, y: c.y + c.h / 2, S, tout: c }); continue; }
    const nx = Math.max(1, Math.ceil(c.w / (S / 2))), ny = Math.max(1, Math.ceil(c.h / (S / 2)));
    for (let j = 0; j < ny; j++) for (let i = 0; i < nx; i++) taches.push({ x: c.x + ((i + 0.5) * c.w) / nx, y: c.y + ((j + 0.5) * c.h) / ny, S, cw: c.w / nx / 2 + 1, ch: c.h / ny / 2 + 1 });
  }
  // Les fenêtres s'enchaînent : pendant que l'IA peint la suivante sur l'autre cœur, celui-ci remet la texture dans la précédente.
  const vu = taches.length > 1 ? px.slice() : px, lancer = (t) => {
    for (; t < taches.length; t++) {
      const a = taches[t], cw = Math.min(w, a.S), ch = Math.min(h, a.S);
      const x0 = Math.round(Math.min(w - cw, Math.max(0, a.x - cw / 2))), y0 = Math.round(Math.min(h - ch, Math.max(0, a.y - ch / 2)));
      const m = new Uint8Array(cw * ch); let n = 0;
      const ici = (x, y) => a.tout ? x >= a.tout.x && x < a.tout.x + a.tout.w && y >= a.tout.y && y < a.tout.y + a.tout.h : Math.abs(x - a.x) <= a.cw && Math.abs(y - a.y) <= a.ch;
      for (let y = 0; y < ch; y++) for (let x = 0; x < cw; x++) if (reste[(y0 + y) * w + x0 + x]) { m[y * cw + x] = 1; if (ici(x0 + x, y0 + y)) n++; }
      if (!n) continue;
      const petit = M.redim(M.extraireRVB(vu, w, x0, y0, cw, ch), cw, ch, T, T);
      const mf = M.redim(Float32Array.from(m), cw, ch, T, T, 1), mp = new Uint8Array(T * T); for (let i = 0; i < mp.length; i++) mp[i] = mf[i] > 0.01 ? 1 : 0;
      const p = peindre(petit, mp, nom); p.catch(() => {}); return { t, a, cw, ch, x0, y0, m, n, ici, petit, p };
    }
    return null;
  };
  for (let f = lancer(0); f;) {
    verifier(); avance(f.t / taches.length); const { a, cw, ch, x0, y0, m, n, ici, petit } = f, res = await f.p; verifier();
    const img = M.extraireRVB(px, w, x0, y0, cw, ch), grandRes = M.redim(res, T, T, cw, ch);
    for (let y = 0; y < ch; y++) for (let x = 0; x < cw; x++) { const i = y * cw + x; if (!m[i] || !ici(x0 + x, y0 + y)) continue; const j = (y0 + y) * w + x0 + x; reste[j] = 0; if (vu !== px) for (let c = 0; c < 3; c++) vu[j * 4 + c] = grandRes[i * 3 + c]; }
    const apres = lancer(f.t + 1);
    if (Math.max(cw, ch) > T * 1.25 && n < 1.2e6) {
      const connuFlou = M.redim(petit, T, T, cw, ch), g = grandRes.slice(), fin = img.slice();
      for (let i = 0; i < m.length; i++) if (!m[i]) for (let c = 0; c < 3; c++) g[i * 3 + c] = connuFlou[i * 3 + c];
      M.rendreDetails(fin, g, m, cw, ch); for (let i = 0; i < m.length; i++) if (m[i]) for (let c = 0; c < 3; c++) grandRes[i * 3 + c] = fin[i * 3 + c];
    }
    // couture : on aligne la lumière sur les pixels connus qui bordent le trou
    const zone = { w: cw, h: ch, px: new Uint8ClampedArray(cw * ch * 4), dist: M.distanceAuMasque(m, cw, ch) };
    for (let y = 0; y < ch; y++) zone.px.set(px.subarray(((y0 + y) * w + x0) * 4, ((y0 + y) * w + x0 + cw) * 4), y * cw * 4);
    M.coller(zone, grandRes, new Uint8Array(cw * ch).fill(1), 5);
    for (let y = 0; y < ch; y++) for (let x = 0; x < cw; x++) {
      const i = y * cw + x, j = (y0 + y) * w + x0 + x;
      const bord = !m[i] && zone.dist[i] < 3; if (!(m[i] || bord) || !ici(x0 + x, y0 + y) && !(a.tout && bord)) continue;
      for (let c = 0; c < 3; c++) px[j * 4 + c] = zone.px[i * 4 + c];
    }
    f = apres;
  }
  avance(1);
}

/* ---------- Sélection automatique (SlimSAM) ---------- */

// Empreinte d'une vue carrée { x0, y0, S } de l'image (pixels source), calculée en `taille` px. dessiner(ctx) dessine l'image entière.
const entiere = (w, h) => ({ x0: 0, y0: 0, S: Math.max(w, h) });
const tailleEntiere = () => (etat.gpu ? 1024 : 672);
function empreinte(cle, dessiner, vue, taille, loin = false) {
  if (etat.empreintes.has(cle)) return etat.empreintes.get(cle);
  const p = (async () => {
    const n = taille * taille, c = new OffscreenCanvas(taille, taille), x = c.getContext('2d', { willReadFrequently: true }), k = taille / vue.S; x.imageSmoothingQuality = 'high';
    x.setTransform(k, 0, 0, k, -vue.x0 * k, -vue.y0 * k); await dessiner(x);
    const d = x.getImageData(0, 0, taille, taille).data, t = new Float32Array(n * 3), moy = [123.675, 116.28, 103.53], ec = [58.395, 57.12, 57.375];
    for (let i = 0; i < n; i++) if (d[i * 4 + 3]) for (let q = 0; q < 3; q++) t[q * n + i] = (d[i * 4 + q] - moy[q]) / ec[q];
    const r = await executer('sam_enc', taille, { pixel_values: ['float32', t, [1, 3, taille, taille]] }, loin), lire = (v) => ['float32', v.d, v.dims];
    return { e: lire(r.image_embeddings), p: lire(r.image_positional_embeddings), ...vue, taille };
  })();
  etat.empreintes.set(cle, p); p.catch(() => etat.empreintes.delete(cle));
  if (etat.empreintes.size > 6) etat.empreintes.delete(etat.empreintes.keys().next().value);
  return p;
}
// points : [[x, y, etiquette]] en pixels source (1 = dedans, 0 = dehors, 2 et 3 = coins d'un cadre). Masques rendus en W x H.
async function decouper(emp, points, W, H, w) {
  const n = points.length, k = 1024 / emp.S;
  const r = await executer('sam_dec', 0, {
    input_points: ['float32', Float32Array.from(points.flatMap((p) => [(p[0] - emp.x0) * k, (p[1] - emp.y0) * k])), [1, 1, n, 2]],
    input_labels: ['int64', BigInt64Array.from(points.map((p) => BigInt(p[2]))), [1, 1, n]],
    image_embeddings: emp.e, image_positional_embeddings: emp.p,
  });
  const L = emp.taille / 4, l = r.pred_masks.d, sc = r.iou_scores.d, q = w / W, f = L / emp.S, out = [];
  const xa = Math.max(0, Math.ceil(emp.x0 / q - 0.5)), xb = Math.min(W, Math.ceil((emp.x0 + emp.S) / q - 0.5)), ya = Math.max(0, Math.ceil(emp.y0 / q - 0.5)), yb = Math.min(H, Math.ceil((emp.y0 + emp.S) / q - 0.5));
  for (let m = 0; m < 3; m++) {
    const o = new Uint8Array(W * H), b = l.subarray(m * L * L, (m + 1) * L * L); let aire = 0;
    for (let y = ya; y < yb; y++) for (let x = xa; x < xb; x++) if (M.lireChamp(b, L, L, ((x + 0.5) * q - emp.x0) * f - 0.5, ((y + 0.5) * q - emp.y0) * f - 0.5) > 0) { o[y * W + x] = 1; aire++; }
    out.push({ masque: o, score: sc[m], aire });
  }
  return out.sort((a, b) => a.aire - b.aire);
}

/* ---------- Vidéo ---------- */

async function ouvrirVideo(fichier) {
  await fermerVideo();
  const entree = new mb.Input({ source: await sourceDe(fichier), formats: mb.ALL_FORMATS });
  const piste = await entree.getPrimaryVideoTrack(); if (!piste) throw new Error('SANS_VIDEO');
  if (!(await piste.canDecode())) throw new Error('CODEC:' + ((await piste.getCodec()) || 'inconnu'));
  const son = await entree.getPrimaryAudioTrack(), ts = [], puits = new mb.EncodedPacketSink(piste);
  let fin = 0;
  for await (const p of puits.packets(undefined, undefined, { metadataOnly: true })) { ts.push(p.timestamp); fin = Math.max(fin, p.timestamp + p.duration); }
  ts.sort((a, b) => a - b); while (ts.length > 1 && ts[0] < 0) ts.shift();
  const w = await piste.getDisplayWidth(), h = await piste.getDisplayHeight(), duree = Math.max(fin, ts[ts.length - 1]);
  etat.video = { entree, piste, son, ts, w, h, fin: duree, taille: fichier.size, ips: ts.length > 1 ? (ts.length - 1) / (ts[ts.length - 1] - ts[0]) : 25, analyse: null };
  return { w, h, ts, duree, ips: etat.video.ips, son: !!son };
}
async function fermerVideo() {
  const v = etat.video; etat.video = null; etat.empreintes.clear();
  if (v) { v.analyse = null; try { v.entree.dispose(); } catch { /* déjà fermé */ } }
}
const eps = 1e-4;
async function imageVideo(i, max) {
  const v = etat.video, e = Math.min(1, max / Math.max(v.w, v.h)), W = Math.round(v.w * e), H = Math.round(v.h * e);
  v.puits ??= new Map(); if (!v.puits.has(W)) v.puits.set(W, new mb.CanvasSink(v.piste, { width: W, height: H, fit: 'fill', poolSize: 1 }));
  const r = await v.puits.get(W).getCanvas(v.ts[i] + eps); if (!r) throw new Error('IMAGE');
  return createImageBitmap(r.canvas);
}

// Lit une fois le passage : miniatures grises (mouvement) et JPEG (sélection automatique).
async function analyser(a, b) {
  const v = etat.video; if (v.analyse && v.analyse.a === a && v.analyse.b === b) return v.analyse;
  const n = b - a + 1, max = n > 600 ? 480 : 640, e = Math.min(1, max / Math.max(v.w, v.h)), w = Math.round(v.w * e), h = Math.round(v.h * e);
  const E = Math.min(1, 1024 / Math.max(v.w, v.h)), W = Math.round(v.w * E), H = Math.round(v.h * E);
  const an = { a, b, n, w, h, gris: [], jpeg: [], coupe: new Uint8Array(n), plan: new Int32Array(n), pyr: new Map() };
  const c = new OffscreenCanvas(w, h), x = c.getContext('2d', { willReadFrequently: true });
  const puits = new mb.CanvasSink(v.piste, { width: W, height: H, fit: 'fill', poolSize: 2 });
  let k = 0;
  for await (const r of puits.canvases(v.ts[a] - eps, v.ts[b] + eps * 2)) {
    if (k >= n) break; verifier();
    x.drawImage(r.canvas, 0, 0, w, h); an.gris.push(M.enGris(x.getImageData(0, 0, w, h).data));
    const g = new OffscreenCanvas(W, H); g.getContext('2d').drawImage(r.canvas, 0, 0); an.jpeg.push(g.convertToBlob({ type: 'image/jpeg', quality: 0.85 }));
    if (k) { an.coupe[k] = M.changementDePlan(an.gris[k - 1], an.gris[k]) ? 1 : 0; an.plan[k] = an.plan[k - 1] + an.coupe[k]; }
    k++; if (k % 8 === 0) { progres('lecture', k / n); await souffler(); }
  }
  if (!k) throw new Error('IMAGE'); while (an.gris.length < n) { an.gris.push(an.gris[k - 1]); an.jpeg.push(an.jpeg[k - 1]); an.plan[an.gris.length - 1] = an.plan[k - 1]; }
  return (v.analyse = an);
}
function pyr(an, k) {
  if (!an.pyr.has(k)) { an.pyr.set(k, M.pyramide(an.gris[k], an.w, an.h)); if (an.pyr.size > 60) an.pyr.delete(an.pyr.keys().next().value); }
  return an.pyr.get(k);
}

/** Suit un objet dans le passage. cles : [{ i, m }] (indices dans la vidéo, masques à la taille de l'analyse). */
async function suivre(an, objet, avance) {
  const { w, h, n } = an, res = new Array(n).fill(null);
  const cles = objet.cles.map((c) => ({ k: c.i - an.a, m: M.redimMasque(c.m, c.w, c.h, w, h) })).filter((c) => c.k >= 0 && c.k < n).sort((p, q) => p.k - q.k);
  if (!cles.length) return res;
  if (objet.fixe) { for (let k = 0; k < n; k++) { let c = cles[0]; for (const d of cles) if (d.k <= k) c = d; res[k] = c.m; } return res; }
  await preparerOrt();
  const pas = objet.pas || (etat.gpu ? (n > 450 ? 2 : 1) : n > 160 ? Math.ceil(n / 40) : 4), v = etat.video, s = v.w / w, prets = new Map(); let fait = 0, rythme = 1;
  // SlimSAM regarde l'objet en gros plan : la même finesse que l'image entière en 1024 px, pour 10 à 40 fois moins de calcul.
  const vueDe = (c, large) => {
    const cote = Math.max(v.w, v.h), S = Math.max(cote * 0.2, Math.max(c.w, c.h) * s * large); if (S > cote * 0.8) return { ...entiere(v.w, v.h), taille: 672 };
    return { x0: Math.max(0, Math.min(v.w - S, (c.x + c.w / 2) * s - S / 2)), y0: Math.max(0, Math.min(v.h - S, (c.y + c.h / 2) * s - S / 2)), S, taille: S <= cote * 0.28 ? 224 : 448 };
  };
  const regarder = (k, { taille, ...vue }, loin) => empreinte(`v${an.a + k}:${taille}:${Math.round(vue.x0)}:${Math.round(vue.y0)}:${Math.round(vue.S)}`, async (x) => x.drawImage(await imageDeBlob(await an.jpeg[k]), 0, 0, v.w, v.h), vue, taille, loin);
  const affiner = async (k, m, seuil, vue = null) => {
    const c = M.cadre(m, w, h); if (!c || c.w * c.h < 60) return null;
    let emp = prets.get(k); prets.delete(k);
    if (emp) { // vue préparée d'avance d'après une prévision : encore faut-il que l'objet soit bien dedans
      emp = await emp.catch(() => null); const g = emp && emp.S * 0.06;
      if (emp && ((c.x * s > 2 && c.x * s < emp.x0 + g) || (c.y * s > 2 && c.y * s < emp.y0 + g) || ((c.x + c.w) * s < v.w - 2 && (c.x + c.w) * s > emp.x0 + emp.S - g) || ((c.y + c.h) * s < v.h - 2 && (c.y + c.h) * s > emp.y0 + emp.S - g))) emp = emp.taille === 672 ? emp : null;
    }
    emp ||= await regarder(k, vue || vueDe(c, 1.8), false);
    const d = M.distanceAuMasque(m, w, h, true); let best = 0; for (let i = 1; i < d.length; i++) if (d[i] < 1e5 && d[i] > d[best]) best = i;
    const px = 3 + c.w * 0.04, py = 3 + c.h * 0.04, pts = [[(best % w) * s, ((best / w) | 0) * s, 1], [(c.x - px) * s, (c.y - py) * s, 2], [(c.x + c.w + px) * s, (c.y + c.h + py) * s, 3]];
    let top = null; for (const r of await decouper(emp, pts, w, h, v.w)) { const o = M.nettoyer(r.masque, w, h), q = M.iou(o, m) + r.score * 0.1; if (!top || q > top.q) top = { m: o, q }; }
    if (top) rythme = top.q > 0.82 ? 2 : 1; // l'objet change vite : on le revoit à chaque image
    return top && top.q - 0.1 >= seuil ? top.m : null;
  };
  // Déplacement de l'objet entre deux images voisines, d'après les points visibles dans le masque.
  const mouvement = (de, vers, m, vit) => {
    const c = M.cadre(m, w, h); if (!c) return null;
    const P = M.coins(an.gris[de], w, h, (i) => m[i], Math.max(4, Math.round(Math.sqrt((c.w * c.h) / 90))), 110); if (P.length < 5) return null;
    const t = M.transformation(P, M.suivrePoints(pyr(an, de), pyr(an, vers), P, P.map((p) => M.appliquer(vit, p[0], p[1]))), 'similitude', 1.6, 100), z = t ? Math.hypot(t.H[0], t.H[3]) : 0;
    return t && t.n >= 5 && t.part > 0.35 && z > 0.8 && z < 1.25 ? t.H : null;
  };
  // L'objet a-t-il changé d'aspect depuis le dernier contour sûr ? (saut, rotation, membres qui bougent)
  const transforme = (de, vers, m, H) => {
    const A = an.gris[de], G = an.gris[vers]; let e = 0, q = 0;
    for (let y = 0; y < h; y += 2) for (let x = 0; x < w; x += 2) if (m[y * w + x]) { const [u, v] = M.appliquer(H, x, y), a = Math.round(u), b = Math.round(v); q++; e += a >= 0 && b >= 0 && a < w && b < h ? Math.abs(A[y * w + x] - G[b * w + a]) : 40; }
    return q > 0 && e / q > 17;
  };
  const parcourir = async (cle, fin) => {
    const s = fin >= cle.k ? 1 : -1; let ref = cle.m, H = M.IDENTITE, m = cle.m, vit = M.IDENTITE, perdu = 0, ancre = cle.k, vu = cle.k, rates = 0; res[cle.k] = m;
    const auto = !!(await affiner(cle.k, m, 0.65) || await affiner(cle.k, m, 0.65, { ...entiere(v.w, v.h), taille: 672 })); // si la forme dessinée ne correspond pas à un objet, on garde le dessin tel quel
    // Les prochaines images à vérifier sont devinées et préparées d'avance, à tour de rôle sur les deux cœurs.
    let prevu = cle.k;
    const preparer = (k, m) => {
      let g = m, t = vit, der = k, R = M.IDENTITE, base = m, nb = 0; if (!auto || !second()) return;
      for (let j = k + s; nb < 4; j += s) {
        if ((s > 0 ? j > fin : j < fin) || an.plan[j] !== an.plan[cle.k]) break;
        const u = mouvement(j - s, j, g, t); t = u || t; R = M.composer(t, R); g = M.deformerMasque(base, w, h, R); const c = M.cadre(g, w, h); if (!c) break;
        if (Math.abs(j - cle.k) % pas === 0 || (Math.abs(j - der) >= rythme && (!u || transforme(der, j, base, R)))) {
          if (!prets.has(j)) { const p = regarder(j, vueDe(c, 1.9), nb % 2 === 0); p.catch(() => {}); prets.set(j, p); } nb++; der = j; base = g; R = M.IDENTITE; prevu = j;
        }
      }
    };
    prets.clear(); preparer(cle.k, m);
    for (let k = cle.k + s; s > 0 ? k <= fin : k >= fin; k += s) {
      verifier(); if (an.plan[k] !== an.plan[cle.k]) break; // l'objet n'est plus suivi après un changement de plan
      if (M.cadre(m, w, h)) {
        const t = mouvement(k - s, k, m, vit); if (t) { vit = t; perdu = 0; } else if (++perdu > 12) vit = M.IDENTITE;
        H = M.composer(vit, H); m = M.deformerMasque(ref, w, h, H); res[k] = m;
        if (auto && (prets.has(k) || Math.abs(k - cle.k) % pas === 0 || k === fin || ((etat.gpu || Math.abs(k - vu) >= rythme) && (perdu === 1 || transforme(ancre, k, ref, H))))) {
          let f = await affiner(k, m, 0.5); vu = k;
          if (f) rates = 0; else if (rates++ % 3 === 0 && !etat.gpu) f = await affiner(k, m, 0.5, { ...entiere(v.w, v.h), taille: 672 }); // le gros plan hésite : on regarde l'image entière
          if (f) { // entre deux contours sûrs, on réunit la prévision partie de l'un et celle partie de l'autre
            if (rythme === 1) { const u = f.slice(); for (let i = 0; i < u.length; i++) if (m[i]) u[i] = 1; res[k] = u; } else res[k] = f; // en plein mouvement, mieux vaut trop couvrir que laisser une patte
            ref = m = f; H = M.IDENTITE; let g = f, R = M.IDENTITE, v = M.IDENTITE;
            for (let q = k - s; q !== ancre; q -= s) { const t2 = mouvement(q + s, q, g, v); if (t2) v = t2; R = M.composer(v, R); g = M.deformerMasque(f, w, h, R); const u = res[q].slice(); for (let i = 0; i < u.length; i++) if (g[i]) u[i] = 1; res[q] = u; }
            ancre = k;
          }
          if (s > 0 ? k >= prevu : k <= prevu) preparer(k, m);
        }
      }
      if (++fait % 3 === 0) { avance(Math.min(1, fait / n)); await souffler(); }
    }
  };
  await parcourir(cles[0], 0);
  for (let i = 0; i < cles.length; i++) await parcourir(cles[i], i + 1 < cles.length ? cles[i + 1].k - 1 : n - 1);
  // Un contour raté sur une image est rattrapé par ses voisines : on ajoute ce que montrent à la fois l'image d'avant et celle d'après.
  const fixes = new Set(cles.map((c) => c.k)), lisse = res.map((m, k) => {
    const a = res[k - 1], b = res[k + 1]; if (!m || !a || !b || fixes.has(k)) return m; const o = m.slice(); for (let i = 0; i < o.length; i++) if (a[i] && b[i]) o[i] = 1; return o;
  });
  return lisse;
}

async function suivreTout({ a, b, objets }) {
  const an = await analyser(a, b), out = [];
  for (let o = 0; o < objets.length; o++) {
    const r = await suivre(an, objets[o], (p) => progres('suivi', (o + p) / objets.length)); out.push(r.map((m) => (m ? emballer(m, an.w, an.h) : null)));
  }
  return { w: an.w, h: an.h, masques: out };
}
// Les masques voyagent recadrés, pour ne pas saturer la mémoire.
function emballer(m, w, h) {
  const c = M.cadre(m, w, h); if (!c) return null; const d = new Uint8Array(c.w * c.h);
  for (let y = 0; y < c.h; y++) d.set(m.subarray((c.y + y) * w + c.x, (c.y + y) * w + c.x + c.w), y * c.w); return { x: c.x, y: c.y, w: c.w, h: c.h, d };
}

// Mouvement de caméra : H[k] envoie l'image k vers l'image 0 de son plan (coordonnées réduites).
async function camera(an, unions) {
  const { w, h, n } = an, cumul = [M.IDENTITE], fiable = new Uint8Array(n).fill(1);
  an.dist = unions.map((m) => (m ? M.distanceAuMasque(m, w, h) : null));
  for (let k = 1; k < n; k++) {
    verifier(); let H = M.IDENTITE;
    if (an.coupe[k]) { cumul.push(M.IDENTITE); continue; }
    const da = an.dist[k - 1], db = an.dist[k], P = M.coins(an.gris[k], w, h, (i) => (!da || da[i] > 6) && (!db || db[i] > 6), Math.round(w / 22), 180);
    const t = M.transformation(P, M.suivrePoints(pyr(an, k), pyr(an, k - 1), P), 'homographie', 0.9);
    const s = t && t.part < 0.5 ? null : t;
    if (s && s.n >= 12) H = s.H; else if (P.length > 20) fiable[k] = 0;
    if (M.deplacementMax(H, w, h) < 0.25) H = M.IDENTITE; // caméra sur pied : on ne fabrique pas de tremblement
    cumul.push(M.composer(cumul[k - 1], H));
    if (k % 6 === 0) { progres('camera', k / n); await souffler(); }
  }
  // Un mouvement lent resterait sous le seuil : on contrôle l'immobilité sur la durée du plan.
  for (let d = 0; d < n;) {
    let f = d; while (f + 1 < n && an.plan[f + 1] === an.plan[d]) f++;
    if (f > d && cumul.slice(d, f + 1).every((H) => H === M.IDENTITE || M.deplacementMax(H, w, h) < 0.3)) {
      const t = direct(an, f, d, M.IDENTITE);
      if (t && M.deplacementMax(t, w, h) > 1) for (let k = d; k <= f; k++) cumul[k] = direct(an, k, d, cumul[Math.max(d, k - 1)]) || cumul[k];
      else for (let k = d; k <= f; k++) cumul[k] = M.IDENTITE;
    }
    d = f + 1;
  }
  an.cumul = cumul; an.fiable = fiable;
}
// Recalage direct de l'image k sur l'image r, à partir d'une première estimation.
function direct(an, k, r, H0) {
  const { w, h } = an, da = an.dist[k], db = an.dist[r]; an.pts ??= new Map();
  if (!an.pts.has(k)) { an.pts.set(k, M.coins(an.gris[k], w, h, (i) => !da || da[i] > 6, Math.round(w / 16), 80)); if (an.pts.size > 80) an.pts.delete(an.pts.keys().next().value); }
  const P = [], D = [];
  for (const p of an.pts.get(k)) { const q = M.appliquer(H0, p[0], p[1]); if (q[0] > 3 && q[1] > 3 && q[0] < w - 4 && q[1] < h - 4 && (!db || db[Math.round(q[1]) * w + Math.round(q[0])] > 6)) { P.push(p); D.push(q); } }
  if (P.length < 14) return null;
  const t = M.transformation(P, M.suivrePoints(pyr(an, k).slice(0, 2), pyr(an, r).slice(0, 2), P, D, 5), 'homographie', 0.8);
  return t && t.n >= 12 && t.part > 0.4 ? t.H : null;
}

async function rendreVideo({ a, b, masques, marge, methode, qualite, sortie, sonGarde }) {
  const v = etat.video, an = await analyser(a, b), { w, h, n } = an, unions = new Array(n).fill(null);
  for (const l of masques) for (let k = 0; k < n; k++) { const m = l[k]; if (!m) continue; const u = (unions[k] ??= new Uint8Array(w * h)); for (let y = 0; y < m.h; y++) for (let x = 0; x < m.w; x++) if (m.d[y * m.w + x]) u[(m.y + y) * w + m.x + x] = 1; }
  if (!unions.some(Boolean)) throw new Error('RIEN');
  an.dist = null; an.pts = null;
  if (methode === 'temporel') await camera(an, unions); else an.dist = unions.map((m) => (m ? M.distanceAuMasque(m, w, h) : null));
  const L = v.w & ~1, Ht = v.h & ~1, ech = v.w / w, echY = v.h / h, r = marge, anneau = Math.max(7, 4 * ech);
  const toile = new OffscreenCanvas(v.w, v.h), cx = toile.getContext('2d', { willReadFrequently: true });

  // Zone de travail d'une image : le trou élargi, plus un anneau de contexte.
  const zoneDe = (k, lire) => {
    const u = unions[k], c = u && M.cadre(u, w, h); if (!c) return null; const p = r * ech + anneau + 4;
    const x0 = Math.max(0, Math.floor(c.x * ech - p)), y0 = Math.max(0, Math.floor(c.y * echY - p)), x1 = Math.min(v.w, Math.ceil((c.x + c.w) * ech + p)), y1 = Math.min(v.h, Math.ceil((c.y + c.h) * echY + p));
    const z = { x: x0, y: y0, w: x1 - x0, h: y1 - y0 }; z.dist = new Float32Array(z.w * z.h); const d = an.dist[k];
    for (let y = 0; y < z.h; y++) for (let x = 0; x < z.w; x++) z.dist[y * z.w + x] = Math.max(0, (M.lireChamp(d, w, h, (x0 + x + 0.5) / ech - 0.5, (y0 + y + 0.5) / echY - 0.5) - r) * ech);
    z.px = lire(z); return z;
  };
  const valide = (k) => { const d = an.dist[k]; if (!d) return () => true; return (x, y) => d[Math.min(h - 1, (y / echY) | 0) * w + Math.min(w - 1, (x / ech) | 0)] > r + 1.8; };

  const refs = [], synth = [], immobile = (k, j) => an.cumul[k] === M.IDENTITE && an.cumul[j] === M.IDENTITE, approche = (k, j) => M.composer(M.inverser(an.cumul[j]), an.cumul[k]);
  const versRef = (k, j, grossier = false) => { // passe de l'image k à l'image j
    if (immobile(k, j)) return null;
    const H0 = approche(k, j), H = (!grossier && direct(an, k, j, H0)) || H0; // coordonnées réduites
    const g = M.composer([ech, 0, (ech - 1) / 2, 0, echY, (echY - 1) / 2, 0, 0, 1], M.composer(H, [1 / ech, 0, (1 / ech - 1) / 2, 0, 1 / echY, (1 / echY - 1) / 2, 0, 0, 1]));
    return !grossier && M.deplacementMax(g, v.w, v.h) < 0.3 ? null : g;
  };
  // Images proches d'abord, mais espacées d'au moins un quart de seconde : si un bout d'objet échappe au suivi, il ne domine pas la médiane.
  const ecart = Math.max(2, Math.round(v.ips * 0.25)), voisines = (k) => {
    const l = refs.filter((s) => s.k !== k && an.plan[s.k] === an.plan[k]).sort((p, q) => Math.abs(p.k - k) - Math.abs(q.k - k)), pris = [], suite = [];
    for (const s of l) (pris.every((p) => Math.abs(p.k - s.k) >= ecart) ? pris : suite).push(s); return [...pris, ...suite];
  };
  const sources = (k) => {
    const l = [];
    for (const s of voisines(k)) l.push({ px: s.px, W: v.w, H: v.h, valide: s.valide, get T0() { return versRef(k, s.k, true); }, get T() { const t = versRef(k, s.k); Object.defineProperty(this, 'T', { value: t }); return t; } });
    for (const s of synth) if (an.plan[s.k] === an.plan[k]) l.push({ px: s.px, W: v.w, H: v.h, synth: s.m, valide: (x, y) => s.m[Math.round(y) * v.w + Math.round(x)] === 1, get T0() { return s.k === k ? null : versRef(k, s.k, true); }, get T() { const t = s.k === k ? null : versRef(k, s.k); Object.defineProperty(this, 'T', { value: t }); return t; } });
    return l;
  };
  // Complète une image ; ce qu'aucune autre image ne montre est peint par l'IA, puis réutilisé partout pour rester stable.
  const traiter = async (k, z, pleine) => {
    if (methode !== 'temporel') return false;
    const f = M.fondDepuisSources(z, sources(k), anneau); M.coller(z, f.fond, f.connu, anneau);
    if (!f.reste) return true;
    const aire = f.reste, petit = aire < Math.max(60, v.w * v.h * 0.0002, f.trous * (synth.length < 8 ? 0.06 : 0.2)), px = await pleine(), m = new Uint8Array(v.w * v.h);
    if (petit) {
      const val = M.extraireRVB(z.px, z.w, 0, 0, z.w, z.h), p = new Float32Array(z.w * z.h); for (let i = 0; i < p.length; i++) p[i] = f.manque[i] ? 0 : 1;
      M.tirerPousser(val, p, z.w, z.h); for (let i = 0; i < p.length; i++) if (f.manque[i]) for (let c = 0; c < 3; c++) z.px[i * 4 + c] = val[i * 3 + c];
      return true;
    }
    const d = M.distanceAuMasque(f.manque, z.w, z.h);
    for (let y = 0; y < z.h; y++) { px.set(z.px.subarray(y * z.w * 4, (y + 1) * z.w * 4), ((z.y + y) * v.w + z.x) * 4); for (let x = 0; x < z.w; x++) { const i = y * z.w + x; if (f.manque[i] || (d[i] <= 2 && z.dist[i] <= 0)) m[(z.y + y) * v.w + z.x + x] = 1; } }
    await effacerDans(px, v.w, v.h, m, qualite);
    for (let y = 0; y < z.h; y++) z.px.set(px.subarray(((z.y + y) * v.w + z.x) * 4, ((z.y + y) * v.w + z.x + z.w) * 4), y * z.w * 4);
    // Le raccord sert aussi aux autres images, avec un peu de son pourtour : sans lui, chaque image réclamerait un nouveau calcul pour un liseré.
    if (synth.length < 14) synth.push({ k, px, m: M.dilater(m, v.w, v.h, Math.ceil(5 * ech)) });
    return true;
  };

  if (methode === 'temporel') {
    const budget = Math.max(6, Math.min(36, Math.floor(6e8 / (v.w * v.h * 4)))), choix = new Set(), nb = Math.min(budget, n);
    for (let i = 0; i < nb; i++) choix.add(Math.round((i * (n - 1)) / Math.max(1, nb - 1)));
    const ks = [...choix], puits = new mb.CanvasSink(v.piste, { poolSize: 1 }); let q = 0;
    for await (const s of puits.canvasesAtTimestamps(ks.map((k) => v.ts[a + k] + eps))) { verifier(); if (s) { cx.drawImage(s.canvas, 0, 0, v.w, v.h); const k = ks[q]; refs.push({ k, px: cx.getImageData(0, 0, v.w, v.h).data, valide: valide(k) }); } q++; progres('fond', (q / ks.length) * 0.4); await souffler(); }
    // On part du milieu de chaque plan : ses pixels inventés servent ensuite à tout le plan.
    const plans = new Map(); for (const s of refs) { if (!plans.has(an.plan[s.k])) plans.set(an.plan[s.k], []); plans.get(an.plan[s.k]).push(s); }
    let fait = 0;
    for (const l of plans.values()) { const mil = l.length / 2; for (const s of l.map((s, i) => [Math.abs(i - mil), s]).sort((p, t) => p[0] - t[0]).map((e) => e[1])) {
      verifier(); const lire = (z) => { const o = new Uint8ClampedArray(z.w * z.h * 4); for (let y = 0; y < z.h; y++) o.set(s.px.subarray(((z.y + y) * v.w + z.x) * 4, ((z.y + y) * v.w + z.x + z.w) * 4), y * z.w * 4); return o; };
      const z = zoneDe(s.k, lire); if (z && synth.length < 10) await traiter(s.k, z, async () => s.px.slice()); progres('fond', 0.4 + (++fait / refs.length) * 0.6); await souffler();
    } }
  }

  const debut = sortie === 'extrait' ? a : 0, fin = sortie === 'extrait' ? b : v.ts.length - 1, t0 = v.ts[debut], t1 = fin + 1 < v.ts.length ? v.ts[fin + 1] : v.fin, total = fin - debut + 1;
  const debit = Math.round(Math.min(60e6, Math.max(2.5e6, L * Ht * Math.min(60, v.ips) * 0.16, ((v.taille * 8) / Math.max(0.1, v.fin)) * 1.1)));
  const codec = await mb.getFirstEncodableVideoCodec(['avc', 'hevc', 'vp9', 'av1', 'vp8'], { width: L, height: Ht, bitrate: debit }); if (!codec) throw new Error('ENCODEUR');
  const codecSon = v.son && sonGarde ? await v.son.getCodec() : null, webm = codec !== 'avc' && codec !== 'hevc';
  const format = webm ? new mb.WebMOutputFormat() : new mb.Mp4OutputFormat({ fastStart: 'in-memory' });
  const final = new OffscreenCanvas(L, Ht), fx = final.getContext('2d', { alpha: false }), out = new mb.Output({ format, target: new mb.BufferTarget() });
  const src = new mb.CanvasSource(final, { codec, bitrate: debit, keyFrameInterval: 2 }); out.addVideoTrack(src, { frameRate: undefined });
  let son = null, sonPerdu = false;
  if (codecSon) {
    const conf = await v.son.getDecoderConfig();
    if (format.getSupportedCodecs().includes(codecSon) && conf) { son = { copie: true, src: new mb.EncodedAudioPacketSource(codecSon), conf }; } else if (await v.son.canDecode()) {
      const c = await mb.getFirstEncodableAudioCodec(webm ? ['opus'] : ['aac', 'opus', 'mp3']); if (c) son = { src: new mb.AudioSampleSource({ codec: c, bitrate: 192000 }) };
    }
    if (son) out.addAudioTrack(son.src); else sonPerdu = true;
  }
  try {
    await out.start();
    const ecrireSon = (async () => {
      if (!son) return;
      if (son.copie) { const s = new mb.EncodedPacketSink(v.son); let p = (await s.getPacket(t0)) || (await s.getFirstPacket()), premier = true; if (p && p.timestamp < t0 - 1e-3) p = await s.getNextPacket(p);
        while (p && p.timestamp < t1) { verifier(); await son.src.add(p.clone({ timestamp: Math.max(0, p.timestamp - t0) }), premier ? { decoderConfig: son.conf } : undefined); premier = false; p = await s.getNextPacket(p); } }
      else for await (const s of new mb.AudioSampleSink(v.son).samples(t0, t1)) { verifier(); s.setTimestamp(Math.max(0, s.timestamp - t0)); await son.src.add(s); s.close(); }
      son.src.close();
    })();
    ecrireSon.catch(() => {});
    let i = debut; const chrono = performance.now(), lecteur = new mb.CanvasSink(v.piste, { poolSize: 2 });
    for await (const s of lecteur.canvases(v.ts[debut] - eps, v.ts[fin] + eps * 2)) {
      if (i > fin) break; verifier(); const k = i - a; let dessine = false;
      if (k >= 0 && k < n && unions[k]) {
        cx.drawImage(s.canvas, 0, 0, v.w, v.h); const z = zoneDe(k, (z) => cx.getImageData(z.x, z.y, z.w, z.h).data);
        if (z && methode === 'temporel') { await traiter(k, z, async () => cx.getImageData(0, 0, v.w, v.h).data); cx.putImageData(new ImageData(z.px, z.w, z.h), z.x, z.y); }
        else if (z) { const px = cx.getImageData(0, 0, v.w, v.h), m = new Uint8Array(v.w * v.h); for (let y = 0; y < z.h; y++) for (let x = 0; x < z.w; x++) if (z.dist[y * z.w + x] <= 0) m[(z.y + y) * v.w + z.x + x] = 1; await effacerDans(px.data, v.w, v.h, m, qualite); cx.putImageData(px, 0, 0); }
        fx.drawImage(toile, 0, 0); dessine = true;
      }
      if (!dessine) fx.drawImage(s.canvas, 0, 0, v.w, v.h);
      const t = Math.max(0, v.ts[i] - t0), d = (i + 1 < v.ts.length ? v.ts[i + 1] : v.fin) - v.ts[i]; await src.add(t, d > 0 ? d : 1 / v.ips); i++;
      const f = i - debut; if (f % 4 === 0 || f === total) {
        const extra = { restant: ((performance.now() - chrono) / f) * (total - f) / 1000 };
        if (f % 12 === 0 && k >= 0 && k < n) { const e = Math.min(1, 480 / Math.max(L, Ht)); extra.apercu = await createImageBitmap(final, { resizeWidth: Math.round(L * e), resizeHeight: Math.round(Ht * e) }); }
        progres('ecriture', f / total, extra); await souffler();
      }
    }
    src.close(); await ecrireSon; await out.finalize();
  } catch (e) { try { await out.cancel(); } catch { /* déjà arrêté */ } throw e; }
  return { blob: new Blob([out.target.buffer], { type: webm ? 'video/webm' : 'video/mp4' }), ext: webm ? 'webm' : 'mp4', t0, sonPerdu };
}

/* ---------- Dialogue avec la page ---------- */

const actions = {
  async prechauffer({ noms }) {
    await preparerOrt();
    for (const n of noms) {
      if (n === 'sam_enc') await session(n, tailleEntiere());
      else if (n === 'sam_dec' || !second()) await session(n);
      else { // un premier calcul à blanc : le navigateur optimise le code pendant que vous choisissez l'objet
        const T = TAILLES[n], t = n === 'lama' ? ['float32', Float32Array] : ['uint8', Uint8Array];
        await executer(n, T, { image: [t[0], new t[1](T * T * 3), [1, 3, T, T]], mask: [t[0], new t[1](T * T), [1, 1, T, T]] }, true);
        await executer('sam_enc', 448, { pixel_values: ['float32', new Float32Array(448 * 448 * 3), [1, 3, 448, 448]] }, true);
      }
    }
    return { gpu: etat.gpu };
  },
  executer: ({ nom, taille, flux }) => executer(nom, taille, flux),
  // Analyse l'image affichée avant même le premier clic.
  async preparer({ source }) { await actions.regarder(source); },
  async regarder(source) {
    await preparerOrt(); const w = source.w || etat.video.w, h = source.h || etat.video.h;
    return empreinte(source.type === 'image' ? source.cle : 'i' + source.i, (x) => x.drawImage(source.bitmap, 0, 0, w, h), entiere(w, h), tailleEntiere(), source.loin);
  },
  async selectionner({ source, points, W, H }) {
    const emp = await actions.regarder(source), w = source.w || etat.video.w;
    const un = points.length === 1 ? points[0] : null;
const trier = (l) => l.map((r) => { let m = M.nettoyer(r.masque, W, H); if (un) m = M.morceauSous(m, W, H, (un[0] * W) / w, (un[1] * W) / w); return { ...r, masque: m }; });
    const l = trier(await decouper(emp, points, W, H, w)), h = source.h || etat.video.h, cote = Math.max(w, h), S = cote * 0.42, k0 = w / W, b0 = un && emp.taille < 1024 && M.cadre(l[2].masque, W, H);
    if (b0 && Math.max(b0.w, b0.h) * k0 < S * 0.8) { // petit objet : un gros plan autour du clic donne un contour plus fin
      const vue = { x0: Math.max(0, Math.min(w - S, un[0] - S / 2)), y0: Math.max(0, Math.min(h - S, un[1] - S / 2)), S };
      const pres = trier(await decouper(await empreinte(`gp${source.cle || source.i}:${Math.round(vue.x0)}:${Math.round(vue.y0)}`, (x) => x.drawImage(source.bitmap, 0, 0, w, h), vue, 448), points, W, H, w)), c = M.cadre(pres[2].masque, W, H), g = 3;
      const coupe = !c || (vue.x0 > 0 && c.x * k0 < vue.x0 + g) || (vue.y0 > 0 && c.y * k0 < vue.y0 + g) || (vue.x0 + S < w - 1 && (c.x + c.w) * k0 > vue.x0 + S - g) || (vue.y0 + S < h - 1 && (c.y + c.h) * k0 > vue.y0 + S - g);
      if (!coupe && pres[2].score > 0.6) return pres;
    }
    const g = l[2], c = un && emp.taille < 1024 && M.cadre(g.masque, W, H);
    if (c) { // seconde passe, presque gratuite : le contour trouvé sert de cadre et l'objet entier se complète
      const k = w / W, gx = 2 + c.w * 0.03, gy = 2 + c.h * 0.03; let top = null;
      for (const r of await decouper(emp, [un, [c.x * k - 3, c.y * k - 3, 2], [(c.x + c.w) * k + 3, (c.y + c.h) * k + 3, 3]], W, H, w)) {
        const m = r.masque; for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) if (x < c.x - gx || y < c.y - gy || x > c.x + c.w + gx || y > c.y + c.h + gy) m[y * W + x] = 0;
        const n = M.morceauSous(M.nettoyer(m, W, H), W, H, (un[0] * W) / w, (un[1] * W) / w), q = r.score + M.iou(n, g.masque) * 0.3; if (!top || q > top.q) top = { ...r, masque: n, q };
      }
      if (top.score > g.score) l[2] = { masque: top.masque, score: top.score, aire: top.aire };
    }
    return l;
  },
  async effacer({ px, w, h, masque, mw, mh, marge, qualite }) {
    // On ne travaille que sur la partie utile de la photo.
    const c = M.cadre(masque, mw, mh); if (!c) throw new Error('RIEN');
    const s = w / mw, sy = h / mh, d = Math.max(c.w * s, c.h * sy), p = Math.max(400, d * 0.8) + marge * s;
    const x0 = Math.max(0, Math.floor(c.x * s - p)), y0 = Math.max(0, Math.floor(c.y * sy - p)), x1 = Math.min(w, Math.ceil((c.x + c.w) * s + p)), y1 = Math.min(h, Math.ceil((c.y + c.h) * sy + p)), W = x1 - x0, H = y1 - y0;
    const z = new Uint8ClampedArray(W * H * 4), src = new Uint8ClampedArray(px); for (let y = 0; y < H; y++) z.set(src.subarray(((y0 + y) * w + x0) * 4, ((y0 + y) * w + x1) * 4), y * W * 4);
    const dist = M.distanceAuMasque(masque, mw, mh), m = new Uint8Array(W * H);
    for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) if (M.lireChamp(dist, mw, mh, (x0 + x + 0.5) / s - 0.5, (y0 + y + 0.5) / sy - 0.5) <= marge + 0.5) m[y * W + x] = 1;
    await effacerDans(z, W, H, m, qualite, (p) => progres('effacement', p));
    return { px: z, x: x0, y: y0, w: W, h: H };
  },
  ouvrirVideo: ({ fichier }) => ouvrirVideo(fichier),
  fermerVideo,
  async imageVideo({ i, max }) { const b = await imageVideo(i, max); return { bitmap: b, i }; },
  async vignettes({ nb, h, a = 0, b = etat.video.ts.length - 1 }) {
    const v = etat.video, w = Math.round((v.w * h) / v.h), l = [], s = new mb.CanvasSink(v.piste, { width: w, height: h, fit: 'fill', poolSize: 1 });
    for await (const r of s.canvasesAtTimestamps(Array.from({ length: nb }, (_, i) => v.ts[a + Math.round((i * (b - a)) / Math.max(1, nb - 1))] + eps))) { if (etat.video !== v) return []; l.push(r ? await createImageBitmap(r.canvas) : null); }
    return l;
  },
  suivre: suivreTout,
  rendre: rendreVideo,
};
const recevoir = async ({ data }) => {
  if (data.port) { emettre = (m, tr = []) => data.port.postMessage(m, tr); data.port.onmessage = recevoir; return; }
  if (data.service) { const a = services.get(data.service); services.delete(data.service); data.erreur ? a?.ko(new Error(data.erreur)) : a?.ok(data.r); return; }
  if (data.aidePerdue) { if (aide) aide.perdue(); return; }
  if (data.ressource) { const l = attentes.get(data.ressource) || [], a = l.shift(); if (!l.length) attentes.delete(data.ressource); if (data.octets) a?.ok(data.octets); else a?.ko(new Error('RESSOURCE:' + data.ressource)); return; }
  if (data.annuler) { etat.annule = true; return; }
  if (data.reprendre) { etat.annule = false; return; }
  try {
    const r = await actions[data.action](data.args || {}), tr = [];
    const chercher = (o, p = 0) => { if (!o || typeof o !== 'object' || p > 4) return; if (o instanceof ImageBitmap) tr.push(o); else if (ArrayBuffer.isView(o)) { if (!tr.includes(o.buffer)) tr.push(o.buffer); } else if (!(o instanceof Blob)) for (const k of Object.values(o)) chercher(k, p + 1); };
    if (data.action !== 'ouvrirVideo' && data.action !== 'suivre') chercher(r);
    emettre({ id: data.id, r }, tr);
  } catch (e) { emettre({ id: data.id, erreur: e instanceof Annulation ? 'ANNULE' : String(e?.message || e) }); if (!(e instanceof Annulation)) console.error(e); }
};
onmessage = recevoir;
if (!AIDE) postMessage({ evt: 'pret' });
