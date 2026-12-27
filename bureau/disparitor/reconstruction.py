"""Reconstruction du décor caché par un texte ou une étiquette incrustés dans une vidéo.

Une incrustation ne bouge pas à l'écran, mais la caméra, elle, bouge presque toujours : le décor glisse sous le texte. Ce module
en tire parti, plan par plan :

1. il suit le mouvement de la caméra autour du texte (points suivis d'une image à l'autre, puis une transformation par image) ;
2. il assemble un « canevas » du décor du plan : une image du même plan où le texte n'est pas encore, ou n'est plus, affiché quand
   il y en a une ; sinon une image du milieu, complétée par ce que les autres images montrent du décor quand il sort de sous le texte ;
3. ce que personne n'a vu, et ce qui bougeait devant le décor, est inventé une seule fois par l'IA (LaMa) sur le canevas ;
4. à chaque image, le canevas est replacé sous le texte selon le mouvement de la caméra, et sa lumière réglée sur le pourtour.

Le décor rendu est donc le vrai chaque fois qu'il existe, et il reste le même d'une image à l'autre : plus de fourmillement.
Si le mouvement ne se laisse pas suivre (décor sans relief, fondu, gros plan flou), le plan est rendu à rebouchage.Reboucheur."""
import os
import sys

import cv2
import numpy as np

from . import image as I

MAX = 240          # images par canevas : au-delà, le plan est découpé
GARDE = 2          # une image n'est tenue pour « sans texte » qu'à deux images de sa présence (fondus d'entrée et de sortie)
COTE = 960         # le suivi se fait sur une zone ramenée à cette largeur au plus
LK = dict(winSize=(25, 25), maxLevel=4, criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, 0.01))
RESIDU = 26.0      # écart médian toléré (0 à 255) entre l'image de référence replacée et les autres, autour du texte
TROUBLE = 0.45     # part du pourtour en désaccord, sur une image sur quatre au moins, au-delà de laquelle le plan est rendu image par image
TROUBLE_INVENTE = 0.18  # la même, quand le décor du plan est inventé : il n'apporte alors que sa tenue d'une image à l'autre
CALME = 0.08       # en deçà, rien ne bouge devant le décor : ce que la caméra découvre au fil du plan peut être repris
DOUTE = 30.0       # écart local au-delà duquel le décor du plan ne vaut plus à cet endroit de l'image


def coupes(v, a, b, verifier=lambda: None):
    """Numéros des images de a à b qui ouvrent un nouveau plan."""
    from .video import changement_de_plan
    l, avant = [], None
    for i, px in v.images(a, b, 160):
        verifier()
        g = cv2.cvtColor(px, cv2.COLOR_RGB2GRAY)
        if avant is not None and changement_de_plan(avant, g):
            l.append(i)
        avant = g
    return l


def _semer(g, permis, deja=None, nb=700):
    m = permis.astype(np.uint8)
    if deja is not None and len(deja):
        for x, y in np.rint(deja).astype(int):
            cv2.circle(m, (int(x), int(y)), 8, 0, -1)
    p = cv2.goodFeaturesToTrack(g, nb, 0.008, 8, mask=m)
    return np.zeros((0, 2), np.float32) if p is None else p.reshape(-1, 2)


def _transformation(p, q):
    """Homographie de p vers q si elle est bien assise, sinon simple déplacement avec zoom et rotation."""
    if len(p) >= 30:
        H, bons = cv2.findHomography(p, q, cv2.RANSAC, 1.5)
        if H is not None and bons.sum() >= 24 and abs(H[2, 0]) < 2e-3 and abs(H[2, 1]) < 2e-3:
            return H, int(bons.sum())
    if len(p) >= 8:
        A, bons = cv2.estimateAffinePartial2D(p, q, method=cv2.RANSAC, ransacReprojThreshold=1.5)
        if A is not None and bons.sum() >= 8:
            return np.vstack([A, [0, 0, 1]]), int(bons.sum())
    return None, 0


