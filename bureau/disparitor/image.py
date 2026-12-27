"""Calculs sur les images : silhouettes, sélection automatique, reconstruction par IA et raccords.

Conventions : une image est un tableau uint8 (h, w, 3) en RVB ; un masque est un uint8 (h, w) où 1 = à effacer.
"""
from collections import OrderedDict

import cv2
import numpy as np

from . import modeles

TAILLES = {"lama": 256, "migan": 512}
FIN = 512  # LaMa existe aussi en 512 px (mêmes poids) : quatre fois plus de calcul, pour un décor inventé plus net et mieux construit


class Annulation(Exception):
    pass


class Refus(Exception):
    """Erreur prévue, dont le texte est destiné à l'utilisateur."""


# ---------- Masques ----------

def distance(m, dedans=False):
    """Distance de chaque pixel au masque (0 dans le masque) ; dedans=True : profondeur à l'intérieur du masque."""
    s = (m != 0) if dedans else (m == 0)
    if s.all():
        return np.full(m.shape, 1e6, np.float32)
    return cv2.distanceTransform(s.astype(np.uint8), cv2.DIST_L2, 5)


def dilater(m, r):
    return (distance(m) <= r).astype(np.uint8) if r > 0 and m.any() else m.copy()


def cadre(m):
    """(x, y, w, h) du masque, ou None s'il est vide."""
    x, y, w, h = cv2.boundingRect(m)
    return (x, y, w, h) if w and h else None


def nettoyer(m):
    """Retire les miettes et bouche les petits trous d'une silhouette issue de la sélection automatique."""
    n, e, s, _ = cv2.connectedComponentsWithStats(m, connectivity=4)
    if n < 2:
        return m.copy()
    aires = s[:, cv2.CC_STAT_AREA].copy()
    aires[0] = 0
    grand = aires.max()
    o = (aires >= grand * 0.06)[e] & (m > 0)
    n, e, s, _ = cv2.connectedComponentsWithStats((~o).astype(np.uint8), connectivity=4)
    h, w = m.shape
    touche = (s[:, 0] == 0) | (s[:, 1] == 0) | (s[:, 0] + s[:, 2] == w) | (s[:, 1] + s[:, 3] == h)
    trou = ~touche & (s[:, cv2.CC_STAT_AREA] < grand * 0.25)
    trou[0] = False
    return (o | trou[e]).astype(np.uint8)


def morceau_sous(m, x, y):
    """Ne garde que le morceau désigné par le point, en tolérant de petites coupures."""
    h, w = m.shape
    _, e = cv2.connectedComponents(dilater(m, 2), connectivity=4)
    i = e[min(h - 1, max(0, int(y))), min(w - 1, max(0, int(x)))]
    return ((e == i) & (m > 0)).astype(np.uint8) if i else m


def iou(a, b):
    u = np.count_nonzero(a | b)
    return np.count_nonzero(a & b) / u if u else 0.0


def redim_masque(m, w, h):
    if m.shape == (h, w):
        return m.copy()
    return (cv2.resize(m.astype(np.float32), (w, h), interpolation=cv2.INTER_LINEAR) >= 0.5).astype(np.uint8)


def redim(img, w, h):
    """Moyenne de surface en réduction, bilinéaire en agrandissement."""
    reduit = w < img.shape[1] or h < img.shape[0]
    return cv2.resize(img, (w, h), interpolation=cv2.INTER_AREA if reduit else cv2.INTER_LINEAR)


# ---------- Raccords ----------

