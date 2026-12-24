"""Fenêtre principale."""
import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PySide6.QtCore import QObject, QPoint, QSettings, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFontMetrics, QGuiApplication, QIcon, QImage, QKeySequence, QPainter, QPixmap
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QMainWindow, QMessageBox,
                               QProgressBar, QPushButton, QScrollArea, QSizePolicy, QSlider, QStackedWidget, QToolButton, QVBoxLayout, QWidget)

from . import __version__
from . import photo as Ph
from . import style as St
from .guide import POURQUOI, Etapes, Fiche, Guide, Visite
from .image import Refus, redim, redim_masque
from .service import Service, deballer
from .video import MAX_IMAGES
from .vues import Defileur, Demo, Frise, Toile, Vignettes, teinter, vers_qimage

VIDEOS = "mp4 mov m4v mkv webm avi mts m2ts ts wmv mpg mpeg 3gp flv".split()
OUTILS = [("clic", "Clic", "S", "Clic : l'objet sous la souris est reconnu"), ("pinceau", "Pinceau", "B", "Pinceau : peindre la zone à effacer"),
          ("gomme", "Gomme", "E", "Gomme : retirer une partie de la sélection"), ("rect", "Cadre", "R", "Cadre : tout effacer dans un rectangle. Dans une vidéo, un titre ou une étiquette encadrés sont reconnus tout seuls"),
          ("lasso", "Lasso", "L", "Lasso : entourer à main levée"), ("main", "Déplacer", "H", "Déplacer la vue")]
AIDES = {"clic": "Cliquez sur l'objet à effacer, ou encadrez-le", "pinceau": "Peignez l'objet à effacer",
         "gomme": "Rien à gommer ici : désignez d'abord l'objet avec Clic, Pinceau, Cadre ou Lasso",
         "rect": "Tracez un cadre à effacer", "lasso": "Entourez l'objet à effacer", "main": ""}
ETAPES = {"lecture": "Lecture du passage", "suivi": "Suivi de l'objet", "camera": "Analyse du mouvement de la caméra", "fond": "Reconstruction du décor",
          "ecriture": "Écriture de la vidéo", "effacement": "Reconstruction du décor", "retour": "Suivi de l'objet vers le début du passage",
          "rendu": "Reconstruction du décor et écriture de la vidéo", "logo": "Étude du logo"}
DEFAUTS = {"outil": "clic", "taille": 40, "marge": 6, "margeVideo": 11, "qualite": "soigne", "sortie": "tout", "son": True, "explications": True}


def touche(t):
    return "⌘" + t if sys.platform == "darwin" else "Ctrl+" + t


def duree(s):
    s = round(s)
    return f"{s} s" if s < 60 else f"{s // 60} min {s % 60:02d}" if s < 3600 else f"{s // 3600} h {s % 3600 // 60:02d}"


def duree_passage(s):
    return f"{s:.1f} s".replace(".", ",") if s < 60 else duree(s)


def horloge(s):
    s = round(s * 10) / 10
    return f"{int(s // 60)}:{s % 60:04.1f}".replace(".", ",")


def libre(p):
    """Un nom qui n'écrase aucun fichier."""
    p, n = Path(p), 2
    q = p
    while q.exists():
        q, n = p.with_name(f"{p.stem}_{n}{p.suffix}"), n + 1
    return q


def montrer_dans_dossier(p):
    if sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(p)])
    elif sys.platform == "win32":
        subprocess.Popen(f'explorer /select,"{p}"')
    else:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(p).parent)))


@dataclass
class Objet:
    id: int
    couleur: str
    fixe: bool = False
    cles: dict = field(default_factory=dict)   # numéro d'image -> masque posé à la main
    piste: tuple = None                        # (première image, masques emballés)
    a_jour: bool = False
    auto: bool = False                         # « fixe » a été choisi par l'application, en reconnaissant un logo
    inc: dict = None                           # texte ou étiquette incrustés : {a, b, encre, i, m}, donnés par l'examen de la zone

    @property
    def nom(self):
        return f"Objet {self.id}"


class Pont(QObject):
    recu = Signal(object)


class Elide(QLabel):
    """Texte raccourci au milieu quand la place manque."""

    def __init__(self):
        super().__init__()
        self.tout = ""
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.setMinimumWidth(40)

    def mettre(self, t):
        self.tout = t
        self.resizeEvent(None)

    def resizeEvent(self, _):
        self.setText(QFontMetrics(self.font()).elidedText(self.tout, Qt.ElideMiddle, max(20, self.width() - 4)))


def bouton(texte, genre=None, clic=None, bulle=None, ic=None):
    b = QPushButton(texte)
    if genre:
        b.setProperty("genre", genre)
    if ic:
        b.setIcon(St.icone(ic))
    if clic:
        b.clicked.connect(lambda: clic())
    if bulle:
        b.setToolTip(bulle)
    b.setCursor(Qt.PointingHandCursor)
    return b


def outil(ic, nom, clic=None, cote=22):
    b = QToolButton()
    b.setIcon(St.icone(ic, cote=cote))
    b.setIconSize(QSize(cote, cote))
    b.setToolTip(nom)
    b.setAccessibleName(nom)
    if clic:
        b.clicked.connect(lambda: clic())
    b.setCursor(Qt.PointingHandCursor)
    return b


def titre(t):
    l = QLabel(t)
    l.setProperty("titre", "1")
    return l


class Segment(QFrame):
    change = Signal(str)

    def __init__(self, choix, nom):
        super().__init__()
        self.setObjectName("segment")
        self.setAccessibleName(nom)
        l = QHBoxLayout(self)
        l.setContentsMargins(3, 3, 3, 3)
        l.setSpacing(3)
        self.g, self.b = QButtonGroup(self), {}
        for v, t in choix:
            b = QPushButton(t)
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=0, v=v: self.change.emit(v))
            self.g.addButton(b)
            l.addWidget(b, 1)
            self.b[v] = b

    def mettre(self, v):
        self.b[v].setChecked(True)


class Curseur(QWidget):
    change = Signal(int)

    def __init__(self, nom, a, b, unite=""):
        super().__init__()
        l = QGridLayout(self)
        l.setContentsMargins(0, 0, 0, 0)
        self.s, self.v, self.unite = QSlider(Qt.Horizontal), QLabel(), unite
        self.s.setRange(a, b)
        self.s.setAccessibleName(nom)
        self.v.setObjectName("discret")
        l.addWidget(QLabel(nom), 0, 0)
        l.addWidget(self.v, 0, 1, Qt.AlignRight)
        l.addWidget(self.s, 1, 0, 1, 2)
        self.s.valueChanged.connect(self._change)

    def _change(self, v):
        self.v.setText(f"{v}{self.unite}")
        self.change.emit(v)

    def mettre(self, v):
        self.s.blockSignals(True)
        self.s.setValue(int(v))
        self.v.setText(f"{int(v)}{self.unite}")
        self.s.blockSignals(False)


