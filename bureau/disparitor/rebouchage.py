"""Rebouchage d'une incrustation (titre, étiquette, bandeau) au fil de la vidéo.

Une incrustation reste à la même place de l'écran : ce qu'elle cache ne se voit dans aucune autre image. Le décor est donc
inventé par l'IA, image par image. Pour ne pas refaire ce calcul tant que rien ne bouge derrière elle, le rebouchage de
chaque mot (ou de chaque étiquette) est gardé et repris tel quel tant que son pourtour n'a pas changé ; dès qu'il change,
le mot est recalculé en entier. Reprendre un morceau de mot et recalculer le reste mêlait deux décors inventés à des
instants différents : après un éclair ou un fondu, une tache sombre s'installait et grossissait d'image en image.
Le rebouchage ne scintille donc pas sur un décor immobile, et suit le décor quand il vit."""
import cv2
import numpy as np

from . import image as I

ECART = 6.0       # écart moyen (0 à 255) du pourtour en deçà duquel le décor est tenu pour inchangé
VIF = 30          # un pixel du pourtour qui change de plus que cela signale un objet qui passe
PART_VIVE = 0.04


def zone_utile(masque, w, h):
    """La partie de l'image à surveiller : l'incrustation et son pourtour."""
    x, y, cw, ch = I.cadre(masque)
    m = 48
    return max(0, x - m), max(0, y - m), min(w, x + cw + m), min(h, y + ch + m)


class Reboucheur:
    """Rebouche, image après image, un trou qui reste en place. Les images doivent être données dans l'ordre.
    zone : (x0, y0, x1, y1), partie de l'image qui contient le trou et son pourtour."""

    def __init__(self, zone, qualite="soigne", verifier=lambda: None):
        self.x0, self.y0, self.x1, self.y1 = zone
        self.qualite, self.verifier = qualite, verifier
        self.inventes = self.repris = self.appels = 0
        self.trou = self.mots = None
        self.couper()

    def couper(self):
        """Changement de plan : rien de ce qui précède ne peut servir."""
        self.garde = {}  # mot → (son pourtour au moment du calcul, son rebouchage)

    def _decouper(self, H):
        """Les mots du trou : (fenêtre, mot avec le liseré que l'IA retouche, pourtour du mot), dans les coordonnées de la zone."""
        n, l, st, _ = cv2.connectedComponentsWithStats(cv2.dilate(H.astype(np.uint8), np.ones((25, 25), np.uint8)), connectivity=8)
        mots = []
        for q in range(1, n):
            x, y, w, h, _ = st[q]
            f = np.s_[max(0, y - 16):y + h + 16, max(0, x - 16):x + w + 16]
            mot = H[f] & (l[f] == q)
            tour = (cv2.dilate(mot.astype(np.uint8), np.ones((33, 33), np.uint8)) > 0) & ~H[f]
            if mot.any() and tour.any():
                mots.append((f, cv2.dilate(mot.astype(np.uint8), np.ones((7, 7), np.uint8)) > 0, tour))
        return mots

    def traiter(self, px, trou, coupe=False):
        """Rebouche sur place l'image px. trou : masque de l'image entière (ou None s'il n'y a rien à effacer ici)."""
        if coupe:
            self.couper()
        z = px[self.y0:self.y1, self.x0:self.x1]
        H = None if trou is None else trou[self.y0:self.y1, self.x0:self.x1] > 0
        if H is None or not H.any():
            self.couper()
            return px
        if self.trou is None or self.trou.shape != H.shape or (self.trou != H).any():
            self.trou, self.mots = H.copy(), self._decouper(H)
            self.couper()
        refaire = np.zeros(H.shape, bool)
        a_garder = []
        for q, (f, mot, tour) in enumerate(self.mots):
            g = self.garde.get(q)
            if g is not None:
                ecart = z[f][tour].astype(np.int16) - g[0]
                d = np.abs(ecart).max(1)
                if d.mean() < ECART and (d > VIF).mean() < PART_VIVE:
                    # la lumière peut avoir glissé un peu : le rebouchage gardé suit celle du pourtour
                    z[f][mot] = np.clip(np.rint(g[1] + ecart.mean(0)), 0, 255)
                    self.repris += int(mot.sum())
                    continue
            refaire[f] |= mot & H[f]
            a_garder.append((q, f, mot, z[f][tour].astype(np.int16)))
        if a_garder:
            self.verifier()
            self.inventes += int(refaire.sum())
            self.appels += 1
            m = np.zeros(px.shape[:2], np.uint8)  # l'IA voit l'image entière : un aplat réclame beaucoup de décor autour de lui
            m[self.y0:self.y1, self.x0:self.x1] = refaire
            I.effacer_dans(px, m, self.qualite, verifier=self.verifier, vite=True)
            for q, f, mot, tour in a_garder:
                self.garde[q] = tour, z[f][mot].astype(np.float32)
        return px


