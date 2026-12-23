"""Logos de chaîne et autres incrustations fixes.

Un objet de la scène cache un décor qui ne change pas : on le retrouve dans les autres images. Un logo, lui, reste au même
endroit de l'écran pendant que tout change derrière lui. On le reconnaît à cela, et on le retire autrement : à travers un logo
à demi transparent l'image se voit encore, il suffit de lui rendre sa lumière et son contraste. Ce qui est opaque est rebouché
d'après ses voisins immédiats, trait par trait."""
import math

import cv2
import numpy as np

from . import image as I

VOILE_MAX = 0.8   # au-delà de cette opacité, on ne voit plus assez à travers


def _niveaux(pile):
    """Valeur médiane et dispersion de chaque pixel au fil des images (pile : n, h, w, 3)."""
    t, n = np.sort(pile, axis=0), len(pile) - 1
    return t[n // 2].astype(np.float32), (t[round(0.84 * n)].astype(np.float32) - t[round(0.16 * n)]) / 2


def _aretes(pile):
    """Arêtes présentes dans presque toutes les images : la médiane, au fil du temps, des différences entre pixels voisins.
    Celles du décor s'annulent, celles d'une incrustation restent."""
    n, h, w, _ = pile.shape
    g = np.zeros((h, w), np.float32)
    for c in range(3):
        x = pile[..., c].astype(np.int16)
        gx, gy = np.zeros((h, w), np.float32), np.zeros((h, w), np.float32)
        gx[:, 1:-1] = np.median(x[:, :, 2:] - x[:, :, :-2], axis=0)
        gy[1:-1] = np.median(x[:, 2:] - x[:, :-2], axis=0)
        g = np.maximum(g, np.hypot(gx, gy) / 2)
    return g


def reperer(v, verifier=lambda: None, nb=72, cote=480):
    """Cherche ce qui reste incrusté au même endroit dans toute la vidéo. Renvoie des masques (h, w réduits) ; liste vide si
    la vidéo est trop courte ou trop immobile pour le dire."""
    pile = []
    for _, img in v.reparties(nb, cote):
        verifier()
        pile.append(img)
    if len(pile) < 16:
        return []
    pile = np.stack(pile)
    if np.median(_niveaux(pile[:, ::4, ::4])[1]) < 10:  # plan fixe : tout paraît incrusté
        return []
    verifier()
    g = _aretes(pile)
    h, w = g.shape
    net = (g > max(4.0, 8 * float(np.mean(g)))).astype(np.uint8)
    for axe in (0, 1):  # le bord d'une bande noire traverse l'image : ce n'est pas une incrustation, et un logo voisin s'y collerait
        long = np.flatnonzero(net.mean(axis=1 - axe) > 0.35)
        for d in (-1, 0, 1):
            net[np.clip(long + d, 0, net.shape[axe] - 1)] = 0
        net = net.T
    r = max(3, round(max(w, h) * 0.022))
    bloc = cv2.morphologyEx(net, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1)))
    n, l, s, _ = cv2.connectedComponentsWithStats(bloc, connectivity=8)
    blocs = []
    for k in range(1, n):
        x, y, bw, bh, aire = s[k]
        if aire < 40 or bw > 0.45 * w or bh > 0.45 * h or net[l == k].sum() < 20:
            continue  # miette, ou bord d'une bande noire
        m = I.nettoyer((l == k).astype(np.uint8))
        blocs.append(I.dilater(cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8)), 3))
    if sum(int(b.sum()) for b in blocs) > 0.12 * w * h:
        return []
    return blocs


def _combler(px, trou):
    """Valeurs de px (h, w, 3, flottant) prolongées en douceur dans le trou."""
    return I.tirer_pousser(px, 1 - trou.astype(np.float32))


