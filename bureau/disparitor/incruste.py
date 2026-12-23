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

