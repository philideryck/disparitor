// Fil de calcul de Disparitor (Web Worker) : modèles d'IA, lecture, suivi et reconstruction des vidéos.
import * as ort from 'onnxruntime-web/webgpu';
import * as mb from 'mediabunny';
import * as M from './moteur.js';

const etat = { image: null, video: null, empreintes: new Map(), annule: false, gpu: false };
class Annulation extends Error {}
const verifier = () => { if (etat.annule) throw new Annulation('annulé'); };
const souffler = () => new Promise((r) => setTimeout(r, 0)); // laisse passer les messages (annulation, aperçus)
const progres = (etape, part, extra) => postMessage({ evt: 'progres', etape, part, ...extra });

/* ---------- Modèles ---------- */

const attentes = new Map();
function ressource(nom) {
  return new Promise((ok, ko) => { attentes.set(nom, { ok, ko }); postMessage({ evt: 'besoin', nom }); });
}
async function degonfler(octets) {
  return new Uint8Array(await new Response(new Blob([octets]).stream().pipeThrough(new DecompressionStream('gzip'))).arrayBuffer());
}
// Format « .pack » : en-tête JSON, graphe ONNX, poids en 8 bits avec une échelle par canal (voir outils/preparer_modeles.py).
function deballer(u) {
  const lh = new DataView(u.buffer, u.byteOffset).getUint32(0, true), e = JSON.parse(new TextDecoder().decode(u.subarray(4, 4 + lh)));
  const g0 = 4 + lh, graphe = u.slice(g0, g0 + e.graphe), b0 = u.byteOffset + g0 + e.graphe + ((4 - (e.graphe % 4)) % 4);
  const poids = new Float32Array(e.total / 4); let p = 0;
  for (const t of e.t) {
    if (t.m === 'f32') poids.set(new Float32Array(u.buffer.slice(b0 + t.o, b0 + t.o + t.n * 4)), p);
    else {
      const s = new Float32Array(u.buffer.slice(b0 + t.o, b0 + t.o + t.r * 4)), q = new Int8Array(u.buffer, b0 + t.o + t.r * 4, t.n), l = t.n / t.r;
      for (let r = 0, i = 0; r < t.r; r++) for (let k = 0; k < l; k++, i++) poids[p + i] = q[i] * s[r];
    }
    p += t.n;
  }
  return { graphe, poids: new Uint8Array(poids.buffer) };
}

let moteurPret = null;
function preparerOrt() {
  return (moteurPret ??= (async () => {
    ort.env.logLevel = 'error';
    ort.env.wasm.numThreads = self.crossOriginIsolated ? Math.min(8, navigator.hardwareConcurrency || 4) : 1;
    ort.env.wasm.wasmBinary = (await degonfler(await ressource('ort'))).buffer;
    try { etat.gpu = !!(navigator.gpu && await navigator.gpu.requestAdapter()); } catch { etat.gpu = false; }
  })());
}
const sessions = new Map();
function session(nom, forcerCpu = false) {
  if (!sessions.has(nom)) sessions.set(nom, (async () => {
    await preparerOrt();
    const { graphe, poids } = deballer(await degonfler(await ressource(nom)));
    const creer = (ep) => ort.InferenceSession.create(graphe, { executionProviders: ep, externalData: [{ path: 'w.bin', data: poids }], graphOptimizationLevel: 'all' });
    const gpu = etat.gpu && !forcerCpu && nom !== 'sam_dec';
    if (gpu) { try { const s = await creer(['webgpu', 'wasm']); s.gpu = true; return s; } catch (e) { console.warn('WebGPU indisponible pour', nom, e); } }
    return creer(['wasm']);
  })().catch((e) => { sessions.delete(nom); throw e; }));
  return sessions.get(nom);
}

/* ---------- Effacement par IA ---------- */

