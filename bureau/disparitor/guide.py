"""Ce qui guide : le fil des étapes, les fiches animées des outils, la visite guidée et le guide intégré."""
import math
import sys

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QLinearGradient, QPainter, QPainterPath, QPainterPathStroker, QPen, QPolygonF
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QTextBrowser, QVBoxLayout,
                               QWidget)

from . import __version__
from . import style as St
from .vues import hachures

VERT = "#0d8a72"
MAC = sys.platform == "darwin"
CMD = "⌘" if MAC else "Ctrl+"

# ---------- Textes ----------

ETAPES = ["Désigner", "Effacer", "Vérifier", "Enregistrer"]

# outil -> (ce qu'il fait, astuce)
FICHES = {
    "clic": ("Cliquez sur l'objet : son contour est trouvé tout seul.",
             "Trop ou pas assez ? Choisissez Détail, Partie ou Objet entier. Un second clic sur la zone la retire."),
    "pinceau": ("Peignez ce qu'il faut effacer. Inutile d'être précis : débordez un peu.",
                "Les touches [ et ] changent la taille du pinceau."),
    "gomme": ("Retire de la zone hachurée ce qui a été pris en trop.",
              "Elle ne touche pas à l'image : elle corrige seulement la sélection."),
    "rect": ("Tracez un rectangle : tout ce qu'il contient sera effacé.",
             "Dans une vidéo, un titre ou une étiquette encadrés sont reconnus tout seuls, avec leur durée."),
    "lasso": ("Entourez l'objet à main levée, quand sa forme se prête mal au cadre.",
              "Inutile de fermer le tracé : il se referme tout seul."),
    "main": ("Faites glisser l'image pour voir ailleurs quand elle est agrandie.",
             "La molette agrandit. Le bouton du milieu de la souris déplace aussi l'image, quel que soit l'outil."),
}

# étape du calcul -> ce que fait l'application à ce moment
POURQUOI = {
    "lecture": "Les images du passage sont lues une à une.",
    "suivi": "L'objet est suivi d'image en image, pour savoir où il se trouve à chaque instant.",
    "retour": "L'objet est suivi aussi en remontant vers le début du passage.",
    "camera": "Le mouvement de la caméra est mesuré : il permet de retrouver, dans les autres images, le décor caché par l'objet.",
    "fond": "Le décor caché est recomposé derrière l'objet.",
    "effacement": "Le décor caché est recomposé derrière l'objet.",
    "rendu": "Le décor est recomposé, puis la nouvelle vidéo est écrite. L'original n'est pas touché.",
    "ecriture": "La nouvelle vidéo est écrite dans un fichier à part. L'original n'est pas touché.",
    "logo": "Le logo est étudié sur tout le film, pour être retiré sans abîmer l'image.",
}


def _plume(c, l):
    """Trait à bouts ronds, d'une couleur ou d'un motif."""
    return QPen(QColor(c) if isinstance(c, str) else c, l, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)


def k(*touches):
    """Touches du clavier, mises en valeur dans le guide."""
    return " ".join(f'<span class="k">&nbsp;{t}&nbsp;</span>' for t in touches)


def encadre(t):
    return f'<table width="100%" cellpadding="12" cellspacing="0" bgcolor="{St.PALE}"><tr><td>{t}</td></tr></table>'


