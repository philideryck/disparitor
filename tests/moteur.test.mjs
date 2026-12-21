import test from 'node:test';
import assert from 'node:assert/strict';
import * as M from '../src/moteur.js';

const w = 200, h = 140;
// Décor texturé continu, décalable : sert de « caméra » qui se déplace.
const decor = (x, y) => 128 + 40 * Math.sin(x / 5.3) * Math.cos(y / 7.1) + 35 * Math.sin((x + 2 * y) / 11) + 20 * Math.cos((x * 1.7 - y) / 4.1);
const image = (dx, dy) => { const p = new Uint8ClampedArray(w * h * 4); for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) { const v = decor(x + dx, y + dy), i = (y * w + x) * 4; p[i] = v; p[i + 1] = v * 0.9; p[i + 2] = v * 0.8; p[i + 3] = 255; } return p; };
const rect = (x0, y0, a, b) => { const m = new Uint8Array(w * h); for (let y = y0; y < y0 + b; y++) for (let x = x0; x < x0 + a; x++) m[y * w + x] = 1; return m; };

test('distance, dilatation et cadre', () => {
  const m = rect(50, 40, 10, 10), d = M.distanceAuMasque(m, w, h);
  assert.equal(d[45 * w + 55], 0); assert.equal(d[45 * w + 65], 6);
  assert.deepEqual(M.cadre(M.dilater(m, w, h, 3), w, h), { x: 47, y: 37, w: 16, h: 16, n: M.dilater(m, w, h, 3).reduce((a, b) => a + b) });
  assert.equal(M.cadre(new Uint8Array(w * h), w, h), null);
});

test('nettoyer retire les miettes et bouche les trous', () => {
  const m = rect(50, 40, 40, 40); m[60 * w + 70] = 0; m[5 * w + 5] = 1; const n = M.nettoyer(m, w, h);
  assert.equal(n[60 * w + 70], 1); assert.equal(n[5 * w + 5], 0);
});

test('retrouve un déplacement de caméra au dixième de pixel', () => {
  const a = M.enGris(image(0, 0)), b = M.enGris(image(3.4, -2.2)), P = M.coins(a, w, h, () => true, 12);
  const t = M.transformation(P, M.suivrePoints(M.pyramide(a, w, h), M.pyramide(b, w, h), P), 'homographie', 1);
  const [x, y] = M.appliquer(t.H, 100, 70); assert.ok(Math.abs(x - 96.6) < 0.12 && Math.abs(y - 72.2) < 0.12, `${x} ${y}`);
});

test('inverser et composer se compensent', () => {
  const H = [1.1, 0.02, 5, -0.03, 0.95, -4, 1e-4, 2e-4, 1], I = M.composer(M.inverser(H), H);
  I.forEach((v, i) => assert.ok(Math.abs(v - M.IDENTITE[i]) < 1e-9));
});

test("reconstruit le vrai décor caché à partir d'une autre image", () => {
  const vrai = image(0, 0), px = vrai.slice(), m = rect(80, 50, 30, 30); for (let i = 0; i < m.length; i++) if (m[i]) px.fill(255, i * 4, i * 4 + 3);
  const zone = { x: 0, y: 0, w, h, px, dist: M.distanceAuMasque(m, w, h) };
  const autre = { px: image(12, 0), W: w, H: h, T: [1, 0, -12, 0, 1, 0, 0, 0, 1], valide: () => true };
  const f = M.fondDepuisSources(zone, [autre]); assert.equal(f.reste, 0); M.coller(zone, f.fond, f.connu);
  let e = 0, n = 0; for (let i = 0; i < m.length; i++) if (m[i]) { e += Math.abs(px[i * 4] - vrai[i * 4]); n++; } assert.ok(e / n < 2, `écart moyen ${e / n}`);
});

test("signale ce qu'aucune image ne montre", () => {
  const m = rect(80, 50, 30, 30), zone = { x: 0, y: 0, w, h, px: image(0, 0), dist: M.distanceAuMasque(m, w, h) };
  assert.equal(M.fondDepuisSources(zone, [{ px: image(0, 0), W: w, H: h, T: null, valide: (x, y) => !m[Math.round(y) * w + Math.round(x)] }]).reste, 900);
});

test('un objet suivi garde sa forme en se déplaçant', () => {
  const m = rect(40, 40, 30, 30), d = M.deformerMasque(m, w, h, [1, 0, 25, 0, 1, 10, 0, 0, 1]); assert.ok(M.iou(d, rect(65, 50, 30, 30)) > 0.95);
});

test('détecte un changement de plan mais pas un léger mouvement', () => {
  const a = M.enGris(image(0, 0)); assert.equal(M.changementDePlan(a, M.enGris(image(4, 1))), false); assert.equal(M.changementDePlan(a, new Uint8Array(w * h).fill(20)), true);
});

test('un clic ne garde que le morceau désigné', () => {
  const m = rect(20, 20, 20, 20), b = rect(100, 60, 30, 30); for (let i = 0; i < m.length; i++) m[i] |= b[i];
  assert.equal(M.iou(M.morceauSous(m, w, h, 110, 70), b), 1);
});