// img : RGB flottant 512x512, trou : Uint8Array 512x512. Renvoie du RGB flottant 512x512.
async function peindre512(img, trou, qualite) {
  const n = 512 * 512, nom = qualite === 'soigne' ? 'lama' : 'migan', s = await session(nom); let flux, sortie;
  const masque = new Float32Array(n); for (let i = 0; i < n; i++) masque[i] = trou[i];
  if (nom === 'lama') {
    const e = new Float32Array(n * 3); for (let i = 0; i < n; i++) for (let c = 0; c < 3; c++) e[c * n + i] = img[i * 3 + c] / 255;
    flux = { image: new ort.Tensor('float32', e, [1, 3, 512, 512]), mask: new ort.Tensor('float32', masque, [1, 1, 512, 512]) };
  } else {
    const e = new Uint8Array(n * 3), m = new Uint8Array(n);
    for (let i = 0; i < n; i++) { m[i] = trou[i] ? 0 : 255; for (let c = 0; c < 3; c++) e[c * n + i] = img[i * 3 + c]; }
    flux = { image: new ort.Tensor('uint8', e, [1, 3, 512, 512]), mask: new ort.Tensor('uint8', m, [1, 1, 512, 512]) };
  }
  let correct = true;
  try {
    const r = await s.run(flux), d = r[s.outputNames[0]].data; sortie = new Float32Array(n * 3);
    let ecart = 0, k = 0;
    for (let i = 0; i < n; i++) for (let c = 0; c < 3; c++) { const v = Math.min(255, Math.max(0, d[c * n + i])); sortie[i * 3 + c] = v; if (!trou[i]) { ecart += Math.abs(v - img[i * 3 + c]); k++; } }
    correct = Number.isFinite(ecart) && (!k || ecart / k < 30);
  } catch (e) { if (!s.gpu) throw e; console.warn(e); correct = false; }
  if (!correct && s.gpu) { // certaines cartes graphiques calculent faux : on repasse alors sur le processeur
    sessions.delete(nom); try { await s.release(); } catch { /* sans gravité */ }
    await session(nom, true); return peindre512(img, trou, qualite);
  }
  return sortie;
}

/** Efface `trou` dans px (RGBA, w x h), sur place. Traite par fenêtres carrées adaptées à l'épaisseur du trou. */
async function effacerDans(px, w, h, trou, qualite, avance = () => {}) {
  const reste = trou.slice(), dedans = M.distanceAuMasque(trou, w, h, true);
  const { liste } = M.composantes(M.dilater(trou, w, h, 12), w, h);
  const taches = [];
  for (const c of liste) {
    let ep = 0; for (let y = c.y; y < c.y + c.h; y++) for (let x = c.x; x < c.x + c.w; x++) { const v = dedans[y * w + x]; if (v < 1e5 && v > ep) ep = v; }
    const grand = Math.max(c.w, c.h);
    let S = Math.max(320, Math.round(Math.min(grand * 2, Math.max(512, ep * 7))));
    if (grand * 1.6 <= S) { taches.push({ x: c.x + c.w / 2, y: c.y + c.h / 2, S, tout: c }); continue; }
    const nx = Math.max(1, Math.ceil(c.w / (S / 2))), ny = Math.max(1, Math.ceil(c.h / (S / 2)));
    for (let j = 0; j < ny; j++) for (let i = 0; i < nx; i++) taches.push({ x: c.x + ((i + 0.5) * c.w) / nx, y: c.y + ((j + 0.5) * c.h) / ny, S, cw: c.w / nx / 2 + 1, ch: c.h / ny / 2 + 1 });
  }
  for (let t = 0; t < taches.length; t++) {
    verifier(); avance(t / taches.length); const a = taches[t];
    const cw = Math.min(w, a.S), ch = Math.min(h, a.S);
    const x0 = Math.round(Math.min(w - cw, Math.max(0, a.x - cw / 2))), y0 = Math.round(Math.min(h - ch, Math.max(0, a.y - ch / 2)));
    const m = new Uint8Array(cw * ch); let n = 0;
    const ici = (x, y) => a.tout ? x >= a.tout.x && x < a.tout.x + a.tout.w && y >= a.tout.y && y < a.tout.y + a.tout.h : Math.abs(x - a.x) <= a.cw && Math.abs(y - a.y) <= a.ch;
    for (let y = 0; y < ch; y++) for (let x = 0; x < cw; x++) if (reste[(y0 + y) * w + x0 + x]) { m[y * cw + x] = 1; if (ici(x0 + x, y0 + y)) n++; }
    if (!n) continue;
    const img = M.extraireRVB(px, w, x0, y0, cw, ch), ex = 512 / cw, ey = 512 / ch, petit = M.redim(img, cw, ch, 512, 512);
    const mf = M.redim(Float32Array.from(m), cw, ch, 512, 512, 1), mp = new Uint8Array(512 * 512); for (let i = 0; i < mp.length; i++) mp[i] = mf[i] > 0.01 ? 1 : 0;
    const res = await peindre512(petit, mp, qualite); verifier();
    let grandRes = M.redim(res, 512, 512, cw, ch);
    if (Math.max(cw, ch) > 640 && n < 1.2e6) {
      const connuFlou = M.redim(petit, 512, 512, cw, ch), g = grandRes.slice(), f = img.slice();
      for (let i = 0; i < m.length; i++) if (!m[i]) for (let c = 0; c < 3; c++) g[i * 3 + c] = connuFlou[i * 3 + c];
      M.rendreDetails(f, g, m, cw, ch); for (let i = 0; i < m.length; i++) if (m[i]) for (let c = 0; c < 3; c++) grandRes[i * 3 + c] = f[i * 3 + c];
    }
    // couture : on aligne la lumière sur les pixels connus qui bordent le trou
    const zone = { w: cw, h: ch, px: new Uint8ClampedArray(cw * ch * 4), dist: M.distanceAuMasque(m, cw, ch) };
    for (let y = 0; y < ch; y++) zone.px.set(px.subarray(((y0 + y) * w + x0) * 4, ((y0 + y) * w + x0 + cw) * 4), y * cw * 4);
    M.coller(zone, grandRes, new Uint8Array(cw * ch).fill(1), 5);
    for (let y = 0; y < ch; y++) for (let x = 0; x < cw; x++) {
      const i = y * cw + x, j = (y0 + y) * w + x0 + x;
      const bord = !m[i] && zone.dist[i] < 3; if (!(m[i] || bord) || !ici(x0 + x, y0 + y) && !(a.tout && bord)) continue;
      for (let c = 0; c < 3; c++) px[j * 4 + c] = zone.px[i * 4 + c]; reste[j] = 0;
    }
  }
  avance(1);
}