def chapitres():
    outils = "".join(f"<h2>{nom} {k(t)}</h2><p>{FICHES[c][0]} {FICHES[c][1]}</p>" for c, nom, t in
                     (("clic", "Clic", "S"), ("pinceau", "Pinceau", "B"), ("gomme", "Gomme", "E"), ("rect", "Cadre", "R"), ("lasso", "Lasso", "L"),
                      ("main", "Déplacer", "H")))
    lignes = [
        ("Les outils", [(k("S"), "Clic"), (k("B"), "Pinceau"), (k("E"), "Gomme"), (k("R"), "Cadre"), (k("L"), "Lasso"), (k("H"), "Déplacer la vue"),
                        (k("[", "]"), "Pinceau plus petit, plus grand")]),
        ("L'image", [(k("+", "-"), "Agrandir, réduire (ou la molette)"), (k("0"), "Voir l'image entière"),
                     (k("Espace"), "Photo : la maintenir pour déplacer l'image")]),
        ("La vidéo", [(k("Espace"), "Lire, mettre en pause"), (k("←", "→"), "Image précédente, image suivante"),
                      (k("Maj+←", "Maj+→"), "Reculer, avancer de 10 images"), (k("I", "O"), "Le passage commence ici, finit ici"),
                      (k("Maj+I", "Maj+O"), "Aller au début, à la fin du passage")]),
        ("Le travail", [(k("Entrée"), "Effacer"), (k("Échap"), "Arrêter le calcul"), (k(CMD + "Z"), "Annuler"), (k(CMD + "Maj+Z"), "Rétablir"),
                        (k(CMD + "S"), "Enregistrer"), (k(CMD + "O"), "Ouvrir un fichier"), (k(CMD + "V"), "Coller une image copiée"),
                        (k("F1", "?"), "Ouvrir ce guide")]),
    ]
    raccourcis = "".join(f'<h2>{t}</h2><table cellpadding="5" cellspacing="0">'
                         + "".join(f'<tr><td width="170">{a}</td><td>{b}</td></tr>' for a, b in l) + "</table>" for t, l in lignes)
    return [
        ("Premiers pas", """
<h1>Premiers pas</h1>
<p class="intro">Disparitor efface ce qui gêne dans une photo ou une vidéo, puis referme le décor derrière. Tout se fait en quatre étapes,
rappelées en haut de la fenêtre.</p>
<h2>1. Désigner</h2>
<p>Montrez ce qu'il faut effacer. Le plus simple est l'outil <b>Clic</b> : cliquez sur l'objet, son contour est trouvé tout seul.
La zone choisie se couvre de <b>hachures</b> : c'est elle, et elle seule, qui disparaîtra.</p>
<h2>2. Effacer</h2>
<p>Cliquez sur le bouton rouge. Sur une photo, c'est l'affaire de quelques secondes. Sur une vidéo, seul le <b>passage</b> placé entre
les deux poignées rouges de la barre de temps est recalculé, et le temps restant s'affiche.</p>
<h2>3. Vérifier</h2>
<p>Cochez « Comparer avant et après » : une ligne blanche partage l'image, avec l'avant à gauche et l'après à droite. Faites-la glisser.
Sur une vidéo, lancez aussi la lecture.</p>
<h2>4. Enregistrer</h2>
<p>Disparitor écrit toujours un <b>nouveau fichier</b>. Votre photo ou votre vidéo d'origine n'est jamais modifiée.</p>
<br>""" + encadre("<b>Pour vous faire la main.</b> Sur l'écran d'accueil, « Essayer avec un exemple » ouvre une photo d'essai. "
                  "La visite guidée, en bas à gauche de ce guide, montre où tout se trouve en une minute.")),
        ("Les outils", f"""
<h1>Les outils</h1>
<p class="intro">Ils servent tous à la même chose : montrer ce qu'il faut effacer. Laissez la souris sur un outil pour voir sa démonstration animée.
La lettre est son raccourci au clavier.</p>
{outils}
<h2>Détail, Partie, Objet entier</h2>
<p>Après un clic, trois étendues sont proposées au-dessus de l'image. « Détail » prend le moins, « Objet entier » le plus.
Essayez-les : la zone hachurée change aussitôt.</p>
<br>""" + encadre("<b>Clic étiré ou outil Cadre ?</b> Si vous étirez un clic, Disparitor cherche l'objet <i>à l'intérieur</i> du cadre tracé. "
                  "Avec l'outil Cadre, c'est tout le rectangle qui est pris.")),
        ("Recettes", """
<h1>Recettes</h1>
<p class="intro">Les cas les plus courants, pas à pas.</p>
<h2>Le logo d'une chaîne</h2>
<ol><li>Ouvrez la vidéo. Disparitor cherche tout seul un logo présent d'un bout à l'autre.</li>
<li>S'il en trouve un, un bandeau bleu le propose : cliquez sur « Le sélectionner ». Sinon, cliquez sur le logo, ou encadrez-le.</li>
<li>Cliquez sur « Effacer dans la vidéo ». Le logo est retiré de tout le film.</li></ol>
<h2>Un titre, un générique, une étiquette au nom d'un acteur</h2>
<ol><li>Arrêtez-vous sur une image où le texte est affiché.</li>
<li>Prenez l'outil <b>Cadre</b> et encadrez le texte, sans trop de marge.</li>
<li>Disparitor reconnaît un texte incrusté : il trouve son tracé exact, le moment où il apparaît et celui où il disparaît.
Le passage se règle tout seul.</li>
<li>Cliquez sur « Effacer dans la vidéo ».</li></ol>
<h2>Un passant, une voiture, un objet de la scène</h2>
<ol><li>Arrêtez-vous sur une image où il se voit en entier, puis cliquez dessus.</li>
<li>Laissez « Il bouge », même pour un poteau ou un panneau : dès que la caméra bouge, il se déplace dans l'image.</li>
<li>Placez les poignées rouges autour du moment où il est à l'écran (« Début ici », « Fin ici »).</li>
<li>Cliquez sur « Vérifier le suivi », puis lancez la lecture : la zone colorée doit rester sur l'objet.
Si elle décroche, arrêtez-vous à cet endroit, corrigez-la au pinceau, puis relancez la vérification.</li>
<li>Cliquez sur « Effacer dans la vidéo ».</li></ol>
<h2>Une date, un texte toujours au même endroit de l'écran</h2>
<ol><li>Désignez-le au clic, au cadre ou au pinceau.</li>
<li>Choisissez « Il reste fixe à l'écran » : il sera effacé à la même place sur tout le passage.</li></ol>
<h2>Plusieurs choses à la fois</h2>
<p>Cliquez sur « Ajouter un autre objet ». Chaque objet a sa couleur, son mouvement et ses propres hachures. Tout est effacé en un seul calcul.</p>
<h2>Un seul moment d'un long film</h2>
<p>Placez les poignées rouges autour du moment à corriger. Dans « Fichier final », « Passage seul » n'enregistre que cet extrait, ce qui est bien
plus rapide. « Vidéo entière » réécrit tout le film avec le passage corrigé.</p>
<h2>Une photo</h2>
<p>Cliquez sur ce qui gêne, puis sur « Effacer ». Recommencez autant de fois qu'il le faut : chaque effacement peut être annulé.</p>"""),
        ("Si le résultat déçoit", f"""
<h1>Si le résultat déçoit</h1>
<p class="intro">Rien n'est perdu : sur une vidéo, « Revenir à la sélection » reprend le travail là où il en était. Sur une photo,
{k(CMD + "Z")} annule le dernier effacement.</p>
<h2>Il reste un liseré, une ombre ou un halo</h2>
<p>Augmentez « Marge autour de l'objet », ou repassez un coup de pinceau plus large autour de l'objet, puis effacez de nouveau.</p>
<h2>La zone refermée est floue ou bave</h2>
<p>Choisissez la qualité « Soignée ». Si le décor bouge sans arrêt (eau, foule, écran allumé), cochez « Le décor change sans arrêt ».
Sur une vidéo, un passage plus court donne souvent un meilleur résultat.</p>
<h2>La zone colorée quitte l'objet pendant la vidéo</h2>
<p>Cliquez sur « Vérifier le suivi » et lancez la lecture. À l'endroit où la zone décroche, arrêtez-vous, corrigez-la au pinceau ou à la gomme,
puis relancez la vérification. Chaque image corrigée guide le suivi.</p>
<h2>Le clic ne prend pas le bon contour</h2>
<p>Essayez « Détail », « Partie » ou « Objet entier ». Sinon, étirez le clic pour encadrer l'objet, ou peignez-le au pinceau.</p>
<h2>La gomme ne fait rien</h2>
<p>Elle ne retouche que la zone hachurée. S'il n'y a pas encore de hachures sur l'image affichée, désignez d'abord l'objet.</p>
<h2>Le bouton « Effacer » est gris</h2>
<p>Rien n'est encore désigné. La consigne affichée au-dessus de l'image dit toujours ce qu'il reste à faire.</p>
<h2>Le calcul est très long</h2>
<p>Faites d'abord un essai sur un passage de quelques secondes, en qualité « Rapide ». Quand le réglage est bon, relancez sur le passage entier
en qualité « Soignée ». Vous pouvez laisser l'ordinateur travailler : la fenêtre vous prévient à la fin.</p>
<h2>Le calcul s'est interrompu</h2>
<p>La mémoire a sans doute manqué. Votre sélection est conservée : relancez sur un passage plus court.</p>
<h2>Je me suis trompé</h2>
<p>{k(CMD + "Z")} annule le dernier geste. « Vider la sélection » repart de zéro pour l'objet choisi. Et votre fichier d'origine reste intact,
quoi qu'il arrive.</p>"""),
        ("Raccourcis clavier", f"""
<h1>Raccourcis clavier</h1>
<p class="intro">Tout se fait à la souris. Le clavier fait seulement gagner du temps.</p>
{raccourcis}"""),
        ("Lexique", """
<h1>Lexique</h1>
<p class="intro">Les mots employés dans la fenêtre.</p>
<h2>Sélection, zone hachurée</h2>
<p>Ce que vous avez désigné. Elle est couverte de hachures de la couleur de l'objet. C'est elle qui sera effacée.</p>
<h2>Objet</h2>
<p>Une chose à effacer. Une vidéo peut en compter plusieurs, chacune avec sa couleur.</p>
<h2>Passage</h2>
<p>Le morceau de la vidéo qui sera recalculé. Il va de la poignée rouge de gauche à celle de droite, dans la barre de temps.</p>
<h2>Suivi</h2>
<p>Le travail qui consiste à retrouver l'objet sur chaque image du passage, à partir de l'image où vous l'avez désigné.</p>
<h2>Fixe à l'écran</h2>
<p>Se dit de ce qui est collé à l'écran et ne bouge jamais dans l'image : logo, date, titre. Un poteau filmé par une caméra qui bouge
n'est pas fixe à l'écran.</p>
<h2>Texte incrusté, incrustation</h2>
<p>Un texte ajouté par-dessus l'image pendant quelques secondes : titre, générique, étiquette au nom d'un acteur.</p>
<h2>Marge</h2>
<p>La bande effacée en plus, tout autour de la sélection. Elle évite de laisser un liseré.</p>
<h2>Décor</h2>
<p>Ce qui se trouve derrière l'objet et que Disparitor recompose pour refermer l'image.</p>
<br>""" + encadre(f"Disparitor, version {__version__}. Tout se passe sur votre ordinateur : vos fichiers ne sont envoyés nulle part.")),
    ]