def suivre(gris, ref, ordre, cache, libre_ref):
    """Mouvement de la caméra, de l'image ref vers chacune des images de `ordre` (parcourues de proche en proche).
    gris : {i: image grise} ; cache : là où le texte masque le décor. Renvoie {i: (H, nombre de points d'accord)}."""
    g0 = gris[ref]
    p0 = _semer(g0, np.ones(cache.shape, bool) if libre_ref else ~cache)
    cur, gp, H, sorties = p0.copy(), g0, np.eye(3), {}
    h, w = cache.shape
    for t in ordre:
        g = gris[t]
        if len(cur):
            q, s1, _ = cv2.calcOpticalFlowPyrLK(gp, g, cur[:, None], None, **LK)
            r, s2, _ = cv2.calcOpticalFlowPyrLK(g, gp, q, None, **LK)
            q = q.reshape(-1, 2)
            ok = (s1.ravel() > 0) & (s2.ravel() > 0) & (np.abs(r.reshape(-1, 2) - cur).max(1) < 1.0)
            ok &= (q[:, 0] >= 0) & (q[:, 0] < w) & (q[:, 1] >= 0) & (q[:, 1] < h)
            k = np.clip(np.rint(q).astype(int), 0, [w - 1, h - 1])
            ok &= ~cache[k[:, 1], k[:, 0]]  # un point passé sous le texte ne peut plus être suivi
            p0, cur = p0[ok], q[ok]
        Ht, n = _transformation(p0, cur)
        if Ht is not None:
            H = Ht
        sorties[t] = (H.copy(), n)
        if len(cur) < 220 and Ht is not None:  # les points sortent du champ ou passent sous le texte : on en sème d'autres
            neufs = _semer(g, ~cache, cur, 700 - len(cur))
            if len(neufs):
                p0 = np.vstack([p0, cv2.perspectiveTransform(neufs[None].astype(np.float64), np.linalg.inv(H))[0].astype(np.float32)])
                cur = np.vstack([cur, neufs])
        gp = g
    return sorties


def _ecart_local(a, b, connu, k):
    """Écart moyen entre a et b autour de chaque pixel, mesuré sur les seuls pixels `connu` (fenêtre de côté k).
    Renvoie (écart, part de pixels connus dans la fenêtre). Les images sont un peu adoucies : un décalage d'un pixel ne compte pas."""
    e = cv2.absdiff(cv2.GaussianBlur(a, (0, 0), 1.6), cv2.GaussianBlur(b, (0, 0), 1.6)).astype(np.float32).mean(2)
    c = connu.astype(np.float32)
    den = cv2.boxFilter(c, -1, (k, k), normalize=True)
    return cv2.boxFilter(e * c, -1, (k, k), normalize=True) / np.maximum(den, 1e-4), den


def _encre_presente(x, y, M):
    """Le texte de l'image y (où il est affiché) figure-t-il encore sur l'image x ? Ses contours ne bougent pas : on les compare."""
    lx, ly = (cv2.Laplacian(cv2.cvtColor(q, cv2.COLOR_RGB2GRAY).astype(np.float32), cv2.CV_32F, ksize=3)[M] for q in (x, y))
    lx, ly = lx - lx.mean(), ly - ly.mean()
    d = float(np.sqrt((lx * lx).sum() * (ly * ly).sum()))
    return d > 0 and float((lx * ly).sum()) / d > 0.3


def _mode(e):
    """L'écart le plus fréquent (sommet de l'histogramme lissé), et non le milieu : la moitié des pixels peut être masquée."""
    h = np.bincount(np.clip(np.rint(e) + 255, 0, 510).astype(int), minlength=511).astype(np.float32)[None]
    return float(cv2.GaussianBlur(h, (0, 0), 4, borderType=cv2.BORDER_CONSTANT).argmax() - 255)


