"""Vidéo : lecture et écriture (FFmpeg par PyAV), suivi des objets, reconstruction du décor à partir des autres images."""
import math
import os
from bisect import bisect_left
from collections import OrderedDict
from fractions import Fraction

import av
import cv2
import numpy as np

from . import image as I
from .image import Refus

MAX_IMAGES = int(os.environ.get("DISPARITOR_MORCEAU", 1500))  # images analysées d'un seul tenant : un passage plus long est traité par morceaux
UN = np.eye(3)


# ---------- Lecture ----------

class Lecteur:
    """Donne accès aux images d'une vidéo par leur numéro, dans l'ordre d'affichage."""

    def __init__(self, chemin):
        self.chemin = str(chemin)
        try:
            c = av.open(self.chemin)
        except (av.FFmpegError, OSError) as e:
            raise Refus(f"Cette vidéo ne s'ouvre pas : {getattr(e, 'strerror', None) or e}.") from e
        with c:
            pistes = [s for s in c.streams.video if not int(getattr(s, "disposition", 0)) & 0x400]  # 0x400 : pochette d'album
            if not pistes:
                raise Refus("Ce fichier ne contient pas d'image vidéo.")
            p = pistes[0]
            self.piste, self.base = p.index, p.time_base
            self.son = next((s.index for s in c.streams.audio), None)
            self.sar = p.sample_aspect_ratio or Fraction(1)
            pts, fin = [], 0
            try:
                for q in c.demux(p):
                    t = q.pts if q.pts is not None else q.dts
                    if t is not None and not getattr(q, "is_discard", False):
                        pts.append(t)
                        fin = max(fin, t + (q.duration or 0))
            except av.FFmpegError:
                pass  # fichier tronqué : on garde ce qui est lisible
            if not pts:
                raise Refus("Cette vidéo est vide ou abîmée.")
        pts = sorted(set(pts))
        self.pts = [t for t in pts if t >= 0] or pts
        self.ts = [float(t * self.base) for t in self.pts]
        n = len(self.pts)
        self.ips = (n - 1) / (self.ts[-1] - self.ts[0]) if n > 1 and self.ts[-1] > self.ts[0] else 25.0
        self.fin = max(float(fin * self.base), self.ts[-1] + 1 / self.ips)
        self.octets = os.path.getsize(self.chemin)
        self._c = self._it = None
        self._i = -1
        self.couleurs = (2, 2, 2, 1)
        img = self.image(0)
        self.h, self.w = img.shape[:2]

    def __len__(self):
        return len(self.pts)

    def _rvb(self, f, cote=None):
        sd = f.colorspace if f.colorspace in (1, 4, 5, 6, 7, 9) else (1 if f.height >= 720 else 5)
        self.couleurs = (int(f.color_primaries or 2), int(f.color_trc or 2), int(sd), int(f.color_range or 1))
        W, H = max(1, round(f.width * self.sar)), f.height
        if cote and max(W, H) > cote:
            e = cote / max(W, H)
            W, H = max(1, round(W * e)), max(1, round(H * e))
        a = f.to_ndarray(format="rgb24", width=W, height=H, src_colorspace=sd, interpolation="AREA" if cote else "BICUBIC")
        r = int(getattr(f, "rotation", 0) or 0) % 360
        return np.ascontiguousarray(np.rot90(a, r // 90)) if r % 90 == 0 and r else a

    def _placer(self, i):
        """Se place juste avant l'image i, sans relire inutilement depuis le début."""
        if self._c is not None and self._i < i <= self._i + 48:
            return
        self.fermer()
        self._c = av.open(self.chemin)
        p = self._c.streams[self.piste]
        getattr(p, "cctx", p).thread_type = "AUTO"
        if i > 0:
            self._c.seek(max(0, self.pts[i]) if self.pts[i] >= 0 else self.pts[i], stream=p, backward=True, any_frame=False)
        self._it, self._i = self._decoder(p), -1

    def _decoder(self, p):
        for q in self._c.demux(p):
            try:
                yield from q.decode()
            except av.InvalidDataError:
                continue  # une image abîmée ne doit pas arrêter toute la vidéo

    def images(self, a, b, cote=None):
        """Images a à b (comprises) : (numéro, tableau RVB). Une image illisible est remplacée par la précédente."""
        self._placer(a)
        voulu, dern = a, None
        for f in self._it:
            t = f.pts if f.pts is not None else f.dts
            k = voulu if t is None else min(len(self.pts) - 1, bisect_left(self.pts, t))
            self._i = k
            if k < a:
                continue
            img = self._rvb(f, cote)
            while voulu < min(k, b + 1):
                yield voulu, dern if dern is not None else img
                voulu += 1
            if k > b:
                return
            if k == voulu:
                yield k, img
                voulu += 1
            dern = img
            if voulu > b:
                return
        self.fermer()
        while dern is not None and voulu <= b:
            yield voulu, dern
            voulu += 1

    def reparties(self, nb, cote=None, a=0, b=None):
        """Jusqu'à nb images réparties entre les images a et b (toute la vidéo par défaut) : (numéro, tableau RVB). Elles sont
        prises sur des images clés tant qu'il y en a assez, ce qui se lit vite même dans un long film."""
        b = len(self.pts) - 1 if b is None else b
        nb = min(nb, b - a + 1)
        c = av.open(self.chemin)
        try:
            p = c.streams[self.piste]
            getattr(p, "cctx", p).thread_type = "AUTO"
            dernier = -1
            for k in range(nb):
                i = a + round((k + 0.5) / nb * (b - a))
                if i <= dernier:
                    continue
                c.seek(max(0, self.pts[i]) if self.pts[i] >= 0 else self.pts[i], stream=p, backward=True, any_frame=False)
                f, cle = None, True
                for g in self._decoder_de(c, p):
                    j = self._numero(g)
                    if j >= i or cle and j > dernier and j >= a:  # l'image clé si elle est neuve, sinon l'image visée
                        f = g
                        break
                    cle = False
                if f is not None and dernier < j <= b:
                    dernier = j
                    yield j, self._rvb(f, cote)
        finally:
            c.close()

    def echantillons(self, a, b, pas, cote=None):
        """Une image sur `pas` environ entre a et b : (numéro, tableau RVB). Les images que rien ne suit ne sont pas décodées."""
        c = av.open(self.chemin)
        try:
            p = c.streams[self.piste]
            cc = getattr(p, "cctx", p)
            cc.thread_type = "AUTO"
            if pas > 4:
                cc.skip_frame = "NONREF"
            if a > 0:
                c.seek(max(0, self.pts[a]) if self.pts[a] >= 0 else self.pts[a], stream=p, backward=True, any_frame=False)
            voulu = a
            for f in self._decoder_de(c, p):
                i = self._numero(f)
                if i > b:
                    return
                if i >= voulu:
                    yield i, self._rvb(f, cote)
                    voulu = i - (i - a) % pas + pas
        finally:
            c.close()

    @staticmethod
    def _decoder_de(c, p):
        for q in c.demux(p):
            try:
                yield from q.decode()
            except av.InvalidDataError:
                continue

    def _numero(self, f):
        t = f.pts if f.pts is not None else f.dts
        return 0 if t is None else min(len(self.pts) - 1, bisect_left(self.pts, t))

    def image(self, i, cote=None):
        for _, img in self.images(i, i, cote):
            return img
        if i > 0:
            return self.image(max(0, i - 1), cote)
        raise Refus("Aucune image n'a pu être lue dans cette vidéo.")

    def fermer(self):
        if self._c is not None:
            self._c.close()
        self._c = self._it = None
        self._i = -1


# ---------- Mouvement ----------

LK = dict(winSize=(13, 13), maxLevel=3, criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 15, 0.01))


def appliquer(H, P):
    P = np.asarray(P, np.float64)
    q = P @ H[:, :2].T + H[:, 2]
    return q[:, :2] / q[:, 2:]


def coins(g, permis, pas, nb):
    p = cv2.goodFeaturesToTrack(g, nb, 0.01, pas, mask=permis.astype(np.uint8), blockSize=5)
    return p.reshape(-1, 2) if p is not None else np.zeros((0, 2), np.float32)


def suivre_points(A, B, P, D=None):
    q, ok, err = cv2.calcOpticalFlowPyrLK(A, B, np.float32(P).reshape(-1, 1, 2), None if D is None else np.float32(D).reshape(-1, 1, 2),
                                          flags=0 if D is None else cv2.OPTFLOW_USE_INITIAL_FLOW, **LK)
    h, w = B.shape
    q = q.reshape(-1, 2)
    return q, (ok.ravel() > 0) & (err.ravel() < 22) & (q[:, 0] >= 0) & (q[:, 1] >= 0) & (q[:, 0] < w) & (q[:, 1] < h)


def deplacement_max(H, w, h):
    c = np.float64([[0, 0], [w, 0], [0, h], [w, h], [w / 2, h / 2]])
    return float(np.hypot(*(appliquer(H, c) - c).T).max())


def deformer(m, H):
    return cv2.warpPerspective(m, H, m.shape[::-1], flags=cv2.INTER_NEAREST)


def changement_de_plan(a, b):
    h = np.abs(np.histogram(a[::3, ::3], 32, (0, 256))[0] - np.histogram(b[::3, ::3], 32, (0, 256))[0]).sum() / a[::3, ::3].size
    d = cv2.absdiff(a, b).mean()
    return bool(h > 0.55 and d > 18 or d > 60)


class Passage:
    """Le passage a..b : miniatures grises pour le mouvement, images réduites pour la sélection automatique."""

    def __init__(self, v, a, b, progres, verifier):
        self.v, self.a, self.b, self.n = v, a, b, b - a + 1
        self.w, self.h = reduit(v, self.n)
        self.gris, self.jpeg, self.plan, self.dist, self._pts = [], [], [0], None, {}
        for i, img in v.images(a, b, 1024):
            verifier()
            g = cv2.cvtColor(I.redim(img, self.w, self.h), cv2.COLOR_RGB2GRAY)
            if self.gris:
                self.plan.append(self.plan[-1] + changement_de_plan(self.gris[-1], g))
            self.gris.append(g)
            self.jpeg.append(cv2.imencode(".jpg", img[..., ::-1], [cv2.IMWRITE_JPEG_QUALITY, 88])[1])
            progres("lecture", (i - a + 1) / self.n)

    def image(self, k):
        return cv2.imdecode(self.jpeg[k], cv2.IMREAD_COLOR)[..., ::-1]

    def raccourcir(self, n):
        """Ne garde que les n premières images."""
        self.b, self.n = self.a + n - 1, n
        del self.gris[n:], self.jpeg[n:], self.plan[n:]


def reduit(v, n):
    """Taille des images d'analyse d'un passage de n images."""
    e = min(1, (480 if n > 600 else 640) / max(v.w, v.h))
    return max(2, round(v.w * e)), max(2, round(v.h * e))


def morceau(v, a, b, progres, verifier):
    """Le passage a..b s'il tient en mémoire. Sinon son début, coupé de préférence sur un changement de plan."""
    if b - a < MAX_IMAGES:
        return Passage(v, a, b, progres, verifier)
    an = Passage(v, a, a + MAX_IMAGES - 1, progres, verifier)
    k = next((k for k in range(an.n - 1, an.n // 2, -1) if an.plan[k] != an.plan[k - 1]), None)
    if k is None and b - a + 1 < 1.5 * MAX_IMAGES:
        k = (b - a + 2) // 2  # pas de dernier morceau minuscule
    if k is not None:
        an.raccourcir(k)
    return an


# ---------- Suivi ----------

def suivre(an, objet, progres, verifier):
    """Suit un objet dans le passage. objet : {fixe, cles: {numéro d'image: masque}}. Renvoie un masque (ou None) par image."""
    w, h, n, v = an.w, an.h, an.n, an.v
    res = [None] * n
    cles = sorted((i - an.a, I.redim_masque(m, w, h)) for i, m in objet["cles"].items() if an.a <= i <= an.b)
    if not cles:
        return res
    if objet["fixe"]:
        for k in range(n):
            res[k] = next((m for j, m in reversed(cles) if j <= k), cles[0][1])
        return res
    s, cote, pas, fait = v.w / w, max(v.w, v.h), max(2, math.ceil(n / 150)), 0

    def vue_de(c, large):
        S = max(cote * 0.2, max(c[2:]) * s * large)
        if S > cote * 0.8:
            return {}
        return dict(x0=max(0, min(v.w - S, (c[0] + c[2] / 2) * s - S / 2)), y0=max(0, min(v.h - S, (c[1] + c[3] / 2) * s - S / 2)), S=S,
                    taille=224 if S <= cote * 0.28 else 448)

    def affiner(k, m, seuil, entiere=False):
        c = I.cadre(m)
        if not c or c[2] * c[3] < 60:
            return None
        emp = I.vue(("v", an.a + k), an.image(k), v.w, v.h, **({} if entiere else vue_de(c, 1.8)))
        prof = I.distance(m, True)
        y, x = np.unravel_index(prof.argmax(), prof.shape)
        px, py = 3 + c[2] * 0.04, 3 + c[3] * 0.04
        pts = [(x * s, y * s, 1), ((c[0] - px) * s, (c[1] - py) * s, 2), ((c[0] + c[2] + px) * s, (c[1] + c[3] + py) * s, 3)]
        o, q = max(((o, I.iou(o, m) + sc * 0.1) for o, sc in ((I.nettoyer(o), sc) for o, sc in emp.decouper(pts, w, h, v.w))), key=lambda t: t[1])
        return o if q - 0.1 >= seuil else None

    def mouvement(de, vers, m, vit):
        c = I.cadre(m)
        if not c:
            return None
        P = coins(an.gris[de], m, max(3, round(math.sqrt(c[2] * c[3] / 90))), 110)
        if len(P) < 5:
            return None
        Q, ok = suivre_points(an.gris[de], an.gris[vers], P, appliquer(vit, P))
        if ok.sum() < 4:
            return None
        A, bons = cv2.estimateAffinePartial2D(P[ok], Q[ok], method=cv2.RANSAC, ransacReprojThreshold=1.6)
        if A is None or bons.sum() < 5 or bons.mean() < 0.35 or not 0.8 < math.hypot(A[0, 0], A[1, 0]) < 1.25:
            return None
        return np.vstack([A, [0, 0, 1]])

    def transforme(de, vers, m, H):
        """L'objet a-t-il changé d'aspect depuis le dernier contour sûr ? (saut, rotation, membres qui bougent)"""
        d = deformer(m, H) > 0
        if not d.any():
            return True
        g = cv2.warpPerspective(an.gris[de], H, (w, h))
        return cv2.absdiff(g, an.gris[vers])[d].mean() > 13

    def morceau_principal(f, m):
        f = cv2.morphologyEx(f, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        nb, l = cv2.connectedComponents(f, connectivity=8)
        garde = np.bincount(l[m > 0], minlength=nb) > 0.3 * np.bincount(l.ravel(), minlength=nb)
        garde[0] = False
        return I.nettoyer(garde[l].astype(np.uint8))

    def retenir(f, m, de, vers, avant):
        """Écarte d'un contour qui grossit d'un coup ce qui faisait déjà partie du décor : immobile et hors de l'objet auparavant."""
        if f is None:
            return None
        p = morceau_principal(f, m)  # un morceau séparé n'est gardé que s'il recouvre l'objet attendu
        f = p if p.any() else f
        if f.sum() < 1.12 * m.sum():
            return f
        P = coins(an.gris[de], 1 - I.dilater(avant, 6), max(8, w // 40), 200)
        C = UN
        if len(P) > 12:
            Q, ok = suivre_points(an.gris[de], an.gris[vers], P)
            if ok.sum() > 12:
                A, _ = cv2.estimateAffinePartial2D(P[ok], Q[ok], method=cv2.RANSAC, ransacReprojThreshold=1.5)
                if A is not None:
                    C = np.vstack([A, [0, 0, 1]])
        flou = cv2.absdiff(cv2.blur(cv2.warpPerspective(an.gris[de], C, (w, h), borderValue=0), (3, 3)), cv2.blur(an.gris[vers], (3, 3)))
        fixe = (cv2.blur(flou, (5, 5)) < 9) & (deformer(I.dilater(avant, 2), C) == 0) & (I.dilater(m, 2) == 0)
        n = morceau_principal((f & ~fixe).astype(np.uint8), m)
        if n.sum() < 0.9 * f.sum():
            f = n
        return f if f.sum() < 1.7 * m.sum() and I.iou(f, m) > 0.45 else None

    def parcourir(k0, m0, fin):
        nonlocal fait
        sens = 1 if fin >= k0 else -1
        ref, H, m, vit, perdu, ancre, rates = m0, UN, m0, UN, 0, k0, 0
        res[k0] = m0
        # Si la forme dessinée ne correspond pas à un objet, on garde le dessin tel quel et on le déplace seulement.
        auto = affiner(k0, m0, 0.65) is not None or affiner(k0, m0, 0.65, True) is not None
        for k in range(k0 + sens, fin + sens, sens):
            verifier()
            if an.plan[k] != an.plan[k0]:
                break  # l'objet n'est plus suivi après un changement de plan
            if I.cadre(m):
                t = mouvement(k - sens, k, m, vit)
                if t is not None:
                    vit, perdu = t, 0
                else:
                    perdu += 1
                    if perdu > 12:
                        vit = UN
                H = vit @ H
                m = res[k] = deformer(ref, H)
                if auto and ((k - k0) % pas == 0 or k == fin or perdu or transforme(ancre, k, ref, H)):
                    f = retenir(affiner(k, m, 0.5), m, ancre, k, ref)
                    if f is None:  # le gros plan hésite : on regarde l'image entière
                        f = retenir(affiner(k, m, 0.5, True), m, ancre, k, ref) if rates % 3 == 0 else None
                        rates += 1
                    if f is not None:
                        rates, change = 0, I.iou(f, m) < 0.85
                        res[k] = f | m if change else f  # en plein mouvement, mieux vaut trop couvrir que laisser une patte
                        g, R, u = f, UN, UN
                        for q in range(k - sens, ancre, -sens):  # entre deux contours sûrs, on réunit les deux prévisions
                            t = mouvement(q + sens, q, g, u)
                            u = t if t is not None else u
                            R = u @ R
                            g = deformer(f, R)
                            res[q] = res[q] | g
                        ref, m, H, ancre = f, f, UN, k
            fait += 1
            progres(min(1, fait / n))

    if objet.get("retour", True):  # avant la première désignation, on remonte jusqu'au début
        parcourir(*cles[0], 0)
    for i, (k, m) in enumerate(cles):
        parcourir(k, m, cles[i + 1][0] - 1 if i + 1 < len(cles) else n - 1)
    # Un contour raté sur une image est rattrapé par ses voisines.
    fixes = {k for k, _ in cles}
    lisse = list(res)
    for k in range(1, n - 1):
        if k not in fixes and res[k] is not None and res[k - 1] is not None and res[k + 1] is not None:
            lisse[k] = res[k] | (res[k - 1] & res[k + 1])
    return lisse


def suivre_tout(v, a, b, objets, ouvrir, progres, verifier, ranger=lambda m: m):
    """Suit les objets de l'image a à l'image b, morceau par morceau. Renvoie, par objet, un masque (ou None) par image,
    passé par ranger() pour tenir en mémoire.
    ouvrir(a, b, progres, exact) donne le morceau qui commence en a ; progres(part) va de 0 à 1."""
    N = b - a + 1
    res = [[None] * N for _ in objets]
    mobiles = []
    for q, o in enumerate(objets):
        cles = sorted((i, m) for i, m in o["cles"].items() if a <= i <= b)
        if not cles:
            continue
        if not o["fixe"]:
            mobiles.append(q)
            continue
        w, h = reduit(v, min(N, MAX_IMAGES))
        cles = [(i, I.redim_masque(m, w, h)) for i, m in cles]
        for i in range(a, b + 1):
            res[q][i - a] = ranger(next((m for j, m in reversed(cles) if j <= i), cles[0][1]))
    if not mobiles:
        return res
    nb = len(mobiles)
    if N <= MAX_IMAGES:  # cas courant : tout le passage d'un seul tenant
        an = ouvrir(a, b, lambda p: progres("lecture", p), False)
        for r, q in enumerate(mobiles):
            res[q] = [ranger(m) for m in suivre(an, objets[q], lambda p, r=r: progres("suivi", (r + p) / nb), verifier)]
        return res
    premier = {q: min(i for i in objets[q]["cles"] if a <= i <= b) for q in mobiles}
    bornes, s, bords = [], a, {q: {} for q in mobiles}  # bords : masques des images communes à deux morceaux
    while True:  # vers la fin : chaque morceau repart de la dernière image du précédent
        base = (s - a) / N
        an = ouvrir(s, b, lambda p: progres("suivi", base + 0.3 * p * min(MAX_IMAGES, b - s + 1) / N), False)
        bornes.append((an.a, an.b))
        for r, q in enumerate(mobiles):
            cles = {i: m for i, m in objets[q]["cles"].items() if an.a <= i <= an.b}
            if s not in cles and bords[q].get(s) is not None:
                cles[s] = bords[q][s]
            if cles:
                l = suivre(an, {"fixe": False, "cles": cles, "retour": min(cles) == premier[q]}, lambda p, r=r: progres("suivi", base + (0.3 + 0.7 * (r + p) / nb) * an.n / N), verifier)
                bords[q][an.a], bords[q][an.b] = l[0], l[-1]
                res[q][an.a - a:an.b - a + 1] = [ranger(m) for m in l]
        if an.b >= b:
            break
        s = an.b
    # vers le début, pour un objet désigné plus loin que le premier morceau
    faire = [(t, [q for q in mobiles if premier[q] > bornes[t][1]]) for t in range(len(bornes) - 2, -1, -1)]
    faire = [(t, l) for t, l in faire if l]
    for u, (t, l) in enumerate(faire):
        t0, t1 = bornes[t]
        l = [q for q in l if bords[q].get(t1) is not None]
        if not l:
            continue
        an = ouvrir(t0, t1, lambda p: progres("retour", (u + 0.3 * p) / len(faire)), True)
        for r, q in enumerate(l):
            m = suivre(an, {"fixe": False, "cles": {t1: bords[q][t1]}}, lambda p, r=r: progres("retour", (u + 0.3 + 0.7 * (r + p) / len(l)) / len(faire)), verifier)
            bords[q][t0] = m[0]
            res[q][t0 - a:t1 - a + 1] = [ranger(x) for x in m]
    return res


# ---------- Caméra ----------

def direct(an, k, r, H0):
    """Recalage direct de l'image k sur l'image r, à partir d'une première estimation."""
    w, h, da, db = an.w, an.h, an.dist[k], an.dist[r]
    if k not in an._pts:
        an._pts[k] = coins(an.gris[k], np.ones((h, w), np.uint8) if da is None else da > 6, w / 16, 90)
    P = an._pts[k]
    if len(P) < 14:
        return None
    D = appliquer(H0, P)
    bon = (D[:, 0] > 3) & (D[:, 1] > 3) & (D[:, 0] < w - 4) & (D[:, 1] < h - 4)
    if db is not None:
        i = np.clip(np.rint(D).astype(int), 0, [w - 1, h - 1])
        bon &= db[i[:, 1], i[:, 0]] > 6
    if bon.sum() < 14:
        return None
    Q, ok = suivre_points(an.gris[k], an.gris[r], P[bon], D[bon])
    if ok.sum() < 12:
        return None
    H, bons = cv2.findHomography(P[bon][ok], Q[ok], cv2.RANSAC, 0.8, maxIters=250)
    return H if H is not None and bons.sum() >= 12 and bons.mean() > 0.4 else None


def camera(an, progres, verifier):
    """cumul[k] envoie l'image k vers la première image de son plan (coordonnées réduites) ; None si elle n'a pas bougé."""
    w, h, n, cumul = an.w, an.h, an.n, [UN]
    for k in range(1, n):
        verifier()
        H = UN
        if an.plan[k] == an.plan[k - 1]:
            libre = np.ones((h, w), bool)
            for d in (an.dist[k - 1], an.dist[k]):
                if d is not None:
                    libre &= d > 6
            P = coins(an.gris[k], libre, w / 26, 200)
            if len(P) >= 12:
                Q, ok = suivre_points(an.gris[k], an.gris[k - 1], P)
                if ok.sum() >= 12:
                    T, bons = cv2.findHomography(P[ok], Q[ok], cv2.RANSAC, 0.9, maxIters=500)
                    if T is not None and bons.sum() >= 12 and bons.mean() >= 0.5 and deplacement_max(T, w, h) >= 0.25:
                        H = T
            cumul.append(cumul[-1] @ H)
        else:
            cumul.append(UN)
        progres(k / n)
    # Un mouvement lent resterait sous le seuil : on contrôle l'immobilité sur la durée du plan.
    d = 0
    while d < n:
        f = d
        while f + 1 < n and an.plan[f + 1] == an.plan[d]:
            f += 1
        if all(deplacement_max(H, w, h) < 0.3 for H in cumul[d:f + 1]):
            t = direct(an, f, d, UN) if f > d else None
            if t is not None and deplacement_max(t, w, h) > 1:
                for k in range(d + 1, f + 1):
                    t = direct(an, k, d, cumul[k - 1])
                    cumul[k] = t if t is not None else cumul[k]
            else:
                cumul[d:f + 1] = [None] * (f + 1 - d)
        d = f + 1
    an.cumul = cumul


# ---------- Reconstruction du décor ----------

def _lire(px, u, v, inter=cv2.INTER_LINEAR):
    """Valeurs de px aux points (u, v). cv2.remap veut une image : on range les points en lignes de 1024."""
    n, l = len(u), 1024
    r = -(-n // l)
    U, V = np.full(r * l, -9, np.float32), np.full(r * l, -9, np.float32)
    U[:n], V[:n] = u, v
    o = cv2.remap(px, U.reshape(r, l), V.reshape(r, l), inter, borderMode=cv2.BORDER_REPLICATE)
    return o.reshape((r * l,) + px.shape[2:])[:n]


class Source:
    """Une autre image de la vidéo où chercher le décor caché."""

    def __init__(self, px, valide, ex, ey, passage, synth=None):
        self.px, self.valide, self.ex, self.ey, self.passage, self.synth = px, valide, ex, ey, passage, synth
        self._T = {}

    def points(self, X, Y, grossier=False):
        if grossier not in self._T:
            self._T[grossier] = self.passage(grossier)
        T = self._T[grossier]
        if T is None:
            return X, Y
        z = T[2, 0] * X + T[2, 1] * Y + T[2, 2]
        return ((T[0, 0] * X + T[0, 1] * Y + T[0, 2]) / z).astype(np.float32), ((T[1, 0] * X + T[1, 1] * Y + T[1, 2]) / z).astype(np.float32)

    def visibles(self, u, v):
        H, W = self.px.shape[:2]
        o = (u >= 0) & (v >= 0) & (u <= W - 1) & (v <= H - 1)
        if self.valide is not None:
            h, w = self.valide.shape
            i = np.flatnonzero(o)
            o[i] = self.valide[np.minimum(h - 1, (v[i] / self.ey).astype(np.int32)), np.minimum(w - 1, (u[i] / self.ex).astype(np.int32))]
        return o


def fond_depuis_sources(px, x0, y0, dist, sources, anneau, K=5):
    """Reconstruit le fond de la zone px (dist = 0 : à effacer). Renvoie (fond, connu, manque)."""
    h, w = dist.shape
    i = np.flatnonzero(dist <= anneau)
    di, ici = dist.ravel()[i], px.reshape(-1, 3)[i].astype(np.float32)
    X, Y = np.float32(x0 + i % w), np.float32(y0 + i // w)
    trou, bord, N = di <= 0, di > 1, len(i)
    val, nb = np.zeros((K, N, 3), np.float32), np.zeros(N, np.int64)
    ech = np.flatnonzero(trou)[::7]

    def apport(s, ou):
        e = ech[ou[ech]]
        if len(e) < 20:
            return 1.0
        vus = np.count_nonzero(s.visibles(*s.points(X[e], Y[e], True)))
        return vus / len(e) if vus >= 3 else 0.0

    def lire(s, ou):
        k = np.flatnonzero(ou)
        u, v = s.points(X[k], Y[k])
        bon = s.visibles(u, v)
        k = k[bon]
        c = _lire(s.px, u[bon], v[bon]).astype(np.float32) if len(k) else np.zeros((0, 3), np.float32)
        b = bord[k]
        if b.sum() <= 20:
            return k, c, -1
        ec = ici[k[b]] - c[b]
        o = np.clip(ec.mean(0), -30, 30)
        return k, c + o, float(np.abs(ec[:, 1] - o[1]).mean())

    # Les images qui montrent le plus du trou passent d'abord : cinq bons témoins suffisent en général.
    reelles = [s for s in sources if s.synth is None]
    parts = {id(s): round(apport(s, trou) * 5) for s in reelles}
    lues, meilleur = 0, 1e9
    for s in sorted(reelles, key=lambda s: -parts[id(s)]):
        cherche = trou & (nb < (K if lues < 8 else 2))
        if not cherche.any():
            break
        if not apport(s, cherche):
            continue
        lues += 1
        k, c, e = lire(s, ~trou | (nb < K))
        if e >= 0:
            if e > 14 and e > meilleur * 2.2:
                continue
            meilleur = min(meilleur, e)
        libre = nb[k] < K
        k, c = k[libre], c[libre]
        val[nb[k], k] = c
        nb[k] += 1
    lum = val @ np.float32([0.3, 0.59, 0.11])
    lum[np.arange(K)[:, None] >= nb] = np.inf
    ordre, t = np.argsort(lum, 0), np.arange(N)  # médiane : un passant présent sur une image ne laisse pas de trace
    m = np.maximum(nb, 1)
    qa, qb = np.where(m < 3, 0, (m - 1) // 2), np.where(m < 3, m - 1, m // 2)
    f = (val[ordre[qa, t], t] + val[ordre[qb, t], t]) / 2
    su = nb > 0
    for s in sources:
        if s.synth is None:
            continue
        cherche = trou & ~su
        if not cherche.any():
            break
        if apport(s, cherche):
            # la lumière se règle sur l'anneau, mais seuls les points encore inconnus sont écrits
            k, c, _ = lire(s, ~su)
            f[k], su[k] = c, True
    fond = np.zeros((h * w, 3), np.float32)
    fond[i] = f
    connu, manque = np.zeros(h * w, bool), np.zeros(h * w, np.uint8)
    connu[i], manque[i] = su, trou & ~su
    return fond.reshape(h, w, 3), connu.reshape(h, w), manque.reshape(h, w)


class Effaceur:
    """Efface les zones suivies, image par image. unions[k] : masque réduit de l'image k du passage, ou None."""

    def __init__(self, an, unions, marge, ia_seule, qualite, progres, verifier):
        self.an, self.unions, self.marge, self.ia_seule, self.qualite = an, unions, marge, ia_seule, qualite
        self.progres, self.verifier = progres, verifier
        v = self.v = an.v
        self.ex, self.ey = v.w / an.w, v.h / an.h
        self.anneau = max(7.0, 4 * self.ex)
        an.dist = [None if u is None else I.distance(u) for u in unions]
        an._pts = {}
        self.refs, self.synth = [], []
        if not ia_seule:
            camera(an, lambda p: progres("camera", p), verifier)
            self._references()

    def _zone(self, k):
        c = self.unions[k] is not None and I.cadre(self.unions[k])
        if not c:
            return None
        v, p = self.v, self.marge * self.ex + self.anneau + 4
        x0, y0 = max(0, int(c[0] * self.ex - p)), max(0, int(c[1] * self.ey - p))
        x1, y1 = min(v.w, math.ceil((c[0] + c[2]) * self.ex + p)), min(v.h, math.ceil((c[1] + c[3]) * self.ey + p))
        A = np.float32([[1 / self.ex, 0, (x0 + 0.5) / self.ex - 0.5], [0, 1 / self.ey, (y0 + 0.5) / self.ey - 0.5]])
        d = cv2.warpAffine(self.an.dist[k], A, (x1 - x0, y1 - y0), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REPLICATE)
        return np.s_[y0:y1, x0:x1], np.maximum(0, (d - self.marge) * self.ex)

    def _passage(self, k, j):
        """Fonction donnant l'homographie de l'image k vers l'image j, en pixels d'origine (None : identité)."""
        def calcul(grossier):
            an, v = self.an, self.v
            a, b = an.cumul[k], an.cumul[j]
            if k == j or a is None or b is None:
                return None
            H0 = np.linalg.inv(b) @ a
            H = None if grossier else direct(an, k, j, H0)
            E = np.float64([[self.ex, 0, (self.ex - 1) / 2], [0, self.ey, (self.ey - 1) / 2], [0, 0, 1]])
            G = E @ (H0 if H is None else H) @ np.linalg.inv(E)
            return None if not grossier and deplacement_max(G, v.w, v.h) < 0.3 else G
        return calcul

    def _sources(self, k):
        """Images proches d'abord, mais espacées d'un quart de seconde : un bout d'objet mal suivi ne domine pas la médiane."""
        plan, ecart = self.an.plan, max(2, round(self.v.ips * 0.25))
        pris, suite = [], []
        for r in sorted((r for r in self.refs if r[0] != k and plan[r[0]] == plan[k]), key=lambda r: abs(r[0] - k)):
            (pris if all(abs(p[0] - r[0]) >= ecart for p in pris) else suite).append(r)
        return [Source(px, val, self.ex, self.ey, self._passage(k, j)) for j, px, val in pris + suite] + \
               [Source(px, m, 1, 1, self._passage(k, j), True) for j, px, m in self.synth if plan[j] == plan[k]]

    def _references(self):
        """Garde en mémoire des images entières réparties dans le passage, puis invente une seule fois ce qu'aucune ne montre."""
        an, v = self.an, self.v
        nb = min(an.n, max(6, min(36, int(4.5e8 / (v.w * v.h * 3)))))
        ks = sorted({round(i * (an.n - 1) / max(1, nb - 1)) for i in range(nb)})
        for q, k in enumerate(ks):
            self.verifier()
            d = an.dist[k]
            self.refs.append((k, v.image(an.a + k), None if d is None else d > self.marge + 1.8))
            self.progres("fond", (q + 1) / len(ks) * 0.4)
        plans = {}
        for r in self.refs:
            plans.setdefault(an.plan[r[0]], []).append(r)
        fait = 0
        for l in plans.values():  # on part du milieu de chaque plan : ses pixels inventés servent ensuite à tout le plan
            for _, (k, px, _) in sorted(enumerate(l), key=lambda t: abs(t[0] - len(l) / 2)):
                self.verifier()
                if len(self.synth) < 10:
                    self.effacer(k, px.copy())
                fait += 1
                self.progres("fond", 0.4 + 0.6 * fait / len(self.refs))

    def effacer(self, k, px):
        """Efface sur place l'image k (px : image entière)."""
        z = self._zone(k)
        if z is None:
            return px
        f, dist = z
        trou = dist <= 0
        if self.ia_seule:
            m = np.zeros(px.shape[:2], np.uint8)
            m[f] = trou
            I.effacer_dans(px, m, self.qualite, verifier=self.verifier)
            return px
        zone = px[f].copy()
        fond, connu, manque = fond_depuis_sources(zone, f[1].start, f[0].start, dist, self._sources(k), self.anneau)
        I.coller(zone, dist, fond, connu, self.anneau)
        reste = int(np.count_nonzero(manque))
        if reste and reste < max(60, self.v.w * self.v.h * 0.0002, np.count_nonzero(trou) * (0.06 if len(self.synth) < 8 else 0.2)):
            e = I.tirer_pousser(zone.astype(np.float32), 1 - manque.astype(np.float32))
            zone[manque > 0] = np.clip(np.rint(e[manque > 0]), 0, 255)
            reste = 0
        px[f] = zone
        if reste:
            m = np.zeros(px.shape[:2], np.uint8)
            m[f] = (manque > 0) | ((I.distance(manque) <= 2) & trou)
            I.effacer_dans(px, m, self.qualite, verifier=self.verifier)
            if len(self.synth) < 14:  # avec un peu de son pourtour : sinon chaque image réclamerait un calcul pour un liseré
                self.synth.append((k, px.copy(), I.dilater(m, math.ceil(5 * self.ex)) > 0))
        return px


# ---------- Écriture ----------

COPIABLES = {"aac", "mp3", "ac3", "eac3", "alac"}


class Ecrivain:
    """Enregistre un MP4 (H.264) et y recopie le son d'origine."""

    def __init__(self, sortie, v, debut, fin, son):
        self.v, self.debut, self.p0 = v, debut, v.pts[debut]
        self.t0, self.t1 = v.ts[debut], v.ts[fin + 1] if fin + 1 < len(v) else v.fin + 1
        self.c = av.open(str(sortie), "w", format="mp4", options={"movflags": "+faststart"})
        self.W, self.H = v.w & ~1, v.h & ~1
        cadence = Fraction(v.ips).limit_denominator(1001) or Fraction(25)
        p = self.p = self.c.add_stream("libx264", rate=min(cadence, Fraction(240)))
        p.width, p.height, p.pix_fmt, p.time_base = self.W, self.H, "yuv420p", v.base
        p.codec_context.time_base = v.base
        p.codec_context.gop_size = max(12, round(v.ips * 2))
        p.options = {"crf": "17", "preset": "veryfast"}
        prim, trc, mat, _ = v.couleurs
        self.mat = mat
        cc = p.codec_context
        cc.color_primaries, cc.color_trc, cc.colorspace, cc.color_range = prim, trc, mat, 1
        self.sc, self.sp, self.copie, self.son_perdu = None, None, False, False
        if son and v.son is not None:
            self.sc = av.open(v.chemin)
            e = self.sc.streams[v.son]
            nom = e.codec_context.name if e.codec_context else ""
            try:
                if nom in COPIABLES:
                    self.sp, self.copie = self.c.add_stream_from_template(e), True
                elif nom:
                    self.sp = self.c.add_stream("aac", rate=e.codec_context.sample_rate or 48000)
                    self.sp.bit_rate = 192000
                else:
                    self.son_perdu = True
            except (av.FFmpegError, ValueError):
                self.son_perdu = True
            if self.son_perdu:
                self.sc.close()
                self.sc = None
        self.audio = self._son() if self.sp else iter(())
        self.attente = None

    def _son(self):
        """Paquets de son du passage, décalés pour commencer avec l'image."""
        e = self.sc.streams[self.v.son]
        if self.t0 > 0:
            self.sc.seek(int(max(0, self.t0 - 0.5) / e.time_base), stream=e)
        if self.copie:
            d = round(self.t0 / e.time_base)
            for q in self.sc.demux(e):
                if q.pts is None or q.dts is None or q.pts < d - (q.duration or 0) / 2:
                    continue
                if q.pts * e.time_base >= self.t1:
                    break
                q.pts, q.dts = max(0, q.pts - d), max(0, q.dts - d)
                t = float(q.pts * e.time_base)
                q.stream = self.sp
                yield t, q
            return
        cc, n = self.sp.codec_context, 0
        r = av.AudioResampler(format=cc.format or "fltp", layout=cc.layout or "stereo", rate=cc.sample_rate)
        for f in self.sc.decode(e):
            if f.time is None or f.time < self.t0 - 0.02:
                continue
            if f.time >= self.t1:
                break
            for g in r.resample(f):
                g.pts, g.time_base = n, Fraction(1, cc.sample_rate)
                n += g.samples
                for q in self.sp.encode(g):
                    yield n / cc.sample_rate, q
        for q in self.sp.encode(None):
            yield n / cc.sample_rate, q

    def _avancer_son(self, t):
        while True:
            if self.attente is None:
                self.attente = next(self.audio, None)
            if self.attente is None or self.attente[0] > t:
                return
            self.c.mux(self.attente[1])
            self.attente = None

    def ajouter(self, i, px):
        f = av.VideoFrame.from_ndarray(np.ascontiguousarray(px[:self.H, :self.W]), format="rgb24")
        f = f.reformat(format="yuv420p", dst_colorspace=self.mat, dst_color_range=1, interpolation="BICUBIC")
        f.pts, f.time_base = self.v.pts[i] - self.p0, self.v.base
        for q in self.p.encode(f):
            self.c.mux(q)
        self._avancer_son(self.v.ts[i] - self.t0 + 0.2)

    def finir(self):
        for q in self.p.encode(None):
            self.c.mux(q)
        self._avancer_son(math.inf)
        self.fermer()

    def fermer(self):
        for c in (self.c, self.sc):
            if c is not None:
                c.close()
        self.c = self.sc = None


def rendre(v, a, b, ouvrir, unions_de, sortie, marge, ia_seule, qualite, extrait, son, progres, verifier, apercu=lambda i, px: None, logos=(),
           textes=()):
    """Efface les zones du passage a..b et enregistre la vidéo dans `sortie`. Renvoie {son_perdu}.
    ouvrir(a, b, progres, exact) donne le morceau qui commence en a ; unions_de(morceau) ses masques (None : rien à effacer) ;
    marge en millièmes de la largeur. logos : incrustations permanentes (logo.Logo), retirées sans analyse du mouvement ;
    textes : textes et étiquettes incrustés un moment (rebouchage.Incrustation). unions_de vaut None s'il n'y a rien d'autre à effacer."""
    debut, fin = (a, b) if extrait else (0, len(v) - 1)
    N, long = fin - debut + 1, unions_de is not None and b - a + 1 > MAX_IMAGES
    total, analyse = N + (b - a + 1), 0  # un passage long avance sur une seule barre : analyse et écriture confondues
    provisoire = f"{sortie}.partiel"
    out, lecteur, an, e = None, Lecteur(v.chemin), None, None
    try:
        out = Ecrivain(provisoire, v, debut, fin, son)
        for i, px in lecteur.images(debut, fin):
            verifier()
            if a <= i <= b:
                if unions_de is not None and (an is None or i > an.b):
                    an = e = None  # libère le morceau précédent avant de lire le suivant
                    ecrit, reste = i - debut, min(MAX_IMAGES, b - i + 1)

                    def avance(etape, p, poids=dict(lecture=(0, 0.4), camera=(0.4, 0.2), fond=(0.6, 0.4))):
                        if long:
                            d, l = poids[etape]
                            progres("rendu", (ecrit + analyse + (d + l * p) * reste) / total)
                        else:
                            progres(etape, p)
                    an = ouvrir(i, b, lambda p: avance("lecture", p), False)
                    unions = unions_de(an)
                    if any(u is not None and u.any() for u in unions):
                        e = Effaceur(an, unions, marge * an.w / 1000, ia_seule, qualite, avance, verifier)
                    analyse += an.n
                efface = e is not None and e.unions[i - an.a] is not None
                if efface or logos or textes:
                    px = px.copy()
                if efface:
                    px = e.effacer(i - an.a, px)
                for l in logos:
                    l.retirer(px)
                for t in textes:
                    efface |= t.retirer(i, px)
                if efface and (i - a) % 12 == 0 or logos and not efface and (i - a) % 48 == 0:
                    apercu(i, px)
            out.ajouter(i, px)
            progres("rendu", (i - debut + 1 + analyse) / total) if long else progres("ecriture", (i - debut + 1) / N)
        out.finir()
        os.replace(provisoire, sortie)
        return {"son_perdu": out.son_perdu}
    finally:
        lecteur.fermer()
        if out is not None and out.c is not None:
            try:
                out.fermer()
            except av.FFmpegError:
                pass
        if os.path.exists(provisoire):
            os.remove(provisoire)