def tirer_pousser(v, p):
    """Étend des valeurs connues (poids p > 0) à toute la grille, en douceur. v : (h, w, 3) flottant, p : (h, w)."""
    niveaux = [(v.astype(np.float32), p.astype(np.float32))]
    while max(niveaux[-1][1].shape) > 1:
        a, q = niveaux[-1]
        h, w = q.shape
        H, W = (h + 1) // 2, (w + 1) // 2
        aq = np.zeros((2 * H, 2 * W, 3), np.float32)
        aq[:h, :w] = a * q[..., None]
        qq = np.zeros((2 * H, 2 * W), np.float32)
        qq[:h, :w] = q
        s = qq.reshape(H, 2, W, 2).sum((1, 3))
        r = aq.reshape(H, 2, W, 2, 3).sum((1, 3)) / np.maximum(s, 1e-9)[..., None]
        niveaux.append((r, np.minimum(1, s)))
    o = niveaux[-1][0]
    for a, q in reversed(niveaux[:-1]):
        h, w = q.shape
        e = cv2.resize(o, (o.shape[1] * 2, o.shape[0] * 2), interpolation=cv2.INTER_LINEAR).reshape(o.shape[0] * 2, o.shape[1] * 2, 3)[:h, :w]
        o = a * q[..., None] + e * (1 - q[..., None])
    return o


def coller(px, dist, fond, connu, anneau=7.0):
    """Colle le fond dans px (sur place) : corrige les écarts de lumière au bord, puis fond la couture sur 3 pixels."""
    bord = (dist > 0.5) & (dist <= anneau) & connu
    d = np.zeros(px.shape, np.float32)
    d[bord] = np.clip(px[bord].astype(np.float32) - fond[bord], -35, 35)
    if np.count_nonzero(bord) > 50:  # un bout d'objet oublié ou une ombre au bord ne doit pas baver dans le trou
        s = d.sum(2)
        q1, med, q3 = np.percentile(s[bord], (25, 50, 75))
        bord &= np.abs(s - med) <= max(24, (q3 - q1) * 2)
    d = tirer_pousser(d, bord * np.float32(0.05))  # poids faibles : le bruit de l'anneau est moyenné au lieu d'être recopié
    ici = connu & (dist < 3)
    a = np.where(dist <= 0, 1, (1 - dist / 3) ** 2)[ici][:, None]
    px[ici] = np.clip(np.rint(px[ici] * (1 - a) + (fond[ici] + d[ici]) * a), 0, 255).astype(np.uint8)