class Decor:
    """Le décor d'un morceau de plan (images debut..fin) derrière un texte présent de a à b. ok : le mouvement a pu être suivi.
    vrai : le décor vient d'images du plan où le texte n'est pas affiché ; sinon son cœur est inventé, une fois pour toutes.
    refs : les canevas, [(numéro de l'image de référence, cette image entière, {image: transformation depuis la référence})]."""

    def __init__(self, v, trou, a, b, debut, fin, plan, verifier=lambda: None, qualite="soigne"):
        """trou : masque de l'image entière ; plan : (première, dernière) image du plan qui contient debut..fin."""
        self.debut, self.fin, self.ok, self.vrai, self.qualite, self.verifier = debut, fin, False, False, qualite, verifier
        self.poses = self.inventes = 0
        self.refs = []
        trou = trou > 0
        x, y, cw, ch = I.cadre(trou.astype(np.uint8))
        mg = int(max(64, min(max(cw, ch) * 0.6, 420)))
        self.x0, self.y0, self.x1, self.y1 = max(0, x - mg), max(0, y - mg), min(v.w, x + cw + mg), min(v.h, y + ch + mg)
        z = self.z = np.s_[self.y0:self.y1, self.x0:self.x1]
        zw, zh = self.x1 - self.x0, self.y1 - self.y0
        self.taille = v.w, v.h
        self.decale = np.array([[1, 0, -self.x0], [0, 1, -self.y0], [0, 0, 1]], np.float64)  # de l'image entière vers la zone
        M = self.M = trou[z]
        cache = self.cache = cv2.dilate(M.astype(np.uint8), np.ones((13, 13), np.uint8)) > 0
        self.anneau = (cv2.dilate(M.astype(np.uint8), np.ones((61, 61), np.uint8)) > 0) & ~cache
        self.k = int(np.clip(0.05 * max(zw, zh), 25, 61)) | 1
        e = min(1.0, COTE / zw)
        pw, ph = max(2, round(zw * e)), max(2, round(zh * e))
        S = np.diag([pw / zw, ph / zh, 1.0])
        Si = np.linalg.inv(S)
        cache_p = cv2.resize(cache.astype(np.uint8), (pw, ph), interpolation=cv2.INTER_NEAREST) > 0
        anneau_p = cv2.resize(self.anneau.astype(np.uint8), (pw, ph), interpolation=cv2.INTER_NEAREST) > 0
        # images du même plan où le texte n'est pas encore, ou n'est plus, affiché
        apres = [t for t in range(b + 1, b + 4) if t <= plan[1]] if fin == b else []
        avant = [t for t in range(a - 1, a - 4, -1) if t >= plan[0]] if debut == a else []
        milieu = (debut + fin) // 2
        garder = set(apres + avant + [a, b, milieu])
        # chaque candidate sera comparée à une image prise trois images plus loin (moins si le plan s'arrête avant)
        voisin = {t: min(t + 3, plan[1]) for t in apres if t + 1 <= plan[1]} | {t: max(t - 3, plan[0]) for t in avant if t - 1 >= plan[0]}
        garder |= set(voisin.values())
        lu0, lu1 = min(garder | {debut}), max(garder | {fin})
        gris, couleur = {}, {}
        for i, px in v.images(lu0, lu1):
            verifier()
            gris[i] = cv2.cvtColor(cv2.resize(px[z], (pw, ph), interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2GRAY)
            if i in garder:
                couleur[i] = px.copy()
        if any(i not in gris for i in range(debut, fin + 1)) or milieu not in couleur:
            return
        choix = []
        for l, temoin in ((apres, b), (avant, a)):
            ref, note = None, 0.6
            for t in l:
                if t not in couleur or temoin not in couleur or couleur.get(voisin.get(t)) is None or _encre_presente(couleur[t][z], couleur[temoin][z], M):
                    continue
                # un texte qui s'installe ou s'efface par une animation change en trois images bien plus que le décor autour de lui
                # (une seule image prise dans l'animation suffit à écarter tout ce côté du plan)
                d = cv2.absdiff(cv2.GaussianBlur(couleur[t][z], (0, 0), 2), cv2.GaussianBlur(couleur[voisin[t]][z], (0, 0), 2)).mean(2)
                if d[M].mean() > 1.6 * d[self.anneau].mean() + 5:
                    ref = None
                    break
                # une plaque restée seule à l'écran, sans ses lettres, ne se distingue pas d'un décor immobile : dans le doute,
                # une image qui ressemble encore pour moitié à celle où le texte est affiché n'est pas retenue
                d = cv2.absdiff(cv2.GaussianBlur(couleur[t][z], (0, 0), 2), cv2.GaussianBlur(couleur[temoin][z], (0, 0), 2)).max(2)
                if (d[M] < 10).mean() > 0.5:
                    continue
                # une image prise dans un éclair ou un fondu ne rend pas le décor : on préfère la plus proche de la lumière du plan
                n = abs(float(gris[t][anneau_p].mean()) - float(gris[temoin][anneau_p].mean())) / 255 * 4 + 0.03 * abs(t - temoin)
                if n < note:
                    ref, note = t, n
            if ref is not None:
                choix.append(ref)
        self.vrai = bool(choix)
        plein = np.full((ph, pw), 255, np.uint8)
        for ref in choix or [milieu]:
            T = {ref: (np.eye(3), 999)}
            if ref > debut:
                T.update(suivre(gris, ref, range(ref - 1, debut - 1, -1), cache_p, self.vrai))
            if ref < fin:
                T.update(suivre(gris, ref, range(ref + 1, fin + 1), cache_p, self.vrai))
            verifier()
            if sum(T[i][1] < 8 for i in range(debut, fin + 1)) > 0.15 * (fin - debut + 1):
                continue
            # le plan est-il bien suivi ? L'image de référence, replacée sur chaque autre, doit s'accorder avec elle autour du texte.
            # Si des objets passent sans cesse derrière lui, le décor du plan ne vaut rien : mieux vaut reboucher image par image.
            ecarts, troubles = [], []
            fr = cv2.GaussianBlur(gris[ref], (0, 0), 1.5)
            for i in range(debut, fin + 1):
                if i == ref:
                    continue
                w = cv2.warpPerspective(fr, T[i][0], (pw, ph), flags=cv2.INTER_LINEAR)
                la = anneau_p & (cv2.warpPerspective(plein, T[i][0], (pw, ph), flags=cv2.INTER_NEAREST) == 255)
                if la.sum() < 150:
                    continue
                x, y = w[la].astype(np.float32), cv2.GaussianBlur(gris[i], (0, 0), 1.5)[la].astype(np.float32)
                g = float(np.clip(y.std() / max(1.0, x.std()), 0.5, 2.0))
                d = np.abs(g * (x - x.mean()) + y.mean() - y)
                ecarts.append(float(np.median(d)))
                troubles.append(float((d > DOUTE).mean()))
            self.residu = float(np.median(ecarts)) if ecarts else 0.0
            self.trouble = float(np.percentile(troubles, 75)) if troubles else 0.0
            if os.environ.get("DISPARITOR_TRACE"):
                print(f"décor {debut}-{fin} réf {ref} résidu {self.residu:.1f} trouble {self.trouble:.2f}", file=sys.stderr, flush=True)
            if self.residu > RESIDU or self.trouble > (TROUBLE if self.vrai else TROUBLE_INVENTE):
                continue
            self.refs.append((ref, couleur[ref], {i: Si @ H @ S for i, (H, _) in T.items()}))  # transformations en vraie grandeur, dans la zone
        if not self.refs:
            return
        if not self.vrai:
            ref, C, H = self.refs[0]
            zc = C[z].copy()
            inconnu = M.copy()
            if self.trouble < CALME:
                self._rapporter(v, zc, inconnu, ref, H)  # le décor qui sort de sous le texte au fil du plan
            if inconnu.any():  # le reste, personne ne l'a vu : l'IA l'invente, une seule fois pour tout le plan
                m = np.zeros(C.shape[:2], np.uint8)
                m[z] = cv2.dilate(inconnu.astype(np.uint8), np.ones((5, 5), np.uint8)) & M.astype(np.uint8)
                C[z] = zc
                I.effacer_dans(C, m, qualite, verifier=verifier, fin=True)
            else:
                C[z] = zc
        self.ok = True

    def _rapporter(self, v, C, inconnu, ref, H):
        zh, zw = inconnu.shape
        visible = (~self.cache).astype(np.uint8) * 255
        pas = max(1, (self.fin - self.debut + 1) // 40)
        vues = sorted((i for i in range(self.debut, self.fin + 1) if i != ref and (i - self.debut) % pas == 0), key=lambda i: abs(i - ref))
        if not vues:
            return
        images = {i: px[self.z].copy() for i, px in v.images(self.debut, self.fin) if i in vues}
        connu = ~self.M
        for i in vues:
            self.verifier()
            if i not in images or not inconnu.any():
                continue
            Hi = np.linalg.inv(H[i])
            vu = cv2.warpPerspective(visible, Hi, (zw, zh), flags=cv2.INTER_NEAREST, borderValue=0) == 255
            prendre = inconnu & (cv2.erode(vu.astype(np.uint8), np.ones((7, 7), np.uint8)) > 0)
            if prendre.sum() < 30:
                continue
            w = cv2.warpPerspective(images[i], Hi, (zw, zh), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
            ou = self.anneau & vu  # images proches d'un plan calme : un simple décalage suffit, une courbe de tons y sèmerait des couleurs
            if ou.sum() > 400:
                w = np.clip(np.rint(w + np.median(C[ou].astype(np.float32) - w[ou], 0)), 0, 255).astype(np.uint8)
            # seulement là où cette image s'accorde avec le canevas tout autour : pas d'objet de passage, pas de décalage
            e, part = _ecart_local(w, C, connu & vu, self.k)
            prendre &= (e < DOUTE) & (part > 0.04)
            C[prendre] = w[prendre]
            inconnu &= ~prendre
            connu |= prendre

    @staticmethod
    def _eclairer(w, cible, ou):
        """Règle la lumière de w (flottant) sur celle de `cible`, par une courbe de tons pour chaque couleur, d'après les pixels `ou`.
        Une courbe, et non un simple gain : au début d'un éclair ou d'un fondu, les tons moyens montent alors que les blancs, déjà
        au plus haut, ne bougent pas. Pour chaque tranche de tons, l'écart le plus fréquent est retenu : une médiane se laisse
        entraîner par l'ombre portée de l'étiquette et par ce qui passe devant le décor, et grise les murs blancs."""
        x, y = w[ou], cible[ou]
        if len(x) < 400:
            return np.clip(w, 0, 255).astype(np.uint8)
        pas = max(1, len(x) // 60000)
        x, y = x[::pas], y[::pas]
        w8, tons = np.clip(np.rint(w), 0, 255).astype(np.uint8), np.arange(256, dtype=np.float32)
        table = np.empty((1, 256, 3), np.float32)
        for c in range(3):
            tranche = np.clip(x[:, c] / 16, 0, 15).astype(int)
            pos, ecart = [], []
            for t in range(16):
                b = tranche == t
                if b.sum() >= max(30, 0.004 * len(x)):
                    pos.append(float(x[b, c].mean()))
                    ecart.append(_mode(y[b, c] - x[b, c]))
            if not pos:
                table[0, :, c] = tons
                continue
            courbe = cv2.GaussianBlur(np.interp(tons, pos, ecart).astype(np.float32)[None], (0, 0), 6, borderType=cv2.BORDER_REPLICATE)[0]
            table[0, :, c] = np.maximum.accumulate(tons + courbe)  # une courbe de tons ne redescend jamais
        return np.clip(np.rint(cv2.LUT(w8, table)), 0, 255).astype(np.uint8)

    def poser(self, i, px, trou=None):
        """Pose le décor sous le texte de l'image i, sur place, et renvoie vrai ; faux si aucune référence ne montre ce décor.
        Là où ce qui entoure le texte ne s'accorde pas avec le décor (quelqu'un passe, un objet bouge), le décor du plan ne vaut plus : l'IA rebouche cet endroit d'après l'image elle-même."""
        zone = px[self.z]
        zh, zw = self.M.shape
        M = self.M if trou is None else trou[self.z] > 0
        if not M.any():
            return True
        x, y, cw, ch = cv2.boundingRect(M.astype(np.uint8))
        coins = np.float64([[[x - 6, y - 6], [x + cw + 6, y - 6], [x + cw + 6, y + ch + 6], [x - 6, y + ch + 6]]])
        for ref, C, H in sorted(self.refs, key=lambda r: abs(r[0] - i)):
            # le décor que cache le texte sur cette image figure-t-il sur l'image de référence ? (la caméra a pu trop tourner)
            Hc = H[i] @ self.decale
            p = cv2.perspectiveTransform(coins, np.linalg.inv(Hc))[0]
            if p[:, 0].min() >= 0 and p[:, 1].min() >= 0 and p[:, 0].max() <= self.taille[0] - 1 and p[:, 1].max() <= self.taille[1] - 1:
                break
        else:
            return False
        w = cv2.warpPerspective(C, Hc, (zw, zh), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
        w = self._eclairer(w.astype(np.float32), zone.astype(np.float32), ~self.cache)
        cache = self.cache if trou is None else cv2.dilate(M.astype(np.uint8), np.ones((13, 13), np.uint8)) > 0
        e, part = _ecart_local(w, zone, ~cache, self.k)
        # un aplat (étiquette pleine) garde toujours le décor du plan : l'IA ne sait le reboucher qu'en le brouillant.
        # Un trait fin, lui, se rebouche bien d'après ses bords.
        epais = cv2.dilate(cv2.erode(M.astype(np.uint8), np.ones((21, 21), np.uint8)), np.ones((27, 27), np.uint8)) > 0
        douteux = M & ~epais & (e > DOUTE) & (part > 0.04)
        if douteux.any():
            douteux = cv2.morphologyEx(douteux.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
            douteux = (cv2.dilate(douteux, np.ones((self.k // 2 | 1, self.k // 2 | 1), np.uint8)) > 0) & M
        d = cv2.distanceTransform((~M).astype(np.uint8), cv2.DIST_L2, 3)
        al = np.clip(1 - d / 4, 0, 1)[..., None]  # fondu sur quatre pixels autour du texte
        ici = al[..., 0] > 0
        zone[ici] = np.clip(np.rint(zone[ici] * (1 - al[ici]) + w[ici].astype(np.float32) * al[ici]), 0, 255).astype(np.uint8)
        self.poses += 1
        if douteux.sum() > max(40, 0.004 * M.sum()):
            m = np.zeros(px.shape[:2], np.uint8)
            m[self.z] = douteux
            I.effacer_dans(px, m, self.qualite, verifier=self.verifier, vite=True)
            self.inventes += 1
        return True


def morceaux(a, b, plans):
    """Découpe a..b en morceaux d'un seul plan, d'au plus MAX images. plans : images qui ouvrent un plan, entre a et b.
    Renvoie [(debut, fin, (début du plan ou None s'il commence avant la zone lue, fin du plan ou None))]."""
    bornes = [a] + [c for c in plans if a < c <= b] + [b + 1]
    l = []
    for p0, p1 in zip(bornes, bornes[1:]):
        n = -(-(p1 - p0) // MAX)
        for k in range(n):
            l.append((p0 + k * (p1 - p0) // n, p0 + (k + 1) * (p1 - p0) // n - 1))
    return l
