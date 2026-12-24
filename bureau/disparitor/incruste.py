"""Textes et étiquettes incrustés : titre, générique, nom d'un invité, bandeau.

Une incrustation ne fait pas partie de la scène : elle reste à la même place de l'écran pendant que l'image vit derrière elle,
puis disparaît. On la reconnaît à cela. À partir de la zone désignée sur une image, on cherche de quand à quand elle est
affichée (ses contours restent exactement en place), puis son tracé exact : les pixels qui ne changent pas alors que tout
change autour d'eux."""
import cv2
import numpy as np

from . import image as I


def _pentes(c):
    g = cv2.GaussianBlur(cv2.cvtColor(c, cv2.COLOR_RGB2GRAY).astype(np.float32), (0, 0), 0.8)
    return cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3) / 4, cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3) / 4


def _mini(img):
    return cv2.cvtColor(cv2.resize(img, (160, 90), interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2GRAY)


class _Temoin:
    """Les contours nets de la zone, sur l'image où elle a été désignée : on regarde ensuite, image par image, s'ils y sont encore."""

    def __init__(self, crop, cadre):
        gx, gy = _pentes(crop)
        n = np.hypot(gx, gy)
        self.S = S = cadre & (n > max(12.0, float(np.percentile(n[cadre], 70))))
        self.gx, self.gy, self.n = gx[S], gy[S], n[S]
        self.garde = None

    def accord(self, crop):
        gx, gy = _pentes(crop)
        a, b = gx[self.S], gy[self.S]
        p = a * self.gx + b * self.gy
        return (p > 0.35 * self.n * self.n) & (p > 0.8 * self.n * np.hypot(a, b))

    def presence(self, crop):
        a = self.accord(crop)
        return float(a.mean() if self.garde is None else a[self.garde].mean())


def examiner(v, i0, masque, progres=lambda p: None, verifier=lambda: None):
    """La zone `masque`, désignée sur l'image i0, est-elle une incrustation fixe ? Renvoie None si non, sinon
    {a, b : première et dernière image où elle est affichée ; encre : son tracé (masque v.h × v.w) ; permanent : vrai si
    elle dure presque toute la vidéo (logo de chaîne)}."""
    from .video import changement_de_plan
    m = I.redim_masque(masque, v.w, v.h)
    c = I.cadre(m)
    if c is None:
        return None
    x, y, bw, bh = c
    mg = int(min(160, max(24, 0.5 * min(bw, bh))))
    x0, y0, x1, y1 = max(0, x - mg), max(0, y - mg), min(v.w, x + bw + mg), min(v.h, y + bh + mg)
    z = np.s_[y0:y1, x0:x1]
    cadre = np.zeros((y1 - y0, x1 - x0), bool)
    cadre[y - y0:y - y0 + bh, x - x0:x - x0 + bw] = True
    n, ips = len(v), v.ips
    T = _Temoin(v.image(i0)[z], cadre)
    if T.S.sum() < 40:
        return None
    # 1. autour de l'image désignée : les contours tiennent-ils en place ?
    r = max(25, round(1.5 * ips))
    lo, hi = max(0, i0 - r), min(n - 1, i0 + r)
    acc, minis = {}, {}
    for i, img in v.images(lo, hi):
        verifier()
        acc[i], minis[i] = T.accord(img[z]), _mini(img)
        progres(0.3 * (i - lo + 1) / (hi - lo + 1))
    pres = {i: float(q.mean()) for i, q in acc.items()}
    vois = [pres[i] for i in range(max(lo, i0 - 8), min(hi, i0 + 8) + 1) if i != i0]
    niveau = float(np.median(vois)) if vois else 0
    if niveau < 0.3:
        return None  # tout bouge avec la scène : c'est un objet
    a = b = i0
    while a > lo and pres[a - 1] > 0.5 * niveau:
        a -= 1
    while b < hi and pres[b + 1] > 0.5 * niveau:
        b += 1
    if b - a + 1 < max(6, round(0.2 * ips)):
        return None
    T.garde = np.mean([acc[i] for i in range(a, b + 1)], axis=0) >= 0.85
    if T.garde.sum() < 30:
        return None
    p2 = {i: float(q[T.garde].mean()) for i, q in acc.items()}
    del acc
    a = b = i0
    while a > lo and p2[a - 1] > 0.5:
        a -= 1
    while b < hi and p2[b + 1] > 0.5:
        b += 1

    def etendre(bord, sens):
        """L'incrustation est encore là au bord de ce qu'on a lu : on cherche plus loin, à grands pas puis image par image."""
        pas = round(8 * ips)
        while True:
            s0, s1 = (max(0, bord - pas), bord - 1) if sens < 0 else (bord + 1, min(n - 1, bord + pas))
            if s1 < s0:
                return bord
            verifier()
            vus = [(j, T.presence(img[z])) for j, img in v.reparties(16, None, s0, s1)]
            dernier, absent = bord, None
            for j, p in (reversed(vus) if sens < 0 else vus):
                if p > 0.5:
                    dernier = j
                else:
                    absent = j
                    break
            if absent is None:
                if s0 == 0 and sens < 0 or s1 == n - 1 and sens > 0:
                    return 0 if sens < 0 else n - 1
                bord, pas = dernier, pas * 2
                continue
            d, f = min(absent, dernier), max(absent, dernier)
            for j, img in v.images(d, f):
                p2[j], minis[j] = T.presence(img[z]), _mini(img)
            e = dernier
            while d <= e + sens <= f and p2[e + sens] > 0.5:
                e += sens
            return e
    if a == lo and lo > 0:
        a = etendre(a, -1)
    progres(0.45)
    if b == hi and hi < n - 1:
        b = etendre(b, 1)
    progres(0.6)
    # 2. les abords du début et de la fin, image par image (fondu, apparition)
    bords = {}
    for d, f in ((max(0, a - 14), min(n - 1, a + 14)), (max(0, b - 14), min(n - 1, b + 14))):
        for j, img in v.images(d, f):
            verifier()
            bords[j] = img[z].copy()
            minis[j] = _mini(img)
            if j not in p2:
                p2[j] = T.presence(bords[j])
    while a > 0 and p2.get(a - 1, 0) > 0.08:
        a -= 1
    while b < n - 1 and p2.get(b + 1, 0) > 0.08:
        b += 1
    progres(0.7)
    # 3. le tracé : ce qui ne change pas pendant que le décor change
    d, f = (a + 3, b - 3) if b - a > 12 else (a, b)
    nb = int(max(8, min(48, 5e7 / (cadre.size * 3))))
    pile = [img[z].copy() for _, img in v.reparties(nb, None, d, f)]
    if len(pile) < 6:
        pile = [img[z].copy() for _, img in v.images(d, f)][::max(1, (f - d + 1) // nb)]
    if len(pile) < 3:
        return None
    verifier()
    k = len(pile) - 1
    t = np.sort(np.stack(pile), axis=0)
    etal = (t[round(0.9 * k)].astype(np.int16) - t[round(0.1 * k)]).max(2)
    del t
    # les contours qui tiennent exactement en place d'un bout à l'autre, quoi qu'il se passe derrière
    pentes = [_pentes(c) for c in pile]
    mx, my = np.median([p[0] for p in pentes], axis=0), np.median([p[1] for p in pentes], axis=0)
    mn = np.hypot(mx, my)
    tient = np.zeros(mn.shape, np.float32)
    for gx, gy in pentes:
        p = gx * mx + gy * my
        tient += (p > 0.5 * mn * mn) & (p > 0.8 * mn * np.hypot(gx, gy))
    del pentes
    arete = (mn > 5) & (tient >= 0.8 * len(pile))
    arete = cv2.dilate(arete.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
    # les aplats qui ne changent pas (plein d'une lettre, fond d'une étiquette), séparés les uns des autres et du décor par ces
    # contours et par les changements de couleur de l'image moyenne : derrière une incrustation, la moyenne du décor est floue
    fond = np.median(np.stack(pile[::max(1, len(pile) // 15)]), axis=0).astype(np.float32)
    fond = cv2.GaussianBlur(fond, (0, 0), 0.8)
    bord = np.hypot(cv2.Sobel(fond, cv2.CV_32F, 1, 0, ksize=3), cv2.Sobel(fond, cv2.CV_32F, 0, 1, ksize=3)).max(2) / 4 > 7
    limite = arete | (cv2.dilate(bord.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0)
    const = (etal < 26) & ~limite
    progres(0.9)
    large = cv2.dilate(cadre.astype(np.uint8), np.ones((7, 7), np.uint8)) > 0
    h, w = cadre.shape
    k5 = np.ones((5, 5), np.uint8)
    encre = arete & large
    nbc, l, st, _ = cv2.connectedComponentsWithStats(const.astype(np.uint8), connectivity=4)
    for q in range(1, nbc):
        cx, cy, cw, ch, aire = st[q]
        if aire < 6 or cx == 0 or cy == 0 or cx + cw == w or cy + ch == h:
            continue  # miette, ou morceau de décor qui sort de la zone
        u0, v0, u1, v1 = max(0, cx - 2), max(0, cy - 2), min(w, cx + cw + 2), min(h, cy + ch + 2)
        cm = l[v0:v1, u0:u1] == q
        if large[v0:v1, u0:u1][cm].mean() < 0.6:
            continue
        gros = cv2.dilate(cm.astype(np.uint8), k5) > 0
        if limite[v0:v1, u0:u1][gros & ~cm].mean() >= 0.75:  # cerné de toutes parts : étiquette, plein d'une lettre
            encre[v0:v1, u0:u1] |= gros
    # décor immobile : tout y tient en place ; seul l'instant où l'incrustation apparaît ou disparaît la distingue
    vue = None
    for cote in (a, b):
        dans = sorted((j for j in bords if abs(j - cote) <= 14 and a <= j <= b and p2[j] > 0.9), key=lambda j: abs(j - cote))[:5]
        hors = sorted((j for j in bords if abs(j - cote) <= 14 and not a <= j <= b and p2[j] < 0.1), key=lambda j: abs(j - cote))[:5]
        if not dans or not hors:
            continue
        j0, j1 = min(dans + hors), max(dans + hors)
        if any(j not in minis or j + 1 not in minis or changement_de_plan(minis[j], minis[j + 1]) for j in range(j0, j1)):
            continue  # un changement de plan sépare les deux : la comparaison ne dirait rien
        D = np.abs(np.median([bords[j] for j in dans], axis=0).astype(np.float32) - np.median([bords[j] for j in hors], axis=0)).max(2)
        if np.median(D[~cadre]) < 8 and np.percentile(D[~cadre], 90) < 20:
            vue = D if vue is None else np.maximum(vue, D)
    if vue is not None:
        pres = cv2.dilate((vue > 20).astype(np.uint8), np.ones((9, 9), np.uint8)) > 0
        if (encre & pres).sum() > max(12, 0.004 * cadre.sum()):
            encre &= pres
        else:
            encre = (vue > 30) & cadre
    progres(1)
    if encre.sum() < max(12, 0.004 * cadre.sum()):
        return None
    encre = cv2.morphologyEx(encre.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    # les trous enfermés dans le tracé : on les comble s'ils sont minuscules ou s'ils ne changent pas non plus (reflet d'une
    # étiquette) ; le décor qu'on voit vivre au creux d'un O ou d'un P reste intact
    nbc, l, st, _ = cv2.connectedComponentsWithStats((encre == 0).astype(np.uint8), connectivity=4)
    mini = 40 * (v.w / 1280) ** 2
    for q in range(1, nbc):
        cx, cy, cw, ch, aire = st[q]
        if cx == 0 or cy == 0 or cx + cw == w or cy + ch == h:
            continue
        cm = l[cy:cy + ch, cx:cx + cw] == q
        if aire <= mini or np.median(etal[cy:cy + ch, cx:cx + cw][cm]) < 30:
            encre[cy:cy + ch, cx:cx + cw][cm] = 1
    encre = (encre > 0) & large
    tout = np.zeros((v.h, v.w), np.uint8)
    tout[z] = I.dilater(encre, max(3, v.w / 380))
    return dict(a=int(a), b=int(b), encre=tout, permanent=bool(b - a + 1 > 0.9 * n and n > 60 * ips))



# ---------- Recherche automatique ----------

PAS = 5         # images lues par seconde pour la recherche
TENUE = 5       # un contour doit tenir en place sur autant d'intervalles (une seconde) pour être retenu
FORT = 9.0


def _net(img, l):
    gx, gy = _pentes(cv2.resize(img, (l, max(2, round(img.shape[0] * l / img.shape[1]))), interpolation=cv2.INTER_AREA) if img.shape[1] > l else img)
    return gx, gy, np.hypot(gx, gy)


def _pareils(p, q):
    n, m = p[2], q[2]
    return (n > FORT) & (m > FORT) & (p[0] * q[0] + p[1] * q[1] > 0.9 * n * m) & (np.minimum(n, m) > 0.6 * np.maximum(n, m))


def _blocs(tient, p):
    """Les pavés de texte parmi les contours qui ont tenu : des traits serrés, dans toutes les directions."""
    h, w = tient.shape
    f = cv2.boxFilter((p[2] > FORT).astype(np.float32), -1, (15, 15))
    brut = tient
    tient = tient & (cv2.boxFilter(tient.astype(np.float32), -1, (15, 15)) > 0.62 * np.maximum(f, 1e-3))  # le décor ne tient que par bribes
    n, l, s, _ = cv2.connectedComponentsWithStats(tient.astype(np.uint8), connectivity=8)
    garde = np.zeros(n, bool)
    garde[1:] = s[1:, 4] >= 10
    tient = garde[l]
    r = max(2, round(w * 0.012))
    dense = (cv2.boxFilter(tient.astype(np.float32), -1, (4 * r + 1, 2 * r + 1)) > 0.13).astype(np.uint8)
    n, l, s, _ = cv2.connectedComponentsWithStats(dense, connectivity=8)
    blocs = []
    for k in range(1, n):
        x, y, bw, bh, _ = s[k]
        z = np.s_[y:y + bh, x:x + bw]
        t = tient[z] & (l[z] == k)
        c = I.cadre(t.astype(np.uint8))
        if c is None or t.sum() < 0.7 * w or c[2] < 0.03 * w or c[3] < 0.016 * h or c[2] > 0.92 * w or c[3] > 0.6 * h:
            continue
        gx, gy = np.abs(p[0][z][t]).sum(), np.abs(p[1][z][t]).sum()
        if min(gx, gy) < 0.3 * max(gx, gy):
            continue  # des lignes toutes parallèles : une étagère, un store, le bord d'une bande noire
        b = np.s_[y + c[1]:y + c[1] + c[3], x + c[0]:x + c[0] + c[2]]
        tenue = brut[b].sum() / max(1, (p[2][b] > FORT).sum())
        sur = t.sum() > 2 * w and tenue > 0.55 and float(np.median(p[2][z][t])) > 28
        blocs.append((x + c[0], y + c[1], x + c[0] + c[2], y + c[1] + c[3], int(t.sum()), bool(sur)))
    return blocs


def _elargir(c, tenus, fois):
    """Complète un pavé avec les lettres de la même ligne que le décor a gênées par moments. tenus : nombre de fois où chaque
    contour a tenu pendant la vie du pavé (vue `fois` fois)."""
    h, w = tenus.shape
    t = (tenus >= max(1, 0.6 * fois)).astype(np.uint8)
    n, l, s, _ = cv2.connectedComponentsWithStats(t, connectivity=8)
    garde = np.zeros(n, bool)
    garde[1:] = s[1:, 4] >= 8
    t = garde[l].astype(np.float32)
    x0, y0, x1, y1 = c[:4]
    if y1 - y0 > 0.16 * h:
        return c  # une étiquette ou plusieurs lignes : le décor voisin serait pris avec
    marge = 0.3 * (y1 - y0)
    r = max(2, round(w * 0.012))
    haut, bas = max(0, round(y0 - marge)), min(h, round(y1 + marge))
    n, _, s, _ = cv2.connectedComponentsWithStats((cv2.boxFilter(t, -1, (2 * r + 1, r + 1)) > 0.12).astype(np.uint8), connectivity=8)
    suites = [(x, y, x + bw, y + bh) for x, y, bw, bh, _ in s[1:] if y >= haut and y + bh <= bas and bw < 0.4 * w]
    ecart = max(2.5 * r, 0.6 * (y1 - y0))  # entre deux lettres ou deux mots, l'espace suit la taille du texte
    change = True
    while change:
        change = False
        for q in suites:
            if (q[0] < x0 or q[2] > x1) and q[0] - ecart < x1 and x0 < q[2] + ecart and min(q[3], y1) - max(q[1], y0) > 0.5 * (q[3] - q[1]):
                x0, x1, change = min(x0, q[0]), max(x1, q[2]), True
    return (x0, y0, x1, y1) + tuple(c[4:]) if x1 - x0 < 0.92 * w else c


def _part_commune(p, q):
    c = max(0, min(p[2], q[2]) - max(p[0], q[0])) * max(0, min(p[3], q[3]) - max(p[1], q[1]))
    return c / max(1, min((p[2] - p[0]) * (p[3] - p[1]), (q[2] - q[0]) * (q[3] - q[1])))


def _candidats(v, a, b, progres, verifier, exclus, cote=960):
    """Première lecture, rapide : les endroits où des contours serrés restent en place une seconde. Liste de (image, zone, sûr)."""
    pas = max(1, round(v.ips / PAS))
    l = min(cote, v.w)
    e = v.w / l
    fen, accords, pistes, tenus, larges = [], [], [], {}, {}
    interdit = None
    for i, img in v.images(a, b, cote if v.w >= v.h else None):
        if (i - a) % pas:
            continue
        verifier()
        progres((i - a + 1) / (b - a + 1))
        p = _net(img, l)
        if fen:
            accords.append(_pareils(fen[-1][1], p))
        fen.append((i, p))
        if len(fen) <= TENUE:
            continue
        if interdit is None:
            interdit = np.zeros(p[2].shape, bool)
            for m in exclus:
                interdit |= I.dilater(I.redim_masque(m, l, p[2].shape[0]), 4) > 0
        tient = _pareils(fen[0][1], p) & ~interdit
        for x in accords:
            tient &= x
        milieu, q = fen[TENUE // 2]
        court = accords[TENUE // 2] & ~interdit  # ce qui a tenu d'une image lue à la suivante : moins exigeant, pour compléter les lignes
        for c in _blocs(tient, q):
            suite = next((t for t in pistes if 0 < milieu - t[-1][0] <= 2 * pas and _part_commune(t[-1][1], c) > 0.5), None)
            if suite is None:
                pistes.append([(milieu, c)])
                tenus[id(pistes[-1])] = court.astype(np.uint16)
            else:
                suite.append((milieu, c))
                tenus[id(suite)] += court
        for t in pistes:
            if id(t) in tenus and milieu - t[-1][0] > 2 * pas:  # ce texte a disparu
                larges[id(t)] = _elargir(max(t, key=lambda x: x[1][4])[1], tenus.pop(id(t)), len(t))
        del fen[0], accords[0]
    trouves = []
    for t in pistes:
        i, c = max(t, key=lambda x: x[1][4])
        c = larges[id(t)] if id(t) in larges else _elargir(c, tenus[id(t)], len(t))
        trouves.append([t[0][0], t[-1][0], i, list(c)])
    # deux lignes voisines affichées ensemble ne font qu'un texte
    fini = False
    while not fini:
        fini = True
        for x in trouves:
            for y in trouves:
                g = 0.05 * v.h / e
                if x is not y and abs(x[0] - y[0]) <= pas and abs(x[1] - y[1]) <= pas and x[0] <= y[2] <= x[1] and \
                        x[3][0] - g < y[3][2] and y[3][0] - g < x[3][2] and x[3][1] - g < y[3][3] and y[3][1] - g < x[3][3]:
                    c, d = x[3], y[3]
                    x[2] = x[2] if c[4] >= d[4] else y[2]
                    x[3] = [min(c[0], d[0]), min(c[1], d[1]), max(c[2], d[2]), max(c[3], d[3]), c[4] + d[4], c[5] or d[5]]
                    trouves.remove(y)
                    fini = False
                    break
            if not fini:
                break
    return [(i, tuple(k * e for k in c[:4]), c[5]) for _, _, i, c in sorted(trouves, key=lambda t: t[0])]


def _fondre(textes, v):
    """Deux morceaux d'un même texte (affichés aux mêmes images, côte à côte) n'en font qu'un."""
    tol, g = 0.3 * v.ips, 0.08 * v.w
    sortie = []
    for r in textes:
        x = r["zone"]
        for q in sortie:
            y = q["zone"]
            hx, hy = x[3] - x[1], y[3] - y[1]
            if min(hx, hy) > 0.75 * max(hx, hy) and abs(r["a"] - q["a"]) <= tol and abs(r["b"] - q["b"]) <= tol and x[0] - g < y[2] and y[0] - g < x[2] and x[1] - g / 2 < y[3] and y[1] - g / 2 < x[3]:
                q["encre"] = np.maximum(q["encre"], r["encre"])
                q["a"], q["b"], q["sur"] = min(q["a"], r["a"]), max(q["b"], r["b"]), q["sur"] or r["sur"]
                q["zone"] = (min(x[0], y[0]), min(x[1], y[1]), max(x[2], y[2]), max(x[3], y[3]))
                break
        else:
            sortie.append(r)
    return sortie


def reperer(v, a, b, progres=lambda p: None, verifier=lambda: None, exclus=()):
    """Cherche tout seul les textes et étiquettes affichés un moment entre les images a et b. Chacun est ensuite examiné comme
    s'il avait été encadré à la main. Renvoie les résultats d'`examiner`, avec i (l'image où le texte se voit bien), zone et
    sur (faux : c'est peut-être un morceau de décor). exclus : masques à laisser de côté (logos permanents)."""
    cands = _candidats(v, a, b, lambda p: progres(0.4 * p), verifier, exclus)
    pris = []
    for k, (i, c, sur) in enumerate(cands):
        verifier()
        progres(0.4 + 0.6 * k / len(cands))
        if any(r["a"] <= i <= r["b"] and r["encre"][int(c[1]):int(c[3]) + 1, int(c[0]):int(c[2]) + 1].mean() > 0.25 for r in pris):
            continue  # déjà compris dans un texte trouvé
        g = max(6, 0.06 * max(c[2] - c[0], c[3] - c[1]))
        z = [max(0, int(c[0] - g)), max(0, int(c[1] - g)), min(v.w, int(c[2] + g)), min(v.h, int(c[3] + g))]
        m = np.zeros((v.h, v.w), np.uint8)
        m[z[1]:z[3], z[0]:z[2]] = 1
        r = examiner(v, i, m, verifier=verifier)
        if r is None or r["permanent"]:
            continue
        r["encre"] = (r["encre"] > 0).astype(np.uint8)
        r["i"], r["zone"], r["sur"] = i, c, sur
        pris.append(r)
    progres(1)
    return _fondre(pris, v)
