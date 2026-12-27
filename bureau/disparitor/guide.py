"""Tout ce qui explique : le guide pas à pas, l'aide illustrée, les leçons et le dépannage."""
import sys
from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QCheckBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton,
                               QScrollArea, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget)

from . import exemples
from . import style as St

CMD = "⌘" if sys.platform == "darwin" else "Ctrl+"

# ---------- Textes ----------

EXPLICATIONS = {
    "lecture": "Je lis les images du passage, une par une.",
    "suivi": "Je suis l'objet d'image en image pour savoir où il se trouve à chaque instant.",
    "retour": "Je suis l'objet à rebours, jusqu'au début du passage.",
    "camera": "Je mesure les mouvements de la caméra pour pouvoir comparer les images entre elles.",
    "fond": "Je cherche, dans les autres images, le décor que l'objet cachait.",
    "effacement": "J'imagine ce qu'il y a derrière d'après ce qui l'entoure.",
    "ecriture": "J'efface, image par image, et j'écris la nouvelle vidéo. L'aperçu ci-dessus montre où j'en suis.",
    "rendu": "J'efface, image par image, et j'écris la nouvelle vidéo. L'aperçu ci-dessus montre où j'en suis.",
    "logo": "J'étudie la transparence du logo sur de nombreuses images, pour retirer son voile.",
    "raccord": "Je vérifie, sur un petit morceau, que le reste de votre vidéo peut être recopié sans être recalculé.",
    "assemblage": "Je réunis les images refaites, celles d'origine, le son et les sous-titres.",
    "controle": "Je relis le fichier fini et je le compare à l'original.",
    "textes": "Je repère ce qui reste immobile à l'écran pendant que le décor bouge : c'est ainsi que se trahit un texte ajouté.",
}

# cle, icône, ce que l'on voit, pourquoi, ce qu'on fait, bouton, pour quoi (« photo », « video » ou les deux)
SOUCIS = [
    ("lisere", "marge", "Il reste un contour, une ombre ou un reflet", "La zone effacée s'arrête trop près de l'objet. Son ombre n'en fait pas partie.",
     "Élargir la marge", "photo video"),
    ("reste", "pinceau", "Un morceau n'a pas été effacé", "Ce morceau n'était pas dans la zone colorée.", "L'ajouter au pinceau", "photo video"),
    ("trop", "gomme", "Une partie du décor a disparu aussi", "La zone colorée débordait sur le décor.", "La retirer à la gomme", "photo video"),
    ("flou", "loupe", "Le décor refait est flou ou étrange", "Ce que l'objet cachait n'existe nulle part : il est imaginé. Plus la zone est petite, plus c'est crédible.",
     "Resserrer et soigner", "photo video"),
    ("revient", "retour", "L'objet réapparaît par moments", "Le suivi l'a perdu, souvent parce qu'il tourne, passe derrière quelque chose ou va très vite.",
     "Le désigner à nouveau", "video"),
    ("tremble", "eau", "Le décor traîne ou tremble (eau, foule, écran)", "Le décor change sans arrêt : celui des autres images ne convient pas.",
     "Refaire chaque image seule", "video"),
]

OUTILS = [
    ("clic", "Clic", "Pour presque tout. Cliquez sur l'objet : son contour est trouvé tout seul. Vous pouvez aussi l'encadrer en glissant."),
    ("rect", "Cadre", "Le meilleur choix pour un titre, un nom ou une date. Tracez un cadre un peu plus large que le texte."),
    ("lasso", "Lasso", "Pour une forme compliquée. Entourez-la à main levée, comme avec un crayon."),
    ("pinceau", "Pinceau", "Pour ajouter un morceau oublié, une ombre, un fil. Touches [ et ] pour changer la taille."),
    ("gomme", "Gomme", "Pour retirer de la zone colorée ce qui doit rester à l'image."),
    ("main", "Déplacer", "Pour se promener dans une image agrandie. La molette zoome."),
]

LEXIQUE = [
    ("Zone colorée", "Ce qui va disparaître. Tant que vous n'avez pas lancé l'effacement, rien n'est modifié."),
    ("Passage", "Le morceau de vidéo à traiter, entre les deux poignées rouges de la barre de temps. Le reste de la vidéo ne change pas."),
    ("Marge", "La petite bande ajoutée autour de l'objet pour emporter son ombre et son contour."),
    ("Texte incrusté", "Un titre, un nom, une date ajoutés par-dessus l'image. Il ne bouge pas quand la caméra bouge : c'est à cela qu'on le reconnaît."),
    ("Logo de chaîne", "Un texte incrusté présent d'un bout à l'autre du film, souvent à demi transparent."),
    ("Projet", "Un petit fichier qui garde ce que vous avez désigné et vos réglages. La vidéo n'est pas dedans : gardez-la à sa place, ou à côté du projet."),
    ("Suivi", "Vous désignez l'objet une fois, l'application le retrouve sur les images suivantes."),
]


