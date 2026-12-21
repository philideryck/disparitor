// Moteur de calcul de Disparitor : fonctions pures, sans DOM ni modèle d'IA.
// Conventions : un masque est un Uint8Array (1 = à effacer) ; une homographie est un
// tableau de 9 nombres, lignes d'abord, qui envoie (x, y) de l'image A vers l'image B.

export const IDENTITE = [1, 0, 0, 0, 1, 0, 0, 0, 1];
const borne = (v, a, b) => (v < a ? a : v > b ? b : v);

/* ---------- Masques ---------- */

// Distance (en pixels) de chaque pixel au masque ; 0 dans le masque. Chanfrein 5-7 / 5.
export function distanceAuMasque(m, w, h, inverse = false) {
  const d = new Float32Array(w * h), D = 1.4;
  for (let i = 0; i < d.length; i++) d[i] = (m[i] ? !inverse : inverse) ? 0 : 1e6;
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
    const i = y * w + x; let v = d[i]; if (!v) continue;
    if (x) v = Math.min(v, d[i - 1] + 1);
    if (y) {
      v = Math.min(v, d[i - w] + 1);
      if (x) v = Math.min(v, d[i - w - 1] + D);
      if (x < w - 1) v = Math.min(v, d[i - w + 1] + D);
    }
    d[i] = v;
  }
  for (let y = h - 1; y >= 0; y--) for (let x = w - 1; x >= 0; x--) {
    const i = y * w + x; let v = d[i]; if (!v) continue;
    if (x < w - 1) v = Math.min(v, d[i + 1] + 1);
    if (y < h - 1) {
      v = Math.min(v, d[i + w] + 1);
      if (x < w - 1) v = Math.min(v, d[i + w + 1] + D);
      if (x) v = Math.min(v, d[i + w - 1] + D);
    }
    d[i] = v;
  }
  return d;
}

export function dilater(m, w, h, r) {
  if (r <= 0) return m.slice();
  const d = distanceAuMasque(m, w, h), o = new Uint8Array(w * h);
  for (let i = 0; i < o.length; i++) o[i] = d[i] <= r ? 1 : 0;
  return o;
}

export function cadre(m, w, h) {
  let x0 = w, y0 = h, x1 = -1, y1 = -1, n = 0;
  for (let y = 0, i = 0; y < h; y++) for (let x = 0; x < w; x++, i++) if (m[i]) {
    n++; if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y;
  }
  return n ? { x: x0, y: y0, w: x1 - x0 + 1, h: y1 - y0 + 1, n } : null;
}

// Étiquette les composantes connexes (4-voisinage) des pixels valant `valeur`.
export function composantes(m, w, h, valeur = 1) {
  const n0 = w * h, e = new Int32Array(n0), pile = new Int32Array(n0), liste = [];
  for (let i = 0; i < n0; i++) if ((m[i] ? 1 : 0) !== valeur) e[i] = -1; // -1 : hors sujet, 0 : pas encore visité
  for (let s = 0; s < n0; s++) {
    if (e[s]) continue;
    const id = liste.length + 1; let x0 = w, y0 = h, x1 = 0, y1 = 0, n = 0, p = 0;
    e[s] = id; pile[p++] = s;
    while (p) {
      const i = pile[--p], y = (i / w) | 0, x = i - y * w; n++;
      if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y;
      if (x && !e[i - 1]) { e[i - 1] = id; pile[p++] = i - 1; } if (x < w - 1 && !e[i + 1]) { e[i + 1] = id; pile[p++] = i + 1; }
      if (y && !e[i - w]) { e[i - w] = id; pile[p++] = i - w; } if (y < h - 1 && !e[i + w]) { e[i + w] = id; pile[p++] = i + w; }
    }
    liste.push({ id, n, x: x0, y: y0, w: x1 - x0 + 1, h: y1 - y0 + 1 });
  }
  for (let i = 0; i < n0; i++) if (e[i] < 0) e[i] = 0;
  return { e, liste };
}

// Retire les miettes et bouche les trous d'une silhouette issue de la sélection automatique.
export function nettoyer(m, w, h) {
  const o = m.slice(), a = composantes(o, w, h, 1);
  const max = Math.max(0, ...a.liste.map((c) => c.n));
  for (let i = 0; i < o.length; i++) if (o[i] && a.liste[a.e[i] - 1].n < max * 0.06) o[i] = 0;
  const t = composantes(o, w, h, 0);
  for (let i = 0; i < o.length; i++) if (!o[i]) {
    const c = t.liste[t.e[i] - 1];
    const touche = c.x === 0 || c.y === 0 || c.x + c.w === w || c.y + c.h === h;
    if (!touche && c.n < max * 0.25) o[i] = 1;
  }
  return o;
}