/* ---------- Sélection automatique (SlimSAM) ---------- */

async function empreinte(cle, dessiner, w, h) {
  if (etat.empreintes.has(cle)) return etat.empreintes.get(cle);
  const p = (async () => {
    const s = await session('sam_enc'), e = 1024 / Math.max(w, h), W = Math.round(w * e), H = Math.round(h * e);
    const c = new OffscreenCanvas(1024, 1024), x = c.getContext('2d', { willReadFrequently: true }); x.imageSmoothingQuality = 'high'; dessiner(x, W, H);
    const d = x.getImageData(0, 0, 1024, 1024).data, n = 1024 * 1024, t = new Float32Array(n * 3), moy = [123.675, 116.28, 103.53], ec = [58.395, 57.12, 57.375];
    for (let y = 0; y < H; y++) for (let u = 0; u < W; u++) { const i = y * 1024 + u; for (let k = 0; k < 3; k++) t[k * n + i] = (d[i * 4 + k] - moy[k]) / ec[k]; }
    const r = await s.run({ pixel_values: new ort.Tensor('float32', t, [1, 3, 1024, 1024]) });
    const lire = async (v) => new ort.Tensor('float32', await v.getData(), v.dims);
    return { e: await lire(r.image_embeddings), p: await lire(r.image_positional_embeddings), ech: e, W, H };
  })();
  etat.empreintes.set(cle, p); p.catch(() => etat.empreintes.delete(cle));
  if (etat.empreintes.size > 3) etat.empreintes.delete(etat.empreintes.keys().next().value);
  return p;
}
// points : [[x, y, etiquette]] en pixels source (1 = dedans, 0 = dehors, 2 et 3 = coins d'un cadre). Masques rendus en W x H.
async function decouper(emp, points, W, H, w) {
  const s = await session('sam_dec'), n = points.length, k = emp.ech;
  const r = await s.run({
    input_points: new ort.Tensor('float32', Float32Array.from(points.flatMap((p) => [p[0] * k, p[1] * k])), [1, 1, n, 2]),
    input_labels: new ort.Tensor('int64', BigInt64Array.from(points.map((p) => BigInt(p[2]))), [1, 1, n]),
    image_embeddings: emp.e, image_positional_embeddings: emp.p,
  });
  const l = r.pred_masks.data, sc = r.iou_scores.data, f = (w / W) * k / 4, out = [];
  for (let m = 0; m < 3; m++) {
    const o = new Uint8Array(W * H), b = l.subarray(m * 65536, (m + 1) * 65536); let aire = 0;
    for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) if (M.lireChamp(b, 256, 256, (x + 0.5) * f - 0.5, (y + 0.5) * f - 0.5) > 0) { o[y * W + x] = 1; aire++; }
    out.push({ masque: o, score: sc[m], aire });
  }
  return out.sort((a, b) => a.aire - b.aire);
}