def bouton(texte, genre=None, clic=None, bulle=None):
    b = QPushButton(texte)
    if genre:
        b.setProperty("genre", genre)
    if clic:
        b.clicked.connect(lambda: clic())
    if bulle:
        b.setToolTip(bulle)
    b.setCursor(Qt.PointingHandCursor)
    return b


def texte(t, nom=None, plein=True):
    l = QLabel(t, wordWrap=plein)
    l.setIndent(0)
    if nom == "titre2":
        l.setProperty("titre", "1")
    elif nom:
        l.setObjectName(nom)
    return l


# ---------- Guide pas à pas ----------

class Pastilles(QWidget):
    """Les étapes, de la première à la dernière, avec celle où l'on se trouve."""

    def __init__(self):
        super().__init__()
        self.noms, self.k = [], 0
        self.court = False  # petite fenêtre : seul le nom de l'étape en cours est écrit
        self.setFixedHeight(30)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

    def mettre(self, noms, k):
        self.noms, self.k = noms, k
        self.setToolTip(" · ".join(noms))
        self.setAccessibleName(f"Étape {k + 1} sur {len(noms)} : {noms[k]}")
        self.setFixedWidth(self._large())
        self.update()

    def _police(self, gras):
        f = self.font()
        f.setBold(gras)
        return f

    def _large(self):
        from PySide6.QtGui import QFontMetrics
        m = QFontMetrics(self._police(True))
        return sum(34 + (0 if self.court and i != self.k else m.horizontalAdvance(n)) + 22 for i, n in enumerate(self.noms)) - 10

    def paintEvent(self, _):
        from PySide6.QtGui import QFontMetrics
        q = QPainter(self)
        q.setRenderHint(QPainter.Antialiasing)
        x, m = 1.0, QFontMetrics(self._police(True))
        for i, n in enumerate(self.noms):
            fait, ici = i < self.k, i == self.k
            q.setPen(Qt.NoPen if fait or ici else QPen(QColor("#9fb4cc"), 1.5))
            q.setBrush(QColor(St.ROUGE if ici else St.BLEU if fait else "#ffffff"))
            q.drawEllipse(QRectF(x, 3, 24, 24))
            q.setPen(QPen(QColor("#ffffff" if fait or ici else St.DOUX), 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            if fait:
                q.drawPolyline([QPoint(round(x) + 7, 15), QPoint(round(x) + 11, 19), QPoint(round(x) + 17, 11)])
            else:
                q.setFont(self._police(True))
                q.drawText(QRectF(x, 3, 24, 24), Qt.AlignCenter, str(i + 1))
            q.setFont(self._police(ici))
            q.setPen(QColor(St.BLEU if ici else St.DOUX))
            l = 0 if self.court and not ici else m.horizontalAdvance(n)
            if l:
                q.drawText(QRectF(x + 31, 3, l + 4, 24), Qt.AlignVCenter | Qt.AlignLeft, n)
            x += 34 + l + 22
            if i < len(self.noms) - 1:
                q.setPen(QPen(QColor("#b9cbe0"), 1.5))
                q.drawLine(round(x) - 17, 15, round(x) - 6, 15)


class Fil(QFrame):
    """Bandeau du guide : l'étape en cours, ce qu'il faut faire maintenant, et le bouton pour le faire."""
    ferme = Signal()

    def __init__(self):
        super().__init__(objectName="fil")
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 9, 10, 10)
        v.setSpacing(5)
        h = QHBoxLayout()
        self.p = Pastilles()
        h.addWidget(self.p)
        h.addStretch()
        x = QPushButton("Masquer", objectName="discretbouton")
        x.setCursor(Qt.PointingHandCursor)
        x.setToolTip("Masquer le guide. Le bouton « Aide » le fait revenir")
        x.clicked.connect(self.ferme)
        h.addWidget(x)
        v.addLayout(h)
        h = QHBoxLayout()
        h.setSpacing(10)
        self.phrase = QLabel(wordWrap=True, objectName="phrase")
        self.phrase.setMinimumHeight(38)
        self.b = [bouton("", "petitbleu"), bouton("", "petit")]
        self.f = [None, None]
        h.addWidget(self.phrase, 1)
        for k, b in enumerate(self.b):
            b.clicked.connect(lambda _=0, k=k: self.f[k] and self.f[k]())
            h.addWidget(b)
        v.addLayout(h)

    def resizeEvent(self, e):
        court = self.width() < 600
        if court != self.p.court and self.p.noms:
            self.p.court = court
            self.p.mettre(self.p.noms, self.p.k)
        super().resizeEvent(e)

    def mettre(self, etapes, k, phrase, *actions):
        self.p.mettre(etapes, k)
        if self.phrase.text() != phrase:
            self.phrase.setText(phrase)
        for i, b in enumerate(self.b):
            t, f = actions[i] if i < len(actions) else ("", None)
            self.f[i] = f
            b.setText(t)
            b.setVisible(bool(t))


# ---------- Cartes ----------

def pastille(n, cote=34, couleur=St.BLEU):
    p = QPixmap(cote * 3, cote * 3)
    p.setDevicePixelRatio(3)
    p.fill(Qt.transparent)
    q = QPainter(p)
    q.setRenderHint(QPainter.Antialiasing)
    q.setPen(Qt.NoPen)
    q.setBrush(QColor(couleur))
    q.drawEllipse(0, 0, cote, cote)
    f = q.font()
    f.setBold(True)
    f.setPixelSize(round(cote * 0.52))
    q.setFont(f)
    q.setPen(QColor("#ffffff"))
    q.drawText(QRectF(0, 0, cote, cote), Qt.AlignCenter, str(n))
    q.end()
    return p


def ligne(image, t, corps, bas=None):
    """Une carte : une image à gauche, un titre et son explication à droite."""
    f = QFrame(objectName="carte")
    h = QHBoxLayout(f)
    h.setContentsMargins(16, 13, 16, 13)
    h.setSpacing(15)
    if image is not None:
        i = QLabel()
        i.setPixmap(image)
        h.addWidget(i, 0, Qt.AlignTop)
    v = QVBoxLayout()
    v.setSpacing(3)
    if t:
        v.addWidget(texte(t, "gras"))
    v.addWidget(texte(corps))
    if bas is not None:
        v.addWidget(bas, 0, Qt.AlignLeft)
    h.addLayout(v, 1)
    return f


def icone(nom, cote=30):
    return St.icone(nom, cote=cote).pixmap(QSize(cote, cote))


class Choix(QPushButton):
    """Grande carte cliquable : icône, titre, une phrase."""

    def __init__(self, ic, t, corps, clic):
        super().__init__(objectName="choix")
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName(f"{t}. {corps}")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.clicked.connect(lambda: clic())
        h = QHBoxLayout(self)
        h.setContentsMargins(15, 13, 15, 13)
        h.setSpacing(13)
        i = QLabel()
        i.setPixmap(icone(ic, 32))
        v = QVBoxLayout()
        v.setSpacing(2)
        v.addWidget(texte(t, "gras"))
        v.addWidget(texte(corps, "discret"))
        v.addStretch()
        h.addWidget(i, 0, Qt.AlignTop)
        h.addLayout(v, 1)
        for w in self.findChildren(QLabel):
            w.setAttribute(Qt.WA_TransparentForMouseEvents)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, l):
        return self.layout().heightForWidth(l)

    def sizeHint(self):
        return QSize(250, self.layout().heightForWidth(250))

    def minimumSizeHint(self):
        return QSize(190, 74)