// Ne garde que le morceau désigné par le point (x, y), en tolérant de petites coupures.
export function morceauSous(m, w, h, x, y) {
  const c = composantes(dilater(m, w, h, 2), w, h), id = c.e[Math.min(h - 1, y | 0) * w + Math.min(w - 1, x | 0)]; if (!id) return m;
  const o = new Uint8Array(w * h); for (let i = 0; i < o.length; i++) if (m[i] && c.e[i] === id) o[i] = 1; return o;
}

export function iou(a, b) {
  let i = 0, u = 0;
  for (let k = 0; k < a.length; k++) { if (a[k] && b[k]) i++; if (a[k] || b[k]) u++; }
  return u ? i / u : 0;
}

export function redimMasque(m, w, h, W, H) {
  if (w === W && h === H) return m.slice();
  const o = new Uint8Array(W * H), sx = w / W, sy = h / H;
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
    const fx = borne((x + 0.5) * sx - 0.5, 0, w - 1), fy = borne((y + 0.5) * sy - 0.5, 0, h - 1);
    const x0 = fx | 0, y0 = fy | 0, x1 = Math.min(x0 + 1, w - 1), y1 = Math.min(y0 + 1, h - 1), ax = fx - x0, ay = fy - y0;
    const v = (m[y0 * w + x0] * (1 - ax) + m[y0 * w + x1] * ax) * (1 - ay) + (m[y1 * w + x0] * (1 - ax) + m[y1 * w + x1] * ax) * ay;
    o[y * W + x] = v >= 0.5 ? 1 : 0;
  }
  return o;
}

/* ---------- Images ---------- */

export function enGris(rgba, n = rgba.length / 4) {
  const g = new Uint8Array(n);
  for (let i = 0, j = 0; i < n; i++, j += 4) g[i] = (rgba[j] * 77 + rgba[j + 1] * 150 + rgba[j + 2] * 29) >> 8;
  return g;
}

// Extrait un rectangle d'une image RGBA vers du RGB flottant.
export function extraireRVB(src, sw, x0, y0, w, h) {
  const o = new Float32Array(w * h * 3);
  for (let y = 0, k = 0; y < h; y++) {
    let j = ((y0 + y) * sw + x0) * 4;
    for (let x = 0; x < w; x++, j += 4) { o[k++] = src[j]; o[k++] = src[j + 1]; o[k++] = src[j + 2]; }
  }
  return o;
}

// Redimensionne du flottant à c canaux : moyenne de surface en réduction, bilinéaire en agrandissement.
export function redim(src, w, h, W, H, c = 3) {
  const axe = (n, N) => { // pour chaque case : première source, nombre de sources, poids
    const s = n / N, L = Math.ceil(Math.max(1, s)) + 1, d = new Int32Array(N), l = new Int32Array(N), p = new Float32Array(N * L);
    for (let i = 0; i < N; i++) {
      if (s > 1) {
        const a = i * s, b = Math.min(n, a + s); d[i] = Math.floor(a);
        for (let k = d[i]; k < Math.ceil(b - 1e-6); k++) p[i * L + l[i]++] = (Math.min(b, k + 1) - Math.max(a, k)) / (b - a);
      } else {
        const f = borne((i + 0.5) * s - 0.5, 0, n - 1), k = f | 0; d[i] = k; l[i] = 1; p[i * L] = 1 - (f - k); if (f > k) { l[i] = 2; p[i * L + 1] = f - k; }
      }
    }
    return { d, l, p, L };
  };
  const X = axe(w, W), Y = axe(h, H), lc = W * c, o = new Float32Array(lc * H), lignes = new Map();
  const ligne = (y) => { // réduction horizontale, calculée une seule fois par ligne source
    let t = lignes.get(y); if (t) return t; t = new Float32Array(lc); const b0 = y * w * c;
    if (c === 3) for (let x = 0; x < W; x++) { let r = 0, g = 0, b = 0, a = b0 + X.d[x] * 3; for (let k = 0, q = x * X.L; k < X.l[x]; k++, q++, a += 3) { const p = X.p[q]; r += src[a] * p; g += src[a + 1] * p; b += src[a + 2] * p; } t[x * 3] = r; t[x * 3 + 1] = g; t[x * 3 + 2] = b; }
    else for (let x = 0; x < W; x++) for (let k = 0, q = x * X.L; k < X.l[x]; k++, q++) { const a = b0 + (X.d[x] + k) * c, p = X.p[q]; for (let i = 0; i < c; i++) t[x * c + i] += src[a + i] * p; }
    lignes.set(y, t); return t;
  };
  for (let y = 0; y < H; y++) {
    for (const k of lignes.keys()) if (k < Y.d[y]) lignes.delete(k);
    const b = y * lc; for (let k = 0; k < Y.l[y]; k++) { const t = ligne(Math.min(h - 1, Y.d[y] + k)), p = Y.p[y * Y.L + k]; for (let i = 0; i < lc; i++) o[b + i] += t[i] * p; }
  }
  return o;
}