CSS = f"""
body {{ font-family: 'DM Sans'; font-size: 15px; color: {St.TEXTE}; }}
h1 {{ font-family: 'Syne'; font-size: 27px; font-weight: 800; color: {St.BLEU}; margin-top: 0; margin-bottom: 6px; }}
h2 {{ font-family: 'Syne'; font-size: 16px; font-weight: 700; color: {St.BLEU}; margin-top: 20px; margin-bottom: 2px; }}
p {{ margin-top: 5px; margin-bottom: 5px; }}
li {{ margin-bottom: 5px; }}
.intro {{ color: {St.DOUX}; font-size: 16px; }}
.k {{ background-color: {St.CLAIR}; color: {St.BLEU}; font-weight: 700; }}
"""


# ---------- Fil des étapes ----------

class Etapes(QWidget):
    """Le fil des quatre étapes, dans la barre du haut : celles qui sont faites, celle en cours, celles à venir."""
    choisie = Signal()

    def __init__(self):
        super().__init__()
        self.c = 0
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Les quatre étapes du travail. Cliquez pour ouvrir le guide.")
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.setAccessibleName("Étapes du travail")

    def mettre(self, c):
        """c : numéro de l'étape en cours, de 0 à 3 ; 4 quand tout est fait."""
        if c != self.c:
            self.c = c
            self.update()
        self.setAccessibleDescription("Tout est fait" if c > 3 else f"Étape {c + 1} sur 4 : {ETAPES[c]}")

    @staticmethod
    def _police(gras):
        f = QFont("DM Sans")
        f.setPixelSize(13)
        f.setBold(gras)
        return f

    def _largeurs(self, court):
        m = QFontMetrics(self._police(True))
        return [24 + (7 + m.horizontalAdvance(n) if not court or i == min(self.c, 3) else 0) for i, n in enumerate(ETAPES)]

    def sizeHint(self):
        return QSize(sum(self._largeurs(False)) + 3 * 30 + 8, 34)

    def minimumSizeHint(self):
        return QSize(sum(self._largeurs(True)) + 3 * 16 + 8, 34)

    def mouseReleaseEvent(self, e):
        if self.rect().contains(e.position().toPoint()):
            self.choisie.emit()

    def paintEvent(self, _):
        court = self.width() < self.sizeHint().width()
        l, trait = self._largeurs(court), 16 if court else 30
        q = QPainter(self)
        q.setRenderHint(QPainter.Antialiasing)
        x, y = 4.0, self.height() / 2
        for i, n in enumerate(ETAPES):
            fait, ici = i < self.c, i == self.c
            if i:
                q.setPen(_plume(VERT if i <= self.c else "#c3d2e4", 2))
                q.drawLine(QPointF(x + 5, y), QPointF(x + trait - 5, y))
                x += trait
            q.setPen(Qt.NoPen if fait or ici else QPen(QColor("#b9cfe8"), 1.5))
            q.setBrush(QColor(VERT if fait else St.BLEU if ici else "#ffffff"))
            q.drawEllipse(QPointF(x + 12, y), 11.5, 11.5)
            if fait:
                q.setPen(_plume("#ffffff", 2.2))
                q.drawPolyline([QPointF(x + 7, y + 0.5), QPointF(x + 10.5, y + 4), QPointF(x + 17, y - 3.5)])
            else:
                q.setPen(QColor("#ffffff" if ici else St.DOUX))
                q.setFont(self._police(True))
                q.drawText(QRectF(x, y - 12, 24, 24), Qt.AlignCenter, str(i + 1))
            if l[i] > 24:
                q.setPen(QColor(St.BLEU if ici else St.TEXTE if fait else St.DOUX))
                q.setFont(self._police(ici))
                q.drawText(QRectF(x + 30, y - 12, l[i] - 24, 24), Qt.AlignVCenter | Qt.AlignLeft, n)
            x += l[i]