# ---------- Aide illustrée ----------

def _avant_apres(demo, large=560, haut=215):
    """La plage, coupée en deux : le cône à gauche du trait, le même endroit refait à droite."""
    im = QPixmap(large * 2, haut * 2)
    im.setDevicePixelRatio(2)
    im.fill(Qt.transparent)
    q = QPainter(im)
    q.setRenderHint(QPainter.Antialiasing)
    m = (large - 12) / 2
    for k, (x, t) in enumerate(((0, "Avant"), (m + 12, "Après"))):
        s = demo.rendu(k, 1200, 1000)
        c = QPainterPath()
        c.addRoundedRect(QRectF(x, 0, m, haut), 9, 9)
        q.setClipPath(c)
        q.drawImage(QRectF(x, 0, m, haut), s, QRectF(1200 - 760, 1000 - 760 * haut / m - 60, 760, 760 * haut / m))
        q.setPen(Qt.NoPen)
        q.setBrush(QColor(255, 255, 255, 235))
        q.drawRoundedRect(QRectF(x + 9, 9, 56, 24), 6, 6)
        f = q.font()
        f.setBold(True)
        f.setPixelSize(13)
        q.setFont(f)
        q.setPen(QColor(St.BLEU))
        q.drawText(QRectF(x + 9, 9, 56, 24), Qt.AlignCenter, t)
    q.end()
    return im