// Interpolation « tirer-pousser » : étend des valeurs connues (poids > 0) à toute la grille, en douceur.
export function tirerPousser(v, p, w, h, c = 3) {
  const niv = [{ v, p, w, h }];
  while (niv[niv.length - 1].w > 1 || niv[niv.length - 1].h > 1) {
    const a = niv[niv.length - 1], W = (a.w + 1) >> 1, H = (a.h + 1) >> 1;
    const nv = new Float32Array(W * H * c), np = new Float32Array(W * H);
    for (let y = 0; y < a.h; y++) for (let x = 0; x < a.w; x++) {
      const i = y * a.w + x, q = a.p[i]; if (!q) continue;
      const j = (y >> 1) * W + (x >> 1); np[j] += q;
      for (let k = 0; k < c; k++) nv[j * c + k] += a.v[i * c + k] * q;
    }
    for (let j = 0; j < np.length; j++) if (np[j]) { for (let k = 0; k < c; k++) nv[j * c + k] /= np[j]; np[j] = Math.min(1, np[j]); }
    niv.push({ v: nv, p: np, w: W, h: H });
  }
  for (let l = niv.length - 2; l >= 0; l--) {
    const a = niv[l], b = niv[l + 1];
    for (let y = 0; y < a.h; y++) for (let x = 0; x < a.w; x++) {
      const i = y * a.w + x, q = a.p[i]; if (q >= 1) continue;
      const fx = borne((x + 0.5) / 2 - 0.5, 0, b.w - 1), fy = borne((y + 0.5) / 2 - 0.5, 0, b.h - 1);
      const x0 = fx | 0, y0 = fy | 0, x1 = Math.min(x0 + 1, b.w - 1), y1 = Math.min(y0 + 1, b.h - 1), ux = fx - x0, uy = fy - y0;
      for (let k = 0; k < c; k++) {
        const e = (b.v[(y0 * b.w + x0) * c + k] * (1 - ux) + b.v[(y0 * b.w + x1) * c + k] * ux) * (1 - uy)
          + (b.v[(y1 * b.w + x0) * c + k] * (1 - ux) + b.v[(y1 * b.w + x1) * c + k] * ux) * uy;
        a.v[i * c + k] = a.v[i * c + k] * q + e * (1 - q);
      }
    }
  }
  return v;
}

// L'IA travaille en 512 px : sur une grande photo, son résultat est flou. On lui rend le grain et la
// texture du reste de l'image en recopiant les détails fins des zones connues qui lui ressemblent (PatchMatch).
export function rendreDetails(img, flou, trou, w, h) {
  const g = new Float32Array(w * h);
  for (let i = 0; i < g.length; i++) g[i] = flou[i * 3] * 0.3 + flou[i * 3 + 1] * 0.59 + flou[i * 3 + 2] * 0.11;
  const loin = distanceAuMasque(trou, w, h), M = 4, src = [], cible = [];
  for (let y = M; y < h - M; y++) for (let x = M; x < w - M; x++) {
    const i = y * w + x; if (trou[i]) cible.push(i); else if (loin[i] > 4) src.push(i);
  }
  if (src.length < 200 || !cible.length) return;
  let graine = 12345; const alea = () => (graine = (graine * 1103515245 + 12345) & 0x7fffffff) / 0x7fffffff;
  const d = 3 * w, o0 = -d - 3, o1 = -d, o2 = -d + 3, o6 = d - 3, o7 = d, o8 = d + 3, N = w * h;
  const nnf = new Int32Array(N).fill(-1), cout = new Float32Array(N).fill(1e9), permis = new Uint8Array(N); for (const i of src) permis[i] = 1;
  const essai = (i, j) => {
    const max = cout[i], a = i * 3, b = j * 3; let v = flou[a] - flou[b], s = v * v; v = flou[a + 1] - flou[b + 1]; s += v * v; v = flou[a + 2] - flou[b + 2]; s += v * v; if (s >= max) return;
    v = g[i + o0] - g[j + o0]; s += v * v; v = g[i + o1] - g[j + o1]; s += v * v; v = g[i + o2] - g[j + o2]; s += v * v; if (s >= max) return;
    v = g[i - 3] - g[j - 3]; s += v * v; v = g[i] - g[j]; s += v * v; v = g[i + 3] - g[j + 3]; s += v * v; if (s >= max) return;
    v = g[i + o6] - g[j + o6]; s += v * v; v = g[i + o7] - g[j + o7]; s += v * v; v = g[i + o8] - g[j + o8]; s += v * v;
    if (s < max) { cout[i] = s; nnf[i] = j; }
  };
  for (const i of cible) essai(i, src[(alea() * src.length) | 0]);
  for (let t = 0; t < 3; t++) {
    const s = t % 2 ? -1 : 1;
    for (let q = 0; q < cible.length; q++) {
      const i = cible[s > 0 ? q : cible.length - 1 - q];
      let j = nnf[i - s]; if (j >= 0 && permis[j + s]) essai(i, j + s);
      j = nnf[i - s * w]; if (j >= 0 && j + s * w >= 0 && j + s * w < N && permis[j + s * w]) essai(i, j + s * w);
      for (let r = Math.max(w, h) / 2; r > 2; r /= 4) {
        const c = nnf[i], cy = (c / w) | 0, x = (c - cy * w + (alea() * 2 - 1) * r) | 0, y = (cy + (alea() * 2 - 1) * r) | 0;
        if (x >= 0 && x < w && y >= 0 && y < h && permis[y * w + x]) essai(i, y * w + x);
      }
    }
  }
  for (const i of cible) { const j = nnf[i]; if (j >= 0) for (let k = 0; k < 3; k++) img[i * 3 + k] = flou[i * 3 + k] + img[j * 3 + k] - flou[j * 3 + k]; }
}