# ---------- Fiches animées des outils ----------

def _le_long(pts, p):
    """Le début d'une ligne brisée, jusqu'à la part p de sa longueur ; le dernier point est le bout du trait."""
    longs = [math.dist(a, b) for a, b in zip(pts, pts[1:])]
    reste, l = p * sum(longs), [pts[0]]
    for (a, b), d in zip(zip(pts, pts[1:]), longs):
        if reste >= d:
            l.append(b)
            reste -= d
        else:
            f = reste / d if d else 0
            l.append((a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f))
            break
    return l


def _part(t, a, b):
    """Avancement, de 0 à 1 et adouci, d'un mouvement qui dure de l'instant a à l'instant b."""
    x = min(1.0, max(0.0, (t - a) / (b - a)))
    return x * x * (3 - 2 * x)


def _chemin(pts):
    c = QPainterPath(QPointF(*pts[0]))
    for p in pts[1:]:
        c.lineTo(QPointF(*p))
    return c


class Geste(QWidget):
    """Petite scène animée : le geste d'un outil, montré sur un ballon et une étiquette."""
    L, H, DUREE = 264, 124, 3800
    BALLON, RAYON = (150, 50), 21
    ETIQUETTE = QRectF(20, 80, 84, 22)

    def __init__(self):
        super().__init__()
        self.outil, self.t = "clic", 0.0
        self.setFixedSize(self.L, self.H)
        self.brosse = hachures(St.OBJETS[0])
        self.minuteur = QTimer(self, interval=40)
        self.minuteur.timeout.connect(self._avancer)

    def montrer(self, outil):
        self.outil, self.t = outil, 0.0
        self.update()

    def _avancer(self):
        self.t = (self.t + self.minuteur.interval() / self.DUREE) % 1
        self.update()

    def showEvent(self, _):
        self.minuteur.start()

    def hideEvent(self, _):
        self.minuteur.stop()

    def _scene(self, q, dx=0.0):
        d = QLinearGradient(0, 0, 0, self.H)
        d.setColorAt(0, QColor("#cfe2f8"))
        d.setColorAt(1, QColor("#eef4fb"))
        q.fillRect(QRectF(0, 0, self.L, self.H), d)
        q.translate(dx, 0)
        q.setPen(Qt.NoPen)
        q.setBrush(QColor("#ffffff"))
        for cx, cy, rx, ry in ((214, 30, 13, 8), (228, 25, 12, 10), (240, 31, 11, 7)):  # un nuage
            q.drawEllipse(QPointF(cx, cy), rx, ry)
        sol = QPainterPath(QPointF(-40, self.H))
        sol.lineTo(-40, 98)
        sol.cubicTo(60, 70, 150, 112, 304, 84)
        sol.lineTo(304, self.H)
        q.setBrush(QColor("#bcdccb"))
        q.drawPath(sol)
        x, y = self.BALLON
        q.setPen(QPen(QColor(St.DOUX), 1.2))
        q.drawLine(QPointF(x, y + self.RAYON), QPointF(x - 4, 100))
        q.setPen(Qt.NoPen)
        q.setBrush(QColor("#f4c542"))
        q.drawEllipse(QPointF(x, y), self.RAYON, self.RAYON)
        q.setBrush(QColor(255, 255, 255, 120))
        q.drawEllipse(QPointF(x - 7, y - 8), 5, 6.5)
        q.setBrush(QColor(St.BLEU))
        q.drawRoundedRect(self.ETIQUETTE, 4, 4)
        q.setBrush(QColor(255, 255, 255, 215))
        q.drawRoundedRect(QRectF(28, 86, 50, 3.5), 1.5, 1.5)
        q.drawRoundedRect(QRectF(28, 93, 34, 3.5), 1.5, 1.5)

    @staticmethod
    def _fleche(q, p):
        q.setPen(_plume(St.TEXTE, 1.2))
        q.setBrush(QColor("#ffffff"))
        q.drawPolygon(QPolygonF([QPointF(p[0] + a, p[1] + b) for a, b in ((0, 0), (0, 16), (4.5, 12.5), (7.5, 19), (10, 18), (7, 11.5), (12.5, 11.5))]))

    @staticmethod
    def _rond(q, p, r=9):
        q.setBrush(Qt.NoBrush)
        for pen in (QPen(QColor(St.BLEU), 3), QPen(QColor("#ffffff"), 1.3)):
            q.setPen(pen)
            q.drawEllipse(QPointF(*p), r, r)

    def _pointilles(self, q, forme, ferme=False):
        q.setBrush(St.teinte(St.OBJETS[0], 45) if ferme else Qt.NoBrush)
        for pen in (QPen(QColor("#ffffff"), 3), QPen(QColor(St.OBJETS[0]), 1.5, Qt.DashLine)):
            q.setPen(pen)
            q.drawPath(forme)

    def paintEvent(self, _):
        q = QPainter(self)
        q.setRenderHint(QPainter.Antialiasing)
        cadre = QPainterPath()
        cadre.addRoundedRect(QRectF(0, 0, self.L, self.H), 9, 9)
        q.setClipPath(cadre)
        t, o, (bx, by), R = self.t, self.outil, self.BALLON, self.RAYON
        self._scene(q, 26 * math.sin(2 * math.pi * t) if o == "main" else 0)
        rond = QPainterPath()
        rond.addEllipse(QPointF(bx, by), R + 1.5, R + 1.5)
        q.setPen(Qt.NoPen)
        if o == "clic":
            p = _part(t, 0.05, 0.38)
            c = 62 + (bx - 62) * p, 108 + (by - 108) * p
            if t > 0.46:
                q.setOpacity(_part(t, 0.46, 0.54))
                q.fillPath(rond, self.brosse)
                q.setOpacity(1)
            if 0.38 < t < 0.56:
                f = (t - 0.38) / 0.18
                q.setBrush(Qt.NoBrush)
                q.setPen(QPen(St.teinte("#ffffff", round(255 * (1 - f))), 2.5))
                q.drawEllipse(QPointF(*c), 5 + 16 * f, 5 + 16 * f)
            self._fleche(q, c)
        elif o == "pinceau":
            pts = [(132, 34), (170, 40), (130, 49), (171, 56), (133, 64), (165, 69)]
            l = _le_long(pts, _part(t, 0.1, 0.78))
            q.strokePath(_chemin(l), _plume(self.brosse, 15))
            self._rond(q, l[-1], 8)
        elif o == "gomme":
            pts = [(206, 36), (184, 42), (205, 50), (184, 57), (204, 64)]
            l = _le_long(pts, _part(t, 0.18, 0.74))
            trop = QPainterPath()
            trop.addEllipse(QPointF(bx + 30, by), 24, 17)
            trace = QPainterPathStroker(_plume("#000000", 17)).createStroke(_chemin(l)) if len(l) > 1 else QPainterPath()
            q.fillPath(rond.united(trop).subtracted(trace), self.brosse)
            self._rond(q, l[-1], 9)
        elif o == "rect":
            e = self.ETIQUETTE
            p = _part(t, 0.1, 0.52)
            a, b = (e.left() - 8, e.top() - 8), (e.left() - 8 + (e.width() + 16) * p, e.top() - 8 + (e.height() + 16) * p)
            if t < 0.6:
                forme = QPainterPath()
                forme.addRect(QRectF(QPointF(*a), QPointF(*b)))
                self._pointilles(q, forme, True)
            else:
                q.setOpacity(_part(t, 0.6, 0.68))
                forme = QPainterPath()
                forme.addRoundedRect(e.adjusted(-2, -2, 2, 2), 5, 5)
                q.fillPath(forme, self.brosse)
                q.setOpacity(1)
            self._fleche(q, b)
        elif o == "lasso":
            tour = [(bx + (R + 10 + 3 * math.sin(3 * a)) * math.cos(a), by + (R + 10 + 3 * math.sin(3 * a)) * math.sin(a))
                    for a in (math.radians(-100 + 4 * n) for n in range(84))]
            l = _le_long(tour, _part(t, 0.08, 0.6))
            if t < 0.66:
                self._pointilles(q, _chemin(l))
            else:
                forme = _chemin(tour)
                forme.closeSubpath()
                q.setOpacity(_part(t, 0.66, 0.74))
                q.fillPath(forme, self.brosse)
                q.setOpacity(1)
            self._fleche(q, l[-1])
        else:
            c = QPointF(132, 62)
            q.setPen(QPen(QColor(St.BORD), 1))
            q.setBrush(QColor("#ffffff"))
            q.drawEllipse(c, 15, 15)
            St.icone("main", cote=20).paint(q, QRect(int(c.x()) - 10, int(c.y()) - 10, 20, 20))