def _barre_temps(large=560):
    im = QPixmap(large * 2, 170)
    im.setDevicePixelRatio(2)
    im.fill(Qt.transparent)
    q = QPainter(im)
    q.setRenderHint(QPainter.Antialiasing)
    q.setPen(Qt.NoPen)
    q.setBrush(QColor(St.CLAIR))
    q.drawRoundedRect(QRectF(8, 26, large - 16, 34), 6, 6)
    a, b = large * 0.3, large * 0.62
    q.setBrush(St.teinte(St.ROUGE, 55))
    q.drawRect(QRectF(a, 26, b - a, 34))
    q.setBrush(QColor(St.ROUGE))
    for x in (a, b):
        q.drawRoundedRect(QRectF(x - 5, 21, 10, 44), 4, 4)
    q.setPen(QColor(St.ROUGE))
    f = q.font()
    f.setPixelSize(13)
    f.setBold(True)
    q.setFont(f)
    q.drawText(QRectF(a - 60, 0, 120, 18), Qt.AlignCenter, "Début")
    q.drawText(QRectF(b - 60, 0, 120, 18), Qt.AlignCenter, "Fin")
    q.drawText(QRectF(a, 26, b - a, 34), Qt.AlignCenter, "le passage")
    q.setPen(QColor(St.DOUX))
    f.setBold(False)
    q.setFont(f)
    q.drawText(QRectF(8, 26, a - 16, 34), Qt.AlignCenter, "ne change pas")
    q.drawText(QRectF(b + 8, 26, large - b - 24, 34), Qt.AlignCenter, "ne change pas")
    q.end()
    return im


def _image(p):
    l = QLabel()
    l.setPixmap(p)
    return l