/* ---------- Mouvement ---------- */

export function pyramide(g, w, h, n = 4) {
  const p = [{ g, w, h }];
  while (p.length < n && Math.min(p[p.length - 1].w, p[p.length - 1].h) > 40) {
    const a = p[p.length - 1], W = a.w >> 1, H = a.h >> 1, o = new Uint8Array(W * H);
    for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
      const i = 2 * y * a.w + 2 * x; o[y * W + x] = (a.g[i] + a.g[i + 1] + a.g[i + a.w] + a.g[i + a.w + 1] + 2) >> 2;
    }
    p.push({ g: o, w: W, h: H });
  }
  return p;
}

// Meilleurs coins (Shi-Tomasi), au plus un par cellule, là où permis(i) est vrai.
export function coins(g, w, h, permis, cellule, max = 200) {
  const l = [];
  for (let cy = 4; cy < h - 4; cy += cellule) for (let cx = 4; cx < w - 4; cx += cellule) {
    let mieux = 60, bx = -1, by = -1;
    for (let y = cy; y < Math.min(cy + cellule, h - 4); y += 2) for (let x = cx; x < Math.min(cx + cellule, w - 4); x += 2) {
      if (!permis(y * w + x)) continue;
      let a = 0, b = 0, d = 0;
      for (let v = -2; v <= 2; v++) for (let u = -2; u <= 2; u++) {
        const i = (y + v) * w + x + u, gx = g[i + 1] - g[i - 1], gy = g[i + w] - g[i - w];
        a += gx * gx; b += gx * gy; d += gy * gy;
      }
      const s = (a + d - Math.sqrt((a - d) ** 2 + 4 * b * b)) / 2;
      if (s > mieux) { mieux = s; bx = x; by = y; }
    }
    if (bx >= 0) l.push([bx, by, mieux]);
  }
  return l.sort((a, b) => b[2] - a[2]).slice(0, max);
}