class Logo:
    """Retire d'une image une incrustation fixe, désignée par un masque. Elle est étudiée d'abord sur toute la vidéo (logo de
    chaîne), puis, si rien n'y est permanent, sur le passage a..b seul (titre affiché un moment). mode reste None quand la
    zone n'a rien d'une incrustation : c'est alors un objet comme un autre, à effacer en retrouvant le décor."""

    def __init__(self, v, masque, a, b, progres=lambda p: None, verifier=lambda: None, nb=200):
        m = I.dilater(I.redim_masque(masque, v.w, v.h), max(3, round(v.w * 0.004)))
        x, y, w, h = I.cadre(m)
        bord = max(24, round(0.4 * max(w, h)))
        self.zone = z = np.s_[max(0, y - bord):min(v.h, y + h + bord), max(0, x - bord):min(v.w, x + w + bord)]
        self.dedans = dedans = m[z] > 0
        nb = int(max(40, min(nb, 6e7 / (dedans.size * 3))))  # la mémoire reste mesurée, même pour un grand logo
        self.mode = None
        for q, (mode, a0, b0) in enumerate((("film", 0, len(v) - 1), ("passage", a, b))):
            pile = []
            for k, (_, img) in enumerate(v.reparties(nb, None, a0, b0)):
                verifier()
                pile.append(img[z].copy())
                progres((q + min(1, (k + 1) / nb)) / 2)
            if len(pile) >= 12 and self._etudier(np.stack(pile), verifier, mode == "passage"):
                self.mode = mode
                break
        progres(1)

    def _etudier(self, pile, verifier, passage):
        dedans = self.dedans
        g = _aretes(pile)
        aretes = I.dilater((g > max(4.0, 8 * float(np.mean(g[~dedans])))).astype(np.uint8), 2.5)
        if passage:
            # titre affiché un moment : on n'en connaît pas assez pour voir à travers, seuls ses traits, nets et permanents,
            # sont rebouchés d'après leurs voisins
            m = dedans & (cv2.morphologyEx(aretes, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8)) > 0)
            if not 12 <= m.sum() < 0.6 * dedans.sum():
                return False
            self.voile, self.opaque = np.zeros(dedans.shape, bool), m
            return True
        med, ect = _niveaux(pile)
        if np.median(ect[~dedans]) < 8:
            return False  # le décor ne change pas assez pour distinguer l'incrustation
        aretes = aretes > 0
        # premier tri, d'après la moyenne et le contraste de chaque pixel comparés à ceux du pourtour
        hors = ~dedans
        for _ in range(2):
            mu, sg = _combler(med, ~hors), _combler(ect, ~hors)
            r = ect.sum(2) / np.maximum(sg.sum(2), 1)
            d = np.abs(med - mu).max(2)
            bruit = cv2.absdiff(med, cv2.blur(med, (9, 9))).max(2)[~dedans]
            seuil = max(5.0, 3 * float(np.percentile(bruit, 75)))
            logo = dedans & (aretes | (r < 0.82) | (d > seuil))
            hors = ~(I.dilater(logo.astype(np.uint8), 2) > 0)
        if logo.sum() < 12:
            return False
        # puis, pixel par pixel : vu = p × décor + q, le décor étant estimé dans chaque image d'après les voisins épargnés
        trou = ~hors
        n = len(pile)
        fonds = np.empty(pile.shape, np.uint8)
        for k in range(n):
            if k % 16 == 0:
                verifier()
            fonds[k] = np.clip(np.rint(_combler(pile[k].astype(np.float32), trou)), 0, 255)

        def droite(bon=None):
            """Pente et ordonnée de chaque pixel, sur les images retenues (bon : n, h, w)."""
            t = [np.zeros(trou.shape + (3,), np.float64) for _ in range(4)]
            nn = np.zeros(trou.shape + (1,), np.float64)
            for k in range(0, n, 16):
                x, y = fonds[k:k + 16].astype(np.float32), pile[k:k + 16].astype(np.float32)
                w = np.ones((len(x),) + trou.shape + (1,), np.float32) if bon is None else bon[k:k + 16, ..., None].astype(np.float32)
                nn += w.sum(0)
                for d, z in zip(t, (x, y, x * x, x * y)):
                    d += (z * w).sum(0)
            nn = np.maximum(nn, 1)
            sx, sy, sxx, sxy = t
            vx = (sxx - sx * sx / nn).sum(2)
            p = np.clip((sxy - sx * sy / nn).sum(2) / np.maximum(vx, 1e-3), 0, 1.5).astype(np.float32)
            mx = (sx / nn).astype(np.float32)
            return p, (sy / nn - p[..., None] * mx).astype(np.float32), mx, vx / nn[..., 0]
        p, q, mx, vx = droite()
        for _ in range(2):  # les images où l'incrustation manque, ou qui sont saturées, sont écartées
            verifier()
            res = np.empty((n,) + trou.shape, np.float32)
            for k in range(0, n, 16):
                res[k:k + 16] = np.abs(pile[k:k + 16].astype(np.float32) - p[None, ..., None] * fonds[k:k + 16] - q[None]).sum(3)
            p, q, mx, vx = droite(res <= 3 * np.maximum(np.median(res, axis=0), 2)[None])
            del res
        sur = vx > 3 * 36  # assez de variété pour se fier à la pente
        voile = trou & sur & ((p < 0.93) | (np.abs(q + (p[..., None] - 1) * mx).max(2) > 4))
        self.opaque = (trou & ~sur & dedans) | (voile & (p < 1 - VOILE_MAX))
        self.voile = voile & ~self.opaque
        if (self.voile | self.opaque).sum() < max(12, 0.02 * dedans.sum()):
            return False
        self.p = np.where(self.voile, np.clip(p, 1 - VOILE_MAX, 1.2), 1).astype(np.float32)[..., None]
        self.q = np.where(self.voile[..., None], q, 0).astype(np.float32)
        if self.voile.any() and not self._voile_fiable(pile):
            self.opaque, self.voile = self.opaque | self.voile, np.zeros(dedans.shape, bool)
        return True

    def _voile_fiable(self, pile):
        """Contrôle sur les images étudiées : une fois le voile levé, le logo doit avoir le même grain que son pourtour. Un logo
        trop opaque, ou trop fin pour la compression de la vidéo, donnerait une bouillie : mieux vaut alors le reboucher."""
        tout = I.dilater((self.voile | self.opaque).astype(np.uint8), 2)
        pres = (I.dilater(tout, 8) > 0) & (tout == 0)
        if not pres.any():
            return True
        grains = []
        for k in range(0, len(pile), max(1, len(pile) // 24)):
            y = pile[k].astype(np.float32)
            r = np.where(self.voile[..., None], np.clip((y - self.q) / self.p, 0, 255), y)
            g = np.abs(r - cv2.GaussianBlur(r, (0, 0), 1.5)).mean(2)
            grains.append((g[self.voile].mean(), g[pres].mean()))
        dans, autour = np.median(grains, axis=0)
        return dans < 3 or dans < 3.5 * max(autour, 0.7)

    def _cadres(self):
        """Les deux parties à traiter, chacune réduite à son cadre : le voile à lever, puis ce qui est à reboucher."""
        def cadre(m, marge):
            c = I.cadre(m.astype(np.uint8))
            if c is None:
                return None
            x, y, w, h = c
            return np.s_[max(0, y - marge):y + h + marge, max(0, x - marge):x + w + marge]
        tout = I.dilater((self.voile | self.opaque).astype(np.uint8), 2)
        f = cadre(self.voile, 10)
        if f:
            libre = (tout[f] == 0).astype(np.float32)
            n = 2 * math.ceil(float(I.distance(tout[f], True).max())) + 5  # assez large pour que chaque pixel ait des voisins épargnés
            self._voile = f, self.voile[f], self.p[f], self.q[f], (libre[..., None], np.maximum(cv2.blur(libre, (n, n)), 1e-6)[..., None], (n, n))
        else:
            self._voile = None
        trou = I.dilater(self.opaque.astype(np.uint8), 1.5)
        if self.voile.any():  # le liseré presque opaque qui borde une partie pleine est rebouché avec elle
            trou |= (self.voile & (self.p[..., 0] < 0.5) & (I.dilater(self.opaque.astype(np.uint8), 3.5) > 0)).astype(np.uint8)
        f = cadre(trou, 12)
        self._trou = f and (f, trou[f] > 0)
        self._etat = None

    def _lever(self, y, m, p, q, voisins):
        """Lève le voile de la zone y (flottant). D'ordinaire décor = (vu - q) / p. Mais le logo peut manquer ou s'estomper
        (publicité, générique, fondu, bandeau du lecteur) : sa présence k, de 0 à 1, est mesurée dans chaque image en
        comparant ses pixels à leurs voisins, et lissée d'une image à la suivante, pour ne pas graver un logo en négatif."""
        libre, poids, noyau = voisins
        x = (cv2.blur(y * libre, noyau) / poids)[m]  # le décor, d'après la moyenne des voisins épargnés
        f = q[m] - (1 - p[m]) * x  # ce que le logo ajoute à l'image quand il est là
        den = float((f * f).sum())
        sur = den / (100.0 * f.size)  # contraste du logo sur ce décor, rapporté au bruit
        k = float(np.clip(((y[m] - x) * f).sum() / max(den, 1e-3), 0, 1.2))
        K = self._etat
        if K is None:
            K = k if sur > 1 else 1.0
        elif abs(k - K) > 0.5 and sur > 1:
            K = k  # apparition ou disparition franche
        else:
            K += min(0.5, sur / (sur + 2)) * (k - K)
        self._etat = K
        if K > 0.8:
            return (y - q) / p
        if K < 0.08:
            return y
        return (y - K * q) / (1 - K * (1 - p))

    def retirer(self, px):
        """Retire l'incrustation de l'image px (sur place)."""
        if not hasattr(self, "_trou"):
            self._cadres()
        z = px[self.zone]
        if self._voile:
            f, m, p, q, voisins = self._voile
            y = z[f].astype(np.float32)
            z[f] = np.where(m[..., None], np.clip(np.rint(self._lever(y, m, p, q, voisins)), 0, 255).astype(np.uint8), z[f])
        if self._trou:
            f, m = self._trou
            z[f] = np.where(m[..., None], np.clip(np.rint(_combler(z[f].astype(np.float32), m)), 0, 255).astype(np.uint8), z[f])
        return px


def etudier(v, masque, a, b, progres=lambda p: None, verifier=lambda: None):
    """Un Logo par incrustation du masque (un logo en haut, un pictogramme en bas : chacun est étudié dans sa propre zone).
    Renvoie None si l'une d'elles n'a rien d'une incrustation : l'objet entier est alors effacé comme un objet de la scène."""
    r = max(3, round(max(masque.shape) * 0.022))
    n, l = cv2.connectedComponents(cv2.dilate(masque, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))), connectivity=8)
    logos = []
    for k in range(1, n):
        g = Logo(v, masque & (l == k).astype(np.uint8), a, b, lambda p, k=k: progres((k - 1 + p) / (n - 1)), verifier)
        if g.mode is None:
            return None
        logos.append(g)
    return logos