class Aide(QDialog):
    lecon = Signal(str)

    def __init__(self, parent, demo, page=0):
        super().__init__(parent)
        self.setWindowTitle("Aide de Disparitor")
        self.resize(900, 640)
        self.setObjectName("page")
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        self.menu = m = QListWidget(objectName="menuaide")
        m.setFixedWidth(228)
        m.setAccessibleName("Chapitres de l'aide")
        self.pages = QStackedWidget()
        h.addWidget(m)
        h.addWidget(self.pages, 1)
        rac = [("Entrée", "Effacer"), ("Espace", "Lire ou arrêter la vidéo"), ("← et →", "Image précédente, image suivante (avec Maj : de dix en dix)"),
               ("I et O", "Le passage commence ici, finit ici"), ("S  R  L  B  E", "Clic, Cadre, Lasso, Pinceau, Gomme"), ("[ et ]", "Pinceau plus petit, plus grand"),
               ("+  -  0", "Agrandir, réduire, tout voir"), (CMD + "Z", "Annuler"), (CMD + "O", "Ouvrir un fichier"), (CMD + "S", "Enregistrer le résultat, ou le projet s'il n'y en a pas encore"),
               ("Échap", "Arrêter le calcul"), ("F1", "Ouvrir cette aide")]
        chapitres = [
            ("Premiers pas", "Quatre gestes suffisent", [
                _image(_avant_apres(demo)),
                ligne(pastille(1), "Désignez", "Cliquez sur ce qui gêne ou encadrez-le. Il se couvre d'une couleur : c'est ce qui va disparaître."),
                ligne(pastille(2), "Essayez", "Sur une vidéo, faites d'abord un essai d'une seconde. Vous voyez le résultat sans attendre, et combien de temps prendra le reste."),
                ligne(pastille(3), "Effacez", "Lancez l'effacement de tout le passage. Vous pouvez faire autre chose pendant ce temps."),
                ligne(pastille(4), "Enregistrez", "Comparez avant et après, puis enregistrez une copie. Votre fichier d'origine n'est jamais modifié."),
                self._lecons()]),
            ("Que voulez-vous effacer ?", "À chaque gêne son geste", [
                ligne(icone("objet"), "Un objet, une personne, un animal", "Choisissez une image où on le voit bien, puis cliquez dessus avec l'outil Clic. Dans une vidéo, il est suivi tout seul d'une image à l'autre."),
                ligne(icone("titre"), "Un titre, un nom d'acteur, une date", "Appuyez sur « Chercher les textes » : ceux du passage sont trouvés ensemble. Ou tracez un cadre autour d'un seul. Dans les deux cas, le moment où il apparaît et disparaît est réglé pour vous."),
                ligne(icone("logo"), "Le logo d'une chaîne", "À l'ouverture d'une vidéo, il est cherché tout seul. Quand il est trouvé, un bouton propose de le sélectionner. Il sera retiré de tout le film."),
                ligne(icone("marge"), "Une ombre, un reflet", "Ils ne font pas partie de l'objet. Ajoutez-les au pinceau, ou élargissez la marge."),
                texte("Dans une vidéo, seul le passage entre les deux poignées rouges est traité.", "gras"),
                _image(_barre_temps())]),
            ("Les outils", "Lequel choisir ?", [ligne(icone(k), n, t) for k, n, t in OUTILS]),
            ("Le résultat ne me plaît pas", "Ce que l'on voit, ce qu'il faut faire", [
                texte("Après un effacement, le bouton « Le résultat ne me plaît pas » fait ces réglages pour vous.")] +
                [ligne(icone(ic), t, f"{p} <b>{r}.</b>") for _, ic, t, p, r, _ in SOUCIS]),
            ("Comment ça marche ?", "Rien ne montre ce qu'il y a derrière", [
                texte("Une image ne garde aucune trace de ce que cache un objet. Il faut donc retrouver le décor, ou l'imaginer. Disparitor choisit la méthode selon ce que vous désignez."),
                ligne(icone("photo"), "Sur une photo", "Un réseau de neurones a appris, sur des millions d'images, à prolonger un décor. Il est très bon pour du sable, un mur, un feuillage, moins bon pour un visage ou un texte."),
                ligne(icone("objet"), "Un objet qui bouge dans une vidéo", "Quand l'objet se déplace, ce qu'il cachait devient visible sur une autre image. C'est du vrai décor, repris au bon endroit."),
                ligne(icone("logo"), "Un logo transparent", "On voit un peu au travers. En étudiant des centaines d'images, l'application calcule son voile et le retire, comme on ôte un filtre."),
                ligne(icone("titre"), "Un titre ou une étiquette", "Il cache le même endroit tout le temps qu'il est affiché. Si le plan continue juste avant ou juste après lui, je reprends le vrai décor sur ces images et je le fais suivre la caméra. Sinon le décor est imaginé : derrière des lettres fines, cela ne se voit presque pas ; derrière une grande étiquette, un léger flou peut rester."),
                texte("Tout se calcule sur votre ordinateur. Aucun fichier n'est envoyé sur Internet.", "gras")]),
            ("Plusieurs vidéos, projets", "Travailler sans surveiller", [
                ligne(icone("file"), "Préparer plusieurs vidéos", "Désignez ce qu'il faut effacer, puis « Mettre en file d'attente ». Ouvrez la vidéo suivante et recommencez. « Lancer la file » les traite l'une après l'autre, la nuit par exemple."),
                ligne(icone("logo"), "Le même logo dans toute une série", "Sélectionnez le logo dans un épisode, puis choisissez « Appliquer à d'autres vidéos » dans le menu Traitement. Il sera retiré au même endroit dans chacune."),
                ligne(icone("retour"), "Reprendre plus tard", "Votre dernier travail vous attend à l'accueil. Pour garder plusieurs travaux, choisissez « Enregistrer le projet » dans le menu Fichier. Un calcul arrêté reprend où il en était."),
                ligne(icone("photo"), "Une copie fidèle", "Seul le passage retouché est recalculé. Le reste de la vidéo est recopié à l'identique, avec toutes les pistes son, les sous-titres et les chapitres. Le fichier fini est relu et comparé à l'original."),
                ligne(icone("rect"), "Choisir le format", "MP4 H.264 convient presque toujours. H.265 est plus léger, ProRes sert à continuer dans un logiciel de montage. Ces deux-là demandent de réécrire toute la vidéo : c'est plus long.")]),
            ("Petit lexique", "Les mots de l'application", [ligne(None, t, d) for t, d in LEXIQUE]),
            ("Raccourcis du clavier", "Pour aller plus vite", [self._raccourcis(rac)]),
        ]
        for nom, t, corps in chapitres:
            m.addItem(QListWidgetItem(nom))
            s = QScrollArea(widgetResizable=True, horizontalScrollBarPolicy=Qt.ScrollBarAlwaysOff)
            w = QWidget(objectName="page")
            v = QVBoxLayout(w)
            v.setContentsMargins(34, 26, 34, 30)
            v.setSpacing(11)
            v.addWidget(texte(t, "titreaide"))
            for c in corps:
                v.addWidget(c)
            v.addStretch()
            s.setWidget(w)
            self.pages.addWidget(s)
        m.currentRowChanged.connect(self.pages.setCurrentIndex)
        m.setCurrentRow(page)

    def _lecons(self):
        f = QFrame(objectName="carte")
        v = QVBoxLayout(f)
        v.setContentsMargins(16, 13, 16, 14)
        v.addWidget(texte("Le mieux est d'essayer : deux leçons d'une à deux minutes", "gras"))
        h = QHBoxLayout()
        for k, l in LECONS.items():
            h.addWidget(bouton(l.nom, None, lambda k=k: (self.accept(), self.lecon.emit(k))))
        h.addStretch()
        v.addLayout(h)
        return f

    @staticmethod
    def _raccourcis(l):
        f = QFrame(objectName="carte")
        g = QGridLayout(f)
        g.setContentsMargins(18, 14, 18, 14)
        g.setHorizontalSpacing(22)
        g.setVerticalSpacing(9)
        for k, (t, d) in enumerate(l):
            g.addWidget(texte(t, "touche", False), k, 0, Qt.AlignLeft)
            g.addWidget(texte(d), k, 1)
        g.setColumnStretch(1, 1)
        return f