// Lucas-Kanade pyramidal. Renvoie pour chaque point sa position dans B, ou null.
export function suivrePoints(A, B, pts, depart, R = 6) {
  const N = (2 * R + 1) ** 2, I = new Float32Array(N), Gx = new Float32Array(N), Gy = new Float32Array(N);
  const lire = (p, x, y) => {
    x = borne(x, 0, p.w - 1.001); y = borne(y, 0, p.h - 1.001);
    const x0 = x | 0, y0 = y | 0, a = x - x0, b = y - y0, i = y0 * p.w + x0, g = p.g;
    return (g[i] * (1 - a) + g[i + 1] * a) * (1 - b) + (g[i + p.w] * (1 - a) + g[i + p.w + 1] * a) * b;
  };
  return pts.map((pt, k) => {
    const d0 = depart ? depart[k] : pt; let dx = d0[0] - pt[0], dy = d0[1] - pt[1], err = 0;
    const nv = Math.min(A.length, B.length);
    for (let l = nv - 1; l >= 0; l--) {
      const s = 1 / (1 << l), a = A[l], b = B[l], px = (pt[0] + 0.5) * s - 0.5, py = (pt[1] + 0.5) * s - 0.5;
      let xx = 0, xy = 0, yy = 0, q = 0;
      for (let v = -R; v <= R; v++) for (let u = -R; u <= R; u++, q++) {
        I[q] = lire(a, px + u, py + v);
        Gx[q] = (lire(a, px + u + 1, py + v) - lire(a, px + u - 1, py + v)) / 2;
        Gy[q] = (lire(a, px + u, py + v + 1) - lire(a, px + u, py + v - 1)) / 2;
        xx += Gx[q] * Gx[q]; xy += Gx[q] * Gy[q]; yy += Gy[q] * Gy[q];
      }
      const det = xx * yy - xy * xy; if (det < 1) { if (l === 0) return null; continue; }
      let ux = dx * s, uy = dy * s;
      for (let it = 0; it < 12; it++) {
        let ex = 0, ey = 0; q = 0; err = 0;
        for (let v = -R; v <= R; v++) for (let u = -R; u <= R; u++, q++) {
          const d = I[q] - lire(b, px + ux + u, py + uy + v); ex += d * Gx[q]; ey += d * Gy[q]; err += Math.abs(d);
        }
        const mx = (yy * ex - xy * ey) / det, my = (xx * ey - xy * ex) / det;
        ux += mx; uy += my; if (mx * mx + my * my < 1e-4) break;
      }
      dx = ux / s; dy = uy / s;
    }
    const x = pt[0] + dx, y = pt[1] + dy;
    if (!(x >= 0 && y >= 0 && x < A[0].w && y < A[0].h) || err / N > 22) return null;
    return [x, y];
  });
}

export function appliquer(H, x, y) {
  const z = H[6] * x + H[7] * y + H[8]; return [(H[0] * x + H[1] * y + H[2]) / z, (H[3] * x + H[4] * y + H[5]) / z];
}
export function composer(B, A) { // applique A puis B
  const o = new Array(9);
  for (let i = 0; i < 3; i++) for (let j = 0; j < 3; j++) o[i * 3 + j] = B[i * 3] * A[j] + B[i * 3 + 1] * A[3 + j] + B[i * 3 + 2] * A[6 + j];
  return o.map((v) => v / o[8]);
}
export function inverser(m) {
  const [a, b, c, d, e, f, g, h, i] = m, A = e * i - f * h, B = f * g - d * i, C = d * h - e * g, D = a * A + b * B + c * C;
  return [A, c * h - b * i, b * f - c * e, B, a * i - c * g, c * d - a * f, C, b * g - a * h, a * e - b * d].map((v) => v / D);
}
function resoudre(M, n) { // Gauss, matrice augmentée n x (n+1)
  for (let c = 0; c < n; c++) {
    let p = c; for (let r = c + 1; r < n; r++) if (Math.abs(M[r][c]) > Math.abs(M[p][c])) p = r;
    if (Math.abs(M[p][c]) < 1e-10) return null; [M[c], M[p]] = [M[p], M[c]];
    for (let r = 0; r < n; r++) if (r !== c) { const f = M[r][c] / M[c][c]; if (f) for (let k = c; k <= n; k++) M[r][k] -= f * M[c][k]; }
  }
  return M.map((l, i) => l[n] / l[i]);
}
function ajuster(P, Q, idx, type, s) { // moindres carrés ; s = échelle de normalisation
  const n = type === 'homographie' ? 8 : 4, M = Array.from({ length: n }, () => new Array(n + 1).fill(0));
  const ajoute = (l, b) => { for (let i = 0; i < n; i++) if (l[i]) { for (let j = 0; j < n; j++) M[i][j] += l[i] * l[j]; M[i][n] += l[i] * b; } };
  const ox = P[idx[0]][0], oy = P[idx[0]][1];
  for (const i of idx) {
    const x = (P[i][0] - ox) / s, y = (P[i][1] - oy) / s, u = (Q[i][0] - ox) / s, v = (Q[i][1] - oy) / s;
    if (n === 8) { ajoute([x, y, 1, 0, 0, 0, -u * x, -u * y], u); ajoute([0, 0, 0, x, y, 1, -v * x, -v * y], v); }
    else { ajoute([x, -y, 1, 0], u); ajoute([y, x, 0, 1], v); }
  }
  const r = resoudre(M, n); if (!r) return null;
  const H = n === 8 ? [...r, 1] : [r[0], -r[1], r[2], r[1], r[0], r[3], 0, 0, 1];
  return composer([s, 0, ox, 0, s, oy, 0, 0, 1], composer(H, [1 / s, 0, -ox / s, 0, 1 / s, -oy / s, 0, 0, 1]));
}