class Incrustation:
    """Un texte incrusté de l'image a à l'image b, de tracé `encre` (masque de l'image entière), à retirer au fil du rendu.
    vifs : de quoi suivre les lettres d'un titre qui bouge ou s'écrit peu à peu (voir incruste.traits_du_moment)."""

    def __init__(self, v, encre, a, b, verifier=lambda: None, vifs=()):
        self.encre, self.a, self.b, self.vifs = encre, a, b, vifs
        tout = encre
        for vif in vifs:  # le texte bouge : on surveille partout où il passe
            from .incruste import masque_lignes
            tout = tout | masque_lignes([c for _, l in vif["vues"] for c in l], v.w, v.h, 0.4 * vif["ht"])
        self.bord = max(5, v.w / 190)
        self.r = Reboucheur(zone_utile(tout, v.w, v.h), verifier=verifier)
        self.vu = None
        self.v, self.tout, self.verifier = v, tout, verifier
        self.parts = self.decor = None  # morceaux de plan (reconstruction.morceaux) et décor du morceau en cours

    def _decor(self, i):
        """Le décor du plan de l'image i, suivi au fil de la caméra (voir reconstruction.py), ou None s'il ne se laisse pas suivre."""
        if self.vifs:  # un titre animé change de forme : aucune image ne dit sûrement ce qu'il cache
            return None
        from . import reconstruction as R
        from .video import Lecteur
        if self.parts is not None and self.decor is not None and self.decor.debut <= i <= self.decor.fin:
            return self.decor if self.decor.ok else None
        lecteur = Lecteur(self.v.chemin, self.v)  # un lecteur à soi : celui du rendu est peut-être en train de lire
        try:
            return self._preparer(R, lecteur, i)
        finally:
            lecteur.fermer()

    def _preparer(self, R, lecteur, i):
        if self.parts is None:
            lu0, lu1 = max(0, self.a - 6), min(len(self.v) - 1, self.b + 6)
            c = R.coupes(lecteur, lu0, lu1, self.verifier)
            self.parts = []
            for d, f in R.morceaux(self.a, self.b, c):
                p0 = max([lu0] + [x for x in c if x <= d])
                p1 = min([lu1] + [x - 1 for x in c if x > f])
                self.parts.append((d, f, (p0, p1)))
        if self.decor is None or not self.decor.debut <= i <= self.decor.fin:
            self.decor = None  # libère le précédent
            part = next((x for x in self.parts if x[0] <= i <= x[1]), None)
            if part is None or part[1] - part[0] < 5:
                return None
            try:
                self.decor = R.Decor(lecteur, self.tout, self.a, self.b, part[0], part[1], part[2], self.verifier)
            except I.Annulation:
                raise
            except Exception:  # la reconstruction est un mieux : en cas de surprise, le rebouchage image par image prend le relais
                self.parts = [x for x in self.parts if x is not part]
                return None
        return self.decor if self.decor.ok else None

    def retirer(self, i, px):
        """Rebouche sur place l'image i si l'incrustation y figure. Renvoie vrai si l'image a été modifiée."""
        if not self.a <= i <= self.b:
            self.vu = None
            return False
        from .video import changement_de_plan
        g = cv2.cvtColor(cv2.resize(px, (160, 90), interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2GRAY)
        coupe = self.vu is None or self.vu[0] != i - 1 or changement_de_plan(self.vu[1], g)
        self.vu = i, g
        trou = self.encre
        for vif in self.vifs:
            from .incruste import traits_du_moment
            t = traits_du_moment(vif, i, px)
            if t is not None and (t & (trou == 0)).any():
                trou = trou | I.dilater(t.astype(np.uint8), max(self.bord, 0.12 * vif["ht"]))
        d = self._decor(i)
        if d is not None and d.poser(i, px, trou):
            self.r.couper()
        else:
            self.r.traiter(px, trou, coupe)
        return True