# ---------- Dépannage ----------

class Souci(QDialog):
    """« Le résultat ne me plaît pas » : on dit ce qu'on voit, l'application règle ce qu'il faut."""

    def __init__(self, parent, genre):
        super().__init__(parent)
        self.setWindowTitle("Le résultat ne me plaît pas")
        self.setObjectName("page")
        self.choix = None
        v = QVBoxLayout(self)
        v.setContentsMargins(28, 22, 28, 22)
        v.setSpacing(9)
        v.addWidget(texte("Que voyez-vous ?", "titreaide"))
        v.addWidget(texte("Choisissez ce qui ressemble le plus à votre image. Je reviens à la sélection avec le bon réglage, et vous relancez."))
        for cle, ic, t, p, r, pour in SOUCIS:
            if genre in pour:
                v.addWidget(ligne(icone(ic), t, p, bouton(r, "petit", lambda c=cle: self._prendre(c))))
        h = QHBoxLayout()
        h.addStretch()
        h.addWidget(bouton("Fermer", None, self.reject))
        v.addLayout(h)
        self.setFixedWidth(620)
        for f in self.findChildren(QFrame, "carte"):  # hauteur exacte des textes sur plusieurs lignes
            f.setFixedHeight(f.layout().heightForWidth(620 - 56) + 12)
        v.activate()
        self.setFixedHeight(max(v.totalMinimumSize().height(), v.minimumHeightForWidth(620)) + 22)

    def _prendre(self, c):
        self.choix = c
        self.accept()


# ---------- Textes trouvés ----------