// Transformation dominante entre deux nuages de points (RANSAC). type : 'homographie' ou 'similitude'.
export function transformation(P, Q, type, seuil = 1.2, taille = 500) {
  const idx = []; for (let i = 0; i < P.length; i++) if (Q[i]) idx.push(i);
  const k = type === 'homographie' ? 4 : 2; if (idx.length < k + 2) return null;
  let graine = 7; const alea = (n) => ((graine = (graine * 1103515245 + 12345) & 0x7fffffff) >> 8) % n;
  const bons = (H) => idx.filter((i) => { const [x, y] = appliquer(H, P[i][0], P[i][1]); return (x - Q[i][0]) ** 2 + (y - Q[i][1]) ** 2 < seuil * seuil; });
  let mieux = [];
  for (let t = 0; t < 160; t++) {
    const e = new Set(); let garde = 0; while (e.size < k && garde++ < 50) e.add(idx[alea(idx.length)]);
    const H = ajuster(P, Q, [...e], type, taille); if (!H || !H.every(Number.isFinite)) continue;
    const b = bons(H); if (b.length > mieux.length) { mieux = b; if (b.length > idx.length * 0.95) break; }
  }
  if (mieux.length < k + 1) return null;
  let H = null;
  for (let t = 0; t < 3; t++) { const n = ajuster(P, Q, mieux, type, taille); if (!n) break; H = n; mieux = bons(H); if (mieux.length < k + 1) break; }
  return H && { H, n: mieux.length, part: mieux.length / idx.length };
}

export function deplacementMax(H, w, h) {
  let m = 0; for (const [x, y] of [[0, 0], [w, 0], [0, h], [w, h], [w / 2, h / 2]]) { const [u, v] = appliquer(H, x, y); m = Math.max(m, Math.hypot(u - x, v - y)); }
  return m;
}
export function changerEchelle(H, s) { return composer([s, 0, 0, 0, s, 0, 0, 0, 1], composer(H, [1 / s, 0, 0, 0, 1 / s, 0, 0, 0, 1])); }

export function deformerMasque(m, w, h, H) {
  const I = inverser(H), o = new Uint8Array(w * h), c = cadre(m, w, h); if (!c) return o;
  let x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9;
  for (const [x, y] of [[c.x, c.y], [c.x + c.w, c.y], [c.x, c.y + c.h], [c.x + c.w, c.y + c.h]]) {
    const [u, v] = appliquer(H, x, y); x0 = Math.min(x0, u); y0 = Math.min(y0, v); x1 = Math.max(x1, u); y1 = Math.max(y1, v);
  }
  for (let y = Math.max(0, Math.floor(y0) - 1); y <= Math.min(h - 1, y1 + 1); y++) for (let x = Math.max(0, Math.floor(x0) - 1); x <= Math.min(w - 1, x1 + 1); x++) {
    const [u, v] = appliquer(I, x, y), a = Math.round(u), b = Math.round(v);
    if (a >= 0 && b >= 0 && a < w && b < h && m[b * w + a]) o[y * w + x] = 1;
  }
  return o;
}

export function changementDePlan(a, b) { // deux images grises de même taille
  const h = new Float32Array(32), n = a.length; let d = 0, k = 0;
  for (let i = 0; i < n; i += 7) { h[a[i] >> 3]++; h[b[i] >> 3]--; d += Math.abs(a[i] - b[i]); k++; }
  let s = 0; for (const v of h) s += Math.abs(v);
  return s / k > 0.55 && d / k > 18 || d / k > 60;
}

/* ---------- Remplissage temporel ---------- */

// Valeur, au point (x, y) de la petite grille, d'un champ de distance (interpolation bilinéaire).
export function lireChamp(c, w, h, x, y) {
  x = borne(x, 0, w - 1.001); y = borne(y, 0, h - 1.001);
  const x0 = x | 0, y0 = y | 0, a = x - x0, b = y - y0, i = y0 * w + x0;
  return (c[i] * (1 - a) + c[i + 1] * a) * (1 - b) + (c[i + w] * (1 - a) + c[i + w + 1] * a) * b;
}

/**
 * Reconstruit le fond d'une zone à partir d'autres images de la même vidéo.
 * zone    : { x, y, w, h, px (RGBA de l'image courante), dist (distance au trou, 0 = à effacer) }
 * sources : [{ px (RGBA pleine image), W, H, T (homographie zone pleine image -> source), valide(x, y), synth }]
 *           T0 (facultatif) : estimation grossière de T, pour écarter sans la recaler une source qui ne montrerait rien d'utile ;
 *           les sources réelles d'abord ; `synth` (Uint8Array) limite la source aux pixels inventés par l'IA.
 * Renvoie { fond (RGB flottant), manque (Uint8Array), reste }.
 */