/* ---------- Vidéo ---------- */

async function ouvrirVideo(fichier) {
  await fermerVideo();
  const entree = new mb.Input({ source: new mb.BlobSource(fichier), formats: mb.ALL_FORMATS });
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
  const sam = (await session('sam_enc')), pas = objet.pas || (sam.gpu ? (n > 450 ? 2 : 1) : n > 160 ? Math.ceil(n / 40) : 4); let fait = 0;
  const affiner = async (k, m, seuil) => {
    const c = M.cadre(m, w, h); if (!c || c.w * c.h < 60) return null;
    const v = etat.video, bmp = await createImageBitmap(await an.jpeg[k]);
    const emp = await empreinte('v' + an.a + ':' + (an.a + k), (x, W, H) => x.drawImage(bmp, 0, 0, W, H), v.w, v.h);
    const s = v.w / w, d = M.distanceAuMasque(m, w, h, true); let best = 0; for (let i = 1; i < d.length; i++) if (d[i] < 1e5 && d[i] > d[best]) best = i;
    const px = 3 + c.w * 0.04, py = 3 + c.h * 0.04, pts = [[(best % w) * s, ((best / w) | 0) * s, 1], [(c.x - px) * s, (c.y - py) * s, 2], [(c.x + c.w + px) * s, (c.y + c.h + py) * s, 3]];
    let top = null; for (const r of await decouper(emp, pts, w, h, v.w)) { const o = M.nettoyer(r.masque, w, h), q = M.iou(o, m) + r.score * 0.1; if (!top || q > top.q) top = { m: o, q }; }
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
    const s = fin >= cle.k ? 1 : -1; let ref = cle.m, H = M.IDENTITE, m = cle.m, vit = M.IDENTITE, perdu = 0, ancre = cle.k; res[cle.k] = m;
    const auto = !!(await affiner(cle.k, m, 0.72)); // si la forme dessinée ne correspond pas à un objet, on garde le dessin tel quel
    for (let k = cle.k + s; s > 0 ? k <= fin : k >= fin; k += s) {
      verifier(); if (an.plan[k] !== an.plan[cle.k]) break; // l'objet n'est plus suivi après un changement de plan
      if (M.cadre(m, w, h)) {
        const t = mouvement(k - s, k, m, vit); if (t) { vit = t; perdu = 0; } else if (++perdu > 12) vit = M.IDENTITE;
        H = M.composer(vit, H); m = M.deformerMasque(ref, w, h, H); res[k] = m;
        if (auto && (Math.abs(k - cle.k) % pas === 0 || perdu === 1 || k === fin || transforme(ancre, k, ref, H))) {
          const f = await affiner(k, m, 0.5);
          if (f) { // entre deux contours sûrs, on réunit la prévision partie de l'un et celle partie de l'autre
            res[k] = ref = m = f; H = M.IDENTITE; let g = f, R = M.IDENTITE, v = M.IDENTITE;
            for (let q = k - s; q !== ancre; q -= s) { const t2 = mouvement(q + s, q, g, v); if (t2) v = t2; R = M.composer(v, R); g = M.deformerMasque(f, w, h, R); const u = res[q].slice(); for (let i = 0; i < u.length; i++) if (g[i]) u[i] = 1; res[q] = u; }
            ancre = k;
          }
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
  if (!an.pts.has(k)) { an.pts.set(k, M.coins(an.gris[k], w, h, (i) => !da || da[i] > 6, Math.round(w / 16), 110)); if (an.pts.size > 80) an.pts.delete(an.pts.keys().next().value); }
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

  const refs = [], synth = [], versRef = (k, j) => {
    if (an.cumul[k] === M.IDENTITE && an.cumul[j] === M.IDENTITE) return null;
    const H0 = M.composer(M.inverser(an.cumul[j]), an.cumul[k]), H = direct(an, k, j, H0) || H0; // k -> j, coordonnées réduites
    const g = M.composer([ech, 0, (ech - 1) / 2, 0, echY, (echY - 1) / 2, 0, 0, 1], M.composer(H, [1 / ech, 0, (1 / ech - 1) / 2, 0, 1 / echY, (1 / echY - 1) / 2, 0, 0, 1]));
    return M.deplacementMax(g, v.w, v.h) < 0.3 ? null : g;
  };
  // Images proches d'abord, mais espacées d'au moins un quart de seconde : si un bout d'objet échappe au suivi, il ne domine pas la médiane.
  const ecart = Math.max(2, Math.round(v.ips * 0.25)), voisines = (k) => {
    const l = refs.filter((s) => s.k !== k && an.plan[s.k] === an.plan[k]).sort((p, q) => Math.abs(p.k - k) - Math.abs(q.k - k)), pris = [], suite = [];
    for (const s of l) (pris.every((p) => Math.abs(p.k - s.k) >= ecart) ? pris : suite).push(s); return [...pris, ...suite];
  };
  const sources = (k) => {
    const l = [];
    for (const s of voisines(k)) l.push({ px: s.px, W: v.w, H: v.h, valide: s.valide, get T() { const t = versRef(k, s.k); Object.defineProperty(this, 'T', { value: t }); return t; } });
    for (const s of synth) if (an.plan[s.k] === an.plan[k]) l.push({ px: s.px, W: v.w, H: v.h, synth: s.m, valide: (x, y) => s.m[Math.round(y) * v.w + Math.round(x)] === 1, T: s.k === k ? null : versRef(k, s.k) });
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
    if (synth.length < 14) synth.push({ k, px, m });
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
  async prechauffer({ noms }) { await preparerOrt(); for (const n of noms) await session(n); return { gpu: etat.gpu }; },
  async selectionner({ source, points, W, H }) {
    let emp, w;
    if (source.type === 'image') { w = source.w; emp = await empreinte(source.cle, (x, a, b) => x.drawImage(source.bitmap, 0, 0, a, b), source.w, source.h); }
    else { const v = etat.video; w = v.w; emp = await empreinte('i' + source.i, (x, a, b) => x.drawImage(source.bitmap, 0, 0, a, b), v.w, v.h); }
    const un = points.length === 1 ? points[0] : null;
    return (await decouper(emp, points, W, H, w)).map((r) => { let m = M.nettoyer(r.masque, W, H); if (un) m = M.morceauSous(m, W, H, (un[0] * W) / w, (un[1] * W) / w); return { ...r, masque: m }; });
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
onmessage = async ({ data }) => {
  if (data.ressource) { const a = attentes.get(data.ressource); attentes.delete(data.ressource); if (data.octets) a?.ok(data.octets); else a?.ko(new Error('RESSOURCE:' + data.ressource)); return; }
  if (data.annuler) { etat.annule = true; return; }
  if (data.reprendre) { etat.annule = false; return; }
  try {
    const r = await actions[data.action](data.args || {}), tr = [];
    const chercher = (o, p = 0) => { if (!o || typeof o !== 'object' || p > 4) return; if (o instanceof ImageBitmap) tr.push(o); else if (ArrayBuffer.isView(o)) { if (!tr.includes(o.buffer)) tr.push(o.buffer); } else if (!(o instanceof Blob)) for (const k of Object.values(o)) chercher(k, p + 1); };
    if (data.action !== 'ouvrirVideo' && data.action !== 'suivre') chercher(r);
    postMessage({ id: data.id, r }, tr);
  } catch (e) { postMessage({ id: data.id, erreur: e instanceof Annulation ? 'ANNULE' : String(e?.message || e) }); if (!(e instanceof Annulation)) console.error(e); }
};
postMessage({ evt: 'pret' });