class Fenetre(QMainWindow):
    def __init__(self, reglages=None, journal=None):
        super().__init__()
        self.setWindowTitle("Disparitor")
        self.setAcceptDrops(True)
        self.resize(1240, 800)
        self.setMinimumSize(900, 600)
        self.reglages = reglages or QSettings("Disparitor", "Disparitor")
        self.p = {}
        for k, d in DEFAUTS.items():
            try:
                self.p[k] = self.reglages.value(k, d, type(d))
            except (TypeError, ValueError):
                self.p[k] = d
        if self.p["outil"] not in AIDES:
            self.p["outil"] = "clic"
        self.dossier = Path(tempfile.mkdtemp(prefix="disparitor-"))
        self.type = self.photo = self.defileur = self.vig = self.resultat = None
        self.vigs = []
        self.chemin, self.nom, self.occupe, self.cherche, self.lecture = None, "", False, False, False
        self.examen = False
        self.objets, self.actif, self.hist, self.futur = [], 0, [], []
        self.i = self.a = self.b = self.version = self.modifie = 0
        self.ts, self.q_brut, self.q_avant, self.candidats, self.enregistre = [0.0], None, None, None, True
        self.attentes, self.chutes, self.travail_num = {}, [], None
        self.guide = self.visite = None
        self.debut_travail = 0.0
        self._construire()
        g = self.reglages.value("geometrie")
        if g:
            self.restoreGeometry(g)
        self._expliquer(self.p["explications"])
        self._montrer_recents()
        pont = self.pont = Pont()
        pont.recu.connect(self._recevoir, Qt.QueuedConnection)

        def transmettre(*m):
            try:
                pont.recu.emit(m)
            except RuntimeError:
                pass  # la fenêtre vient d'être fermée
        self.service = Service(transmettre, journal)
        self.demander("prechauffer")
        self.anticipe = QTimer(self, singleShot=True, interval=450)
        self.anticipe.timeout.connect(self._anticiper)
        self.garde = QTimer(self, singleShot=True, interval=5000)
        self.garde.timeout.connect(self._forcer_arret)
        self.actualiser()

    # ---------- Construction ----------

    def _construire(self):
        c = QWidget(objectName="corps")
        self.setCentralWidget(c)
        v = QVBoxLayout(c)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        v.addWidget(self._barre())
        self.pages = QStackedWidget()
        self.pages.addWidget(self._accueil())
        self.pages.addWidget(self._atelier())
        v.addWidget(self.pages, 1)

    def _barre(self):
        f = QFrame(objectName="barre")
        l = QHBoxLayout(f)
        l.setContentsMargins(14, 8, 14, 8)
        m = QPushButton(" Disparitor", objectName="marque")
        m.setIcon(St.logo(30))
        m.setIconSize(QSize(30, 30))
        m.setToolTip("Revenir à l'accueil")
        m.clicked.connect(lambda: self.accueil())
        self.l_fichier = Elide()
        self.l_fichier.setObjectName("fichier")
        self.b_annuler, self.b_refaire = outil("annuler", f"Annuler ({touche('Z')})", self.annuler), outil("refaire", f"Rétablir ({touche('Maj+Z')})", self.refaire)
        self.b_ouvrir = bouton("Ouvrir un fichier", clic=self.choisir)
        self.etapes = Etapes()
        self.etapes.choisie.connect(lambda: self.ouvrir_guide(0))
        self.b_guide = bouton("Guide", clic=self.ouvrir_guide, bulle="Premiers pas, recettes, dépannage et raccourcis (F1 ou ?)", ic="aide")
        for w in (m, self.l_fichier, self.etapes, self.b_annuler, self.b_refaire, self.b_ouvrir, self.b_guide):
            l.addWidget(w)
        l.setSpacing(10)
        return f

    def _accueil(self):
        f = QWidget(objectName="accueil")
        l = QHBoxLayout(f)
        l.setContentsMargins(56, 30, 44, 40)
        l.setSpacing(48)
        g = QVBoxLayout()
        g.setSpacing(18)
        t = QLabel("Faites disparaître ce qui gêne", objectName="titre", wordWrap=True)
        i = QLabel("Un passant, un poteau, une date incrustée : cliquez dessus et le décor se referme derrière, sur une photo, une vidéo "
                   "entière ou juste un passage. Le logo d'une chaîne est repéré tout seul et retiré de tout le film.", objectName="intro", wordWrap=True)
        self.depot = d = QPushButton(objectName="depot")
        d.setCursor(Qt.PointingHandCursor)
        d.setMinimumHeight(132)
        d.setAccessibleName("Choisir une photo ou une vidéo")
        d.clicked.connect(lambda: self.choisir())
        dl = QVBoxLayout(d)
        for texte, nom in (("Choisir une photo ou une vidéo", "depotTitre"), ("ou glisser le fichier ici, ou coller une image", "discret")):
            q = QLabel(texte, objectName=nom, alignment=Qt.AlignCenter)
            q.setAttribute(Qt.WA_TransparentForMouseEvents)
            dl.addWidget(q, 0, Qt.AlignCenter)
        dl.setSpacing(2)
        dl.insertStretch(0)
        dl.addStretch()
        n = QLabel(f"Tout se passe sur votre ordinateur : vos fichiers ne sont envoyés nulle part. Version {__version__}.", objectName="discret",
                   wordWrap=True)
        pas = QHBoxLayout()
        pas.setSpacing(20)
        for k, x in enumerate(("Ouvrez une photo\nou une vidéo", "Montrez ce\nqui gêne", "Effacez, vérifiez,\nenregistrez"), 1):
            h = QHBoxLayout()
            h.setSpacing(9)
            c = QLabel(str(k), objectName="pastille", alignment=Qt.AlignCenter)
            c.setFixedSize(26, 26)
            h.addWidget(c)
            h.addWidget(QLabel(x, objectName="pasTexte"))
            pas.addLayout(h)
        pas.addStretch()
        liens = QHBoxLayout()
        liens.setSpacing(24)
        self.b_visite = bouton("Visite guidée (1 minute)", "lien" if self.reglages.value("visite", False, bool) else "petit", self.visiter,
                               "Ouvre la photo d'exemple et montre où tout se trouve")
        for w in (bouton("Essayer avec un exemple", "lien", self.exemple), self.b_visite, bouton("Ouvrir le guide", "lien", self.ouvrir_guide)):
            liens.addWidget(w, 0, Qt.AlignVCenter)
        liens.addStretch()
        self.g_recents = QWidget()
        self.l_recents = QVBoxLayout(self.g_recents)
        self.l_recents.setContentsMargins(0, 4, 0, 0)
        self.l_recents.setSpacing(0)
        g.addStretch()
        g.addWidget(t)
        g.addWidget(i)
        g.addLayout(pas)
        g.addWidget(d)
        g.addWidget(n)
        g.addLayout(liens)
        g.addWidget(self.g_recents)
        g.addStretch()
        self.demo = Demo()
        l.addLayout(g, 10)
        l.addWidget(self.demo, 11)
        return f

    def _atelier(self):
        f = QWidget(objectName="page")
        l = QHBoxLayout(f)
        l.setContentsMargins(0, 0, 0, 0)
        l.setSpacing(0)
        # outils
        self.f_outils = o = QFrame(objectName="outils")
        ol = QVBoxLayout(o)
        ol.setContentsMargins(7, 10, 7, 10)
        self.b_outils = {}
        grp = QButtonGroup(self)
        for k, n, t, bulle in OUTILS:
            b = QToolButton(text=n, checkable=True)
            b.setIcon(St.icone(k, actif="#ffffff", cote=24))
            b.setIconSize(QSize(24, 24))
            b.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            b.setToolTip(f"{bulle} ({t})")
            b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=0, k=k: self.choisir_outil(k))
            b.installEventFilter(self)
            grp.addButton(b)
            ol.addWidget(b)
            self.b_outils[k] = b
        ol.addStretch()
        l.addWidget(o)
        # scène
        m = QVBoxLayout()
        m.setSpacing(0)
        self.f_consigne = c = QFrame(objectName="consigne")
        c.setFixedHeight(54)
        cl = QHBoxLayout(c)
        cl.setContentsMargins(14, 5, 14, 5)
        cl.setSpacing(12)
        self.l_num, self.l_consigne = QLabel(objectName="etapeNum"), QLabel(wordWrap=True)
        self.l_consigne.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)  # un long texte n'élargit jamais la fenêtre
        self.l_consigne.setAccessibleName("Consigne")
        cl.addWidget(self.l_num, 0, Qt.AlignVCenter)
        cl.addWidget(self.l_consigne, 1)
        m.addWidget(c)
        self.toile = Toile()
        self.toile.clic.connect(self.cliquer)
        self.toile.encadre.connect(self.encadrer)
        self.toile.peint.connect(self._peint)
        self.toile.zoome.connect(lambda z: self.b_zoom.setText(f"{z} %"))
        m.addWidget(self.toile, 1)
        m.addWidget(self._temps())
        l.addLayout(m, 1)
        self._flottants()
        l.addWidget(self._panneau())
        self.fiche = Fiche(f)
        self.t_fiche = QTimer(self, singleShot=True, interval=450)  # la souris s'attarde sur un outil : sa fiche s'ouvre
        self.t_fiche.timeout.connect(lambda: self._montrer_fiche(self.survol))
        self.survol = None
        return f

    def _flottants(self):
        T = self.toile
        self.f_zoom = z = QFrame(T, objectName="flottant")
        zl = QHBoxLayout(z)
        zl.setContentsMargins(3, 3, 3, 3)
        zl.setSpacing(0)
        self.b_zoom = bouton("100 %", "petit", T.ajuster, "Ajuster à la fenêtre (0)")
        self.b_zoom.setMinimumWidth(66)
        for w in (outil("moins", "Réduire (-)", lambda: T.zoomer(1 / 1.3), 18), self.b_zoom, outil("plus", "Agrandir (+)", lambda: T.zoomer(1.3), 18)):
            zl.addWidget(w)
        self.f_tailles = t = QFrame(T, objectName="flottant")
        tl = QHBoxLayout(t)
        tl.setContentsMargins(12, 6, 6, 6)
        tl.addWidget(QLabel("Sélection :"))
        self.s_tailles = Segment([("0", "Détail"), ("1", "Partie"), ("2", "Objet entier")], "Étendue de la sélection")
        self.s_tailles.change.connect(lambda v: self._retenir(int(v), False))
        for b in self.s_tailles.b.values():
            b.setMinimumWidth(b.fontMetrics().horizontalAdvance(b.text()) + 34)
        tl.addWidget(self.s_tailles)
        self.l_aide = QLabel(T, objectName="aide")
        self.l_aide.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.f_annonce = a = QFrame(T, objectName="annonce")
        al = QHBoxLayout(a)
        al.setContentsMargins(18, 10, 8, 10)
        self.l_annonce = QLabel(wordWrap=True)
        self.b_annonce = bouton("", "petit")
        self.b_annonce.clicked.connect(lambda: self._agir_annonce())
        x = outil("croix", "Fermer", a.hide, 18)
        x.setIcon(St.icone("croix", "#ffffff", 18))
        al.addWidget(self.l_annonce, 1)
        al.addWidget(self.b_annonce)
        al.addWidget(x)
        self.t_annonce = QTimer(self, singleShot=True)
        self.t_annonce.timeout.connect(a.hide)
        self.f_travail = w = QFrame(T, objectName="travail")
        w.setFixedWidth(400)
        wl = QVBoxLayout(w)
        wl.setContentsMargins(24, 20, 24, 20)
        wl.setSpacing(10)
        self.l_apercu = QLabel(alignment=Qt.AlignCenter)
        self.l_etape = titre("")
        self.barre = QProgressBar(textVisible=False)
        self.barre.setAccessibleName("Avancement")
        self.l_detail = QLabel(objectName="discret")
        self.l_pourquoi = QLabel(objectName="note", wordWrap=True)
        self.l_pourquoi.setMinimumHeight(34)
        self.l_pourquoi.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.b_arreter = bouton("Arrêter", clic=self.arreter, bulle="Échap")
        for q in (self.l_apercu, self.l_etape, self.barre, self.l_detail, self.l_pourquoi, self.b_arreter):
            wl.addWidget(q)
        for q in (t, a, w):
            q.hide()
        T.installEventFilter(self)

    def _temps(self):
        self.f_temps = f = QFrame(objectName="temps")
        v = QVBoxLayout(f)
        v.setContentsMargins(12, 8, 12, 6)
        v.setSpacing(2)
        h = QHBoxLayout()
        self.b_lire = outil("lire", "Lire (espace)", self.lire)
        self.b_lire.setObjectName("lire")
        self.l_temps, self.l_passage = QLabel(), QLabel(objectName="discret")
        h.addWidget(outil("avant", "Image précédente (←)", lambda: self.pas(-1)))
        h.addWidget(self.b_lire)
        h.addWidget(outil("apres", "Image suivante (→)", lambda: self.pas(1)))
        h.addWidget(self.l_temps)
        self.frise = Frise()
        self.b_loupes = [outil("moins", "Voir plus large dans la barre de temps (molette)", lambda: self.frise.zoomer(2), 18),
                         outil("plus", "Zoomer dans la barre de temps (molette)", lambda: self.frise.zoomer(0.5), 18),
                         outil("cadrer", "Zoomer sur le passage à traiter", self.frise.cadrer_passage, 18),
                         outil("etendre", "Voir toute la vidéo", self.frise.tout_voir, 18)]
        h.addStretch()
        h.addWidget(self.l_passage)
        self.b_debut = bouton("Début ici", "petit", lambda: self.borner("a", self.i), "Le passage à traiter commence sur l'image affichée (touche I)")
        self.b_fin = bouton("Fin ici", "petit", lambda: self.borner("b", self.i), "Le passage à traiter finit sur l'image affichée (touche O)")
        h.addWidget(self.b_debut)
        h.addWidget(self.b_fin)
        v.addLayout(h)
        self.frise.deplacee.connect(self.aller)
        self.frise.bornee.connect(self._borner_glisse)
        self.t_vignettes = QTimer(self, singleShot=True, interval=220)
        self.t_vignettes.timeout.connect(self._vignettes)
        self.frise.vue.connect(self._vue_changee)
        h, g = QHBoxLayout(), QGridLayout()
        h.setSpacing(6)
        g.setSpacing(4)
        for k, b in enumerate(self.b_loupes):  # les loupes, en carré au bout de la barre
            b.setFixedSize(28, 28)
            g.addWidget(b, k // 2, k % 2)
        h.addWidget(self.frise, 1)
        h.addLayout(g)
        h.setAlignment(g, Qt.AlignBottom)
        v.addLayout(h)
        return f

    def _panneau(self):
        f = QFrame(objectName="panneau")
        f.setFixedWidth(318)
        v = QVBoxLayout(f)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        s = QScrollArea(widgetResizable=True, horizontalScrollBarPolicy=Qt.ScrollBarAlwaysOff)
        w = QWidget(objectName="page")
        s.setWidget(w)
        l = QVBoxLayout(w)
        l.setContentsMargins(18, 14, 18, 12)
        l.setSpacing(17)

        def conseil(w, texte=""):
            """Un réglage et, juste dessous, une ligne qui dit à quoi il sert."""
            g, n = QWidget(), QLabel(texte, objectName="note", wordWrap=True)
            k = QVBoxLayout(g)
            k.setContentsMargins(0, 0, 0, 0)
            k.setSpacing(3)
            k.addWidget(w)
            k.addWidget(n)
            self.conseils.append(n)
            return g, n
        self.conseils = []

        def bloc(nom, *enfants):
            g = QWidget()
            k = QVBoxLayout(g)
            k.setContentsMargins(0, 0, 0, 0)
            k.setSpacing(9)
            k.addWidget(titre(nom))
            for e in enfants:
                k.addWidget(e) if isinstance(e, QWidget) else k.addLayout(e)
            l.addWidget(g)
            return g
        # objets
        self.liste = QVBoxLayout()
        self.liste.setSpacing(6)
        self.b_objet = bouton("Ajouter un autre objet", "petit", self.ajouter_objet, ic="plus")
        self.s_mouvement = Segment([("suivi", "Il bouge"), ("fixe", "Il reste fixe à l'écran")], "Mouvement de l'objet")
        self.s_mouvement.b["fixe"].setToolTip("Logo, date, titre ou texte incrusté : toujours au même endroit de l'image. "
                                              "Un titre ou une étiquette encadrés sont reconnus tout seuls.")
        self.s_mouvement.layout().setStretch(1, 2)
        self.s_mouvement.change.connect(self._mouvement)
        self.b_suivre = bouton("Vérifier le suivi", clic=self.verifier_suivi, bulle="Suit l'objet sans rien effacer, pour contrôler la zone colorée avant de lancer")
        g_mouvement, self.n_mouvement = conseil(self.s_mouvement)
        self.g_objets = bloc("Objets à effacer", self.liste, self.b_objet, g_mouvement, self.b_suivre)
        # réglages
        self.c_taille = Curseur("Taille du pinceau", 4, 200, " px")
        self.c_taille.change.connect(lambda x: self._regler("taille", x))
        self.c_marge = Curseur("Marge autour de l'objet", 0, 30)
        self.c_marge.setToolTip("À augmenter s'il reste un liseré ou une ombre")
        self.c_marge.change.connect(lambda x: self._regler("margeVideo" if self.type == "video" else "marge", x))
        self.s_qualite = Segment([("soigne", "Soignée"), ("rapide", "Rapide")], "Qualité")
        self.s_qualite.change.connect(lambda x: self._regler("qualite", x))
        self.c_change = QCheckBox("Le décor change sans arrêt")
        self.c_change.setToolTip("À cocher pour l'eau, la foule ou un écran : chaque image est alors reconstruite seule")
        self.b_vider = bouton("Vider la sélection", "lien", self.vider)
        g_marge, _ = conseil(self.c_marge, "À augmenter s'il reste un liseré ou une ombre.")
        g_qualite, self.n_qualite = conseil(self.s_qualite)
        self.g_reglages = bloc("Réglages", self.c_taille, g_marge, QLabel("Qualité"), g_qualite, self.c_change, self.b_vider)
        # fichier final
        self.s_sortie = Segment([("tout", "Vidéo entière"), ("passage", "Passage seul")], "Vidéo à enregistrer")
        self.s_sortie.change.connect(lambda x: (self._regler("sortie", x), self._barre_temps()))
        self.c_son = QCheckBox("Garder le son", checked=self.p["son"])
        self.c_son.toggled.connect(lambda x: self._regler("son", x))
        self.l_sortie = QLabel(objectName="discret", wordWrap=True)
        g_sortie, self.n_sortie = conseil(self.s_sortie)
        self.g_sortie = bloc("Fichier final", g_sortie, self.l_sortie, self.c_son)
        # résultat
        self.l_resultat = QLabel(wordWrap=True)
        self.b_retour = bouton("Revenir à la sélection", clic=self.retour)
        self.b_lecteur = bouton("Ouvrir dans le lecteur vidéo", clic=lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.resultat["chemin"]))),
                                bulle="Pour écouter le résultat avec le son")
        self.g_resultat = bloc("Résultat", self.l_resultat, self.b_lecteur, self.b_retour,
                               bouton("Le résultat ne convient pas ?", "lien", lambda: self.ouvrir_guide(3)))
        l.addStretch()
        v.addWidget(s, 1)
        self.defilant = s
        # pied
        self.f_pied = p = QFrame(objectName="pied")
        pl = QVBoxLayout(p)
        pl.setContentsMargins(18, 14, 18, 16)
        pl.setSpacing(10)
        self.c_comparer = QCheckBox("Comparer avant et après")
        self.c_comparer.toggled.connect(lambda _: self.afficher())
        self.b_effacer = bouton("Effacer", "rouge", self.effacer, "Entrée")
        self.b_enregistrer = bouton("Enregistrer…", "bleu", self.enregistrer, touche("S"))
        for q in (self.c_comparer, self.b_effacer, self.b_enregistrer):
            pl.addWidget(q)
        v.addWidget(p)
        return f

    def eventFilter(self, o, e):
        t = e.type()
        if "fiche" not in self.__dict__:  # la fenêtre est encore en construction
            return False
        if o is self.toile:
            if t == e.Type.Resize:
                self.f_consigne.setFixedHeight(54 if o.width() >= 700 else 72)  # fenêtre étroite : la consigne tient sur trois lignes
                self._placer()
            elif t == e.Type.MouseButtonPress:
                self.fiche.hide()  # le geste commence : la fiche de l'outil s'efface
        elif t == e.Type.Enter:
            self.survol = next((k for k, b in self.b_outils.items() if b is o), None)
            self.t_fiche.start()
        elif t == e.Type.Leave:
            self.t_fiche.stop()
            if not self.fiche.minuteur.isActive():
                self.fiche.hide()
        return super().eventFilter(o, e)

    def _placer(self):
        T, m = self.toile, 14
        L, H = T.width(), T.height()
        for w in (self.f_zoom, self.f_tailles, self.l_aide, self.f_travail):
            w.adjustSize()
        self.f_zoom.move(L - self.f_zoom.width() - m, H - self.f_zoom.height() - m)
        self.l_aide.move((L - self.l_aide.width()) // 2, m)
        self.f_tailles.move((L - self.f_tailles.width()) // 2, m)
        self.f_travail.move((L - self.f_travail.width()) // 2, max(0, (H - self.f_travail.height()) // 2))
        l = min(640, L - 2 * m)
        self.f_annonce.setFixedWidth(l)
        self.f_annonce.setFixedHeight(max(52, self.f_annonce.layout().heightForWidth(l)))
        self.f_annonce.move((L - l) // 2, H - self.f_annonce.height() - 66)
        self.f_annonce.raise_()

    # ---------- Dialogue avec le calcul ----------

    def demander(self, action, *args, ok=None, ko=None):
        n = self.service.demander(action, *args)
        self.attentes[n] = ok, ko
        return n

    def _recevoir(self, m):
        genre, *r = m
        if genre == "progres":
            if self.occupe:
                self._progres(*r)
        elif genre == "apercu":
            if self.occupe:
                p = QPixmap.fromImage(vers_qimage(r[0])).scaled(352 * 2, 220 * 2, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                p.setDevicePixelRatio(2)
                neuf = self.l_apercu.isHidden()
                self.l_apercu.setPixmap(p)
                self.l_apercu.show()
                if neuf:
                    self._placer()
        elif genre == "tombe":
            self._tombe()
        else:
            ok, ko = self.attentes.pop(r[0], (None, None))
            if r[0] == self.travail_num:
                self._fin_travail()
            if genre == "fini":
                if ok:
                    ok(r[1])
            else:
                if ko:
                    ko()
                if genre == "refus" and (ok or ko):
                    self.annoncer(r[1])
            self.actualiser()

    def _tombe(self, message="Le calcul s'est interrompu, sans doute faute de mémoire. Votre travail est conservé : relancez, "
                             "en choisissant au besoin un passage plus court."):
        t = time.monotonic()
        self.chutes = [x for x in self.chutes if t - x < 60] + [t]
        prevenir = any(ok or ko for ok, ko in self.attentes.values())
        ko = [k for _, k in self.attentes.values() if k]
        self.attentes.clear()
        self._fin_travail()
        self.cherche = self.examen = False
        if len(self.chutes) > 4:
            self.annoncer("Le calcul ne démarre pas sur cet ordinateur. Redémarrez Disparitor ; si cela persiste, un antivirus le bloque peut-être.", 0)
        else:
            self.service.redemarrer()
            for k in ko:
                k()
            if prevenir:
                self.annoncer(message, 15000)
        self.actualiser()

    # ---------- Travail long ----------

    def _travailler(self, nom, action, *args, ok):
        self.pause()
        self.occupe = True
        self.f_tailles.hide()
        self.f_annonce.hide()
        self.l_etape.setText(nom)
        self.l_detail.setText(" ")
        self.l_pourquoi.setText("")
        self.debut_travail = time.monotonic()
        self.fiche.hide()
        self.l_apercu.hide()
        self.barre.setRange(0, 0)
        self.b_arreter.setEnabled(True)
        self.b_arreter.setText("Arrêter")
        self.service.arret.clear()
        self.travail_num = self.demander(action, *args, ok=ok)
        self.f_travail.show()
        self.f_travail.raise_()
        self.actualiser()
        self._placer()

    def _progres(self, etape, part, restant):
        self.l_etape.setText(ETAPES.get(etape, etape))
        self.l_pourquoi.setText(POURQUOI.get(etape, ""))
        self.barre.setRange(0, 1000)
        self.barre.setValue(round(part * 1000))
        if self.b_arreter.isEnabled():
            self.l_detail.setText(f"{round(part * 100)} %" + (f", encore {duree(restant)} environ" if restant and restant > 1 else ""))

    def _fin_travail(self):
        if self.occupe and time.monotonic() - self.debut_travail > 20:
            QApplication.alert(self)  # un long calcul vient de finir : la fenêtre se signale si l'on regardait ailleurs
        self.occupe, self.travail_num = False, None
        self.garde.stop()
        self.f_travail.hide()
        self.service.arret.clear()

    def arreter(self):
        if not self.occupe:
            return
        self.b_arreter.setEnabled(False)
        self.l_detail.setText("Arrêt en cours…")
        self.service.arret.set()
        self.garde.start()

    def _forcer_arret(self):
        if self.occupe:  # le calcul ne répond pas : on le remplace par un neuf
            self.attentes.clear()
            self.service.redemarrer()
            self._fin_travail()
            self.actualiser()

    def annoncer(self, texte, ms=9000, action=None):
        if self.pages.currentIndex() == 0:
            return QMessageBox.information(self, "Disparitor", texte)
        self.l_annonce.setText(texte)
        self._action_annonce = action[1] if action else None
        self.b_annonce.setText(action[0] if action else "")
        self.b_annonce.setVisible(bool(action))
        self.f_annonce.show()
        self._placer()
        self.t_annonce.stop()
        if ms:
            self.t_annonce.start(ms)

    def _agir_annonce(self):
        self.f_annonce.hide()
        if self._action_annonce:
            self._action_annonce()

    # ---------- Ouverture ----------

    def choisir(self):
        if self.occupe:
            return
        ext = " ".join(f"*.{e} *.{e.upper()}" for e in Ph.EXTENSIONS + VIDEOS)
        d = self.reglages.value("dossier", "", str)
        f, _ = QFileDialog.getOpenFileName(self, "Choisir une photo ou une vidéo", d, f"Photos et vidéos ({ext});;Tous les fichiers (*)")
        if f:
            self.reglages.setValue("dossier", str(Path(f).parent))
            self.ouvrir(f)

    def _abandonner(self):
        """Vrai si l'on peut quitter le travail affiché."""
        if self.enregistre or not (self.modifie or self.resultat):
            return True
        q = QMessageBox(QMessageBox.Question, "Disparitor", "Le résultat n'est pas enregistré.", parent=self)
        q.setInformativeText("Voulez-vous l'enregistrer avant de continuer ?")
        o = q.addButton("Enregistrer", QMessageBox.AcceptRole)
        n = q.addButton("Ne pas enregistrer", QMessageBox.DestructiveRole)
        q.addButton("Annuler", QMessageBox.RejectRole)
        q.setDefaultButton(o)
        q.exec()
        return q.clickedButton() is n or (q.clickedButton() is o and self.enregistrer())

    def ouvrir(self, f):
        if self.occupe or not self._abandonner():
            return
        f = Path(f)
        if f.suffix.lower().lstrip(".") in VIDEOS:
            return self._ouvrir_video(f)
        try:
            QGuiApplication.setOverrideCursor(Qt.WaitCursor)
            ph = Ph.ouvrir(f)
        except Refus as e:
            if f.suffix.lower().lstrip(".") in Ph.EXTENSIONS:
                return self.annoncer(str(e))
            return self._ouvrir_video(f)  # extension inconnue : peut-être une vidéo
        except MemoryError:
            return self.annoncer("Cette photo est trop grande pour la mémoire de cet ordinateur.")
        finally:
            QGuiApplication.restoreOverrideCursor()
        self._ouvrir_photo(ph, f.name, f)

    def coller(self):
        if self.occupe:
            return
        d = QGuiApplication.clipboard().mimeData()
        if d.hasUrls() and d.urls()[0].isLocalFile():
            return self.ouvrir(d.urls()[0].toLocalFile())
        im = QGuiApplication.clipboard().image()
        if not im.isNull() and self._abandonner():
            self._depuis_qimage(im, "image collée.png")

    def _depuis_qimage(self, im, nom):
        im = im.convertToFormat(QImage.Format_RGB888)
        a = np.frombuffer(im.constBits(), np.uint8).reshape(im.height(), im.bytesPerLine())[:, :im.width() * 3].reshape(im.height(), im.width(), 3).copy()
        self._ouvrir_photo(Ph.Photo(a), nom, None)

    def exemple(self):
        if self._abandonner():
            self._depuis_qimage(self.demo.rendu(0, 1440, 1200), "exemple.png")

    def _remettre(self, genre, nom, chemin, w, h):
        self.pause()
        self._fermer_video()
        if self.visite:
            self.visite.finir()
        self.fiche.hide()
        self._noter_recent(chemin)
        self.type, self.nom, self.chemin, self.W, self.H = genre, nom, chemin, w, h
        e = min(1, (1600 if genre == "image" else 960) / max(w, h))
        self.mw, self.mh = max(2, round(w * e)), max(2, round(h * e))
        self.objets, self.actif, self.hist, self.futur = [Objet(1, St.OBJETS[0])], 0, [], []
        self.i = self.i_vue = self.modifie = 0
        self.version += 1
        self.photo = self.q_brut = self.q_avant = self.resultat = None
        self.logos = []
        self.enregistre = True
        self.cherche = False
        self.f_tailles.hide()
        self.f_annonce.hide()
        self.c_comparer.setChecked(False)
        self.toile.forme = self.mh, self.mw
        self.toile.split = 0.5
        self.l_fichier.mettre(nom)
        self.pages.setCurrentIndex(1)
        self.toile.definir(w, h)
        self.toile.setFocus()

    def _ouvrir_photo(self, ph, nom, chemin):
        h, w = ph.px.shape[:2]
        if min(w, h) < 8:
            return self.annoncer("Cette image est trop petite.")
        self._remettre("image", nom, chemin, w, h)
        self.photo = ph
        self._photo_changee()
        self.q_avant = self.q_brut
        self.refaire_calques()
        self.actualiser()
        self.toile.ajuster()

    def _photo_changee(self):
        self.version += 1
        p = self.photo
        if p.alpha is None:
            self.q_brut = vers_qimage(p.px)
        else:
            a = np.dstack([p.px, p.alpha])
            self.q_brut = QImage(a.tobytes(), a.shape[1], a.shape[0], a.shape[1] * 4, QImage.Format_RGBA8888).copy()
        self.anticipe.start()

    def _ouvrir_video(self, f):
        d = Defileur(str(f))
        QGuiApplication.setOverrideCursor(Qt.WaitCursor)
        self.b_ouvrir.setEnabled(False)
        self.depot.setEnabled(False)

        def fini():
            QGuiApplication.restoreOverrideCursor()
            self.b_ouvrir.setEnabled(True)
            self.depot.setEnabled(True)
            self.attente_video = None

        def ouverte(v):
            fini()
            self._remettre("video", f.name, f, v["w"], v["h"])
            self.defileur, self.ts, self.ips, self.fin, self.a_son = d, v["ts"], v["ips"], v["fin"], v["son"]
            d.image.connect(self._image_lue)
            d.arretee.connect(self.pause)
            self.a, self.b = 0, min(len(self.ts), MAX_IMAGES) - 1
            self.c_change.setChecked(False)
            self.aller(0)
            self.refaire_calques()
            self.actualiser()
            QTimer.singleShot(0, self._vignettes)
            self._reperer_logos()

        def refusee(m):
            fini()
            d.fermer()
            self.annoncer(m)
        d.ouverte.connect(ouverte)
        d.refusee.connect(refusee)
        self.attente_video = d
        d.start()

    def _reperer_logos(self):
        """Cherche, sans bloquer, ce qui est incrusté en permanence dans la vidéo : un clic dessus le sélectionnera en entier."""
        version = self.version

        def ok(l):
            if self.version != version or self.type != "video":
                return
            self.logos = [redim_masque(deballer(e), self.mw, self.mh) for e in l if e]
            if self.logos and not (self.occupe or self.resultat or self.objet.cles):
                un = len(self.logos) == 1
                self.annoncer("J'ai repéré un logo incrusté dans cette vidéo." if un else f"J'ai repéré {len(self.logos)} logos incrustés dans cette vidéo.",
                              30000, ("Le sélectionner" if un else "Les sélectionner", self.choisir_logos))
            self.actualiser()
        self.demander("reperer", str(self.chemin), ok=ok)

    def choisir_logos(self):
        """Sélectionne d'un coup toutes les incrustations repérées, sur toute la vidéo."""
        if self.occupe or self.resultat or self.cherche or not self.logos or self.i != self.i_vue:
            return
        o = self.objet
        if o.cles and not o.fixe:
            self.ajouter_objet()
            o = self.objet
        m = np.zeros((self.mh, self.mw), np.uint8)
        for l in self.logos:
            m |= l
        self._designer_logo(m)

    def _designer_logo(self, m):
        o = self.objet
        ancien = self.masque_de(o, self.i)
        if not o.fixe:
            o.fixe = o.auto = True
        self.f_tailles.hide()
        self.poser(m if ancien is None else m | ancien)
        if (self.a, self.b) == (0, len(self.ts) - 1):
            return self.annoncer("Logo sélectionné. Lancez l'effacement.", 12000)
        a, b = self.a, self.b

        def passage_seul():
            self.borner("a", 0)
            self.borner("b", b)
            self.borner("a", a)
            self.frise.cadrer_passage()
        self.borner("a", 0)
        self.borner("b", len(self.ts) - 1)
        self.frise.tout_voir()
        self.annoncer("Logo sélectionné sur toute la vidéo. Lancez l'effacement.", 20000, ("Passage seul", passage_seul))

    def _fermer_video(self):
        self.t_vignettes.stop()
        if self.defileur is not None:
            self.defileur.blockSignals(True)
        l = [x for x in (self.vig, *self.vigs) if x is not None]
        for x in l:
            x.blockSignals(True)
            x.stop = True
        for x in l:
            x.wait(5000)
        self.vigs = []
        if self.defileur is not None:
            self.defileur.fermer()
        self.defileur = self.vig = None

    def accueil(self):
        if not self.occupe and self._abandonner():
            self.pause()
            self._fermer_video()
            self.type, self.modifie, self.resultat, self.enregistre = None, 0, None, True
            self.photo = self.q_brut = self.q_avant = None
            self.l_fichier.mettre("")
            self.fiche.hide()
            self._montrer_recents()
            self.pages.setCurrentIndex(0)
            self.actualiser()

    # ---------- Vidéo ----------

    def aller(self, i):
        if self.type != "video":
            return
        if self.lecture:
            self.pause()
        self.f_tailles.hide()
        r = self.resultat
        a, b = (r["a"], r["b"]) if r and r["extrait"] else (0, len(self.ts) - 1)
        self.i = max(a, min(b, i))
        self.defileur.aller(self.i)
        self._barre_temps(True)

    def pas(self, d):
        self.pause()
        self.aller(self.i + d)

    def lire(self):
        if self.type != "video" or self.occupe:
            return
        if self.lecture:
            self.pause()
            return self.aller(self.i)
        self.f_tailles.hide()
        a, b = self.a, self.b
        if self.resultat:
            a, b = (self.resultat["a"], self.resultat["b"]) if self.resultat["extrait"] else (0, len(self.ts) - 1)
        elif not a <= self.i <= b:
            a, b = 0, len(self.ts) - 1
        self.lecture = True
        self.defileur.lire(self.i if a <= self.i < b else a, b)
        self.b_lire.setIcon(St.icone("pause", "#ffffff"))
        self.actualiser()

    def pause(self):
        if self.lecture:
            self.lecture = False
            if self.defileur:
                self.defileur.aller(self.i)
            self.actualiser()

    def _image_lue(self, i, avant, apres):
        if self.sender() is not self.defileur or (not self.lecture and i != self.i):
            return
        self.i = self.i_vue = i
        self.q_avant, self.q_brut = (avant, apres) if self.resultat and apres is not None else (None, avant)
        self._barre_temps(True)
        self.refaire_calques()
        if not self.lecture:
            if self.p["outil"] == "gomme":
                self._aider(None)  # d'une image à l'autre, il y a ou non de quoi gommer
            self.anticipe.start()

    def _barre_temps(self, suivre=False):
        if self.type != "video":
            return
        f, r = self.frise, self.resultat
        f.i, f.a, f.b, f.editable = self.i, self.a, self.b, not r and not self.occupe
        f.etendre(*((r["a"], r["b"] - r["a"] + 1) if r and r["extrait"] else (0, len(self.ts))))
        f.reperes = [] if r else [(k, o.couleur) for o in self.objets for k in o.cles]
        if suivre:
            f.montrer(self.i)
        f.update()
        t0 = self.ts[0]
        self.l_temps.setText(f"<b>{horloge(self.ts[self.i] - t0)}</b> / {horloge(self.fin - t0)}")
        n = self.b - self.a + 1
        self.l_passage.setText("" if r else f"De {horloge(self.ts[self.a] - t0)} à {horloge(self.ts[self.b] - t0)} ({'1 image' if n == 1 else duree_passage(self.ts[self.b] - self.ts[self.a] + 1 / self.ips)})")
        self.l_passage.setToolTip(f"Le passage à traiter, entre les deux poignées rouges : {n} image{'s' if n > 1 else ''}. Maj+I et Maj+O y conduisent.")
        for k, b in enumerate(self.b_loupes):
            b.setVisible(f.tn > 60)
            b.setEnabled((f.n < f.tn, f.n > 12, f.editable and (f.a, f.b) != (f.t0, f.t0 + f.tn - 1), f.zoomee)[k])
        dehors = len(self.ts) - (self.b - self.a + 1)
        self.l_sortie.setVisible(not r and self.p["sortie"] == "tout" and dehors > 3000 and dehors / self.ips > 120)
        self.l_sortie.setText(f"Toute la vidéo ({duree(self.fin - t0)}) sera réécrite, ce qui est long. « Passage seul » n'enregistre que le passage.")

    def borner(self, quoi, i, glisse=False):
        """Place le début ("a") ou la fin ("b") du passage sur l'image i. Le passage n'a pas de longueur maximale."""
        if self.type != "video" or self.occupe or self.resultat:
            return
        dern = len(self.ts) - 1
        i = max(0, min(dern, i))
        a, b = self.a, self.b
        garde = min(b - a, MAX_IMAGES - 1)  # longueur conservée quand une borne saute par-dessus l'autre
        if quoi == "a":
            if i > b and not glisse:
                b = min(dern, i + garde)
                self.annoncer("Le passage commence maintenant ici. Allez à l'endroit où il doit finir, puis cliquez sur « Fin ici ».", 7000)
            a = min(i, b)
        else:
            if i < a and not glisse:
                a = max(0, i - garde)
                self.annoncer("Le passage finit maintenant ici. Allez à l'endroit où il doit commencer, puis cliquez sur « Début ici ».", 7000)
            b = max(i, a)
        if (a, b) != (self.a, self.b):
            self.a, self.b = a, b
            for o in self.objets:
                o.a_jour = False
            self.frise.a, self.frise.b = a, b
            if not glisse and self.frise.passage_etroit():
                self.frise.cadrer_passage()
        self._barre_temps()
        self.refaire_calques()

    def _borner_glisse(self, quoi, i):
        self.borner(quoi, i, True)
        self.aller(self.a if quoi == "a" else self.b)

    def _vue_changee(self):
        self.frise.images = []
        self.t_vignettes.start()
        self._barre_temps()

    def _vignettes(self):
        if self.type != "video":
            return
        if self.vig is not None:  # l'ancienne série s'arrête d'elle-même, sans faire attendre la fenêtre
            self.vig.stop = True
            self.vig.blockSignals(True)
            self.vigs = [x for x in self.vigs if x.isRunning()] + [self.vig]
        self._barre_temps()
        f = self.frise
        nb = max(4, round((f.width() - 24) / max(30, 54 * self.W / self.H)))
        f.images = [None] * nb
        # sans retour en arrière : une image de la vidéo d'origine par case
        self.vig = v = Vignettes(str(self.chemin), [f.debut + round((k + 0.5) / nb * (f.n - 1)) for k in range(nb)], max(160, round(120 * max(1, self.W / self.H))))

        def prete(k, im):
            if self.vig is v and k < len(f.images):
                f.images[k] = im
                f.update()
        v.prete.connect(prete)
        v.start(v.Priority.LowPriority)

    # ---------- Masques ----------

    @property
    def objet(self):
        return self.objets[self.actif]

    def masque_de(self, o, i):
        if i in o.cles:
            return o.cles[i]
        if self.type == "image" or not self.a <= i <= self.b:
            return None
        inc = self.incruste(o)
        if inc:  # une incrustation n'est à l'écran que de son apparition à sa disparition
            return inc["m"] if inc["a"] <= i <= inc["b"] else None
        if o.fixe:
            l = [k for k in sorted(o.cles) if k <= i] or sorted(o.cles)[:1]
            return o.cles[l[-1]] if l else None
        if o.piste and 0 <= i - o.piste[0] < len(o.piste[1]):
            m = deballer(o.piste[1][i - o.piste[0]])
            return None if m is None else redim_masque(m, self.mw, self.mh)
        return None

    def incruste(self, o):
        """L'incrustation reconnue dans cet objet, tant que sa sélection n'a pas été retouchée à la main."""
        inc = o.inc
        return inc if inc and len(o.cles) == 1 and o.cles.get(inc["i"]) is inc["m"] else None

    def refaire_calques(self):
        if not self.type:
            return
        self.toile.calques = []
        if not self.resultat:
            for o in self.objets:
                m = self.masque_de(o, self.i)
                if m is not None and m.any():
                    self.toile.calques.append(teinter(m, o.couleur))
            self.toile.masque, self.toile.couleur = self.masque_de(self.objet, self.i), self.objet.couleur
        self.afficher()

    def afficher(self):
        T = self.toile
        T.img, T.avant = self.q_brut, self.q_avant if self.modifie or self.resultat else None
        T.comparer = self.c_comparer.isChecked()
        T.outil, T.taille, T.actif = self.p["outil"], self.p["taille"], not (self.resultat or self.occupe or self.lecture or self.i != self.i_vue)
        T.update()

    def _peint(self, m, fini):
        if fini:
            o, i = self.objet, self.i
            if m is None:
                return self.refaire_calques()
            if self.p["outil"] in ("pinceau", "gomme"):
                vu = self.masque_de(o, i)
                if not m.any() if vu is None else np.array_equal(m, vu):  # le trait n'a rien changé : rien à retenir ni à annuler
                    self.refaire_calques()
                    if self.p["outil"] == "gomme" and not m.any():
                        self.annoncer("Il n'y a rien à gommer sur cette image : la gomme ne fait que retoucher la zone colorée. "
                                      "Désignez d'abord ce qu'il faut effacer.", 12000,
                                      ("Prendre le pinceau", lambda: self.choisir_outil("pinceau")))
                    return
                return self._retoucher(m.copy())
            if self.type != "video" or self.p["outil"] not in ("rect", "lasso") or self.cherche or self.occupe:
                return self.poser(m.copy())
            # un cadre ou un lasso sur une vidéo : s'il entoure un texte ou une étiquette incrustés, ils sont reconnus
            import cv2
            depart, avant, inc = self.masque_de(o, i), o.cles.get(i), self.incruste(o)
            neuf = m.copy() if depart is None else m & ~depart
            if inc and inc["i"] != i:  # une incrustation par objet : ce qu'on désigne sur une autre image est autre chose
                self.ajouter_objet()
                o, m, depart, avant, inc = self.objet, neuf, None, None, None
            self.poser(m.copy())
            x, y, w, h = cv2.boundingRect(neuf)
            if w > 3 and h > 3 and (depart is None or inc):
                e = self.W / self.mw
                self._examiner(o, i, self.version, (x * e, y * e, (x + w) * e, (y + h) * e), o.cles.get(i), avant, inc, None)
            return
        o = self.objet
        if m is not None:
            self.toile.calques = [teinter(x, y.couleur) for y in self.objets if (x := m if y is o else self.masque_de(y, self.i)) is not None and x.any()]

    def _retoucher(self, m):
        """Pose une sélection retouchée à la main (gomme, pinceau, clic sur une zone déjà choisie). Entièrement retirée de l'image,
        elle n'y est plus désignée ; elle n'y reste, vide, que si l'objet est connu par ailleurs (suivi, objet fixe désigné sur une
        autre image) : elle dit alors « il n'est pas là »."""
        o, i = self.objet, self.i
        if m.any():
            return self.poser(m)
        ailleurs = any(x.any() for k, x in o.cles.items() if k != i)
        if ailleurs and self.type == "video" and (o.piste or o.fixe):
            return self.poser(m)
        if ailleurs or not set(o.cles) - {i}:
            return self.poser(None)
        # il ne restait d'autre que des images vides : l'objet n'est plus désigné nulle part
        self._pousser(("cles", o.id, i, dict(o.cles), {}))
        o.cles = {}
        self._appliquer(o, i, None)

    def poser(self, m, avant=...):
        o = self.objet
        avant = o.cles.get(self.i) if avant is ... else avant
        self._pousser(("sel", o.id, self.i, avant, m))
        self._appliquer(o, self.i, m)

    def _appliquer(self, o, i, m):
        if m is None:
            o.cles.pop(i, None)
        else:
            o.cles[i] = m
        o.a_jour = False
        if self.incruste(o):  # sélection d'une incrustation rétablie (annuler, refaire)
            o.fixe = o.auto = True
        if not o.cles:
            o.piste = None
            if o.auto:
                o.fixe = o.auto = False
        self.refaire_calques()
        self.actualiser()

    def _pousser(self, e):
        self.hist = (self.hist + [e])[-40:]
        self.futur = []

    def _voyager(self, de, vers, avant):
        if self.occupe or self.cherche or not de or self.resultat or not self.type:
            return
        e = de.pop()
        vers.append(e)
        self.f_tailles.hide()
        if e[0] in ("sel", "cles"):
            _, ido, i, x, y = e
            o = next((o for o in self.objets if o.id == ido), None)
            if o:
                self.actif = self.objets.index(o)
                if i != self.i:
                    self.aller(i)
                if e[0] == "cles":  # toutes les images de l'objet d'un coup
                    o.cles = dict(x if avant else y)
                    x = y = o.cles.get(i)
                self._appliquer(o, i, x if avant else y)
        else:
            _, x, y, a, b, m = e
            z = a if avant else b
            self.photo.px[y:y + z.shape[0], x:x + z.shape[1]] = z
            self.modifie += -1 if avant else 1
            self.enregistre = False
            self._photo_changee()
            self._appliquer(self.objet, 0, m if avant else None)
        self.actualiser()

    def annuler(self):
        self._voyager(self.hist, self.futur, True)

    def refaire(self):
        self._voyager(self.futur, self.hist, False)

    def vider(self):
        self.f_tailles.hide()
        o = self.objet
        if self.type == "image":
            if 0 in o.cles:
                self.poser(None)
            return
        o.cles, o.piste, o.a_jour = {}, None, False
        self.hist, self.futur = [e for e in self.hist if e[1] != o.id], []
        self.refaire_calques()
        self.actualiser()

    def ajouter_objet(self):
        n = self.objets[-1].id + 1
        self.objets.append(Objet(n, St.OBJETS[(n - 1) % len(St.OBJETS)]))
        self.choisir_objet(len(self.objets) - 1)

    def choisir_objet(self, k):
        self.actif = k
        self.f_tailles.hide()
        self.refaire_calques()
        self.actualiser()

    def retirer_objet(self, k):
        o = self.objets.pop(k)
        self.hist, self.futur = [e for e in self.hist if e[1] != o.id], []
        self.choisir_objet(max(0, min(self.actif - (k < self.actif), len(self.objets) - 1)))

    def _mouvement(self, v):
        o = self.objet
        o.fixe, o.a_jour, o.piste, o.auto, o.inc = v == "fixe", False, None, False, None
        self.refaire_calques()
        self.actualiser()

    # ---------- Sélection au clic ----------

    def _source(self):
        """Clé et image réduite de ce qui est affiché, envoyées au calcul."""
        if self.type == "image":
            px = self.photo.px
        else:
            q = self.q_brut
            px = np.frombuffer(q.constBits(), np.uint8).reshape(q.height(), q.bytesPerLine())[:, :q.width() * 3].reshape(q.height(), q.width(), 3)
        e = min(1, 1800 / max(self.W, self.H))
        return (self.version, self.i_vue), redim(px, max(8, round(self.W * e)), max(8, round(self.H * e)))

    def _anticiper(self):
        """L'image affichée est analysée d'avance : au premier clic, le contour arrive aussitôt."""
        if self.type and not (self.occupe or self.cherche or self.lecture or self.resultat or self.attentes) and self.p["outil"] == "clic" and self.q_brut is not None and self.i == self.i_vue:
            cle, px = self._source()
            self.demander("preparer", cle, px, self.W, self.H)
        elif self.type and (self.attentes or self.i != self.i_vue):
            self.anticipe.start()

    def cliquer(self, x, y):
        if self.cherche or self.lecture or self.occupe or self.i != self.i_vue:
            return
        m = self.masque_de(self.objet, self.i)
        u, v = min(self.mw - 1, int(x * self.mw / self.W)), min(self.mh - 1, int(y * self.mh / self.H))
        if m is not None and m[v, u]:  # clic sur une zone déjà choisie : on la retire
            import cv2
            _, l = cv2.connectedComponents(m, connectivity=4)
            n = (m & (l != l[v, u])).astype(np.uint8)
            self.f_tailles.hide()
            return self._retoucher(n)
        for l in self.logos:  # un logo incrusté se prend en entier : le contour automatique n'y verrait que le décor derrière lui
            if l[v, u]:
                if self.objet.cles and not self.objet.fixe:
                    self.ajouter_objet()
                return self._designer_logo(l)
        tot = self.mw * self.mh

        def choix(l):
            bons = [k for k, (m, s) in enumerate(l) if s > 0.7 and 0 < m.sum() < tot * 0.45]
            return bons[-1] if bons else max(range(3), key=lambda k: l[k][1] if 0 < l[k][0].sum() < tot * 0.7 else -1)
        self._segmenter([(x, y, 1)], choix)

    def encadrer(self, x0, y0, x1, y1):
        if self.cherche or self.lecture or self.occupe or self.i != self.i_vue or x1 - x0 < 2 or y1 - y0 < 2:
            return self.afficher()
        aire = (x1 - x0) * (y1 - y0) * (self.mw / self.W) ** 2
        self._segmenter([(x0, y0, 2), (x1, y1, 3)], lambda l: max(range(3), key=lambda k: l[k][1] - (0.4 if l[k][0].sum() < aire * 0.15 else 0)))

    def _segmenter(self, points, choix):
        if self.type == "video" and (x := self.incruste(self.objet)) and x["i"] != self.i:
            self.ajouter_objet()  # une incrustation par objet : ce qu'on désigne sur une autre image est autre chose
        o, i, version = self.objet, self.i, self.version
        depart, avant, inc = self.masque_de(o, i), o.cles.get(i), self.incruste(o)
        self.cherche = True
        self.actualiser()

        def ok(l):
            self.cherche = False
            if self.version != version or self.i != i or o not in self.objets or self.objet is not o:
                return
            l = [(deballer(m) if m else np.zeros((self.mh, self.mw), np.uint8), s) for m, s in l]
            vide = not any(m.any() for m, _ in l)
            if vide and (self.type != "video" or len(points) == 1):
                return self.annoncer("Je n'ai pas reconnu d'objet ici. Essayez de l'encadrer, ou peignez-le au pinceau.")
            if not vide:
                self.candidats = l, depart, avant
                self._retenir(choix(l), True)
                self.f_tailles.setVisible(len(points) == 1)
                self._placer()
            if self.type == "video" and (depart is None or inc and inc["i"] == i):
                # la zone est-elle un texte ou une étiquette incrustés ? Si oui, son tracé exact et sa durée remplacent le contour
                point = None
                if len(points) == 2:
                    zone = points[0][0], points[0][1], points[1][0], points[1][1]
                else:  # un clic : on examine les alentours, jusqu'au plus grand contour proposé (l'étiquette entière)
                    import cv2
                    m = np.zeros((self.mh, self.mw), np.uint8)
                    for c, _ in l:
                        if 0 < c.sum() < 0.3 * self.mw * self.mh:
                            m |= c
                    x, y, w, h = cv2.boundingRect(m)
                    if not w:
                        return
                    e, g = self.W / self.mw, 0.08 * max(w, h) + 2
                    zone = (x - g) * e, (y - g) * e, (x + w + g) * e, (y + h + g) * e
                    point = min(self.mw - 1, int(points[0][0] / e)), min(self.mh - 1, int(points[0][1] / e))
                self._examiner(o, i, version, zone, None if vide else o.cles.get(i), avant, inc, point)

        def ko():
            self.cherche = False
        cle, px = self._source()
        self.demander("selectionner", cle, px, points, self.mw, self.mh, self.W, self.H, ok=ok, ko=ko)

    def _examiner(self, o, i, version, zone, pose, avant, inc, clic):
        """clic : le point cliqué (en pixels du masque), ou None si la zone a été tracée à la main."""
        self.cherche = self.examen = True
        self.actualiser()

        def fin():
            self.cherche = self.examen = False

        def ok(r):
            fin()
            if self.version != version or self.i != i or o not in self.objets or self.objet is not o or o.cles.get(i) is not pose:
                return
            m = redim_masque(deballer(r["masque"]), self.mw, self.mh) if r else None
            if m is not None and clic:  # l'incrustation trouvée doit être celle qu'on a cliquée, pas une voisine
                g = max(3, self.mw // 60)
                if not m[max(0, clic[1] - g):clic[1] + g + 1, max(0, clic[0] - g):clic[0] + g + 1].any():
                    r = None
            if not r:
                if pose is None:
                    self.annoncer("Je n'ai pas reconnu d'objet ici. Essayez de l'encadrer plus largement, ou peignez-le au pinceau.")
                elif clic:
                    self.f_tailles.show()
                    self._placer()
                return
            if not m.any():
                return
            self.f_tailles.hide()
            if pose is not None and self.hist:
                self.hist.pop()  # le contour automatique cède la place au tracé de l'incrustation
            if r["permanent"]:  # présente d'un bout à l'autre : c'est un logo de chaîne
                self._appliquer(o, i, avant)
                if o.cles and not o.fixe:
                    self.ajouter_objet()
                return self._designer_logo(m)
            a, b, encre, cible = r["a"], r["b"], r["encre"], o
            if inc:  # une seconde étiquette désignée sur la même image : elle rejoint la première
                a, b, m = min(a, inc["a"]), max(b, inc["b"]), m | inc["m"]
                encre = self._emballer(deballer(encre) | deballer(inc["encre"]))
            elif set(o.cles) - {i}:  # l'objet courant est déjà pris ailleurs : l'incrustation devient un objet à part
                self._appliquer(o, i, avant)
                self.ajouter_objet()
                cible = self.objet
            self.poser(m, None if cible is not o else avant)
            cible.inc, cible.fixe, cible.auto = dict(a=a, b=b, encre=encre, i=i, m=m), True, True
            self._passage_des_incrustations()
            t0 = self.ts[0]
            self.annoncer(f"Texte incrusté reconnu : il sera effacé de {horloge(self.ts[a] - t0)} à {horloge(self.ts[b] - t0)}, "
                          "du moment où il apparaît à celui où il disparaît. Lancez l'effacement.", 15000)
            self.refaire_calques()
            self.actualiser()
        self.demander("examiner", str(self.chemin), i, zone, self.mw, self.mh, ok=ok, ko=fin)

    def _passage_des_incrustations(self):
        """Le passage couvre les incrustations reconnues : rien à régler à la main."""
        l = [x for x in map(self.incruste, self.objets) if x]
        if not l:
            return
        a, b = min(x["a"] for x in l), max(x["b"] for x in l)
        if any(o.cles and not self.incruste(o) for o in self.objets) or len(l) > 1:
            a, b = min(a, self.a), max(b, self.b)  # d'autres objets sont désignés : le passage s'étend sans les perdre
        if (a, b) != (self.a, self.b):
            self.a, self.b = a, b
            for o in self.objets:
                o.a_jour = False
            self.frise.a, self.frise.b = a, b
            if self.frise.passage_etroit():
                self.frise.cadrer_passage()
            self._barre_temps()

    def _retenir(self, t, neuf):
        l, depart, avant = self.candidats
        m = l[t][0].copy()
        if depart is not None:
            m |= depart
        if not neuf and self.hist:
            self.hist.pop()
        self.poser(m, avant)
        self.s_tailles.mettre(str(t))

    # ---------- Actions ----------

    def _suivre(self, suite):
        objets = [o for o in self.objets if any(m.any() for m in o.cles.values())]
        for o in objets:
            if not any(self.a <= k <= self.b for k in o.cles):
                return self.annoncer(f"{o.nom} n'est désigné sur aucune image du passage. Désignez-le, ou déplacez les poignées rouges.")
        faire = [o for o in objets if not o.a_jour or not o.piste]
        if not faire:
            return suite(objets)
        a, b = self.a, self.b

        def ok(l):
            for o, p in zip(faire, l):
                o.piste, o.a_jour = (a, p), True
            self.refaire_calques()
            suite(objets)
        # seules les images désignées dans le passage guident le suivi
        self._travailler("Préparation", "suivre", str(self.chemin), a, b,
                         [{"fixe": o.fixe, "cles": {k: self._emballer(m) for k, m in o.cles.items() if o.fixe or a <= k <= b}} for o in faire], ok=ok)

    @staticmethod
    def _emballer(m):
        from .service import emballer
        return emballer(m) or (0, 0, 0, 0, m.shape, b"")  # une image vidée à la main veut dire « l'objet n'est pas là »

    def verifier_suivi(self):
        def suite(_):
            self.aller(self.a)
            self.annoncer("Suivi prêt. Lancez la lecture : si la zone colorée décroche, arrêtez-vous et corrigez-la au pinceau, puis relancez le suivi.", 12000)
        self._suivre(suite)

    def effacer(self):
        if self.occupe or self.cherche or self.resultat or not self.b_effacer.isEnabled():
            return
        self.f_tailles.hide()
        self._effacer_photo() if self.type == "image" else self._suivre(self._rendre)

    def _effacer_photo(self):
        m = self.objet.cles.get(0)

        def ok(r):
            x, y, z = r
            t = self.photo.px[y:y + z.shape[0], x:x + z.shape[1]]
            self._pousser(("img", x, y, t.copy(), z, m))
            t[:] = z
            self.modifie += 1
            self.enregistre = False
            self._photo_changee()
            self._appliquer(self.objet, 0, None)
        self._travailler("Reconstruction du décor", "effacer", self.photo.px, self._emballer(m), self.p["marge"] * self.mw / 1000, self.p["qualite"], ok=ok)

    def _rendre(self, objets):
        extrait, a, b = self.p["sortie"] == "passage", self.a, self.b
        libre_disque = shutil.disk_usage(self.dossier).free
        if libre_disque < 300e6 + self.chemin.stat().st_size:
            return self.annoncer("Il ne reste pas assez de place sur le disque pour écrire la vidéo. Libérez de l'espace, puis relancez.")
        sortie = libre(self.dossier / f"{self.chemin.stem[:80]}-disparitor.mp4")

        def ok(r):
            self.resultat = dict(chemin=sortie, a=a, b=b, extrait=extrait)
            self.enregistre = False
            self.defileur.montrer_resultat(str(sortie), a if extrait else 0)
            mo = f"{sortie.stat().st_size / 1e6:.1f}".replace(".", ",")
            self.l_resultat.setText(f"Vidéo MP4 de {mo} Mo, {self.W} × {self.H}. Lancez la lecture et faites glisser la ligne pour comparer."
                                    + (" Le son n'a pas pu être conservé." if r.get("son_perdu") else ""))
            self.toile.split = 0.5
            self.c_comparer.setChecked(True)
            self.actualiser()
            self.aller(a)
            QTimer.singleShot(0, self._vignettes)
        self._travailler("Reconstruction du décor", "rendre", str(self.chemin), a, b, [o.piste[1] for o in objets], str(sortie), self.p["margeVideo"],
                         self.c_change.isChecked(), self.p["qualite"], extrait, self.p["son"], [o.fixe for o in objets],
                         [(x["a"], x["b"], x["encre"]) if (x := self.incruste(o)) else None for o in objets], ok=ok)

    def retour(self):
        if not self._abandonner():
            return
        self.pause()
        self.defileur.montrer_resultat(None)
        self.resultat, self.enregistre = None, True
        self.c_comparer.setChecked(False)
        self.aller(self.i)
        self.actualiser()
        self._vignettes()

    def enregistrer(self):
        """Vrai si le fichier a bien été écrit."""
        if not self.type or self.occupe or not (self.modifie or self.resultat):
            return False
        d = self.chemin.parent if self.chemin else Path.home() / "Desktop"
        if not os.access(d, os.W_OK):
            d = Path.home()
        jpg = self.type == "image" and Path(self.nom).suffix.lower() in (".jpg", ".jpeg", ".jfif", ".heic", ".heif") and self.photo.alpha is None
        ext = "mp4" if self.type == "video" else "jpg" if jpg else "png"
        types = "Vidéo MP4 (*.mp4)" if ext == "mp4" else ";;".join(["Photo JPEG (*.jpg)", "Image PNG sans perte (*.png)"][::1 if jpg else -1])
        f, _ = QFileDialog.getSaveFileName(self, "Enregistrer", str(libre(d / f"{Path(self.nom).stem}-disparitor.{ext}")), types)
        return bool(f) and self.enregistrer_sous(f, ext)

    def enregistrer_sous(self, f, ext):
        f = Path(f)
        if f.suffix.lower() not in ((".mp4",) if ext == "mp4" else (".jpg", ".jpeg", ".png")):
            f = f.with_name(f.name + "." + ext)
        if self.chemin and f.exists() and f.resolve() == self.chemin.resolve():
            self.annoncer("Choisissez un autre nom : votre fichier d'origine doit rester intact.")
            return False
        part = f.with_name(f".{f.stem}-partiel{f.suffix}")  # le fichier n'apparaît qu'une fois complet
        QGuiApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            if self.type == "video":
                shutil.copyfile(self.resultat["chemin"], part)
            else:
                Ph.enregistrer(self.photo, part)
            os.replace(part, f)
        except Exception as e:
            part.unlink(missing_ok=True)
            self.annoncer(f"L'enregistrement a échoué : {getattr(e, 'strerror', None) or e}. Choisissez un autre dossier.")
            return False
        finally:
            QGuiApplication.restoreOverrideCursor()
        self.enregistre = True
        self.actualiser()
        self.annoncer(f"{f.name} est enregistré.", 12000, ("Afficher le fichier", lambda: montrer_dans_dossier(f)))
        return True

    # ---------- Réglages et affichage ----------

    def _regler(self, k, v):
        self.p[k] = v
        self.reglages.setValue(k, v)
        self.afficher()

    def choisir_outil(self, k):
        if self.occupe or self.resultat:
            return
        self.f_tailles.hide()
        self._regler("outil", k)
        self.actualiser()
        self.t_fiche.stop()  # l'outil vient d'être choisi : sa fiche ne revient pas tant que la souris reste dessus
        self._montrer_fiche(k, True)

    def actualiser(self):
        v, occ, r = self.type == "video", self.occupe, self.resultat
        sel = any(m.any() for o in self.objets for m in o.cles.values())
        for b, on in ((self.b_annuler, self.hist), (self.b_refaire, self.futur)):
            b.setEnabled(bool(self.type and on) and not occ and not r)
            b.setVisible(bool(self.type))
        self.b_ouvrir.setVisible(bool(self.type))
        self.b_ouvrir.setEnabled(not occ)
        self.etapes.setVisible(bool(self.type))
        if not self.type:
            return
        for k, b in self.b_outils.items():
            b.setChecked(k == self.p["outil"])
            b.setEnabled(not occ)
        self.f_outils.setVisible(not r)
        for w, on in ((self.f_temps, v), (self.g_objets, v and not r), (self.g_reglages, not r), (self.g_sortie, v and not r), (self.g_resultat, bool(r)),
                      (self.c_taille, self.p["outil"] in ("pinceau", "gomme")), (self.c_change, v), (self.b_vider, sel), (self.b_effacer, not r),
                      (self.b_enregistrer, bool(self.modifie or r)), (self.c_comparer, bool(self.modifie or r)), (self.b_debut, not r), (self.b_fin, not r)):
            w.setVisible(on)
        for w in (self.g_objets, self.g_reglages, self.g_sortie, self.b_enregistrer, self.b_debut, self.b_fin, self.b_lire):
            w.setEnabled(not occ)
        self.c_taille.mettre(self.p["taille"])
        self.c_marge.mettre(self.p["margeVideo" if v else "marge"])
        self.s_qualite.mettre(self.p["qualite"])
        self.s_sortie.mettre(self.p["sortie"])
        self.b_effacer.setText("Effacer dans la vidéo" if v else "Effacer")
        self.b_effacer.setEnabled(sel and not occ and not self.cherche)
        self.b_effacer.setToolTip("Entrée" if sel else "Rien n'est encore désigné : montrez d'abord, sur l'image, ce qu'il faut effacer")
        expl = self.p["explications"]
        self.f_consigne.setVisible(expl)
        self.l_pourquoi.setVisible(expl)
        for n in self.conseils:
            n.setVisible(expl)
        self.n_qualite.setText("Le plus beau rendu. Plus long à calculer." if self.p["qualite"] == "soigne" else "Pour un essai : plus rapide, rendu moins fin.")
        self.n_sortie.setText("Seulement l'extrait entre les poignées rouges." if self.p["sortie"] == "passage" else "Le film complet, avec le passage corrigé.")
        self.b_enregistrer.setText("Enregistrer la vidéo…" if v else "Enregistrer la photo…")
        if v:
            self.c_son.setEnabled(self.a_son)
            self.c_son.setText("Garder le son" if self.a_son else "Cette vidéo n'a pas de son")
            self.s_mouvement.mettre("fixe" if self.objet.fixe else "suivi")
            self.n_mouvement.setText("Collé à l'écran : logo, date, titre." if self.objet.fixe else "Suivi d'image en image : passant, voiture…")
            self.b_suivre.setVisible(any(not o.fixe for o in self.objets))
            self.b_suivre.setEnabled(sel)
            self.b_lire.setIcon(St.icone("pause" if self.lecture else "lire", "#ffffff"))
            self._lister()
            self._barre_temps()
        self._aider(sel)
        self._guider(sel)
        self.afficher()

    # ---------- Ce qui guide : étapes, consigne, fiches, visite, guide ----------

    def _guider(self, sel):
        """Le fil des étapes et la consigne du moment : où l'on en est, et ce qu'il y a à faire maintenant."""
        v, r, o = self.type == "video", self.resultat, self.objet
        if self.occupe:
            e, t = 1, "Calcul en cours : son avancement s'affiche au milieu de l'image. La touche Échap l'arrête sans rien perdre de votre sélection."
        elif r:
            e, t = (4, "Vidéo enregistrée, et l'original est intact. « Revenir à la sélection » permet d'effacer autre chose dans cette vidéo.") if self.enregistre else \
                (2, "Lancez la lecture et faites glisser la ligne blanche : l'avant est à gauche, l'après à droite. Si le résultat vous convient, enregistrez la vidéo.")
        elif self.cherche:
            e, t = 0, "Un instant : " + ("j'examine la zone, pour savoir si c'est un texte incrusté ou un objet de la scène." if self.examen
                                         else "je cherche le contour de ce que vous avez montré.")
        elif sel and not v:
            e, t = 1, "Les hachures montrent ce qui va disparaître. Retouchez-les au pinceau ou à la gomme si besoin, puis cliquez sur « Effacer »."
        elif sel:
            e = 1
            if not any(m.any() for m in o.cles.values()):
                e, t = 0, f"{o.nom} n'est pas encore désigné : montrez-le sur l'image, ou retirez-le de la liste avec sa croix."
            elif self.incruste(o):
                t = "Texte incrusté reconnu : son tracé et sa durée sont déjà réglés. Il ne reste qu'à cliquer sur « Effacer dans la vidéo »."
            elif o.fixe:
                t = "Les hachures seront effacées à la même place sur tout le passage, entre les deux poignées rouges. Vérifiez le passage, puis cliquez sur « Effacer dans la vidéo »."
            elif o.a_jour and o.piste:
                t = "Suivi prêt : lancez la lecture pour voir si la zone colorée reste bien sur l'objet, puis cliquez sur « Effacer dans la vidéo »."
            else:
                t = "Placez les deux poignées rouges autour du moment où l'objet est à l'écran. « Vérifier le suivi » montre si la zone le suit bien. Ensuite, « Effacer dans la vidéo »."
        elif not v and self.modifie:
            e, t = (4, "Photo enregistrée, et l'original est intact. Vous pouvez effacer autre chose, ou ouvrir un autre fichier.") if self.enregistre else \
                (2, "Cochez « Comparer avant et après » pour vérifier. Si le résultat vous convient, enregistrez la photo. Sinon, annulez ou effacez encore.")
        elif self.lecture:
            e, t = 0, "Lecture en cours. Mettez en pause sur une image où ce qui gêne se voit bien."
        elif v:
            e, t = 0, "Allez sur une image où ce qui gêne se voit bien, puis montrez-le avec un outil : la zone choisie se couvre de hachures." + \
                (" Un logo a été repéré : un clic dessus le prend en entier." if self.logos else "")
        else:
            e, t = 0, "Montrez ce qui gêne avec un outil, à gauche : la zone choisie se couvre de hachures. Le plus simple est de cliquer dessus."
        self.etapes.mettre(e)
        self.l_consigne.setText(t)
        self.l_consigne.setToolTip(t)
        n = "Terminé" if e > 3 else f"Étape {e + 1} sur 4"
        if n != self.l_num.text():
            self.l_num.setText(n)
            self.l_num.setProperty("fait", "1" if e > 3 else "0")
            self.l_num.style().unpolish(self.l_num)
            self.l_num.style().polish(self.l_num)

    def _expliquer(self, oui):
        """Avec les explications, la fiche animée d'un outil remplace sa bulle ; sans elles, la fenêtre reste sobre."""
        self.p["explications"] = bool(oui)
        self.reglages.setValue("explications", bool(oui))
        for (k, _, t, bulle), b in zip(OUTILS, self.b_outils.values()):
            b.setToolTip("" if oui else f"{bulle} ({t})")
        if not oui:
            self.fiche.hide()
        self.actualiser()

    def _montrer_fiche(self, k, seule=False):
        """seule : la fiche s'ouvre d'elle-même au choix de l'outil, les deux premières fois seulement."""
        if not k or not self.p["explications"] or self.occupe or self.resultat or self.visite or self.pages.currentIndex() != 1:
            return
        if seule:
            n = self.reglages.value(f"fiche_{k}", 0, int)
            if n >= 2:
                return self.fiche.hide()
            self.reglages.setValue(f"fiche_{k}", n + 1)
        nom, t = next((n, t) for c, n, t, _ in OUTILS if c == k)
        page = self.pages.widget(1)
        y = max(self.b_outils[k].mapTo(page, QPoint(0, 0)).y(), self.f_consigne.height() + 54)  # sous la consigne et sous l'aide
        self.fiche.montrer(k, nom, t, QPoint(self.f_outils.width() + 10, y), page.height(), 9000 if seule else 0)

    def ouvrir_guide(self, chapitre=None):
        if self.guide is None:
            self.guide = Guide(self, self.p["explications"])
            self.guide.explications.connect(self._expliquer)
            self.guide.visite.connect(self.visiter)
        self.guide.montrer(chapitre)
        self.guide.show()
        self.guide.raise_()
        self.guide.activateWindow()

    def visiter(self):
        """Visite guidée : chaque partie de l'atelier est éclairée et expliquée tour à tour. Sans fichier ouvert, elle prend l'exemple."""
        if self.occupe or self.visite:
            return
        if self.guide:
            self.guide.hide()
        if not self.type:
            self.exemple()
            if not self.type:
                return
        self.pause()
        self.fiche.hide()
        self.f_annonce.hide()
        self.f_tailles.hide()
        self.defilant.verticalScrollBar().setValue(0)
        video = "Dans une vidéo, la barre de temps s'ajoute sous l'image, et la liste des objets à droite. "
        self.visite = Visite(self.centralWidget(), [
            ([], "Bienvenue dans l'atelier", "Quatre étapes suffisent : désigner, effacer, vérifier, enregistrer. Cette visite montre où tout se trouve. "
                                             "Elle dure une minute."),
            ([self.f_outils], "Les outils", "Ils servent à montrer ce qu'il faut effacer. Commencez par « Clic » : il trouve le contour tout seul. "
                                            "Laissez la souris sur un outil pour voir sa démonstration animée."),
            ([self.toile], "L'image", "C'est ici que vous désignez ce qui gêne. La zone choisie se couvre de hachures : c'est elle qui disparaîtra. "
                                      "La molette agrandit l'image."),
            ([self.f_temps], "La barre de temps", "Elle sert à se déplacer dans la vidéo. Les deux poignées rouges délimitent le passage à traiter : "
                                                  "seul ce passage est recalculé."),
            ([self.g_objets], "Les objets à effacer", "Un objet par chose à effacer, chacun avec sa couleur. Dites s'il bouge, comme un passant, "
                                                      "ou s'il reste fixe à l'écran, comme un logo ou une date."),
            ([self.g_reglages], "Les réglages", "Les valeurs proposées conviennent presque toujours. S'il reste un liseré autour de l'objet effacé, "
                                                "augmentez la marge."),
            ([self.f_pied], "Effacer, puis enregistrer", "Le bouton rouge lance le calcul. Ensuite, comparez l'avant et l'après, puis enregistrez. "
                                                         "Votre fichier d'origine n'est jamais modifié."),
            ([self.etapes, self.f_consigne], "Votre fil conducteur", "En haut, les quatre étapes. Juste dessous, la consigne : elle dit toujours "
                                                                     "ce qu'il y a à faire maintenant."),
            ([self.b_guide], "Le guide", ("" if self.type == "video" else video) + "Recettes pas à pas, dépannage, raccourcis et lexique sont dans "
                                         "le guide. Vous pouvez le garder ouvert à côté de votre travail."),
        ])
        self.visite.finie.connect(self._fin_visite)

    def _fin_visite(self):
        self.visite = None
        self.reglages.setValue("visite", True)
        self.b_visite.setProperty("genre", "lien")
        self.b_visite.style().unpolish(self.b_visite)
        self.b_visite.style().polish(self.b_visite)
        self.toile.setFocus()

    def _recents(self):
        l = self.reglages.value("recents", [])
        return [x for x in ([l] if isinstance(l, str) else list(l or [])) if x and os.path.isfile(x)][:3]

    def _noter_recent(self, chemin):
        if chemin:
            c = str(Path(chemin).resolve())
            self.reglages.setValue("recents", ([c] + [x for x in self._recents() if x != c])[:3])

    def _montrer_recents(self):
        """Sur l'accueil, les derniers fichiers ouverts : un clic reprend le travail."""
        while self.l_recents.count():
            w = self.l_recents.takeAt(0).widget()
            w.hide()
            w.deleteLater()
        l = self._recents()
        self.g_recents.setVisible(bool(l))
        if l:
            self.l_recents.addWidget(QLabel("Reprendre un fichier récent :", objectName="note"))
        for c in l:
            n = Path(c).name
            b = bouton(n if len(n) < 54 else n[:28] + "…" + n[-22:], "lien", lambda c=c: self.ouvrir(c), c)
            self.l_recents.addWidget(b, 0, Qt.AlignLeft)

    def _lister(self):
        while self.liste.count():
            w = self.liste.takeAt(0).widget()
            w.hide()
            w.deleteLater()
        for k, o in enumerate(self.objets):
            f = QWidget()
            l = QHBoxLayout(f)
            l.setContentsMargins(0, 0, 0, 0)
            l.setSpacing(2)
            n = sum(bool(m.any()) for m in o.cles.values())
            etat = "à désigner" if not n else "texte incrusté" if self.incruste(o) else "fixe" if o.fixe else "suivi prêt" if o.a_jour else f"{n} image désignée" if n == 1 else f"{n} images désignées"
            b = QPushButton(f"{o.nom}, {etat}", objectName="objet", checkable=True, checked=k == self.actif)
            p = QImage(24, 24, QImage.Format_ARGB32_Premultiplied)
            p.fill(0)
            q = QPainter(p)
            q.setRenderHint(QPainter.Antialiasing)
            q.setPen(Qt.NoPen)
            q.setBrush(QColor(o.couleur))
            q.drawEllipse(1, 1, 22, 22)
            q.end()
            b.setIcon(QIcon(QPixmap.fromImage(p)))
            b.setIconSize(QSize(12, 12))
            b.clicked.connect(lambda _=0, k=k: self.choisir_objet(k))
            l.addWidget(b, 1)
            if len(self.objets) > 1:
                l.addWidget(outil("croix", f"Retirer {o.nom}", lambda k=k: self.retirer_objet(k), 16))
            self.liste.addWidget(f)

    def _aider(self, sel):
        t = ""
        if self.cherche:
            t = "J'examine la zone : texte incrusté ou objet de la scène ?" if self.examen else "Je cherche les contours…"
        elif not (self.resultat or self.occupe or self.lecture):
            if self.p["outil"] == "gomme":  # la gomme ne sert que là où une zone est colorée
                m = self.masque_de(self.objet, self.i)
                t = "" if m is not None and m.any() else AIDES["gomme"]
            elif not self.objet.cles and not (self.type == "image" and self.modifie):
                t = "Cliquez sur l'objet ou le logo à effacer, ou encadrez-le" if self.logos and self.p["outil"] == "clic" else AIDES[self.p["outil"]]
        self.l_aide.setText(t)
        self.l_aide.setVisible(bool(t))
        if self.cherche:
            self.f_tailles.hide()
        self._placer()

    # ---------- Clavier, glisser-déposer, fermeture ----------

    def keyPressEvent(self, e):
        k, ctrl = e.key(), bool(e.modifiers() & Qt.ControlModifier)
        if e.matches(QKeySequence.Open):
            return self.choisir()
        if e.matches(QKeySequence.Paste):
            return self.coller()
        if k == Qt.Key_F1 or e.text() == "?":
            return self.ouvrir_guide()
        if not self.type:
            return super().keyPressEvent(e)
        if ctrl:
            if k == Qt.Key_Z:
                self.refaire() if e.modifiers() & Qt.ShiftModifier else self.annuler()
            elif k == Qt.Key_Y:
                self.refaire()
            elif k == Qt.Key_S:
                self.enregistrer()
            return
        t = e.text().lower()
        if k == Qt.Key_Escape:
            return self.arreter()
        if k == Qt.Key_Space:
            if self.type == "video":
                if not e.isAutoRepeat():
                    self.lire()
            elif not e.isAutoRepeat():
                self.toile.espace = True
                self.toile.setCursor(Qt.OpenHandCursor)
        elif self.type == "video" and k in (Qt.Key_Left, Qt.Key_Right):
            self.pas((1 if k == Qt.Key_Right else -1) * (10 if e.modifiers() & Qt.ShiftModifier else 1))
        elif t in ("i", "o") and self.type == "video":
            if e.modifiers() & Qt.ShiftModifier:
                self.aller(self.a if t == "i" else self.b)
            else:
                self.borner("a" if t == "i" else "b", self.i)
        elif k in (Qt.Key_Return, Qt.Key_Enter):
            self.effacer()
        elif t == "0":
            self.toile.ajuster()
        elif t in ("+", "="):
            self.toile.zoomer(1.3)
        elif t == "-":
            self.toile.zoomer(1 / 1.3)
        elif t in ("[", "]"):
            self._regler("taille", min(200, max(4, round(self.p["taille"] * (1.2 if t == "]" else 1 / 1.2)))))
            self.c_taille.mettre(self.p["taille"])
        else:
            for c, _, touche, _ in OUTILS:
                if t == touche.lower():
                    return self.choisir_outil(c)
            super().keyPressEvent(e)

    def keyReleaseEvent(self, e):
        if e.key() == Qt.Key_Space and not e.isAutoRepeat():
            self.toile.espace = False
            self.toile.setCursor(Qt.ArrowCursor)
        super().keyReleaseEvent(e)

    def dragEnterEvent(self, e):
        if not self.occupe and (e.mimeData().hasUrls() or e.mimeData().hasImage()):
            e.acceptProposedAction()

    def dropEvent(self, e):
        d = e.mimeData()
        e.acceptProposedAction()
        if d.hasUrls() and d.urls()[0].isLocalFile():
            f = d.urls()[0].toLocalFile()
            QTimer.singleShot(0, lambda: self.ouvrir(f))
        elif d.hasImage():
            im = QImage(d.imageData())
            QTimer.singleShot(0, lambda: self._abandonner() and self._depuis_qimage(im, "image déposée.png"))

    def closeEvent(self, e):
        if self.occupe:
            r = QMessageBox.question(self, "Disparitor", "Un calcul est en cours. L'arrêter et quitter ?")
            if r != QMessageBox.Yes:
                return e.ignore()
        elif not self._abandonner():
            return e.ignore()
        self.reglages.setValue("geometrie", self.saveGeometry())
        if self.guide:
            self.guide.close()
        self.service.fermer()
        self._fermer_video()
        shutil.rmtree(self.dossier, ignore_errors=True)
        e.accept()