class Trouvailles(QDialog):
    """Les textes trouvés dans le passage : on garde ceux qu'il faut effacer."""

    def __init__(self, parent, textes, horloge):
        super().__init__(parent)
        self.setWindowTitle("Textes trouvés")
        self.setObjectName("page")
        self.textes = textes
        n = len(textes)
        v = QVBoxLayout(self)
        v.setContentsMargins(26, 20, 26, 20)
        v.setSpacing(10)
        v.addWidget(texte(f"J'ai trouvé {n} textes" if n > 1 else "J'ai trouvé un texte", "titreaide"))
        v.addWidget(texte("Cochez ceux qui doivent disparaître. La zone colorée montre ce qui sera effacé. « À vérifier » veut dire que ce n'est peut-être qu'un morceau de décor."))
        s = QScrollArea(widgetResizable=True, horizontalScrollBarPolicy=Qt.ScrollBarAlwaysOff)
        w = QWidget(objectName="page")
        g = QGridLayout(w)
        g.setContentsMargins(0, 0, 8, 0)
        g.setSpacing(12)
        self.cases = []
        from .vues import vers_qimage
        for k, t in enumerate(textes):
            f = QFrame(objectName="carte")
            l = QVBoxLayout(f)
            l.setContentsMargins(9, 9, 9, 9)
            p = QPixmap.fromImage(vers_qimage(t["vignette"])).scaled(620, 420, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            p.setDevicePixelRatio(2)
            c = QCheckBox(f"De {horloge(t['a'])} à {horloge(t['b'])}" + ("" if t["sur"] else ", à vérifier"), checked=t["sur"])
            c.toggled.connect(self._compter)
            i = QPushButton(objectName="vignette")
            i.setIcon(p)
            i.setIconSize(QSize(round(p.width() / 2), round(p.height() / 2)))
            i.setCursor(Qt.PointingHandCursor)
            i.setAccessibleName(c.text())
            i.clicked.connect(c.toggle)
            l.addWidget(i)
            if t["texte"]:
                e = texte("", "gras")
                e.setWordWrap(False)
                e.setText(e.fontMetrics().elidedText(t["texte"], Qt.ElideRight, round(p.width() / 2)))
                e.setToolTip(t["texte"])
                i.setAccessibleName(f"{t['texte']}. {c.text()}")
                l.addWidget(e)
            l.addWidget(c)
            self.cases.append(c)
            g.addWidget(f, k // 2, k % 2, Qt.AlignTop | Qt.AlignLeft)
        g.setRowStretch(n, 1)
        g.setColumnStretch(2, 1)
        s.setWidget(w)
        v.addWidget(s, 1)
        h = QHBoxLayout()
        self.b_tout = bouton("", None, self._tout)
        self.b_ok = bouton("", "bleu", self.accept)
        h.addWidget(self.b_tout)
        h.addStretch()
        h.addWidget(bouton("Annuler", None, self.reject))
        h.addWidget(self.b_ok)
        v.addLayout(h)
        self.resize(744 if n > 1 else 420, 640 if n > 2 else 430)
        self._compter()

    def _compter(self):
        n = sum(c.isChecked() for c in self.cases)
        self.b_ok.setText("Garder ces textes" if not n else "Garder ce texte" if n == 1 else f"Garder ces {n} textes")
        self.b_ok.setEnabled(n > 0)
        self.b_tout.setText("Tout décocher" if n == len(self.cases) else "Tout cocher")

    def _tout(self):
        on = not all(c.isChecked() for c in self.cases)
        for c in self.cases:
            c.setChecked(on)

    def gardes(self):
        return [t for t, c in zip(self.textes, self.cases) if c.isChecked()]


# ---------- Leçons ----------

@dataclass
class Pas:
    texte: str
    cible: Callable = None    # fenêtre -> élément à montrer
    fait: Callable = None     # fenêtre -> vrai quand le geste est accompli ; None : bouton « Suite »


@dataclass
class Lecon:
    nom: str
    resume: str
    ouvrir: Callable
    pas: list


def _titre_visible(w):
    return exemples.TITRE[0] + 4 <= w.i <= exemples.TITRE[1] - 4 and not w.lecture and w.i == w.i_vue


LECONS = {
    "photo": Lecon("Effacer un objet d'une photo", "1 minute, sur une plage d'exemple", lambda w: w.exemple(), [
        Pas("Un cône de chantier gâche cette plage. Nous allons le faire disparaître. <b>Cliquez sur une bande orange du cône.</b>",
            lambda w: w.toile, lambda w: bool(w.objet.cles) and not w.cherche),
        Pas("La couleur montre ce qui va être effacé. Si elle ne couvre qu'une partie du cône, choisissez <b>« Objet entier »</b> en haut de l'image, ou cliquez sur les parties oubliées.",
            lambda w: w.f_tailles if w.f_tailles.isVisible() else w.toile),
        Pas("Tout le cône est couvert ? <b>Appuyez sur « Effacer ».</b>", lambda w: w.b_effacer, lambda w: w.modifie > 0 and not w.occupe),
        Pas("Le décor s'est refermé derrière lui. Pour voir la différence, <b>cochez « Comparer avant et après ».</b>", lambda w: w.c_comparer,
            lambda w: w.c_comparer.isChecked()),
        Pas("<b>Faites glisser la ligne blanche</b> sur l'image : à gauche l'original, à droite le résultat.", lambda w: w.toile),
        Pas("C'est tout. Avec vos photos, il ne reste qu'à <b>enregistrer une copie</b>. L'original n'est jamais modifié. En cas d'erreur, la flèche « Annuler » revient en arrière.",
            lambda w: w.b_enregistrer),
    ]),
    "titre": Lecon("Effacer un titre d'une vidéo", "2 minutes, sur un extrait d'exemple", lambda w: w.exemple_video(), [
        Pas("Dans cet extrait, un titre s'affiche un moment. <b>Appuyez sur Lecture</b> pour le voir passer.", lambda w: w.b_lire,
            lambda w: w.i > exemples.TITRE[0] + 6),
        Pas("<b>Cliquez dans la barre de temps</b>, vers le milieu, pour vous arrêter sur une image où le titre est bien visible.", lambda w: w.frise, _titre_visible),
        Pas("Pour un texte, le meilleur outil est le cadre. <b>Choisissez « Cadre ».</b>", lambda w: w.b_outils["rect"], lambda w: w.p["outil"] == "rect"),
        Pas("<b>Tracez un cadre autour des deux lignes du titre</b>, un peu plus large que le texte.", lambda w: w.toile,
            lambda w: not w.cherche and w.incruste(w.objet) is not None),
        Pas("Le titre est reconnu. Les <b>deux poignées rouges</b> se sont placées seules sur le moment où il apparaît et celui où il disparaît.", lambda w: w.frise),
        Pas("Avant de tout traiter, voyons le résultat sur une seconde. <b>Appuyez sur « Essayer sur une seconde ».</b>", lambda w: w.b_essayer,
            lambda w: bool(w.resultat) and not w.occupe),
        Pas("À gauche de la ligne, l'original. À droite, le résultat. <b>Faites-la glisser.</b> Si cela ne convient pas, un bouton propose des solutions.", lambda w: w.toile),
        Pas("Tout va bien ? <b>Appuyez sur « Tout effacer ».</b>", lambda w: w.b_tout,
            lambda w: bool(w.resultat) and not w.resultat.get("essai") and not w.occupe),
        Pas("Bravo ! Avec vos vidéos, il ne reste qu'à <b>enregistrer</b>. Et s'il y a beaucoup de titres, le bouton « Chercher les textes » les trouve d'un coup.",
            lambda w: w.b_enregistrer),
    ]),
}


class Voile(QWidget):
    """Entoure d'un trait l'élément dont parle la leçon, sans gêner la souris."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.r = None

    def paintEvent(self, _):
        if self.r is not None:
            q = QPainter(self)
            q.setRenderHint(QPainter.Antialiasing)
            r = QRectF(self.r).adjusted(1.5, 1.5, -1.5, -1.5)
            q.setPen(QPen(St.teinte("#ffffff", 200), 6))
            q.drawRoundedRect(r, 10, 10)
            q.setPen(QPen(QColor(St.ROUGE), 3))
            q.drawRoundedRect(r, 10, 10)


class Bulle(QFrame):
    """Une leçon en cours : elle attend que chaque geste soit fait."""
    finie = Signal()

    def __init__(self, w, cle):
        super().__init__(w.centralWidget(), objectName="bulle")
        self.w, self.lecon, self.k, self.version = w, LECONS[cle], 0, w.version
        self.voile = Voile(w.centralWidget())
        self.setFixedWidth(330)
        v = QVBoxLayout(self)
        v.setContentsMargins(18, 14, 18, 14)
        v.setSpacing(9)
        self.l_n = QLabel(objectName="bullen")
        self.l_t = QLabel(wordWrap=True)
        h = QHBoxLayout()
        self.b_quitter = bouton("Quitter la leçon", "lienclair", self.fermer)
        self.b_suite = bouton("Suite", "petit", self.suite)
        h.addWidget(self.b_quitter)
        h.addStretch()
        h.addWidget(self.b_suite)
        v.addWidget(self.l_n)
        v.addWidget(self.l_t)
        v.addLayout(h)
        self.t = QTimer(self, interval=200)
        self.t.timeout.connect(self.battre)
        self.t.start()
        self._montrer()

    @property
    def pas(self):
        return self.lecon.pas[self.k]

    def _montrer(self):
        n = len(self.lecon.pas)
        self.l_n.setText(f"{self.lecon.nom} : {self.k + 1} sur {n}")
        self.l_t.setText(self.pas.texte)
        self.b_suite.setVisible(self.pas.fait is None)
        self.b_suite.setText("Terminer" if self.k == n - 1 else "Suite")
        self.b_quitter.setVisible(self.k < n - 1)
        self._placer()

    def suite(self):
        if self.k == len(self.lecon.pas) - 1:
            return self.fermer()
        self.k += 1
        self._montrer()

    def battre(self):
        w = self.w
        if w.version != self.version and self.k and w.type != "image" or not w.type or not w.fichier_exemple:
            return self.fermer()
        if self.pas.fait is not None and self.pas.fait(w):
            return self.suite()
        self._placer()

    def _placer(self):
        c, w = self.parentWidget(), self.w
        vis = not w.occupe
        self.setVisible(vis)
        e = self.pas.cible(w) if self.pas.cible else None
        if not vis or e is None or not e.isVisible():
            self.voile.hide()
            e = e if vis and e is not None and e.isVisible() else w.toile
        r = QRect(e.mapTo(c, QPoint(0, 0)), e.size())
        self.adjustSize()
        l, h = self.width(), max(self.sizeHint().height(), self.layout().heightForWidth(self.width()))
        self.setFixedHeight(h)
        if e is w.toile:  # grande zone : la bulle se met dans un coin, sans cacher le sujet
            p = QPoint(r.left() + 14, r.bottom() - h - 14)
        elif r.right() < c.width() * 0.25:
            p = QPoint(r.right() + 14, r.center().y() - h // 2)
        elif r.left() - l - 14 > 0:
            p = QPoint(r.left() - l - 14, r.center().y() - h // 2)
        elif r.top() - h - 14 > 0:
            p = QPoint(r.center().x() - l // 2, r.top() - h - 14)
        elif r.right() + l + 14 < c.width():
            p = QPoint(r.right() + 14, r.center().y() - h // 2)
        else:
            p = QPoint(r.center().x() - l // 2, r.bottom() + 14)
        p.setX(max(10, min(c.width() - l - 10, p.x())))
        p.setY(max(10, min(c.height() - h - 10, p.y())))
        if vis:
            self.move(p)
            self.voile.setGeometry(c.rect())
            q = r.adjusted(-5, -5, 5, 5).intersected(c.rect()) if e is not w.toile else r.adjusted(3, 3, -3, -3)
            if q != self.voile.r or not self.voile.isVisible():
                self.voile.r = q
                self.voile.update()
            self.voile.show()
            self.voile.raise_()
            self.raise_()

    def fermer(self):
        self.t.stop()
        self.voile.hide()
        self.hide()
        self.finie.emit()
        self.voile.deleteLater()
        self.deleteLater()