export function fondDepuisSources(zone, sources, anneau = 7, K = 5) {
  const { w, h, px, dist } = zone, n = w * h;
  const slot = new Int32Array(n).fill(-1), pts = [];
  for (let i = 0; i < n; i++) if (dist[i] <= anneau) { slot[i] = pts.length; pts.push(i); }
  const N = pts.length, val = new Float32Array(N * K * 3), nb = new Uint8Array(N), tmp = new Float32Array(N * 3), ok = new Uint8Array(N);
  let trous = 0; for (const i of pts) if (dist[i] <= 0) trous++;
  let meilleurErr = 1e9;
  const lireSource = (s, filtre) => {
    const { T, W, H, px: p } = s; let e = 0, ne = 0; const o = [0, 0, 0], [t0, t1, t2, t3, t4, t5, t6, t7, t8] = T || IDENTITE;
    for (let k = 0; k < N; k++) {
      ok[k] = 0; const i = pts[k], di = dist[i]; if (filtre ? !filtre(k) : di <= 0 && nb[k] >= K) continue;
      const y0 = (i / w) | 0, x = zone.x + i - y0 * w, y = zone.y + y0; let u = x, v = y;
      if (T) { const z = t6 * x + t7 * y + t8; u = (t0 * x + t1 * y + t2) / z; v = (t3 * x + t4 * y + t5) / z; }
      if (!(u >= 0 && v >= 0 && u <= W - 1 && v <= H - 1) || !s.valide(u, v)) continue;
      const xs = u | 0, ys = v | 0, a = u - xs, b = v - ys, j = (ys * W + xs) * 4, q = k * 3; let r, g, l;
      if (a < 1e-3 && b < 1e-3) { r = p[j]; g = p[j + 1]; l = p[j + 2]; } else {
        const j1 = xs < W - 1 ? j + 4 : j, dy = ys < H - 1 ? W * 4 : 0, j2 = j + dy, j3 = j1 + dy, c0 = (1 - a) * (1 - b), c1 = a * (1 - b), c2 = (1 - a) * b, c3 = a * b;
        r = p[j] * c0 + p[j1] * c1 + p[j2] * c2 + p[j3] * c3; g = p[j + 1] * c0 + p[j1 + 1] * c1 + p[j2 + 1] * c2 + p[j3 + 1] * c3; l = p[j + 2] * c0 + p[j1 + 2] * c1 + p[j2 + 2] * c2 + p[j3 + 2] * c3;
      }
      tmp[q] = r; tmp[q + 1] = g; tmp[q + 2] = l; ok[k] = 1;
      if (di > 1) { ne++; o[0] += px[i * 4] - r; o[1] += px[i * 4 + 1] - g; o[2] += px[i * 4 + 2] - l; }
    }
    if (ne > 20) {
      for (let c = 0; c < 3; c++) o[c] = borne(o[c] / ne, -30, 30);
      for (let k = 0; k < N; k++) if (ok[k] && dist[pts[k]] > 1) e += Math.abs(px[pts[k] * 4 + 1] - tmp[k * 3 + 1] - o[1]);
      e /= ne;
    } else { o.fill(0); e = -1; }
    return { o, e };
  };
  // Part des points du trou (échantillonnés) que cette source montre, d'après sa position approximative.
  const apport = (s, manque) => {
    const T = s.T0 === undefined ? s.T : s.T0; let vus = 0, tous = 0;
    for (let k = 0; k < N; k += 7) {
      const i = pts[k]; if (dist[i] > 0 || !manque(k)) continue; tous++; let u = zone.x + (i % w), v = zone.y + ((i / w) | 0);
      if (T) { const x = u, y = v, z = T[6] * x + T[7] * y + T[8]; u = (T[0] * x + T[1] * y + T[2]) / z; v = (T[3] * x + T[4] * y + T[5]) / z; }
      if (u >= 0 && v >= 0 && u <= s.W - 1 && v <= s.H - 1 && s.valide(u, v)) vus++;
    }
    return tous < 20 ? 1 : vus < 3 ? 0 : vus / tous;
  };
  // Les images qui montrent le plus du trou passent d'abord (à égalité, les plus proches) : cinq bons témoins suffisent en général.
  const parts = new Map(sources.map((s) => [s, s.synth ? 0 : Math.round(apport(s, () => true) * 5)]));
  sources = sources.filter((s) => !s.synth).sort((a, b) => parts.get(b) - parts.get(a)).concat(sources.filter((s) => s.synth));
  let lues = 0;
  for (const s of sources) if (!s.synth) {
    const assez = lues < 8 ? K : 2; // ensuite, on ne cherche plus que les endroits presque sans témoin
    let plein = true; for (let k = 0; k < N && plein; k++) if (nb[k] < assez && dist[pts[k]] <= 0) plein = false; if (plein) break; if (!apport(s, (k) => nb[k] < assez)) continue; lues++;
    const { o, e } = lireSource(s);
    if (e >= 0) { if (e > 14 && e > meilleurErr * 2.2) continue; meilleurErr = Math.min(meilleurErr, e); }
    for (let k = 0; k < N; k++) if (ok[k] && nb[k] < K) { const q = (k * K + nb[k]++) * 3; for (let c = 0; c < 3; c++) val[q + c] = tmp[k * 3 + c] + o[c]; }
  }
  const fond = new Float32Array(n * 3), su = new Uint8Array(N), ordre = [];
  for (let k = 0; k < N; k++) {
    const m = nb[k]; if (!m) continue; su[k] = 1; ordre.length = 0;
    for (let q = 0; q < m; q++) { const a = (k * K + q) * 3; ordre.push([val[a] * 0.3 + val[a + 1] * 0.59 + val[a + 2] * 0.11, a]); }
    ordre.sort((a, b) => a[0] - b[0]);
    const a = m < 3 ? 0 : (m - 1) >> 1, b = m < 3 ? m - 1 : m >> 1; // médiane : un passant présent sur une image ne laisse pas de trace
    for (let c = 0; c < 3; c++) fond[pts[k] * 3 + c] = (val[ordre[a][1] + c] + val[ordre[b][1] + c]) / 2;
  }
  for (const s of sources) if (s.synth) {
    let vide = true; for (let k = 0; k < N && vide; k++) if (!su[k] && dist[pts[k]] <= 0) vide = false; if (vide) break; if (!apport(s, (k) => !su[k])) continue;
    const { o } = lireSource(s, (k) => !su[k]);
    for (let k = 0; k < N; k++) if (ok[k] && !su[k]) { su[k] = 1; for (let c = 0; c < 3; c++) fond[pts[k] * 3 + c] = tmp[k * 3 + c] + o[c]; }
  }
  const manque = new Uint8Array(n); let reste = 0;
  for (let k = 0; k < N; k++) if (!su[k] && dist[pts[k]] <= 0) { manque[pts[k]] = 1; reste++; }
  const connu = new Uint8Array(n); for (let k = 0; k < N; k++) connu[pts[k]] = su[k];
  return { fond, manque, reste, trous, connu };
}