class Fiche(QFrame):
    """La fiche d'un outil : son geste animé, ce qu'il fait, une astuce. Elle flotte près des outils sans gêner la souris."""

    def __init__(self, parent):
        super().__init__(parent, objectName="fiche")
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setFixedWidth(294)
        v = QVBoxLayout(self)
        v.setContentsMargins(15, 15, 15, 14)
        v.setSpacing(7)
        self.geste = Geste()
        self.l_nom, self.l_touche = QLabel(objectName="ficheNom"), QLabel(objectName="touche")
        self.l_texte, self.l_astuce = QLabel(wordWrap=True), QLabel(wordWrap=True, objectName="note")
        h = QHBoxLayout()
        h.addWidget(self.l_nom)
        h.addWidget(self.l_touche)
        h.addStretch()
        v.addWidget(self.geste)
        v.addSpacing(3)
        v.addLayout(h)
        v.addWidget(self.l_texte)
        v.addWidget(self.l_astuce)
        self.minuteur = QTimer(self, singleShot=True)
        self.minuteur.timeout.connect(self.hide)
        self.outil = None
        self.hide()

    def montrer(self, outil, nom, touche, pos, haut, ms=0):
        """pos : coin haut gauche souhaité ; haut : hauteur de la page, pour ne pas en sortir ; ms : durée, 0 pour rester."""
        self.outil = outil
        self.geste.montrer(outil)
        self.l_nom.setText(nom)
        self.l_touche.setText(touche)
        self.l_texte.setText(FICHES[outil][0])
        self.l_astuce.setText("Astuce : " + FICHES[outil][1])
        self.layout().activate()
        self.setFixedHeight(self.layout().totalHeightForWidth(self.width()))
        self.move(pos.x(), max(8, min(pos.y(), haut - self.height() - 8)))
        self.show()
        self.raise_()
        self.minuteur.stop()
        if ms:
            self.minuteur.start(ms)


