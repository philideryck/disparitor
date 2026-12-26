"""Textes et étiquettes incrustés : titre, générique, nom d'un invité, bandeau.

Une incrustation ne fait pas partie de la scène : elle reste à la même place de l'écran pendant que l'image vit derrière elle,
puis disparaît. On la reconnaît à cela. À partir de la zone désignée sur une image, on cherche de quand à quand elle est
affichée (ses contours restent exactement en place), puis son tracé exact : les pixels qui ne changent pas alors que tout
change autour d'eux."""
import cv2
import numpy as np

from . import image as I
from . import lecture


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


def examiner(v, i0, masque, progres=lambda p: None, verifier=lambda: None, lignes=(), suivi=None):
    """La zone `masque`, désignée sur l'image i0, est-elle une incrustation fixe ? Renvoie None si non, sinon
    {a, b : première et dernière image où elle est affichée ; encre : son tracé (masque v.h × v.w) ; permanent : vrai si
    elle dure presque toute la vidéo (logo de chaîne) ; distinct : le décor vit derrière elle, ou elle apparaît en cours de plan}.
    lignes : les lignes de texte que l'IA a lues dans la zone (4 coins chacune) ; elles complètent et bornent le tracé.
    suivi : [(image, lignes)], où étaient ces lignes à d'autres moments. Si le texte bouge ou s'écrit peu à peu, le résultat porte
    `vif`, à donner à `traits_du_moment` pour compléter le tracé image par image."""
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
    temoin, abords = cadre, None
    if len(lignes):  # les lettres seules disent si le texte est là : les contours du décor voisin brouilleraient ses dates
        temoin = masque_lignes([np.float32(c) - (x0, y0) for c in lignes], x1 - x0, y1 - y0, 0.15 * max(map(_hauteur, lignes))) > 0
        abords = np.zeros(cadre.shape, bool)
        for c in lignes:
            abords |= masque_lignes([np.float32(c) - (x0, y0)], x1 - x0, y1 - y0, 0.45 * _hauteur(c)) > 0
    T = _Temoin(v.image(i0)[z], temoin)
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
    lues = v.echantillons(d, f, max(1, (f - d + 1) // nb)) if f - d < 20 * ips else v.reparties(nb, None, d, f)
    lues_ici = [(j, img[z].copy()) for j, img in lues]
    pile = [c for _, c in lues_ici]
    if len(pile) < 6:
        pile = [img[z].copy() for _, img in v.images(d, f)][::max(1, (f - d + 1) // nb)]
    if len(pile) < 3:
        return None
    verifier()
    k = len(pile) - 1
    t = np.sort(np.stack(pile), axis=0)
    etal = _max3(t[round(0.9 * k)].astype(np.int16) - t[round(0.1 * k)])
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
        if large[v0:v1, u0:u1][cm].mean() < 0.6 or abords is not None and abords[v0:v1, u0:u1][cm].mean() < 0.98:
            continue  # ce qui déborde franchement des lignes lues est du décor ; une étiquette est retrouvée plus loin (_plaque)
        gros = cv2.dilate(cm.astype(np.uint8), k5) > 0
        if (gros & ~cm).any() and limite[v0:v1, u0:u1][gros & ~cm].mean() >= 0.75:  # cerné de toutes parts : étiquette, plein d'une lettre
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
    if encre.sum() < max(12, 0.004 * cadre.sum()) and not len(lignes):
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
    encre = _d_apres_lignes(encre, fond, etal, [np.float32(c) - (x0, y0) for c in lignes]) if len(lignes) else _completer(encre, fond, etal)
    vif = _vif(encre, fond, etal, lues_ici, suivi or [(None, lignes)], (x0, y0), v.w) if len(lignes) else None
    autour = ~(cv2.dilate(encre.astype(np.uint8), np.ones((15, 15), np.uint8)) > 0)
    distinct = vue is not None or bool(autour.any() and np.median(etal[autour]) > 10)
    tout = np.zeros((v.h, v.w), np.uint8)
    tout[z] = I.dilater(encre, _halo(encre, pile, v.w))
    return dict(a=int(a), b=int(b), encre=tout, permanent=bool(b - a + 1 > 0.9 * n and n > 60 * ips), distinct=distinct, vif=vif)


def _etiquette(encre, fond, etal, bande):
    """La ligne est-elle posée sur une étiquette ? Tout y tient en place, en deux couleurs : le fond et les lettres."""
    if encre[bande].mean() < 0.3 or (etal[bande] < 30).mean() < 0.7:
        return False
    c = np.float32(fond[bande][::max(1, int(bande.sum()) // 4000)])
    _, l, centres = cv2.kmeans(c, 2, None, (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 12, 1.0), 2, cv2.KMEANS_PP_CENTERS)
    return bool((np.abs(c - centres[l.ravel()]).max(1) < 45).mean() > 0.75)


def _plaque(fond, etal, bande, abords):
    """L'étiquette entière, autour d'une ligne de texte : ce qui tient en place d'un seul tenant avec elle. Si cela déborde dans
    un décor qui bouge peu, on s'en tient à la couleur du fond de l'étiquette."""
    lisiere = abords & ~(cv2.erode(abords.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0)

    def tenant(tient):
        n, l = cv2.connectedComponents((tient & abords).astype(np.uint8), connectivity=4)
        part = np.bincount(l[bande], minlength=n)
        part[0] = 0
        return (part > 0.05 * bande.sum())[l] | bande
    p = tenant(etal < 30)
    if (p & lisiere).sum() > 0.01 * lisiere.sum():
        c = np.float32(fond[bande])
        _, _, centres = cv2.kmeans(c[::max(1, len(c) // 4000)], 2, None, (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 12, 1.0), 2, cv2.KMEANS_PP_CENTERS)
        ourlet = bande & ~(cv2.erode(bande.astype(np.uint8), np.ones((7, 7), np.uint8)) > 0)  # le bord de la ligne montre le fond, pas les lettres
        ton = min(centres, key=lambda x: np.abs(fond[ourlet if ourlet.any() else bande] - x).max(1).mean())
        for tol in (40, 26, 16):
            p = tenant((etal < 30) & (np.abs(fond - ton).max(2) < tol))
            if (p & lisiere).sum() <= 0.01 * lisiere.sum():
                break
        else:
            p = bande
    p = cv2.morphologyEx(p.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    n, l, st, _ = cv2.connectedComponentsWithStats(1 - p, connectivity=4)
    h, w = p.shape
    trous = (st[:, 0] > 0) & (st[:, 1] > 0) & (st[:, 0] + st[:, 2] < w) & (st[:, 1] + st[:, 3] < h)
    trous[0] = False
    return cv2.dilate(((p > 0) | trous[l]).astype(np.uint8), np.ones((5, 5), np.uint8)) > 0


def _d_apres_lignes(encre, fond, etal, lignes):
    """Le tracé trouvé par la durée peut manquer des lettres (fondu, décor qui bouge peu) ou emporter du décor. Là où l'IA a lu
    une ligne, on sait qu'il y a des traits plus clairs ou plus sombres que ce qui les entoure : on les ajoute s'ils manquent.
    Et autour d'un texte sans étiquette, ce qui déborde de la ligne est du décor."""
    h, w = encre.shape
    garde, plus, bandes = (np.zeros(encre.shape, bool) for _ in range(3))
    etiquette = False
    for c in lignes:
        ht = _hauteur(c)
        bande = masque_lignes([c], w, h) > 0
        if not bande.any():
            continue
        plein = _etiquette(encre, fond, etal, bande)
        etiquette |= plein
        bandes |= bande
        if plein:
            garde |= masque_lignes([c], w, h, 0.5 * ht) > 0
            plus |= _plaque(fond, etal, bande, masque_lignes([c], w, h, 2 * ht) > 0)
            continue
        zone = masque_lignes([c], w, h, 0.12 * ht) > 0
        traits, force = None, 0
        for clair in (True, False):  # clair sur sombre, ou l'inverse
            t = _relief(fond, ht, clair)
            if t[zone].sum() > force:
                traits, force = t, t[zone].sum()
        seuil, _ = cv2.threshold(np.clip(traits[zone], 0, 255).astype(np.uint8).reshape(-1, 1), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        lettres = zone & (traits > max(8, 0.8 * seuil))
        if not lettres.any():
            garde |= masque_lignes([c], w, h, 0.3 * ht) > 0
            continue
        garde |= I.dilater(lettres.astype(np.uint8), max(4, 0.16 * ht)) > 0  # le tracé reste au plus près des lettres
        if encre[lettres].mean() < 0.9:
            plus |= lettres
    if etiquette:  # l'étiquette va plus loin que ses lignes : on garde les morceaux qui les touchent
        n, l = cv2.connectedComponents(cv2.dilate(encre.astype(np.uint8), np.ones((5, 5), np.uint8)), connectivity=8)
        bons = np.bincount(l[encre & bandes], minlength=n) > 0
        bons[0] = False
        return encre & garde & bons[l] | plus
    return encre & garde | plus


def _completer(encre, fond, etal):
    """Rend à une étiquette le bout que le tracé a manqué (hors du cadre désigné, par exemple) : on avance de proche en proche
    tant que la couleur est celle de l'aplat et qu'elle ne change pas au fil des images. Un vrai bord d'étiquette arrête la
    progression ; si elle ne s'arrête pas d'elle-même, c'est du décor et on n'ajoute rien."""
    coeur = cv2.erode(encre.astype(np.uint8), np.ones((9, 9), np.uint8))
    n, l, st, _ = cv2.connectedComponentsWithStats(((coeur > 0) & (etal < 26)).astype(np.uint8), connectivity=4)
    aire, h, w = int(encre.sum()), *encre.shape
    sortie = encre.copy()
    for q in range(1, n):
        if st[q, 4] < 0.04 * aire:
            continue
        pose = l == q
        ton = np.median(fond[pose], axis=0)
        if np.abs(fond[pose] - ton).max(1).mean() > 14:
            continue  # pas un aplat
        libre = (np.abs(fond - ton).max(2) < 45) & (etal < 26)
        nb, k = cv2.connectedComponents((libre | pose).astype(np.uint8), connectivity=4)
        plus = np.isin(k, np.unique(k[pose])) & libre & ~encre
        bord = plus[0].any() or plus[-1].any() or plus[:, 0].any() or plus[:, -1].any()
        if not bord and plus.sum() < 0.35 * aire:
            sortie |= cv2.dilate(plus.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
    n, l, st, _ = cv2.connectedComponentsWithStats((~sortie).astype(np.uint8), connectivity=4)
    trous = (st[:, 4] < 0.02 * aire) & (st[:, 0] > 0) & (st[:, 1] > 0) & (st[:, 0] + st[:, 2] < w) & (st[:, 1] + st[:, 3] < h)
    trous[0] = False
    return sortie | trous[l]


def _halo(encre, pile, largeur):
    """De combien élargir le tracé. Un titre est souvent entouré d'une lueur ou d'une ombre trop douce pour faire un contour :
    laissée en place, elle garde la forme des lettres et l'IA la recopie dans le trou. On mesure, sur chaque image, jusqu'où les
    abords du tracé s'écartent du décor plus lointain."""
    if encre.size > 8e5:  # la mesure n'a pas besoin de toute la finesse
        e = (6e5 / encre.size) ** 0.5
        petit = (max(8, round(encre.shape[1] * e)), max(8, round(encre.shape[0] * e)))
        return _halo(cv2.resize(encre.astype(np.uint8), petit, interpolation=cv2.INTER_NEAREST) > 0,
                     [cv2.resize(c, petit, interpolation=cv2.INTER_AREA) for c in pile[::max(1, len(pile) // 12)]], largeur * e) / e
    base, au_plus = max(3, largeur / 190), largeur / 95
    R = round(largeur * 0.02)
    d = cv2.distanceTransform((~encre).astype(np.uint8), cv2.DIST_L2, 5)
    pas = largeur / 960
    anneaux = [(d > k * pas) & (d <= (k + 1) * pas) for k in range(int(au_plus / pas) + 1)]
    loin = d > R
    if not loin.any():
        return base
    portees = []
    for c in pile[::max(1, len(pile) // 12)]:
        c = c.astype(np.float32)
        x = c - I.tirer_pousser(c, loin.astype(np.float32))
        grain = np.abs(c - cv2.GaussianBlur(c, (0, 0), 6))[loin].mean()  # sur un décor chargé, un halo se voit moins et se mesure moins bien
        p = 0
        for k, a in enumerate(anneaux):
            if a.any() and np.abs(x[a].mean(0)).max() < 2 + 0.6 * grain:
                break
            p = k + 1
        portees.append(p * pas)
    return float(np.clip(np.percentile(portees, 75) + 1, base, au_plus))


# ---------- Recherche automatique ----------

PAS = 0.4  # secondes entre deux images lues pour la recherche


def _boite(coins):
    return (*coins.min(0), *coins.max(0))


def _commun(p, q):
    c = max(0, min(p[2], q[2]) - max(p[0], q[0])) * max(0, min(p[3], q[3]) - max(p[1], q[1]))
    return c / max(1, (p[2] - p[0]) * (p[3] - p[1]) + (q[2] - q[0]) * (q[3] - q[1]) - c)


def _voisines(p, q, hp, hq):
    """Deux lignes assez proches pour appartenir au même titre."""
    g = 0.9 * max(hp, hq)
    return p[0] - 1.5 * g < q[2] and q[0] - 1.5 * g < p[2] and p[1] - g < q[3] and q[1] - g < p[3]


def _hauteur(coins):
    return float(min(np.linalg.norm(coins[3] - coins[0]), np.linalg.norm(coins[1] - coins[0])))


def masque_lignes(lignes, w, h, marge=0.0):
    """Les bandes de texte (listes de 4 coins) en masque w × h."""
    m = np.zeros((h, w), np.uint8)
    for c in lignes:
        cv2.fillPoly(m, [np.int32(np.rint(c))], 1)
    return I.dilater(m, marge) if marge else m


def lignes_touchees(img, zone, etendre):
    """Les lignes de texte de l'image comprises dans la zone (x0, y0, x1, y1). etendre : un seul mot désigné suffit à prendre
    toutes les lignes du même titre."""
    toutes = [c for c, _ in lecture.lignes(img, 1280)]
    x0, y0, x1, y1 = zone

    def dedans(c):
        b = _boite(c)
        s = max(0, min(b[2], x1) - max(b[0], x0)) * max(0, min(b[3], y1) - max(b[1], y0))
        return s > (0.02 if etendre else 0.5) * (b[2] - b[0]) * (b[3] - b[1])
    prises = [c for c in toutes if dedans(c)]
    if etendre and prises:
        reste = [c for c in toutes if not dedans(c)]
        k = 0
        while k < len(prises):
            for c in [c for c in reste if _voisines(_boite(prises[k]), _boite(c), _hauteur(prises[k]), _hauteur(c))]:
                prises.append(c)
                reste = [r for r in reste if r is not c]
            k += 1
    return prises


def _max3(a):
    return cv2.max(cv2.max(a[..., 0], a[..., 1]), a[..., 2])


def _relief(img, ht, clair, part=0.5):
    """De combien chaque pixel dépasse (en clair ou en sombre) ce qui l'entoure, pour des traits plus fins que part × ht."""
    e = min(1.0, 24 / ht)  # une grande ouverture coûte très cher : on la calcule en petit
    h, w = img.shape[:2]
    p = cv2.resize(img, (max(8, round(w * e)), max(8, round(h * e))), interpolation=cv2.INTER_AREA) if e < 1 else img
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (max(3, round(part * ht * e)) | 1,) * 2)
    o = cv2.morphologyEx(p, cv2.MORPH_OPEN if clair else cv2.MORPH_CLOSE, k)
    o = cv2.resize(o, (w, h), interpolation=cv2.INTER_LINEAR) if e < 1 else o
    return _max3(cv2.subtract(img, o) if clair else cv2.subtract(o, img))


def _traits(img, lignes, clair, ton):
    """Sur chaque ligne et ses abords, les traits fins de la couleur du texte."""
    h, w = img.shape[:2]
    sortie = np.zeros((h, w), bool)
    for c in lignes:
        ht = _hauteur(c)
        m = masque_lignes([c], w, h, 0.25 * ht)
        r = I.cadre(m)
        if r is None:
            continue
        g = round(0.5 * ht) + 2
        z = np.s_[max(0, r[1] - g):r[1] + r[3] + g, max(0, r[0] - g):r[0] + r[2] + g]
        t = _relief(img[z], ht, clair)
        sortie[z] |= (m[z] > 0) & (t > 28) & (_max3(cv2.absdiff(img[z], np.full_like(img[z], np.uint8(ton)))) < 70)
    return sortie


def _vif(encre, fond, etal, vues, suivi, coin, largeur):
    """Un titre qui grossit lentement, glisse ou s'écrit lettre après lettre déborde de son tracé moyen. Si c'est le cas ici,
    renvoie de quoi retrouver ses traits à chaque image : {clair, ton, ht, vues : [(image, lignes)]}."""
    h, w = encre.shape
    lignes = [np.float32(c) for _, l in suivi for c in l]
    if not lignes:
        return None
    ht = float(np.median([_hauteur(c) for c in lignes]))
    bande = masque_lignes([c - coin for c in lignes], w, h) > 0
    if not bande.any() or _etiquette(encre, fond, etal, bande):
        return None  # une étiquette pleine
    f = np.clip(fond, 0, 255).astype(np.uint8)
    haut, bas = _relief(f, ht, True), _relief(f, ht, False)
    dedans = bande & encre
    if not dedans.any():
        return None
    clair = bool(haut[dedans].mean() >= bas[dedans].mean())
    force = haut if clair else bas
    coeur = dedans & (force >= np.percentile(force[dedans], 80))
    r = dict(portee=0, clair=clair, ton=[float(c) for c in np.median(f[coeur], axis=0)], ht=ht, vues=[(j, [np.float32(c).tolist() for c in l]) for j, l in suivi])
    couvert = I.dilater(encre.astype(np.uint8), max(3, largeur / 190)) > 0
    pire = 0
    for j, c in vues[::max(1, len(vues) // 10)]:
        t = traits_du_moment(r, j, c, coin)
        if t is not None and t.any():
            pire = max(pire, (t & ~couvert).sum() / max(1, dedans.sum()))
    return r if pire > 0.06 else None


def traits_du_moment(vif, j, img, coin=(0, 0)):
    """Les traits du texte sur l'image j (img : l'image, ou sa partie dont le coin haut gauche est `coin`)."""
    proches = [l for i, l in vif["vues"] if i is None or abs(i - j) <= vif.get("portee", 1e9)] or [min(vif["vues"], key=lambda t: abs(t[0] - j))[1]]
    lignes = []
    for c in (np.float32(c) - np.float32(coin) for l in proches for c in l):
        if all(_commun(_boite(c), _boite(q)) < 0.9 for q in lignes):
            lignes.append(c)
    return _traits(img, lignes, vif["clair"], vif["ton"])


def zone_de(lignes, zone, w, h):
    """Le cadre à examiner autour de ces lignes, élargi à `zone` si elle est donnée."""
    m, z = 1.6 * max(map(_hauteur, lignes)), _boite(np.concatenate(lignes))
    z = [max(0, int(z[0] - m)), max(0, int(z[1] - m)), min(w, int(z[2] + m)), min(h, int(z[3] + m))]
    return z if zone is None else [min(z[0], zone[0]), min(z[1], zone[1]), max(z[2], zone[2]), max(z[3], zone[3])]


def _ordre(lignes):
    """Dans l'ordre de la lecture : de haut en bas, puis de gauche à droite sur une même ligne."""
    rangees = []
    for c in sorted(lignes, key=lambda c: c[:, 1].mean()):
        y, h = c[:, 1].mean(), _hauteur(c)
        if rangees and abs(np.mean([q[:, 1].mean() for q in rangees[-1]]) - y) < 0.4 * min(h, *(_hauteur(q) for q in rangees[-1])):
            rangees[-1].append(c)
        else:
            rangees.append([c])
    return [c for r in rangees for c in sorted(r, key=lambda c: c[:, 0].mean())]


def dire(img, lignes):
    """Ce qui est écrit sur ces lignes, de haut en bas, et si c'est bien lisible."""
    lus = [(c, *lecture.lire(img, c)) for c in _ordre(lignes)]
    bons = [t for _, t, n in lus if lecture.lisible(t, n)]
    return " ".join(bons), bool(bons)


def _pistes(v, a, b, progres, verifier, exclus):
    """Les lignes de texte restées en place au moins deux lectures de suite : liste de {de, a : premier et dernier numéro
    d'image où la ligne est vue ; vus : [(numéro, coins)]}."""
    pas = max(1, round(PAS * v.ips))
    interdit = None
    for m in exclus:
        interdit = m > 0 if interdit is None else interdit | (m > 0)
    ouvertes, finies, avant = [], [], None
    for i, img in v.echantillons(a, b, pas, 1280):
        verifier()
        progres((i - a + 1) / (b - a + 1))
        petit = _mini(img).astype(np.int16)
        if avant is not None and np.abs(petit - avant[0]).max() < 6:
            l = avant[1]  # rien n'a bougé depuis la lecture précédente
        else:
            e = v.w / img.shape[1]
            l = [np.float32(c * e) for c, _ in lecture.lignes(img)]
            avant = petit, l
        libres = list(l)
        for p in ouvertes:
            meilleure = max(libres, key=lambda c: _commun(_boite(p["vus"][-1][1]), _boite(c)), default=None)
            if meilleure is not None and _commun(_boite(p["vus"][-1][1]), _boite(meilleure)) > 0.6:
                p["vus"].append((i, meilleure))
                libres = [c for c in libres if c is not meilleure]
        finies += [p for p in ouvertes if i - p["vus"][-1][0] > 2.5 * pas]
        ouvertes = [p for p in ouvertes if i - p["vus"][-1][0] <= 2.5 * pas]
        for c in libres:
            if interdit is not None and interdit[masque_lignes([c], v.w, v.h) > 0].mean() > 0.3:
                continue
            ouvertes.append({"vus": [(i, c)]})
    l = [p for p in finies + ouvertes if len(p["vus"]) > 1]
    for p in l:
        p["de"], p["a"] = p["vus"][0][0], p["vus"][-1][0]
    seules = [p["vus"][0] for p in finies + ouvertes if len(p["vus"]) == 1]
    return sorted(l, key=lambda p: p["de"]), seules, pas


def _titres(pistes, pas):
    """Réunit les lignes voisines affichées aux mêmes moments : un titre de plusieurs lignes, une étiquette à deux étages."""
    groupes = []
    for p in pistes:
        c = p["vus"][len(p["vus"]) // 2][1]
        p["coins"] = c
        proches = [g for g in groupes if any(abs(p["de"] - q["de"]) <= 2 * pas and abs(p["a"] - q["a"]) <= 2 * pas and
                                             _voisines(_boite(c), _boite(q["coins"]), _hauteur(c), _hauteur(q["coins"])) for q in g)]
        groupes = [g for g in groupes if not any(g is q for q in proches)] + [sum(proches, []) + [p]]
    return sorted(groupes, key=lambda g: min(p["de"] for p in g))


def reperer(v, a, b, progres=lambda p: None, verifier=lambda: None, exclus=()):
    """Cherche tout seul les textes et étiquettes affichés un moment entre les images a et b : l'IA de lecture trouve les lignes,
    celles qui restent en place sont examinées comme si elles avaient été encadrées à la main. Renvoie les résultats
    d'`examiner`, avec i (l'image où le texte se voit bien), zone, texte (ce qui est écrit) et sur (faux : c'est peut-être une
    enseigne de la scène, ou une texture prise pour du texte). exclus : masques à laisser de côté (logos permanents)."""
    pistes, seules, pas = _pistes(v, a, b, lambda p: progres(0.55 * p), verifier, exclus)
    titres, pris = _titres(pistes, pas), []
    for k, g in enumerate(titres):
        verifier()
        progres(0.55 + 0.45 * k / len(titres))
        d, f = max(p["de"] for p in g), min(p["a"] for p in g)
        i = (d + f) // 2 if d <= f else g[0]["vus"][len(g[0]["vus"]) // 2][0]
        lignes = [min(p["vus"], key=lambda t: abs(t[0] - i))[1] for p in g]
        img = v.image(i)
        for c in lignes_touchees(img, _boite(np.concatenate(lignes)), True):  # les petits mots du titre, manqués à la première lecture
            if all(_commun(_boite(c), _boite(q)) < 0.2 for q in lignes) and lecture.lisible(*lecture.lire(img, c)):
                lignes.append(c)
        texte, lisible = dire(img, lignes)
        if not lisible:
            j = (g[0]["de"] + 2 * i) // 3  # un décor chargé peut gêner la lecture : on essaie une autre image
            texte, lisible = dire(v.image(j), lignes)
        if not lisible:
            continue
        coeur = masque_lignes(lignes, v.w, v.h)
        if any(r["a"] <= i <= r["b"] and r["encre"][coeur > 0].mean() > 0.25 for r in pris):
            continue  # déjà compris dans un texte trouvé
        z = zone_de(lignes, None, v.w, v.h)
        instants = sorted({j for p in g for j, _ in p["vus"]})
        fixes = [c for c in lignes if not any(c is q for p in g for _, q in p["vus"])]
        suivi = {j: fixes + [c for p in g for k_, c in p["vus"] if k_ == j] for j in instants}
        for j, c in seules:  # un mot entrevu une seule fois à côté du titre : il s'écrit, ou s'efface
            if instants[0] - pas <= j <= instants[-1] + pas and any(_voisines(_boite(c), _boite(q), _hauteur(c), _hauteur(q)) for q in lignes):
                suivi.setdefault(j, []).append(c)
        suivi = sorted(suivi.items())
        M = np.zeros((v.h, v.w), np.uint8)
        M[z[1]:z[3], z[0]:z[2]] = 1
        r = examiner(v, i, M, verifier=verifier, lignes=lignes, suivi=suivi)
        if r is None or r["permanent"]:
            continue
        r["encre"] = (r["encre"] > 0).astype(np.uint8)
        if r["vif"]:
            r["a"], r["b"] = min(r["a"], max(a, instants[0])), max(r["b"], instants[-1])
            r["vif"]["portee"] = 2.5 * pas
        r["i"], r["zone"], r["texte"], r["sur"] = min(max(i, r["a"]), r["b"]), z, texte, r["distinct"]
        pris.append(r)
    progres(1)
    return pris