// Colle le fond dans la zone : corrige les écarts de lumière au bord, puis fond la couture sur 2 à 3 pixels.
export function coller(zone, fond, connu, anneau = 7) {
  const { w, h, px, dist } = zone, n = w * h, d = new Float32Array(n * 3), p = new Float32Array(n);
  for (let i = 0; i < n; i++) if (dist[i] > 0.5 && dist[i] <= anneau && connu[i]) {
    p[i] = 1; for (let c = 0; c < 3; c++) d[i * 3 + c] = borne(px[i * 4 + c] - fond[i * 3 + c], -35, 35);
  }
  // Un bout d'objet oublié ou une ombre au bord ne doit pas baver dans le trou : on écarte les points aberrants.
  const l = []; for (let i = 0; i < n; i++) if (p[i]) l.push(d[i * 3] + d[i * 3 + 1] + d[i * 3 + 2]);
  if (l.length > 50) { l.sort((a, b) => a - b); const med = l[l.length >> 1], tol = Math.max(24, (l[Math.floor(l.length * 0.75)] - l[Math.floor(l.length * 0.25)]) * 2); for (let i = 0; i < n; i++) if (p[i] && Math.abs(d[i * 3] + d[i * 3 + 1] + d[i * 3 + 2] - med) > tol) p[i] = 0; }
  // poids faibles : le tirer-pousser moyenne le bruit de l'anneau au lieu de le recopier
  for (let i = 0; i < n; i++) p[i] *= 0.05;
  tirerPousser(d, p, w, h, 3);
  for (let i = 0; i < n; i++) {
    if (!connu[i] || dist[i] >= 3) continue;
    const a = dist[i] <= 0 ? 1 : (1 - dist[i] / 3) ** 2;
    for (let c = 0; c < 3; c++) px[i * 4 + c] = borne(Math.round(px[i * 4 + c] * (1 - a) + (fond[i * 3 + c] + d[i * 3 + c]) * a), 0, 255);
  }
}