# ---------- Visite guidée ----------

class Visite(QWidget):
    """Voile posé sur la fenêtre : une zone reste éclairée et une bulle l'explique. Suivant, Précédent, ou Échap pour sortir."""
    finie = Signal()

    def __init__(self, parent, pas):
        """pas : liste de (zones, titre, texte) ; zones : les parties de la fenêtre à éclairer, aucune pour une bulle au centre."""
        super().__init__(parent)
        self.pas, self.n = [p for p in pas if all(w.isVisible() for w in p[0])], 0
        self.setFocusPolicy(Qt.StrongFocus)
        self.bulle = b = QFrame(self, objectName="bulle")
        b.setFixedWidth(350)
        v = QVBoxLayout(b)
        v.setContentsMargins(20, 18, 20, 16)
        v.setSpacing(8)
        self.l_rang, self.l_titre, self.l_texte = QLabel(objectName="note"), QLabel(wordWrap=True), QLabel(wordWrap=True)
        self.l_titre.setProperty("titre", "1")
        h = QHBoxLayout()
        h.setSpacing(8)
        self.b_passer, self.b_avant, self.b_apres = QPushButton("Quitter la visite"), QPushButton("Précédent"), QPushButton("Suivant")
        self.b_passer.setProperty("genre", "lien")
        self.b_avant.setProperty("genre", "petit")
        self.b_apres.setProperty("genre", "bleu")
        self.b_apres.setMinimumWidth(104)
        for x, f in ((self.b_passer, self.finir), (self.b_avant, lambda: self.aller(self.n - 1)), (self.b_apres, lambda: self.aller(self.n + 1))):
            x.setCursor(Qt.PointingHandCursor)
            x.setFocusPolicy(Qt.NoFocus)
            x.clicked.connect(lambda _=0, f=f: f())
        h.addWidget(self.b_passer)
        h.addStretch()
        h.addWidget(self.b_avant)
        h.addWidget(self.b_apres)
        for w in (self.l_rang, self.l_titre, self.l_texte):
            v.addWidget(w)
        v.addSpacing(6)
        v.addLayout(h)
        parent.installEventFilter(self)
        self.setGeometry(parent.rect())
        self.show()
        self.raise_()
        self.setFocus()
        self.aller(0)

    def eventFilter(self, o, e):
        if o is self.parent() and e.type() == QEvent.Resize:
            self.setGeometry(o.rect())
            self._placer()
        return False

    def aller(self, n):
        if n >= len(self.pas):
            return self.finir()
        self.n = max(0, n)
        _, titre, texte = self.pas[self.n]
        self.l_rang.setText(f"Visite guidée, {self.n + 1} sur {len(self.pas)}")
        self.l_titre.setText(titre)
        self.l_texte.setText(texte)
        self.b_avant.setVisible(self.n > 0)
        self.b_apres.setText("Terminer" if self.n == len(self.pas) - 1 else "Suivant")
        self._placer()

    def finir(self):
        self.parent().removeEventFilter(self)
        self.hide()
        self.deleteLater()
        self.finie.emit()

    def _zones(self):
        return [QRect(w.mapTo(self.parent(), QPoint(0, 0)), w.size()).adjusted(-5, -5, 5, 5) & self.rect() for w in self.pas[self.n][0]]

    def _placer(self):
        b, z = self.bulle, self._zones()
        b.adjustSize()
        L, H, l, h, m = self.width(), self.height(), b.width(), b.height(), 16
        if not z:
            b.move((L - l) // 2, (H - h) // 2)
        else:
            r = z[0]
            for x in z[1:]:
                r = r | x
            y, x = max(m, min(r.top(), H - h - m)), max(m, min(r.center().x() - l // 2, L - l - m))
            for p in ((r.right() + m, y), (r.left() - l - m, y), (x, r.bottom() + m), (x, r.top() - h - m)):
                if p[0] >= m and p[1] >= m and p[0] + l <= L - m and p[1] + h <= H - m:
                    b.move(*p)
                    break
            else:  # la zone prend presque toute la fenêtre : la bulle se pose dedans, en bas à droite
                b.move(min(r.right(), L) - l - 2 * m, min(r.bottom(), H) - h - 2 * m)
        self.update()

    def paintEvent(self, _):
        q = QPainter(self)
        q.setRenderHint(QPainter.Antialiasing)
        voile = QPainterPath()
        voile.addRect(QRectF(self.rect()))
        for r in self._zones():
            t = QPainterPath()
            t.addRoundedRect(QRectF(r), 10, 10)
            voile = voile.subtracted(t)
        q.fillPath(voile, QColor(16, 32, 56, 165))
        q.setBrush(Qt.NoBrush)
        q.setPen(QPen(QColor("#ffffff"), 2.5))
        for r in self._zones():
            q.drawRoundedRect(QRectF(r), 10, 10)

    def mousePressEvent(self, e):
        e.accept()  # rien d'autre n'est cliquable pendant la visite

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.finir()
        elif e.key() in (Qt.Key_Right, Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.aller(self.n + 1)
        elif e.key() == Qt.Key_Left:
            self.aller(self.n - 1)


# ---------- Guide intégré ----------

class Guide(QDialog):
    """Fenêtre d'aide, à garder ouverte à côté du travail : premiers pas, outils, recettes, dépannage, raccourcis, lexique."""
    visite = Signal()
    explications = Signal(bool)

    def __init__(self, parent, explications):
        super().__init__(parent)
        self.setWindowTitle("Guide de Disparitor")
        self.resize(920, 660)
        self.setMinimumSize(640, 420)
        self.chapitres = chapitres()
        l = QHBoxLayout(self)
        l.setContentsMargins(0, 0, 0, 0)
        l.setSpacing(0)
        s = QFrame(objectName="sommaire")
        s.setFixedWidth(250)
        v = QVBoxLayout(s)
        v.setContentsMargins(14, 18, 14, 16)
        v.setSpacing(4)
        t = QLabel("Guide")
        t.setProperty("titre", "1")
        v.addWidget(t)
        v.addSpacing(8)
        self.g, self.b = QButtonGroup(self), []
        for n, (nom, _) in enumerate(self.chapitres):
            b = QPushButton(nom, objectName="chapitre", checkable=True)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=0, n=n: self.montrer(n))
            self.g.addButton(b)
            self.b.append(b)
            v.addWidget(b)
        v.addStretch()
        self.c_explications = QCheckBox("Afficher les explications\ndans la fenêtre", checked=explications)
        self.c_explications.setToolTip("Fiches animées des outils, conseils sous les réglages, détail du calcul en cours")
        self.c_explications.toggled.connect(self.explications)
        b = QPushButton("Faire la visite guidée")
        b.setCursor(Qt.PointingHandCursor)
        b.clicked.connect(lambda: self.visite.emit())
        v.addWidget(self.c_explications)
        v.addSpacing(8)
        v.addWidget(b)
        self.texte = QTextBrowser(openLinks=False)
        self.texte.document().setDefaultStyleSheet(CSS)
        self.texte.document().setDocumentMargin(34)
        self.texte.setAccessibleName("Texte du guide")
        l.addWidget(s)
        l.addWidget(self.texte, 1)
        self.n = None
        self.montrer(0)
        self.texte.setFocus()

    def montrer(self, n=None):
        n = (self.n or 0) if n is None else max(0, min(len(self.chapitres) - 1, n))
        self.b[n].setChecked(True)
        if n != self.n:
            self.n = n
            self.texte.setHtml(f"<body>{self.chapitres[n][1]}</body>")