def _correspondances(flou, trou):
    """Pour chaque pixel du trou, le pixel connu qui lui ressemble le plus (PatchMatch, du grossier au fin)."""
    h, w = trou.shape
    n, m = h * w, 4
    dedans = np.zeros((h, w), bool)
    dedans[m:h - m, m:w - m] = True
    permis = dedans & (distance(trou) > 4)
    cible, source = np.flatnonzero(dedans & (trou > 0)), np.flatnonzero(permis)
    if len(source) < 200 or not len(cible):
        return None
    gris = flou @ np.float32([0.3, 0.59, 0.11])
    canaux = [flou[..., c] for c in range(3)] + [np.roll(gris, (-y, -x), (0, 1)) for y in (-3, 0, 3) for x in (-3, 0, 3)]
    desc = np.stack(canaux, -1).reshape(n, 12)
    permis = permis.ravel()
    alea = np.random.default_rng(1)
    choix = np.full(n, -1, np.int64)
    choix[cible] = source[alea.integers(0, len(source), len(cible))]
    pas_, rayon = (16, 8, 4, 2, 1, 1), max(w, h) / 2
    if len(cible) > 15000:  # la recherche se fait d'abord en deux fois plus petit, puis se précise
        H, W = h // 2, w // 2
        petit = _correspondances(redim(flou, W, H), (redim(trou.astype(np.float32), W, H) > 0).astype(np.uint8))
        if petit is not None:
            y, x = np.divmod(cible, w)
            v = petit[np.minimum(y // 2, H - 1) * W + np.minimum(x // 2, W - 1)]
            j = np.clip((v // W) * 2 + y % 2, 0, h - 1) * w + np.clip((v % W) * 2 + x % 2, 0, w - 1)
            bon = (v >= 0) & permis[j]
            choix[cible[bon]] = j[bon]
            pas_, rayon = (1,), 3
    dc = desc[cible]
    cout = np.square(dc - desc[choix[cible]]).sum(1)

    def essayer(j, bon):
        k = np.flatnonzero(bon)
        k = k[permis[j[k]] & (j[k] != choix[cible[k]])]
        c = np.square(dc[k] - desc[j[k]]).sum(1)
        mieux = c < cout[k]
        k, c = k[mieux], c[mieux]
        cout[k] = c
        choix[cible[k]] = j[k]

    for pas in pas_:
        for d in (pas, -pas, pas * w, -pas * w):  # la trouvaille du voisin, décalée d'autant, convient souvent
            j = choix[np.clip(cible - d, 0, n - 1)]
            bon = j >= 0
            j = j + d
            essayer(np.clip(j, 0, n - 1), bon & (j >= 0) & (j < n))
        r = rayon
        while r > 2:
            c = choix[cible]
            y, x = c // w + alea.uniform(-r, r, len(c)).astype(np.int64), c % w + alea.uniform(-r, r, len(c)).astype(np.int64)
            essayer(np.clip(y * w + x, 0, n - 1), (x >= 0) & (x < w) & (y >= 0) & (y < h))
            r /= 4
    return choix


def rendre_details(net, flou, trou):
    """L'IA travaille en petit : agrandi, son résultat est flou. On lui rend le grain du reste de l'image en recopiant
    les détails fins des zones connues qui lui ressemblent. Modifie `net` dans le trou."""
    choix = _correspondances(flou, trou)
    if choix is None:
        return
    cible = np.flatnonzero(choix >= 0)
    src = choix[cible]
    fn, ff = net.reshape(-1, 3), flou.reshape(-1, 3)
    fn[cible] = ff[cible] + fn[src] - ff[src]


# ---------- Effacement par IA ----------

def peindre(img, trou, nom, T=None):
    """img : (T, T, 3) flottant 0-255 ; trou : (T, T). Renvoie l'image complétée, de même taille."""
    T = T or TAILLES[nom]
    e = img.transpose(2, 0, 1)[None]
    if nom == "lama":
        r = modeles.executer(nom, T, image=np.ascontiguousarray(e / 255, np.float32), mask=trou[None, None].astype(np.float32))
    else:
        r = modeles.executer(nom, T, image=np.ascontiguousarray(np.rint(e), np.uint8), mask=((1 - trou) * 255)[None, None].astype(np.uint8))
    o = np.nan_to_num(next(iter(r.values()))[0].astype(np.float32)).transpose(1, 2, 0)
    return np.clip(o, 0, 255)


def effacer_dans(px, trou, qualite="soigne", avance=lambda p: None, verifier=lambda: None, vite=False, fin=False):
    """Efface `trou` dans px, sur place, par fenêtres carrées adaptées à l'épaisseur du trou.
    vite : une seule fenêtre par tache, quelle que soit sa taille (vidéo : un calcul par image au lieu de plusieurs).
    fin : l'IA travaille en 512 px au lieu de 256 (photos, et décor inventé une fois pour tout un plan)."""
    nom = "lama" if qualite == "soigne" else "migan"
    T = FIN if fin and nom == "lama" else TAILLES[nom]
    h, w = trou.shape
    reste, prof = trou.astype(bool), distance(trou, True)
    n, _, s, _ = cv2.connectedComponentsWithStats(dilater(trou, 40 if vite else 12), connectivity=4)
    taches = []
    for x, y, cw, ch, _ in s[1:n]:
        ep = prof[y:y + ch, x:x + cw].max()
        grand = max(cw, ch)
        S = max(256 if T == 256 else 512 if nom == "lama" else 320, round(min(grand * 2, max(512, ep * 7))))
        if vite and grand * 1.6 > S:
            # un aplat réclame bien plus de décor autour de lui qu'un trait : trois fois sa taille (mesuré sur des étiquettes de générique)
            S = round(grand * min(3.0, max(1.25, 1.25 + 30 * (ep / grand - 0.02))))
            if S > min(w, h):
                S = max(round(grand * 1.25), min(w, h))  # carrée tant que l'image le permet
            taches.append((x + cw / 2, y + ch / 2, S, (x, y, x + cw, y + ch), True))
            continue
        if grand * 1.6 <= S:
            taches.append((x + cw / 2, y + ch / 2, S, (x, y, x + cw, y + ch), True))
            continue
        nx, ny = max(1, int(np.ceil(cw / (S / 2)))), max(1, int(np.ceil(ch / (S / 2))))
        for j in range(ny):
            for i in range(nx):
                gx, gy = x + (i + 0.5) * cw / nx, y + (j + 0.5) * ch / ny
                taches.append((gx, gy, S, (int(gx - cw / nx / 2), int(gy - ch / ny / 2), int(np.ceil(gx + cw / nx / 2)) + 1, int(np.ceil(gy + ch / ny / 2)) + 1), False))
    for t, (gx, gy, S, (ax, ay, bx, by), seul) in enumerate(taches):
        verifier()
        avance(t / len(taches))
        cw, ch = min(w, S), min(h, S)
        x0, y0 = round(min(w - cw, max(0, gx - cw / 2))), round(min(h - ch, max(0, gy - ch / 2)))
        f = np.s_[y0:y0 + ch, x0:x0 + cw]
        m = reste[f].copy()
        ici = np.zeros((ch, cw), bool)
        ici[max(0, ay - y0):max(0, by - y0), max(0, ax - x0):max(0, bx - x0)] = True
        if not (m & ici).any():
            continue
        img = px[f].astype(np.float32)
        petit = redim(img, T, T)
        mp = (redim(m.astype(np.float32), T, T) > 0.01).astype(np.uint8)
        grand = redim(peindre(petit, mp, nom, T), cw, ch).copy()
        if max(cw, ch) > T * 1.25:
            flou = redim(petit, cw, ch)
            flou[m] = grand[m]
            net = img.copy()
            rendre_details(net, flou, m.astype(np.uint8))
            grand[m] = net[m]
        z, d = px[f].copy(), distance(m.astype(np.uint8))
        coller(z, d, grand, np.ones((ch, cw), bool), 5)
        poser = (m & ici) | (~m & (d < 3) & (ici | seul))
        px[f][poser] = z[poser]
        reste[f][m & ici] = False
    avance(1)


# ---------- Sélection automatique (SlimSAM) ----------

MOY, ECART = np.float32([123.675, 116.28, 103.53]), np.float32([58.395, 57.12, 57.375])


class Vue:
    """Empreinte d'une vue carrée (x0, y0, côté S, en pixels de l'image d'origine), calculée en `taille` px."""

    def __init__(self, img, W, H, x0, y0, S, taille):
        self.x0, self.y0, self.S, self.taille = x0, y0, S, taille
        ex, ey = img.shape[1] / W, img.shape[0] / H
        a, b = max(0, int(x0 * ex)), max(0, int(y0 * ey))
        c, d = min(img.shape[1], int(np.ceil((x0 + S) * ex))), min(img.shape[0], int(np.ceil((y0 + S) * ey)))
        k = taille / S
        l, h = max(1, min(taille, round((c - a) / ex * k))), max(1, min(taille, round((d - b) / ey * k)))
        t = np.zeros((taille, taille, 3), np.float32)
        t[:h, :l] = (redim(img[b:d, a:c], l, h).astype(np.float32) - MOY) / ECART
        r = modeles.executer("sam_enc", taille, pixel_values=np.ascontiguousarray(t.transpose(2, 0, 1)[None]))
        self.e, self.p = r["image_embeddings"], r["image_positional_embeddings"]

    def contient(self, c, W, H, g):
        """Le cadre c est-il entièrement dans la vue, avec une marge g (sauf au bord de l'image) ?"""
        x, y, w, h = c
        return not ((x > 2 and x < self.x0 + g) or (y > 2 and y < self.y0 + g)
                    or (x + w < W - 2 and x + w > self.x0 + self.S - g) or (y + h < H - 2 and y + h > self.y0 + self.S - g))

    def decouper(self, points, w, h, W):
        """points : [(x, y, étiquette)] en pixels d'origine (1 dedans, 0 dehors, 2 et 3 coins d'un cadre).
        Renvoie trois (masque w x h, score), du plus petit au plus grand."""
        k = 1024 / self.S
        r = modeles.executer("sam_dec", 0,
                             input_points=np.float32([[(x - self.x0) * k, (y - self.y0) * k] for x, y, _ in points])[None, None],
                             input_labels=np.int64([e for _, _, e in points])[None, None],
                             image_embeddings=self.e, image_positional_embeddings=self.p)
        L, q = self.taille // 4, W / w
        f = L / self.S
        A = np.float32([[q * f, 0, (0.5 * q - self.x0) * f - 0.5], [0, q * f, (0.5 * q - self.y0) * f - 0.5]])
        X, Y = (np.arange(w) + 0.5) * q, (np.arange(h) + 0.5) * q
        dans = ((X >= self.x0) & (X < self.x0 + self.S))[None] & ((Y >= self.y0) & (Y < self.y0 + self.S))[:, None]
        out = []
        for l, s in zip(r["pred_masks"].reshape(-1, L, L)[:3], r["iou_scores"].ravel()):
            v = cv2.warpAffine(l, A, (w, h), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REPLICATE)
            out.append((((v > 0) & dans).astype(np.uint8), float(s)))
        return sorted(out, key=lambda t: int(t[0].sum()))


_vues = OrderedDict()


def vue(cle, img, W, H, x0=0, y0=0, S=None, taille=672):
    S = S or max(W, H)
    cle = (cle, round(x0), round(y0), round(S), taille)
    if cle not in _vues:
        _vues[cle] = Vue(img, W, H, x0, y0, S, taille)
        while len(_vues) > 6:
            _vues.popitem(last=False)
    _vues.move_to_end(cle)
    return _vues[cle]


def oublier():
    _vues.clear()


def selectionner(cle, img, points, w, h, W=None, H=None):
    """Trois propositions de masque (détail, partie, objet entier) pour des clics donnés en pixels d'origine W x H."""
    H, W = H or img.shape[0], W or img.shape[1]
    ent = vue(cle, img, W, H)
    un = points[0] if len(points) == 1 else None

    def trier(l):
        return [(morceau_sous(nettoyer(m), un[0] * w / W, un[1] * h / H) if un else nettoyer(m), s) for m, s in l]

    l, cote = trier(ent.decouper(points, w, h, W)), max(W, H)
    c = cadre(l[2][0])
    if not un or not c:
        return l
    k, S = W / w, cote * 0.42
    if max(c[2:]) * k < S * 0.8:  # petit objet : un gros plan autour du clic donne un contour plus fin
        v = vue(cle, img, W, H, max(0, min(W - S, un[0] - S / 2)), max(0, min(H - S, un[1] - S / 2)), S, 448)
        pres = trier(v.decouper(points, w, h, W))
        g = cadre(pres[2][0])
        if g and v.contient([z * k for z in g], W, H, 3) and pres[2][1] > 0.6:
            return pres
    # seconde passe, presque gratuite : le contour trouvé sert de cadre et l'objet entier se complète
    x, y, cw, ch = c
    gx, gy = 2 + cw * 0.03, 2 + ch * 0.03
    boite = np.zeros((h, w), np.uint8)
    boite[max(0, int(y - gy)):int(y + ch + gy) + 1, max(0, int(x - gx)):int(x + cw + gx) + 1] = 1
    cadrage = [un, (x * k - 3, y * k - 3, 2), ((x + cw) * k + 3, (y + ch) * k + 3, 3)]
    m, s = max(((morceau_sous(nettoyer(m & boite), un[0] * w / W, un[1] * h / H), s) for m, s in ent.decouper(cadrage, w, h, W)),
               key=lambda t: t[1] + iou(t[0], l[2][0]) * 0.3)
    if s > l[2][1]:
        l[2] = (m, s)
    return l
