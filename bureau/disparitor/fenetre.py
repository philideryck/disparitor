"""Fenêtre principale."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PySide6.QtCore import QLockFile, QObject, QSettings, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFontMetrics, QGuiApplication, QIcon, QImage, QKeySequence, QPainter, QPixmap
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QMainWindow, QMenu, QMessageBox,
                               QProgressBar, QPushButton, QScrollArea, QSizePolicy, QSlider, QStackedWidget, QToolButton, QVBoxLayout, QWidget)

from . import __version__, exemples, projet, veille
from . import guide as Gu
from . import lots as Lo
from . import photo as Ph
from . import reglages as Re
from . import style as St
from .ecriture import FORMATS
from .image import Refus, redim, redim_masque
from .service import Service, deballer
from .video import MAX_IMAGES
from .vues import Defileur, Demo, Frise, Toile, Vignettes, teinter, vers_qimage

VIDEOS = "mp4 mov m4v mkv webm avi mts m2ts ts wmv mpg mpeg 3gp flv".split()
OUTILS = [("clic", "Clic", "S", "Clic : l'objet sous la souris est reconnu"), ("pinceau", "Pinceau", "B", "Pinceau : peindre la zone à effacer"),
          ("gomme", "Gomme", "E", "Gomme : retirer une partie de la sélection"), ("rect", "Cadre", "R", "Cadre : tout effacer dans un rectangle. Dans une vidéo, un titre ou une étiquette encadrés sont reconnus tout seuls"),
          ("lasso", "Lasso", "L", "Lasso : entourer à main levée"), ("main", "Déplacer", "H", "Déplacer la vue")]
AIDES = {"clic": "Cliquez sur l'objet à effacer, ou encadrez-le", "pinceau": "Peignez l'objet à effacer", "gomme": "La gomme corrige une sélection existante",
         "rect": "Tracez un cadre à effacer", "lasso": "Entourez l'objet à effacer", "main": ""}
ETAPES = {"lecture": "Lecture du passage", "suivi": "Suivi de l'objet", "camera": "Analyse du mouvement de la caméra", "fond": "Reconstruction du décor",
          "ecriture": "Écriture de la vidéo", "effacement": "Reconstruction du décor", "retour": "Suivi de l'objet vers le début du passage",
          "rendu": "Reconstruction du décor et écriture de la vidéo", "logo": "Étude du logo", "textes": "Recherche des textes",
          "raccord": "Essai de raccord", "assemblage": "Assemblage du fichier", "controle": "Contrôle du fichier final"}
RECHERCHE_MAX = 300  # secondes de vidéo fouillées en une fois
DEFAUTS = {"outil": "clic", "taille": 40, "marge": 6, "margeVideo": 11, "qualite": "soigne", "sortie": "tout", "son": True, "guide": True, "avances": False,
           "format": "h264", "fidelite": "fidele", "recopie": True, "dossierSortie": ""}
DU_PROJET = ("marge", "margeVideo", "qualite", "sortie", "son", "format", "fidelite", "recopie")  # réglages rangés avec chaque projet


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


def bilan(r):
    """Ce qui a été fait, en une ou deux phrases."""
    n, k = r["images"], r["recalculees"]
    fr = "{:,}".format
    t = f"{fr(k)} images refaites, {fr(n - k)} recopiées sans perte." if k < n else f"{fr(n)} images."
    if r["son_perdu"]:
        t += " Une piste son n'a pas pu être conservée."
    if r["sous_titres_perdus"]:
        t += " Des sous-titres n'ont pas pu être conservés dans ce format."
    return re.sub(r"(?<=\d),(?=\d)", "\u202f", t)


def de_qimage(q):
    q = q.convertToFormat(QImage.Format_RGBA8888 if q.hasAlphaChannel() else QImage.Format_RGB888)
    c = 4 if q.hasAlphaChannel() else 3
    return np.frombuffer(q.constBits(), np.uint8).reshape(q.height(), q.bytesPerLine())[:, :q.width() * c].reshape(q.height(), q.width(), c).copy()


@dataclass
class Objet:
    id: int
    couleur: str
    fixe: bool = False
    cles: dict = field(default_factory=dict)   # numéro d'image -> masque posé à la main
    piste: tuple = None                        # (première image, masques emballés)
    a_jour: bool = False
    auto: bool = False                         # « fixe » a été choisi par l'application, en reconnaissant un logo
    inc: dict = None                           # texte ou étiquette incrustés : {a, b, encre, i, m, texte, vifs}, donnés par l'examen de la zone
    incs: list = field(default_factory=list)   # ses états précédents (avant une retouche), pour annuler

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
    def __init__(self, reglages=None, journal=None, donnees=None):
        """donnees : dossier où garder d'une fois sur l'autre le travail en cours, la file d'attente et les calculs interrompus."""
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
        for k, bons in (("outil", AIDES), ("format", FORMATS), ("fidelite", ("fidele", "legere")), ("sortie", ("tout", "passage")), ("qualite", ("soigne", "rapide"))):
            if self.p[k] not in bons:
                self.p[k] = DEFAUTS[k]
        self.dossier = Path(tempfile.mkdtemp(prefix="disparitor-"))
        self.donnees, self.verrou = self.dossier / "donnees", None
        if donnees:
            self.verrou = QLockFile(str(Path(donnees) / "ouvert.lock"))
            self.verrou.setStaleLockTime(0)
            if self.verrou.tryLock(0):  # une seconde fenêtre lancée en même temps travaille à part, sans gêner la première
                self.donnees = Path(donnees)
        self.travaux, self.f_reprise = self.donnees / "travaux", self.donnees / f"reprise{projet.EXTENSION}"
        self.journal, self.lot, self.refus, self.ecrit = journal, None, None, False
        self.file = Lo.File(self.donnees / "file")
        self.projet = self.signe = self.signe_projet = self.a_restaurer = None
        self.codec, self.sans_copie = "", None
        self.type = self.photo = self.defileur = self.vig = self.resultat = None
        self.vigs = []
        self.chemin, self.nom, self.occupe, self.cherche, self.lecture = None, "", False, False, False
        self.examen = self.fichier_exemple = False
        self.lecon = None
        self.envie = ""                                    # ce que l'utilisateur a dit vouloir effacer : objet, titre ou logo
        self.logos = []
        self.essai_mesure, self.essai_debut = None, 0
        self.objets, self.actif, self.hist, self.futur = [], 0, [], []
        self.i = self.a = self.b = self.version = self.modifie = 0
        self.ts, self.q_brut, self.q_avant, self.candidats, self.enregistre = [0.0], None, None, None, True
        self.attentes, self.chutes, self.travail_num, self.t_travail = {}, [], None, time.monotonic()
        self._construire()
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
        self.sauveur = QTimer(self, interval=15000)
        self.sauveur.timeout.connect(self._sauver)
        self.sauveur.start()
        projet.menage(self.travaux)
        self._montrer_reprise()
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
        self.page_file = Lo.PageFile(self)
        self.pages.addWidget(self.page_file)
        v.addWidget(self.pages, 1)
        self._menus()

    def _menus(self):
        """La barre de menus ; sur Mac, elle s'affiche en haut de l'écran."""
        self.actions = {}

        def menu(nom, *lignes):
            m = self.menuBar().addMenu(nom)
            for x in lignes:
                if x is None:
                    m.addSeparator()
                    continue
                cle, t, clic, *raccourci = x
                a = m.addAction(t, lambda f=clic: f())
                a.setMenuRole(a.MenuRole.NoRole)  # Qt déplacerait sinon des lignes d'après leur nom
                if raccourci:
                    a.setShortcut(QKeySequence(raccourci[0]))
                self.actions[cle] = a
            m.aboutToShow.connect(self._etats_menus)
            return m
        menu("Fichier", ("ouvrir", "Ouvrir une photo, une vidéo ou un projet…", self.choisir, QKeySequence.Open), ("coller", "Coller une image", self.coller, QKeySequence.Paste), None,
             ("enregistrer", "Enregistrer le résultat…", self.enregistrer, "Ctrl+S"), ("projet", "Enregistrer le projet", self.enregistrer_projet),
             ("projet_sous", "Enregistrer le projet sous…", lambda: self.enregistrer_projet(True), "Ctrl+Shift+S"), None, ("accueil", "Revenir à l'accueil", self.accueil),
             ("preferences", "Préférences…", self.preferences, "Ctrl+,"), ("quitter", "Quitter", self.close, QKeySequence.Quit))
        menu("Édition", ("annuler", "Annuler", self.annuler, "Ctrl+Z"), ("refaire", "Rétablir", self.refaire, "Ctrl+Shift+Z"), None,
             ("objet", "Ajouter un autre objet", self.ajouter_objet), ("vider", "Vider la sélection", self.vider))
        menu("Traitement", ("textes", "Chercher les textes", self.chercher_textes), ("logos", "Sélectionner le logo repéré", self.choisir_logos), ("suivi", "Vérifier le suivi", self.verifier_suivi), None,
             ("essayer", "Essayer sur une seconde", self.essayer), ("effacer", "Effacer", self.effacer), None,
             ("en_file", "Mettre en file d'attente", self.mettre_en_file), ("autres", "Appliquer à d'autres vidéos…", self.appliquer_a_d_autres), ("file", "Voir la file d'attente", self.montrer_file))
        menu("Affichage", ("ajuster", "Ajuster à la fenêtre", lambda: self.toile.ajuster()), ("plus", "Agrandir", lambda: self.toile.zoomer(1.3)), ("moins", "Réduire", lambda: self.toile.zoomer(1 / 1.3)), None,
             ("comparer", "Comparer avant et après", lambda: self.c_comparer.toggle()), ("guide", "Guide pas à pas", lambda: self._guide(not self.p["guide"])))
        menu("Aide", ("aide", "Aide illustrée", self.aide, "F1"), *((f"lecon {k}", "Leçon : " + l.nom[0].lower() + l.nom[1:], lambda k=k: self.apprendre(k)) for k, l in Gu.LECONS.items()), None,
             ("diagnostic", "Enregistrer un diagnostic…", self.enregistrer_diagnostic))
        for k in ("comparer", "guide"):
            self.actions[k].setCheckable(True)
        self.actions["preferences"].setMenuRole(self.actions["preferences"].MenuRole.PreferencesRole)
        self.actions["quitter"].setMenuRole(self.actions["quitter"].MenuRole.QuitRole)

    def _etats_menus(self):
        """Ce qui n'a pas de sens pour l'instant est grisé."""
        A, v, occ, r, ici = self.actions, self.type == "video", self.occupe, self.resultat, self.type and self.pages.currentIndex() == 1
        sel = bool(ici) and any(m.any() for o in self.objets for m in o.cles.values())
        repos = bool(ici) and not occ and not self.cherche and not r
        for k, on in dict(ouvrir=not occ, coller=not occ, enregistrer=ici and self.b_enregistrer.isVisible() and not occ, projet=repos and (sel or self.modifie), projet_sous=repos and (sel or self.modifie),
                          accueil=self.type and not occ, preferences=not occ, annuler=repos and self.hist, refaire=repos and self.futur, objet=repos and v and sel, vider=repos and sel,
                          textes=repos and v, logos=repos and v and self.logos, suivi=repos and v and self.b_suivre.isVisible(), essayer=repos and v and sel, effacer=repos and sel,
                          en_file=repos and v and sel, autres=repos and v and bool(self._zones_fixes()), file=not occ, ajuster=ici, plus=ici, moins=ici,
                          comparer=ici and self.c_comparer.isVisible(), diagnostic=not occ, **{f"lecon {k}": not occ for k in Gu.LECONS}).items():
            A[k].setEnabled(bool(on))
        A["comparer"].setChecked(self.c_comparer.isChecked())
        A["guide"].setChecked(self.p["guide"])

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
        self.b_file = bouton("File d'attente", clic=self.montrer_file, bulle="Les vidéos à traiter l'une après l'autre", ic="file")
        self.b_aide = bouton("Aide", clic=self._menu_aide, bulle="Aide illustrée, leçons, guide pas à pas (F1)", ic="aide")
        for w in (m, self.l_fichier, self.b_annuler, self.b_refaire, self.b_ouvrir, self.b_file, self.b_aide):
            l.addWidget(w)
        return f

    def _accueil(self):
        s = QScrollArea(widgetResizable=True, horizontalScrollBarPolicy=Qt.ScrollBarAlwaysOff)
        f = QWidget(objectName="accueil")
        s.setWidget(f)
        tout = QVBoxLayout(f)
        tout.setContentsMargins(48, 26, 48, 26)
        tout.setSpacing(20)
        haut = QHBoxLayout()
        haut.setSpacing(40)
        g = QVBoxLayout()
        g.setSpacing(14)
        t = QLabel("Faites disparaître ce qui gêne", objectName="titre", wordWrap=True)
        i = QLabel("Un passant, un titre, un logo : montrez-le, le décor se referme derrière. Sur une photo ou dans une vidéo.", objectName="intro", wordWrap=True)
        self.depot = d = QPushButton(objectName="depot")
        d.setCursor(Qt.PointingHandCursor)
        d.setMinimumHeight(112)
        d.setAccessibleName("Choisir une photo ou une vidéo")
        d.clicked.connect(lambda: self._vouloir(""))
        dl = QVBoxLayout(d)
        for texte, nom in (("Choisir une photo ou une vidéo", "depotTitre"), ("ou glisser le fichier ici, ou coller une image", "discret")):
            q = QLabel(texte, objectName=nom, alignment=Qt.AlignCenter)
            q.setAttribute(Qt.WA_TransparentForMouseEvents)
            dl.addWidget(q, 0, Qt.AlignCenter)
        dl.setSpacing(2)
        dl.insertStretch(0)
        dl.addStretch()
        g.addStretch()
        for w in (t, i, d):
            g.addWidget(w)
        g.addStretch()
        self.demo = Demo()
        self.demo.setMinimumHeight(250)
        haut.addLayout(g, 11)
        haut.addWidget(self.demo, 9)
        tout.addLayout(haut, 1)

        self.c_reprise = QFrame(objectName="reprise")
        h = QHBoxLayout(self.c_reprise)
        h.setContentsMargins(18, 12, 12, 12)
        self.l_reprise = QLabel(wordWrap=True)
        h.addWidget(self.l_reprise, 1)
        h.addWidget(bouton("Reprendre", "petitbleu", self.reprendre))
        h.addWidget(outil("croix", "Oublier ce travail", self._oublier_reprise, 18))
        tout.addWidget(self.c_reprise)

        def rangee(nom, *cartes):
            tout.addWidget(QLabel(nom, objectName="titrebloc"))
            h = QHBoxLayout()
            h.setSpacing(14)
            for c in cartes:
                h.addWidget(c, 1)
            tout.addLayout(h)
        rangee("Que voulez-vous effacer ?",
               Gu.Choix("objet", "Un objet ou une personne", "Un clic dessus suffit", lambda: self._vouloir("objet")),
               Gu.Choix("titre", "Un titre, un nom, une date", "Les textes d'une vidéo sont trouvés tout seuls", lambda: self._vouloir("titre")),
               Gu.Choix("logo", "Le logo d'une chaîne", "Repéré à l'ouverture, retiré de tout le film", lambda: self._vouloir("logo")))
        rangee("Apprendre en essayant",
               *(Gu.Choix("photo" if k == "photo" else "lire", l.nom, l.resume, lambda k=k: self.apprendre(k)) for k, l in Gu.LECONS.items()),
               Gu.Choix("aide", "Aide illustrée", "Les outils, les solutions, les raccourcis", self.aide))
        self.f_recents = QWidget()
        self.recents = QHBoxLayout(self.f_recents)
        self.recents.setContentsMargins(0, 0, 0, 0)
        self.recents.setSpacing(4)
        tout.addWidget(self.f_recents)
        tout.addWidget(QLabel(f"Tout se passe sur votre ordinateur : vos fichiers ne sont envoyés nulle part. Version {__version__}.", objectName="petite", wordWrap=True))
        self._montrer_recents()
        return s

    def _vouloir(self, envie):
        self.envie = envie
        self.choisir()

    def _montrer_recents(self):
        while self.recents.count():
            x = self.recents.takeAt(0).widget()
            if x:
                x.deleteLater()
        l = [f for f in self._lire_recents() if os.path.isfile(f)][:4]
        self.f_recents.setVisible(bool(l))
        if l:
            self.recents.addWidget(QLabel("Fichiers récents :", objectName="petite"))
            for f in l:
                n = Path(f).name
                self.recents.addWidget(bouton(n if len(n) < 30 else n[:16] + "…" + n[-11:], None, lambda f=f: self.ouvrir(f), f))
                self.recents.itemAt(self.recents.count() - 1).widget().setObjectName("recent")
            self.recents.addStretch()

    def _lire_recents(self):
        l = self.reglages.value("recents", [])
        return [l] if isinstance(l, str) else [str(x) for x in l or []]

    def _retenir_recent(self, f):
        if f and not self.fichier_exemple:
            f = str(f)
            self.reglages.setValue("recents", [f] + [x for x in self._lire_recents() if x != f][:7])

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
            grp.addButton(b)
            ol.addWidget(b)
            self.b_outils[k] = b
        ol.addStretch()
        l.addWidget(o)
        # scène
        m = QVBoxLayout()
        m.setSpacing(0)
        self.fil = Gu.Fil()
        self.fil.ferme.connect(lambda: self._guide(False))
        m.addWidget(self.fil)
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
        self.l_pourquoi = QLabel(wordWrap=True, objectName="petite")
        self.l_pourquoi.setMinimumHeight(38)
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
        l.setContentsMargins(18, 16, 18, 16)
        l.setSpacing(22)

        def bloc(nom, *enfants):
            g = QWidget()
            k = QVBoxLayout(g)
            k.setContentsMargins(0, 0, 0, 0)
            k.setSpacing(10)
            k.addWidget(titre(nom) if isinstance(nom, str) else nom)
            for e in enfants:
                k.addWidget(e) if isinstance(e, QWidget) else k.addLayout(e)
            l.addWidget(g)
            return g

        def mot(t):
            return QLabel(t, wordWrap=True, objectName="petite")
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
        self.b_textes = bouton("Chercher les textes", None, self.chercher_textes, "Trouve les titres, les noms et les étiquettes affichés pendant le passage", "titre")
        self.g_objets = bloc("À effacer", self.liste, self.b_objet, self.b_textes, self.s_mouvement, self.b_suivre)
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
        self.b_reglages = QPushButton(objectName="repli")
        self.b_reglages.setCursor(Qt.PointingHandCursor)
        self.b_reglages.clicked.connect(lambda: (self._regler("avances", not self.p["avances"]), self.actualiser()))
        self.g_detail = d = QWidget()
        dl = QVBoxLayout(d)
        dl.setContentsMargins(0, 0, 0, 0)
        dl.setSpacing(8)
        self.m_change = mot("Pour l'eau, la foule ou un écran : chaque image est refaite seule.")
        for e in (self.c_marge, mot("À augmenter s'il reste un contour ou une ombre."), QLabel("Qualité"), self.s_qualite,
                  mot("« Rapide » convient à un fond simple : ciel, mur, sable."), self.c_change, self.m_change):
            dl.addWidget(e)
        self.g_reglages = bloc(self.b_reglages, self.c_taille, d, self.b_vider)
        # fichier final
        self.s_sortie = Segment([("tout", "Vidéo entière"), ("passage", "Passage seul")], "Vidéo à enregistrer")
        self.s_sortie.change.connect(lambda x: (self._regler("sortie", x), self._barre_temps()))
        self.c_son = QCheckBox("Garder le son", checked=self.p["son"])
        self.c_son.toggled.connect(lambda x: self._regler("son", x))
        self.l_sortie = QLabel(objectName="discret", wordWrap=True)
        self.m_sortie = mot("")
        self.c_format = Re.choix_format()
        self.c_format.currentIndexChanged.connect(lambda _: (self._regler("format", self.c_format.currentData()), self.actualiser()))
        self.m_format = mot("")
        self.b_prefs = bouton("Autres préférences", "lien", self.preferences)
        self.g_sortie = bloc("Fichier final", self.s_sortie, self.m_sortie, self.l_sortie, self.c_son, self.c_format, self.m_format, self.b_prefs)
        # résultat
        self.l_resultat = QLabel(wordWrap=True)
        self.b_retour = bouton("Revenir à la sélection", clic=self.retour)
        self.b_tout = bouton("Tout effacer", "rouge", self.tout_effacer)
        self.b_lecteur = bouton("Ouvrir dans le lecteur vidéo", clic=lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.resultat["chemin"]))),
                                bulle="Pour écouter le résultat avec le son")
        # l'outil choisi, expliqué
        self.f_outil = QFrame(objectName="carte")
        k = QVBoxLayout(self.f_outil)
        k.setContentsMargins(14, 11, 14, 12)
        k.setSpacing(3)
        self.l_outil, self.m_outil = QLabel(objectName="gras"), mot("")
        k.addWidget(self.l_outil)
        k.addWidget(self.m_outil)
        l.addWidget(self.f_outil)
        self.t_resultat = titre("Résultat")
        self.g_resultat = bloc(self.t_resultat, self.l_resultat, self.b_lecteur, self.b_retour)
        l.addStretch()
        v.addWidget(s, 1)
        # pied
        p = QFrame(objectName="pied")
        pl = QVBoxLayout(p)
        pl.setContentsMargins(18, 14, 18, 16)
        pl.setSpacing(10)
        self.c_comparer = QCheckBox("Comparer avant et après")
        self.c_comparer.toggled.connect(lambda _: self.afficher())
        self.b_essayer = bouton("Essayer sur une seconde", None, self.essayer, "Efface seulement une seconde autour de l'image affichée, pour juger du résultat", "essai")
        self.b_souci = bouton("Le résultat ne me plaît pas", None, self.souci, "Dites ce que vous voyez, je propose le bon réglage")
        self.b_effacer = bouton("Effacer", "rouge", self.effacer, "Entrée")
        self.b_enfile = bouton("Mettre en file d'attente", "lien", self.mettre_en_file, "Pour préparer plusieurs vidéos et les traiter toutes à la suite, la nuit par exemple")
        self.b_enregistrer = bouton("Enregistrer…", "bleu", self.enregistrer, touche("S"))
        for q in (self.c_comparer, self.b_souci, self.b_essayer, self.b_effacer, self.b_enfile, self.b_tout, self.b_enregistrer):
            pl.addWidget(q)
        v.addWidget(p)
        return f

    def eventFilter(self, o, e):
        if o is self.toile and e.type() == e.Type.Resize:
            self._placer()
        return super().eventFilter(o, e)

    def _placer(self):
        T, m = self.toile, 14
        L, H = T.width(), T.height()
        self.l_passage.setVisible(L > 640)  # dans une petite fenêtre, les poignées rouges suffisent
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
        elif genre == "reprise":
            if self.occupe:
                self.reprise_dite = f"Je reprends le calcul précédent : {round(r[0] * 100)} % étaient déjà faits."
        elif genre == "tombe":
            self._tombe()
        else:
            ok, ko = self.attentes.pop(r[0], (None, None))
            self.refus = r[1] if genre == "refus" else None
            garde = genre == "annule" and r[0] == self.travail_num and self.ecrit and not self.lot
            if r[0] == self.travail_num:
                self._fin_travail()
            if genre == "fini":
                if ok:
                    ok(r[1])
            else:
                if ko:
                    ko()
                if genre == "refus" and (ok or ko) and not (self.lot or self.pages.currentIndex() == 2):
                    self.annoncer(r[1])
                elif garde:
                    self.annoncer("Ce qui est déjà calculé est gardé : relancez l'effacement, il reprendra où il s'était arrêté.", 15000)
            self.actualiser()

    def _tombe(self, message="Le calcul s'est interrompu, sans doute faute de mémoire. Votre travail est conservé : relancez, "
                             "en choisissant au besoin un passage plus court."):
        t = time.monotonic()
        self.chutes = [x for x in self.chutes if t - x < 60] + [t]
        prevenir = any(ok or ko for ok, ko in self.attentes.values())
        ko = [k for _, k in self.attentes.values() if k]
        self.attentes.clear()
        self.refus = message.split(" Votre travail")[0]
        lot = self.lot
        self._fin_travail()
        self.cherche = self.examen = False
        if len(self.chutes) > 4:
            self.lot = None
            self.annoncer("Le calcul ne démarre pas sur cet ordinateur. Redémarrez Disparitor ; si cela persiste, un antivirus le bloque peut-être.", 0)
        else:
            self.service.redemarrer()
            for k in ko:
                k()
            if prevenir and not lot:
                self.annoncer(message, 15000)
        self.actualiser()

    # ---------- Travail long ----------

    def _travailler(self, nom, action, *args, ok, ko=None):
        self.pause()
        self.occupe, self.ecrit, self.reprise_dite = True, False, ""
        self.f_tailles.hide()
        self.f_annonce.hide()
        self.l_etape.setText(nom)
        self.l_detail.setText(" ")
        self.l_pourquoi.setText("Je prépare le calcul.")
        self.t_travail = time.monotonic()
        veille.bloquer()
        self.l_apercu.hide()
        self.barre.setRange(0, 0)
        self.b_arreter.setEnabled(True)
        self.b_arreter.setText("Arrêter")
        self.service.arret.clear()
        self.travail_num = self.demander(action, *args, ok=ok, ko=ko)
        self.f_travail.show()
        self.f_travail.raise_()
        self.actualiser()
        self._placer()

    def _progres(self, etape, part, restant):
        self.l_etape.setText(ETAPES.get(etape, etape))
        self.l_pourquoi.setText(self.reprise_dite or Gu.EXPLICATIONS.get(etape, ""))
        self.ecrit |= etape in ("ecriture", "rendu", "assemblage", "controle")
        self.setWindowTitle(f"{round(part * 100)} % - Disparitor")
        self.barre.setRange(0, 1000)
        self.barre.setValue(round(part * 1000))
        if self.lot:
            self.page_file.avancer(ETAPES.get(etape, etape), part, f", encore {duree(restant)} environ" if restant and restant > 1 else "")
        if self.b_arreter.isEnabled():
            self.l_detail.setText(f"{round(part * 100)} %" + (f", encore {duree(restant)} environ" if restant and restant > 1 else ""))

    def _fin_travail(self):
        self.occupe, self.travail_num = False, None
        self.garde.stop()
        self.setWindowTitle("Disparitor")
        veille.liberer()
        if time.monotonic() - self.t_travail > 20 and not self.isActiveWindow() and not (self.lot and self.file.suivant()):  # on est parti faire autre chose
            QApplication.alert(self)
            QApplication.beep()
        self.f_travail.hide()
        self.service.arret.clear()

    def arreter(self):
        if not self.occupe:
            return
        self.b_arreter.setEnabled(False)
        self.page_file.b_arreter.setEnabled(False)
        self.l_detail.setText("Arrêt en cours…")
        self.service.arret.set()
        self.garde.start()

    def _forcer_arret(self):
        if self.occupe:  # le calcul ne répond pas : on le remplace par un neuf
            self.attentes.clear()
            self.service.redemarrer()
            self._fin_travail()
            if self.lot:
                self.refus = None
                self._lot_rate()
            self.actualiser()

    def annoncer(self, texte, ms=9000, action=None):
        if self.pages.currentIndex() == 2:
            return self.page_file.dire(texte)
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
        ext = " ".join(f"*.{e} *.{e.upper()}" for e in Ph.EXTENSIONS + VIDEOS + [projet.EXTENSION[1:]])
        d = self.reglages.value("dossier", "", str)
        f, _ = QFileDialog.getOpenFileName(self, "Choisir une photo ou une vidéo", d, f"Photos, vidéos et projets ({ext});;Tous les fichiers (*)")
        if f:
            self.reglages.setValue("dossier", str(Path(f).parent))
            self.ouvrir(f)

    def _abandonner(self):
        """Vrai si l'on peut quitter le travail affiché."""
        self._sauver()
        if self.projet and self.type and not self.resultat and self._signature() != self.signe_projet:
            q = QMessageBox(QMessageBox.Question, "Disparitor", f"Le projet « {self.projet.stem} » a changé.", parent=self)
            q.setInformativeText("Voulez-vous l'enregistrer avant de continuer ?")
            o = q.addButton("Enregistrer", QMessageBox.AcceptRole)
            n = q.addButton("Ne pas enregistrer", QMessageBox.DestructiveRole)
            q.addButton("Annuler", QMessageBox.RejectRole)
            q.setDefaultButton(o)
            q.exec()
            if not (q.clickedButton() is n or q.clickedButton() is o and self.enregistrer_projet()):
                return False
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
        self.a_restaurer = None
        if f.suffix.lower() == projet.EXTENSION:
            return self.ouvrir_projet(f)
        self._ouvrir(f)

    def _ouvrir(self, f):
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
            self.fichier_exemple = True
            return True

    def exemple_video(self):
        if self._abandonner():
            QGuiApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                f = exemples.video(self.demo, self.dossier / "extrait d'exemple.mp4")
            finally:
                QGuiApplication.restoreOverrideCursor()
            self.enregistre = True
            self.ouvrir(f)
            return True

    def _remettre(self, genre, nom, chemin, w, h):
        self.pause()
        self._fermer_video()
        self.type, self.nom, self.chemin, self.W, self.H = genre, nom, chemin, w, h
        e = min(1, (1600 if genre == "image" else 960) / max(w, h))
        self.mw, self.mh = max(2, round(w * e)), max(2, round(h * e))
        self.objets, self.actif, self.hist, self.futur = [Objet(1, St.OBJETS[0])], 0, [], []
        self.i = self.i_vue = self.modifie = 0
        self.version += 1
        self.photo = self.q_brut = self.q_avant = self.resultat = None
        self.logos = []
        self.projet = self.signe = self.signe_projet = None
        self.essai_mesure = None
        self.fichier_exemple = chemin is not None and Path(chemin).parent == self.dossier
        self._retenir_recent(chemin)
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
        self._restaurer()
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
            self.codec, self.sans_copie = v["codec"], v["sans_copie"]
            d.image.connect(self._image_lue)
            d.arretee.connect(self.pause)
            self.a, self.b = 0, min(len(self.ts), MAX_IMAGES) - 1
            self.c_change.setChecked(False)
            if not self._restaurer():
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
            self.projet = None
            self.photo = self.q_brut = self.q_avant = None
            self.envie = ""
            self.l_fichier.mettre("")
            self._montrer_recents()
            self._montrer_reprise()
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
        if len(o.cles) == 1:
            for inc in ([o.inc] if o.inc else []) + o.incs:
                if o.cles.get(inc["i"]) is inc["m"]:
                    return inc
        return None

    def _retoucher(self, o, m):
        """Une incrustation reconnue est complétée ou corrigée à la main : son tracé exact suit, sa durée ne change pas."""
        inc = self.incruste(o)
        encre = deballer(inc["encre"])
        plus, moins = redim_masque(m & (1 - inc["m"]), encre.shape[1], encre.shape[0]), redim_masque(inc["m"] & (1 - m), encre.shape[1], encre.shape[0])
        encre = (encre | plus) & (1 - moins)
        if not encre.any():
            return self._changer(o, inc["i"], inc["m"], None)
        o.incs = ([inc] + [x for x in o.incs if x is not inc])[:40]
        o.inc = dict(inc, m=m, encre=self._emballer(encre))
        self._changer(o, inc["i"], inc["m"], m)

    def _changer(self, o, i, avant, m):
        self._pousser(("sel", o.id, i, avant, m))
        self._appliquer(o, i, m)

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
        gomme = self.toile.trace if self.p["outil"] == "gomme" and m is not None and getattr(self.toile, "trace", None) is not None else None
        if fini and gomme is not None:
            return self._gommer(gomme)
        if fini:
            o, i = self.objet, self.i
            if self.type == "video" and m is not None and self.p["outil"] in ("pinceau", "gomme") and self.incruste(o) and self.masque_de(o, i) is not None:
                return self._retoucher(o, m.copy())
            if self.type != "video" or self.p["outil"] not in ("rect", "lasso") or self.cherche or self.occupe or m is None:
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
            def vu(y):
                x = m if y is o else self.masque_de(y, self.i)
                return x if x is None or gomme is None or y is o else x & (1 - gomme)
            self.toile.calques = [teinter(x, y.couleur) for y in self.objets if (x := vu(y)) is not None and x.any()]

    def _gommer(self, trace):
        """La gomme retire ce qu'elle parcourt de la sélection, quel que soit l'objet auquel cela appartient."""
        i, touche = self.i, False
        for y in sorted(self.objets, key=lambda y: y is self.objet):  # l'objet choisi en dernier : il reste celui qu'on annule d'abord
            x = self.masque_de(y, i)
            if x is None or not (x & trace).any():
                continue
            touche, m = True, x & (1 - trace)
            if self.type == "video" and self.incruste(y):
                self._retoucher(y, m)
            else:
                self._changer(y, i, y.cles.get(i), m)
        if not touche:
            self.refaire_calques()
            self.annoncer("La gomme retire une partie de ce qui est coloré. Passez-la sur une zone colorée.", 6000)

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
        if e[0] == "sel":
            _, ido, i, x, y = e
            o = next((o for o in self.objets if o.id == ido), None)
            if o:
                self.actif = self.objets.index(o)
                if i != self.i:
                    self.aller(i)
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

    def _voir_objet(self, k):
        """Choisit un objet de la liste et montre une image où il figure."""
        o = self.objets[k]
        self.choisir_objet(k)
        if o.cles and self.masque_de(o, self.i) is None:
            self.aller(min(o.cles, key=lambda i: abs(i - self.i)))

    def retirer_objet(self, k):
        o = self.objets.pop(k)
        self.hist, self.futur = [e for e in self.hist if e[1] != o.id], []
        self.choisir_objet(max(0, min(self.actif - (k < self.actif), len(self.objets) - 1)))

    def _mouvement(self, v):
        o = self.objet
        o.fixe, o.a_jour, o.piste, o.auto, o.inc, o.incs = v == "fixe", False, None, False, None, []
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
            return self.poser(n if n.any() or self.type == "video" and self.objet.piste else None)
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
            if not r and inc and inc["i"] == i and pose is not None and not clic:  # un bout de texte que l'examen n'a pas vu : il complète le premier
                if self.hist:
                    self.hist.pop()
                self._appliquer(o, i, inc["m"])
                self._retoucher(o, pose | inc["m"])
                return self.annoncer("Cette zone est ajoutée au texte déjà reconnu.", 7000)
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
            a, b, encre, cible, dit, vifs = r["a"], r["b"], r["encre"], o, r["texte"], r["vifs"]
            if inc:  # une seconde étiquette désignée sur la même image : elle rejoint la première
                a, b, m = min(a, inc["a"]), max(b, inc["b"]), m | inc["m"]
                encre, vifs = self._emballer(deballer(encre) | deballer(inc["encre"])), inc["vifs"] + vifs
                dit = inc["texte"] if dit in inc["texte"] else f"{inc['texte']} {dit}".strip()
            elif set(o.cles) - {i}:  # l'objet courant est déjà pris ailleurs : l'incrustation devient un objet à part
                self._appliquer(o, i, avant)
                self.ajouter_objet()
                cible = self.objet
            self.poser(m, None if cible is not o else avant)
            cible.inc, cible.fixe, cible.auto = dict(a=a, b=b, encre=encre, i=i, m=m, texte=dit, vifs=vifs), True, True
            self._passage_des_incrustations()
            t0 = self.ts[0]
            # le tracé touche franchement un bord du cadre : le texte continue sans doute au-delà
            t, e, q = deballer(r["masque"]), self.mw / self.W, max(4, 0.15 * (zone[3] - zone[1]) * self.mw / self.W)
            gauche, droite = max(0, int(zone[0] * e)), min(self.mw, int(zone[2] * e) + 1)
            coupe = not clic and (gauche > 2 and t[:, gauche:gauche + 1].any(1).sum() > q or droite < self.mw - 2 and t[:, droite - 1:droite].any(1).sum() > q)
            if coupe:
                self.annoncer("Texte reconnu, mais il dépasse peut-être du cadre. S'il manque des lettres, tracez un second cadre autour d'elles : elles rejoindront le texte.", 20000)
            elif not self.lecon:
                self.annoncer((f"Texte incrusté reconnu, « {dit} » : il sera" if dit else "Texte incrusté reconnu : il sera") + f" effacé de {horloge(self.ts[a] - t0)} à {horloge(self.ts[b] - t0)}, "
                              "du moment où il apparaît à celui où il disparaît. Lancez l'effacement.", 15000)
            self.refaire_calques()
            self.actualiser()
        self.demander("examiner", str(self.chemin), i, zone, self.mw, self.mh, bool(clic), ok=ok, ko=fin)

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

    def _rendre(self, objets, essai=None):
        """essai : (première, dernière image) d'un essai rapide, ou None pour tout le passage."""
        a, b = essai or (self.a, self.b)
        extrait = bool(essai) or self.p["sortie"] == "passage"
        libre_disque = shutil.disk_usage(self.dossier).free
        if libre_disque < 300e6 + (0 if essai else self.chemin.stat().st_size):
            return self.annoncer("Il ne reste pas assez de place sur le disque pour écrire la vidéo. Libérez de l'espace, puis relancez.")
        fmt = "h264" if essai else self.p["format"]
        sortie = libre(self.dossier / f"{self.chemin.stem[:80]}-disparitor.{FORMATS[fmt][0]}")
        ecriture = dict(format=fmt, fidelite="fidele", recopie=False) if essai else \
            dict(format=fmt, fidelite=self.p["fidelite"], recopie=self.p["recopie"], travaux=str(self.travaux))
        if not essai:
            projet.menage(self.travaux)

        def ok(r):
            self.resultat = dict(chemin=sortie, a=a, b=b, extrait=extrait, essai=bool(essai), travail=r["travail"])
            self.enregistre = bool(essai)
            self.defileur.montrer_resultat(str(sortie), a if extrait else 0)
            if essai:
                self.essai_mesure = time.monotonic() - self.essai_debut, b - a + 1
                self.l_resultat.setText("Voici une seconde de résultat. Faites glisser la ligne sur l'image, lancez la lecture : cela vous convient ?")
            else:
                mo = f"{sortie.stat().st_size / 1e6:.1f}".replace(".", ",")
                self.l_resultat.setText(f"Vidéo {sortie.suffix[1:].upper()} de {mo} Mo, {self.W} × {self.H}. {bilan(r)} Lancez la lecture et faites glisser la ligne pour comparer.")
                self.l_resultat.setToolTip(f"Tout a été réécrit : {r['sans_copie']}." if r["sans_copie"] and self.p["recopie"] else "")
            self.toile.split = 0.5
            self.c_comparer.setChecked(True)
            self.actualiser()
            self.aller((a + b) // 2 if essai else a)
            QTimer.singleShot(0, self._vignettes)
        self._travailler("Reconstruction du décor", "rendre", str(self.chemin), a, b, [o.piste[1][a - o.piste[0]:b - o.piste[0] + 1] for o in objets], str(sortie),
                         self.p["margeVideo"], self.c_change.isChecked(), self.p["qualite"], extrait, self.p["son"], [o.fixe for o in objets],
                         [(x["a"], x["b"], x["encre"], x["vifs"]) if (x := self.incruste(o)) else None for o in objets], ecriture, ok=ok)

    def essayer(self):
        """Une seconde de résultat autour de l'image affichée, ou à défaut autour de l'image où l'objet a été désigné."""
        if self.occupe or self.cherche or self.resultat or self.type != "video" or not self.b_essayer.isEnabled():
            return
        self.f_tailles.hide()
        n = max(8, round(self.ips))
        vus = [i for i in [self.i] + [k for o in [self.objet] + self.objets for k in o.cles] if self.a <= i <= self.b
               and any((m := self.masque_de(o, i)) is not None and m.any() for o in self.objets)]
        if not vus:
            return self.annoncer("Rien n'est désigné dans le passage. Désignez ce qu'il faut effacer, ou déplacez les poignées rouges.")
        a = max(self.a, min(vus[0] - n // 2, self.b - n + 1))
        b = min(self.b, a + n - 1)
        # on tient compte de ce qui figure dans cette seconde : le reste attendra l'effacement complet
        objets = [o for o in self.objets if any(m.any() for m in o.cles.values())
                  and ((x["a"] <= b and x["b"] >= a) if (x := self.incruste(o)) else o.fixe or o.a_jour and o.piste or any(a <= k <= b for k in o.cles))]
        prets = [o for o in objets if o.a_jour and o.piste]
        faire = [o for o in objets if o not in prets]
        self.essai_debut = time.monotonic()

        def ok(l):
            pistes = {id(o): (a, p) for o, p in zip(faire, l)}
            copies = [Objet(o.id, o.couleur, o.fixe, o.cles, pistes.get(id(o), o.piste), True, o.auto, o.inc, o.incs) for o in objets]
            self._rendre(copies, (a, b))
        if not faire:
            return ok([])
        self._travailler("Préparation", "suivre", str(self.chemin), a, b,
                         [{"fixe": o.fixe, "cles": {k: self._emballer(m) for k, m in o.cles.items() if o.fixe or a <= k <= b}} for o in faire], ok=ok)

    def duree_estimee(self):
        """Durée de l'effacement complet en secondes, d'après l'essai ; None sans essai."""
        if not self.essai_mesure:
            return None
        t, n = self.essai_mesure
        incs = [self.incruste(o) for o in self.objets if o.cles]
        if incs and all(incs):
            travail = set()
            for x in incs:
                travail.update(range(max(self.a, x["a"]), min(self.b, x["b"]) + 1))
            travail = len(travail)
        else:
            travail = self.b - self.a + 1
        ecrit = (self.b - self.a + 1 if self.p["sortie"] == "passage" else len(self.ts)) - travail
        vite = self.p["format"] == "h264" and self.p["recopie"] and not self.sans_copie
        return 2 + max(0.5, t - 2) * travail / n + max(0, ecrit) / (3000 if vite else 60)

    def _signature(self):
        """Change dès que le travail change ; ne coûte rien à calculer."""
        return (self.version, self.modifie, self.a, self.b, self.c_change.isChecked(), tuple(self.p[k] for k in DU_PROJET),
                tuple((o.id, o.fixe, o.a_jour, tuple((i, id(m)) for i, m in o.cles.items()), id(self.incruste(o)) if o.inc else 0) for o in self.objets))

    def tout_effacer(self):
        if self.resultat and not self.occupe:
            self.retour()
            self.effacer()

    def souci(self):
        if self.occupe or not (self.resultat or self.modifie):
            return
        d = Gu.Souci(self, "video" if self.type == "video" else "photo")
        if d.exec() and d.choix:
            self.corriger(d.choix)

    def corriger(self, cle):
        """Revient à la sélection avec le réglage qui répond au défaut constaté."""
        v = self.type == "video"
        if v:
            i = self.i
            self.enregistre = True  # ce résultat ne convient pas : inutile de proposer de l'enregistrer
            self.retour()
            self.aller(i)
        elif self.hist and self.hist[-1][0] == "img":
            self.annuler()
        suite = "Refaites un essai pour comparer." if v else "Relancez l'effacement."
        k = "margeVideo" if v else "marge"
        if cle == "lisere":
            m = min(30, self.p[k] + 6)
            self._regler(k, m)
            t = f"La marge passe à {m} : la zone effacée est plus large. {suite}"
        elif cle == "reste":
            self.choisir_outil("pinceau")
            t = f"Peignez le morceau oublié : il rejoint la zone colorée. {suite}"
        elif cle == "trop":
            self.choisir_outil("gomme")
            t = f"Passez la gomme sur ce qui doit rester à l'image. {suite}"
        elif cle == "flou":
            m = max(2, self.p[k] - 4)
            self._regler(k, m)
            self._regler("qualite", "soigne")
            t = f"Marge resserrée à {m} et qualité soignée. Retirez aussi à la gomme tout ce qui n'a pas besoin d'être effacé. {suite}"
        elif cle == "revient":
            self.choisir_outil("clic")
            t = "Arrêtez-vous sur une image où l'objet n'est plus coloré et cliquez dessus : le suivi repartira de là. Une ou deux corrections suffisent souvent."
        else:
            self.c_change.setChecked(True)
            t = f"Chaque image sera refaite seule, sans rien emprunter aux autres. C'est plus long. {suite}"
        self.actualiser()
        self.annoncer(t, 20000)

    # ---------- Recherche des textes ----------

    def chercher_textes(self):
        if self.type != "video" or self.occupe or self.cherche or self.resultat:
            return
        a, b, n = self.a, self.b, round(RECHERCHE_MAX * self.ips)
        court = b - a + 1 > n
        if court:  # tout un film serait très long : on fouille autour de l'endroit regardé
            a = max(self.a, min(self.i - round(5 * self.ips), self.b - n + 1))
            b = a + n - 1
        t0 = self.ts[0]
        ou = f"de {horloge(self.ts[a] - t0)} à {horloge(self.ts[b] - t0)}"

        def ok(l):
            deja = [x for x in map(self.incruste, self.objets) if x]  # ceux qui sont déjà dans la liste ne sont pas proposés deux fois
            l = [t for t in l if not any(x["a"] <= t["i"] <= x["b"] and (m := deballer(t["masque"])) is not None and m.shape == x["m"].shape
                                         and (m & x["m"]).sum() > 0.5 * m.sum() for x in deja)]
            if not l:
                return self.annoncer(f"Je n'ai pas trouvé d'autre texte {ou}. S'il y en a un, tracez un cadre autour de lui." if deja else
                                     f"Je n'ai pas trouvé de texte ajouté à l'image {ou}. S'il y en a un, tracez un cadre autour de lui.", 15000)
            d = Gu.Trouvailles(self, l, lambda i: horloge(self.ts[i] - t0))
            if d.exec():
                self.prendre_textes(d.gardes(), court)
        self._travailler("Recherche des textes " + ou, "textes", str(self.chemin), a, b, self.mw, self.mh, [self._emballer(m) for m in self.logos], ok=ok)

    def prendre_textes(self, l, court=False):
        """Chaque texte retenu devient un objet, avec sa durée et son tracé."""
        premier = None
        seuls = not any(o.cles for o in self.objets)
        for t in l:
            m = redim_masque(deballer(t["masque"]), self.mw, self.mh)
            if not m.any():
                continue
            if self.objets[-1].cles:
                n = self.objets[-1].id + 1
                self.objets.append(Objet(n, St.OBJETS[(n - 1) % len(St.OBJETS)]))
            o = self.objets[-1]
            o.cles, o.piste, o.fixe, o.auto, o.a_jour = {t["i"]: m}, None, True, True, False
            o.inc = dict(a=t["a"], b=t["b"], encre=t["encre"], i=t["i"], m=m, texte=t["texte"], vifs=t["vifs"])
            premier = premier or o
        if premier is None:
            return
        self.actif = self.objets.index(premier)
        if seuls:  # rien d'autre à effacer : le passage se resserre sur ces textes
            self.a, self.b = min(t["a"] for t in l), max(t["b"] for t in l)
            self.frise.a, self.frise.b = self.a, self.b
        self._passage_des_incrustations()
        self.aller(premier.inc["i"])
        self.refaire_calques()
        self.actualiser()
        n = len(l)
        self.annoncer((f"{n} textes ajoutés à la liste" if n > 1 else "Un texte ajouté à la liste") + ". Essayez sur une seconde, puis effacez tout."
                      + (" Pour la suite du film, avancez puis cherchez à nouveau." if court else ""), 15000)

    def retour(self):
        if self.resultat["essai"]:
            self.enregistre = True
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
        if not self.type or self.occupe or not (self.modifie or self.resultat) or self.resultat and self.resultat["essai"]:
            return False
        d = self._dossier_sortie(self.chemin)
        jpg = self.type == "image" and Path(self.nom).suffix.lower() in (".jpg", ".jpeg", ".jfif", ".heic", ".heif") and self.photo.alpha is None
        ext = self.resultat["chemin"].suffix[1:] if self.type == "video" else "jpg" if jpg else "png"
        types = f"Vidéo {ext.upper()} (*.{ext})" if self.type == "video" else ";;".join(["Photo JPEG (*.jpg)", "Image PNG sans perte (*.png)"][::1 if jpg else -1])
        f, _ = QFileDialog.getSaveFileName(self, "Enregistrer", str(libre(d / f"{Path(self.nom).stem}-disparitor.{ext}")), types)
        return bool(f) and self.enregistrer_sous(f, ext)

    def enregistrer_sous(self, f, ext):
        f = Path(f)
        if f.suffix.lower() not in ((f".{ext}",) if self.type == "video" else (".jpg", ".jpeg", ".png")):
            f = f.with_name(f.name + "." + ext)
        if self.chemin and f.exists() and f.resolve() == self.chemin.resolve():
            self.annoncer("Choisissez un autre nom : votre fichier d'origine doit rester intact.")
            return False
        part = f.with_name(f".{f.stem}-partiel{f.suffix}")  # le fichier n'apparaît qu'une fois complet
        QGuiApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            if self.type == "video":
                part.unlink(missing_ok=True)
                try:
                    os.link(self.resultat["chemin"], part)  # même disque : aucun octet à recopier
                except OSError:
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
        if self.type == "video" and self.resultat["travail"]:
            shutil.rmtree(self.resultat["travail"], ignore_errors=True)  # la vidéo est en lieu sûr : ses morceaux ne servent plus
        self._oublier_reprise()
        self.actualiser()
        self.annoncer(f"{f.name} est enregistré.", 12000, ("Afficher le fichier", lambda: montrer_dans_dossier(f)))
        return True

    def _dossier_sortie(self, chemin):
        d = Path(self.p["dossierSortie"]) if self.p["dossierSortie"] and self.type == "video" else Path(chemin).parent if chemin else Path.home() / "Desktop"
        return d if os.access(d, os.W_OK) else Path.home()

    # ---------- Projets ----------

    def _etat(self):
        """Tout ce qu'il faut pour retrouver ce travail plus tard (voir le module projet)."""
        objets = []
        for o in self.objets:
            x = self.incruste(o)
            objets.append(dict(id=o.id, couleur=o.couleur, fixe=o.fixe, auto=o.auto, a_jour=bool(o.a_jour and o.piste), cles={i: self._emballer(m) for i, m in o.cles.items()},
                               piste=o.piste if o.a_jour else None, inc={k: x[k] for k in ("a", "b", "i", "encre", "texte", "vifs")} if x else None))
        photo = None
        if self.type == "image" and (self.modifie or not self.chemin):
            photo = dict(px=self.photo.px, alpha=self.photo.alpha, avant=de_qimage(self.q_avant) if self.modifie else None)
        return dict(type=self.type, nom=self.nom, chemin=str(self.chemin) if self.chemin else "", W=self.W, H=self.H, mw=self.mw, mh=self.mh, n=len(self.ts) if self.type == "video" else 1,
                    a=self.a, b=self.b, i=self.i, actif=self.actif, change=self.c_change.isChecked(), reglages={k: self.p[k] for k in DU_PROJET}, objets=objets, photo=photo)

    def enregistrer_projet(self, sous=False):
        """Vrai si le projet a bien été écrit."""
        if not self.type or self.occupe or self.cherche or self.fichier_exemple and not self.modifie and not any(o.cles for o in self.objets):
            return False
        f = self.projet
        if sous or not f:
            f, _ = QFileDialog.getSaveFileName(self, "Enregistrer le projet", str(libre(self._dossier_sortie(self.chemin) / f"{Path(self.nom).stem}{projet.EXTENSION}")),
                                               f"Projet Disparitor (*{projet.EXTENSION})")
            if not f:
                return False
            f = Path(f)
            if f.suffix.lower() != projet.EXTENSION:
                f = f.with_name(f.name + projet.EXTENSION)
        return self.ecrire_projet(f)

    def ecrire_projet(self, f):
        try:
            projet.ecrire(self._etat(), f)
        except OSError as e:
            self.annoncer(f"Le projet n'a pas pu être enregistré : {e.strerror or e}. Choisissez un autre dossier.")
            return False
        self.projet, self.signe_projet = Path(f), self._signature()
        self._retenir_recent(f)
        self.l_fichier.mettre(f"{self.nom} (projet « {self.projet.stem} »)")
        self.annoncer(f"Projet enregistré. Ouvrez « {self.projet.name} » pour retrouver ce travail tel quel.", 9000)
        return True

    def ouvrir_projet(self, f, reprise=False):
        """reprise : le fichier est une sauvegarde automatique, pas un projet que l'utilisateur a nommé."""
        try:
            etat = projet.lire(f)
        except Refus as e:
            return self.annoncer(str(e))
        source = projet.retrouver(etat, f)
        if not source and etat["type"] == "video" or not source and not etat["photo"]:
            self.annoncer(f"« {etat['nom']} » n'est plus à sa place. Montrez-moi où se trouve ce fichier.")
            source, _ = QFileDialog.getOpenFileName(self, f"Où se trouve « {etat['nom']} » ?", self.reglages.value("dossier", "", str))
            if not source:
                return
            source = Path(source)
        self.a_restaurer = etat, None if reprise else Path(f)
        if etat["type"] == "image" and etat["photo"]:
            infos = {}
            if source:
                try:
                    infos = Ph.ouvrir(source).infos
                except Refus:
                    source = None
            return self._ouvrir_photo(Ph.Photo(etat["photo"]["px"], etat["photo"].get("alpha"), infos), etat["nom"], source)
        self._ouvrir(source)

    def _restaurer(self):
        """Remet en place le travail du projet qu'on vient d'ouvrir. Faux s'il n'y a rien à remettre."""
        if not self.a_restaurer:
            return False
        (etat, f), self.a_restaurer = self.a_restaurer, None
        v = self.type == "video"
        n = len(self.ts) if v else 1
        if (etat["type"], etat["W"], etat["H"], etat["mw"], etat["mh"]) != (self.type, self.W, self.H, self.mw, self.mh) or etat["n"] not in (n, None):
            self.annoncer("Ce fichier n'est plus le même que celui du projet : ce qui avait été désigné n'a pas pu être remis en place.", 20000)
            return False
        objets = []
        for x in etat["objets"]:
            o = Objet(int(x["id"]), QColor(x["couleur"]).name(), bool(x["fixe"]), auto=bool(x["auto"]))
            o.cles = {i: m for i, e in x["cles"].items() if 0 <= i < n and (m := deballer(e)) is not None and m.shape == (self.mh, self.mw)}
            if x["piste"] and x["a_jour"]:
                o.piste, o.a_jour = x["piste"], True
            q = x["inc"]
            if q and q["i"] in o.cles and 0 <= q["a"] <= q["b"] < n:
                o.inc = dict(q, m=o.cles[q["i"]])
            objets.append(o)
        self.objets, self.actif = objets, max(0, min(etat["actif"], len(objets) - 1))
        for k in DU_PROJET:
            if type(etat["reglages"].get(k)) is type(DEFAUTS[k]):
                self.p[k] = etat["reglages"][k]
        self.c_change.setChecked(bool(etat["change"]))
        self.c_son.setChecked(self.p["son"])
        if v:
            self.b = n - 1 if etat["b"] is None else max(0, min(etat["b"], n - 1))
            self.a = max(0, min(etat["a"], self.b))
            self.aller(max(0, min(etat["i"], n - 1)))
        elif etat["photo"] and etat["photo"].get("avant") is not None:
            a = etat["photo"]["avant"]
            self.q_avant = QImage(a.tobytes(), a.shape[1], a.shape[0], a.shape[1] * a.shape[2], QImage.Format_RGB888 if a.shape[2] == 3 else QImage.Format_RGBA8888).copy()
            self.modifie, self.enregistre = 1, False
        if f:
            self.projet, self.signe_projet = f, self._signature()
            self._retenir_recent(f)
            self.l_fichier.mettre(f"{self.nom} (projet « {f.stem} »)")
        return True

    def _sauver(self):
        """Sauvegarde automatique : le dernier travail se retrouve à l'accueil, même après une panne."""
        if not self.type or self.cherche or self.fichier_exemple or not (self.modifie and not self.enregistre or any(o.cles for o in self.objets)):
            return
        s = self._signature()
        if s == self.signe or self.occupe and self.type == "image":
            return
        try:
            self.donnees.mkdir(parents=True, exist_ok=True)
            projet.ecrire(self._etat(), self.f_reprise)
            self.signe = s
        except OSError as e:
            print("sauvegarde", repr(e))

    def _oublier_reprise(self):
        self.f_reprise.unlink(missing_ok=True)
        self.signe = self._signature() if self.type else None
        self.c_reprise.hide()

    def _montrer_reprise(self):
        self.c_reprise.hide()
        try:
            etat = projet.lire(self.f_reprise)
            quand = time.localtime(self.f_reprise.stat().st_mtime)
        except (Refus, OSError):
            return
        n = sum(bool(o["cles"]) for o in etat["objets"])
        quoi = (f", {n} objets désignés" if n > 1 else ", un objet désigné" if n else "")
        nom = etat["nom"].replace("&", "&amp;").replace("<", "&lt;")
        self.l_reprise.setText(f"<b>Reprendre votre dernier travail ?</b><br>{nom}{quoi}, le {time.strftime('%d/%m à %H:%M', quand)}")
        self.c_reprise.show()

    def reprendre(self):
        if not self.occupe and self._abandonner():
            self.ouvrir_projet(self.f_reprise, True)

    # ---------- File d'attente ----------

    def _demande_sortie(self, chemin):
        """Un nom de fichier qui n'écrase rien et qu'aucun autre travail n'a déjà pris."""
        ext, pris, k = FORMATS[self.p["format"]][0], {t["sortie"] for t in self.file.travaux}, 2
        base = f = self._dossier_sortie(chemin) / f"{Path(chemin).stem}-disparitor.{ext}"
        while f.exists() or str(f) in pris:
            f, k = base.with_name(f"{base.stem} {k}{base.suffix}"), k + 1
        return f

    def mettre_en_file(self):
        """Le travail affiché, tel qu'il est préparé, sera fait plus tard."""
        if self.type != "video" or self.occupe or self.cherche or self.resultat or not self.b_effacer.isEnabled():
            return
        for o in self.objets:
            if o.cles and not o.fixe and not any(self.a <= k <= self.b for k in o.cles):
                return self.annoncer(f"{o.nom} n'est désigné sur aucune image du passage. Désignez-le, ou déplacez les poignées rouges.")
        try:
            self.file.ajouter(self._etat(), self._demande_sortie(self.chemin))
        except OSError as e:
            return self.annoncer(f"La file d'attente n'a pas pu être enregistrée : {e.strerror or e}.")
        self._oublier_reprise()
        self.actualiser()
        n = self.file.compte("attente")
        self.annoncer("Cette vidéo est dans la file d'attente. " + (f"{n} vidéos attendent. " if n > 1 else "") + "Ouvrez-en une autre, ou lancez la file.", 20000, ("Voir la file", self.montrer_file))

    def _zones_fixes(self):
        """Ce qui peut se retirer au même endroit dans d'autres vidéos : logos et zones fixes, pas les titres, qui ne passent qu'un moment."""
        return [o for o in self.objets if o.cles and o.fixe and not self.incruste(o)]

    def appliquer_a_d_autres(self):
        if self.type != "video" or self.occupe or self.cherche or not self._zones_fixes():
            return
        ext = " ".join(f"*.{e} *.{e.upper()}" for e in VIDEOS)
        l, _ = QFileDialog.getOpenFileNames(self, "Vidéos où effacer la même chose, au même endroit", str(self.chemin.parent), f"Vidéos ({ext})")
        if l:
            self.ajouter_autres(l)

    def ajouter_autres(self, l):
        objets = {o.id for o in self._zones_fixes()}
        modele, mis, refuses = self._etat(), 0, []
        for f in l:
            try:
                w, h = Lo.taille(f)
            except Refus:
                refuses.append(f"{Path(f).name} (illisible)")
                continue
            if abs(w * self.H - h * self.W) > 0.02 * w * self.H:
                refuses.append(f"{Path(f).name} (image d'une autre forme)")
                continue
            e = dict(modele, nom=Path(f).name, chemin=str(f), a=0, b=None, n=None, i=0, actif=0, reglages=dict(modele["reglages"], sortie="tout"),
                     objets=[dict(o, cles={0: next(iter(o["cles"].values()))}, piste=None, a_jour=False) for o in modele["objets"] if o["id"] in objets])
            self.file.ajouter(e, self._demande_sortie(f))
            mis += 1
        self.montrer_file()
        self.page_file.dire((f"{mis} vidéos ajoutées." if mis > 1 else "Une vidéo ajoutée." if mis else "Aucune vidéo ajoutée.") + (f" Laissées de côté : {', '.join(refuses)}." if refuses else ""))

    def montrer_file(self):
        if self.occupe and not self.lot:
            return
        self.pause()
        self.f_tailles.hide()
        self.page_file.dire("")
        self.pages.setCurrentIndex(2)
        self.page_file.montrer()
        self.actualiser()

    def quitter_file(self):
        if self.lot:
            return
        self.pages.setCurrentIndex(1 if self.type else 0)
        self.actualiser()

    def lancer_file(self):
        if self.occupe or self.lot:
            return
        t = self.file.suivant()
        if not t:
            return
        self.pages.setCurrentIndex(2)
        self.page_file.dire("")
        self._lot(t)

    def _lot(self, t):
        self.lot = t
        self.file.changer(t, "cours")
        projet.menage(self.travaux, sauf=self.travaux_utiles())
        try:
            etat = self.file.lire(t)
            d = projet.demande(etat, t["sortie"], self.travaux)
            sortie = Path(t["sortie"])
            if not sortie.parent.is_dir():
                raise Refus("Le dossier où enregistrer n'existe plus.")
            if os.path.isfile(d["chemin"]) and shutil.disk_usage(sortie.parent).free < 300e6 + os.path.getsize(d["chemin"]):
                raise Refus("Il ne reste pas assez de place sur le disque.")
            if sortie.exists():  # apparu depuis : on n'écrase jamais rien
                t["sortie"] = d["sortie"] = str(libre(sortie))
        except Refus as e:
            self.refus = str(e)
            return QTimer.singleShot(0, self._lot_rate)

        def ok(r):
            if r["travail"]:
                shutil.rmtree(r["travail"], ignore_errors=True)
            self.file.changer(t, "fini", bilan(r))
            self._lot_suite()
        self._travailler("Préparation", "traiter", d, ok=ok, ko=self._lot_rate)
        self.page_file.montrer()

    def _lot_rate(self):
        t = self.lot
        if not t:
            return
        if self.refus:
            self.file.changer(t, "echec", self.refus)
            return self._lot_suite()
        self.file.changer(t, "attente", "Interrompu : il reprendra où il s'était arrêté.")
        self.lot = None
        self.montrer_file()

    def _lot_suite(self):
        t = self.file.suivant()
        if t:
            return self._lot(t)
        self.lot = None
        self.montrer_file()
        f, e = self.file.compte("fini"), self.file.compte("echec")
        self.page_file.dire("La file est terminée." + (f" {e} vidéos n'ont pas pu être traitées." if e > 1 else " Une vidéo n'a pas pu être traitée." if e else "") if f or e else "")

    def reprendre_travail(self, t):
        """Rouvre dans l'atelier une vidéo de la file, telle qu'elle a été préparée."""
        if self.occupe or not self._abandonner():
            return
        f = self.donnees / f"travail{projet.EXTENSION}"
        try:
            shutil.copyfile(self.file.projet(t), f)
        except OSError:
            return self.page_file.dire("Ce travail n'est plus lisible. Retirez-le de la liste.")
        self.file.retirer(t)
        self.pages.setCurrentIndex(1 if self.type else 0)
        self.ouvrir_projet(f, True)

    def travaux_utiles(self):
        """Les dossiers de calcul à ne pas effacer maintenant."""
        return {self.resultat["travail"]} if self.resultat and self.resultat.get("travail") else set()

    def lire_dehors(self, f):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(f)))

    def montrer_fichier(self, f):
        montrer_dans_dossier(f)

    # ---------- Préférences et diagnostic ----------

    def preferences(self):
        if not self.occupe:
            Re.Preferences(self).exec()
            self.actualiser()

    def enregistrer_diagnostic(self):
        f, _ = QFileDialog.getSaveFileName(self, "Enregistrer un diagnostic", str(libre(self._dossier_sortie(None) / "Diagnostic Disparitor.txt")), "Texte (*.txt)")
        if f:
            Path(f).write_text(Re.diagnostic(self), encoding="utf-8")
            self.annoncer("Diagnostic enregistré. Il décrit l'ordinateur et les dernières erreurs, sans nom de fichier ni image.")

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

    def actualiser(self):
        v, occ, r = self.type == "video", self.occupe, self.resultat
        essai = bool(r and r["essai"])
        sel = any(m.any() for o in self.objets for m in o.cles.values())
        for b, on in ((self.b_annuler, self.hist), (self.b_refaire, self.futur)):
            b.setEnabled(bool(self.type and on) and not occ and not r)
            b.setVisible(bool(self.type))
        self.b_ouvrir.setVisible(bool(self.type))
        self.b_ouvrir.setEnabled(not occ)
        n = self.file.compte("attente", "cours")
        self.b_file.setVisible(bool(self.file.travaux) and self.pages.currentIndex() != 2)
        self.b_file.setText(f"File d'attente ({n})" if n else "File d'attente")
        self.b_file.setEnabled(not occ)
        self._etats_menus()
        if not self.type:
            return
        for k, b in self.b_outils.items():
            b.setChecked(k == self.p["outil"])
            b.setEnabled(not occ)
        self.f_outils.setVisible(not r)
        for w, on in ((self.f_temps, v), (self.g_objets, v and not r), (self.g_reglages, not r), (self.g_sortie, v and not r), (self.g_resultat, bool(r)),
                      (self.c_taille, self.p["outil"] in ("pinceau", "gomme")), (self.c_change, v), (self.m_change, v), (self.b_vider, sel), (self.b_effacer, not r),
                      (self.g_detail, self.p["avances"]), (self.b_essayer, v and not r), (self.b_enfile, v and not r and sel), (self.b_tout, essai), (self.b_lecteur, bool(r) and not essai),
                      (self.b_souci, bool(self.modifie or r)), (self.b_enregistrer, bool(self.modifie or r) and not essai), (self.c_comparer, bool(self.modifie or r)), (self.b_debut, not r), (self.b_fin, not r)):
            w.setVisible(on)
        self.b_reglages.setText(("▾  " if self.p["avances"] else "▸  ") + "Réglages")
        self.b_essayer.setEnabled(sel and not occ and not self.cherche)
        self.b_textes.setEnabled(not self.cherche)
        self.t_resultat.setText("Essai" if essai else "Résultat")
        _, n, t = next(x for x in Gu.OUTILS if x[0] == self.p["outil"])
        self.f_outil.setVisible(not r and self.p["guide"])
        self.l_outil.setText(f"Outil {n}")
        self.m_outil.setText(t)
        self.m_sortie.setText("Votre vidéo complète, avec le passage corrigé." if self.p["sortie"] == "tout" else "Un petit fichier avec le passage seulement.")
        for w in (self.b_souci, self.b_tout, self.b_retour):
            w.setEnabled(not occ)
        d = self.duree_estimee() if v else None
        self.b_tout.setText("Tout effacer" + (f" (environ {max(5, round(d / 5) * 5)} s)" if d and d < 58 else f" (environ {max(1, round(d / 60))} min)" if d and d < 3500 else f" (environ {duree(d)})" if d else ""))
        for w in (self.g_objets, self.g_reglages, self.g_sortie, self.b_enregistrer, self.b_debut, self.b_fin, self.b_lire):
            w.setEnabled(not occ)
        self.c_taille.mettre(self.p["taille"])
        self.c_marge.mettre(self.p["margeVideo" if v else "marge"])
        self.s_qualite.mettre(self.p["qualite"])
        self.s_sortie.mettre(self.p["sortie"])
        self.b_enfile.setEnabled(not occ and not self.cherche)
        self.c_format.blockSignals(True)
        self.c_format.setCurrentIndex(max(0, self.c_format.findData(self.p["format"])))
        self.c_format.blockSignals(False)
        self.m_format.setText(next(t for k, _, t in Re.FORMATS if k == self.p["format"]) if self.p["format"] != "h264" else
                              "Seul le passage retouché est recalculé, le reste est recopié sans perte." if self.p["recopie"] and not self.sans_copie else "Toute la vidéo est réécrite.")
        self.b_effacer.setText("Effacer dans la vidéo" if v else "Effacer")
        self.b_effacer.setEnabled(sel and not occ and not self.cherche)
        self.b_enregistrer.setText("Enregistrer la vidéo…" if v else "Enregistrer la photo…")
        if v:
            self.c_son.setEnabled(self.a_son)
            self.c_son.setText("Garder le son" if self.a_son else "Cette vidéo n'a pas de son")
            self.s_mouvement.mettre("fixe" if self.objet.fixe else "suivi")
            self.b_suivre.setVisible(sel and any(not o.fixe and o.cles for o in self.objets))
            self.s_mouvement.setVisible(bool(self.objet.cles) and not self.incruste(self.objet))
            self.b_objet.setVisible(sel)
            self.b_suivre.setEnabled(sel)
            self.b_lire.setIcon(St.icone("pause" if self.lecture else "lire", "#ffffff"))
            self._lister()
            self._barre_temps()
        self._aider(sel)
        self._guider(sel)
        self.afficher()

    # ---------- Guide, aide et leçons ----------

    def _guide(self, on):
        self._regler("guide", on)
        self.actualiser()

    def _menu_aide(self):
        m = QMenu(self)
        m.addAction(St.icone("aide"), "Aide illustrée", self.aide)
        for k, l in Gu.LECONS.items():
            m.addAction(St.icone("photo" if k == "photo" else "lire"), "Leçon : " + l.nom[0].lower() + l.nom[1:], lambda k=k: self.apprendre(k)).setEnabled(not self.occupe)
        m.addSeparator()
        x = m.addAction("Montrer le guide pas à pas", lambda: self._guide(not self.p["guide"]))
        x.setCheckable(True)
        x.setChecked(self.p["guide"])
        m.exec(self.b_aide.mapToGlobal(self.b_aide.rect().bottomLeft()))

    def aide(self, page=0):
        d = Gu.Aide(self, self.demo, page)
        d.lecon.connect(lambda k: QTimer.singleShot(0, lambda: self.apprendre(k)))
        d.exec()

    def apprendre(self, cle):
        """Ouvre l'exemple de la leçon, puis accompagne les gestes un à un."""
        if self.occupe:
            return
        if self.lecon:
            self.lecon.fermer()
        avant = self.version
        if not Gu.LECONS[cle].ouvrir(self):
            return

        def pret():
            if self.type and self.version != avant and self.fichier_exemple and self.q_brut is not None:
                self.choisir_outil("clic")
                self.lecon = l = Gu.Bulle(self, cle)
                l.finie.connect(self._fin_lecon)
                self.actualiser()
            elif time.monotonic() - t < 20:
                QTimer.singleShot(60, pret)
        t = time.monotonic()
        pret()

    def _fin_lecon(self):
        self.lecon = None
        self.actualiser()

    def _guider(self, sel):
        """Le bandeau du guide : où l'on en est, quoi faire maintenant."""
        self.fil.setVisible(self.p["guide"] and not self.lecon)
        r, v = self.resultat, self.type == "video"
        etapes = ["Désigner", "Essayer", "Effacer", "Enregistrer"] if v else ["Désigner", "Effacer", "Enregistrer"]
        if self.occupe:
            k = 0 if self.l_etape.text().startswith("Recherche") else 2 if v else 1
            return self.fil.mettre(etapes, k, "Le calcul est en cours. Vous pouvez utiliser autre chose pendant ce temps : je vous préviens à la fin.")
        if r and r["essai"]:
            return self.fil.mettre(etapes, 1, "Voici le résultat sur une seconde : faites glisser la ligne pour comparer. S'il vous convient, traitez tout le passage.",
                                   ("Tout effacer", self.tout_effacer), ("Il ne me plaît pas", self.souci))
        if r or self.modifie and not sel:
            if self.enregistre:
                t = "C'est enregistré. Votre fichier d'origine n'a pas changé. Vous pouvez ouvrir un autre fichier" + ("." if v else ", ou désigner autre chose sur cette photo.")
                return self.fil.mettre(etapes, len(etapes) - 1, t)
            t = "C'est effacé. Regardez le résultat, puis enregistrez-le." if v else "C'est effacé. Cochez « Comparer avant et après », enregistrez, ou désignez un autre objet à effacer."
            return self.fil.mettre(etapes, len(etapes) - 1, t, ("Enregistrer", self.enregistrer), ("Il ne me plaît pas", self.souci))
        if self.cherche:
            return self.fil.mettre(etapes, 0, "J'examine ce que vous avez désigné, un instant.")
        if sel and v:
            return self.fil.mettre(etapes, 1, "Ce qui est coloré va disparaître. Faites un essai d'une seconde : vous jugerez le résultat avant de lancer le calcul complet.",
                                   ("Essayer sur une seconde", self.essayer))
        if sel:
            return self.fil.mettre(etapes, 1, "Ce qui est coloré va disparaître. Il manque un morceau ? Cliquez dessus, ou peignez-le. Sinon, effacez.", ("Effacer", self.effacer))
        if v and self.envie == "logo":
            if self.logos:
                return self.fil.mettre(etapes, 0, "J'ai trouvé un logo présent dans toute la vidéo. Sélectionnez-le, il sera retiré du début à la fin.", ("Sélectionner le logo", self.choisir_logos))
            return self.fil.mettre(etapes, 0, "Je cherche un logo présent dans toute la vidéo. Si rien n'est proposé d'ici une minute, tracez un cadre autour de lui avec l'outil Cadre.")
        if v and self.envie == "titre":
            return self.fil.mettre(etapes, 0, "Je peux trouver les titres et les noms affichés dans le passage. Vous pouvez aussi tracer un cadre autour d'un seul.",
                                   ("Chercher les textes", self.chercher_textes))
        if v:
            return self.fil.mettre(etapes, 0, "Allez sur une image où l'on voit bien ce qui gêne, puis cliquez dessus. Pour des titres ou des noms, laissez-moi les chercher.",
                                   ("Chercher les textes", self.chercher_textes))
        self.fil.mettre(etapes, 0, "Cliquez sur ce qui gêne : son contour est trouvé tout seul. Vous pouvez aussi l'encadrer en glissant la souris.")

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
            n = len(o.cles)
            inc = self.incruste(o)
            debut = inc and horloge(self.ts[inc["a"]] - self.ts[0])
            etat = "à désigner" if not n else f"texte à {debut}" if inc else "fixe" if o.fixe else "suivi prêt" if o.a_jour else f"{n} image désignée" if n == 1 else f"{n} images désignées"
            nom = f"{o.nom}, {etat}"
            if inc and inc["texte"]:  # ce qui y est écrit le désigne mieux qu'un numéro
                nom = f"{QFontMetrics(self.font()).elidedText(inc['texte'], Qt.ElideRight, 150)}, à {debut}"
            b = QPushButton(nom, objectName="objet", checkable=True, checked=k == self.actif)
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
            b.clicked.connect(lambda _=0, k=k: self._voir_objet(k))
            b.setToolTip((f"« {inc['texte']} »\n" if inc and inc["texte"] else "") + "Cliquez pour le voir à l'image")
            l.addWidget(b, 1)
            if len(self.objets) > 1:
                l.addWidget(outil("croix", f"Retirer {o.nom}", lambda k=k: self.retirer_objet(k), 16))
            self.liste.addWidget(f)

    def _aider(self, sel):
        t = ""
        if self.cherche:
            t = "J'examine la zone : texte incrusté ou objet de la scène ?" if self.examen else "Je cherche les contours…"
        elif not (self.resultat or self.occupe or self.lecture):
            if not self.objet.cles and not (self.type == "image" and self.modifie):
                t = "Cliquez sur l'objet ou le logo à effacer, ou encadrez-le" if self.logos and self.p["outil"] == "clic" else AIDES[self.p["outil"]]
            elif self.p["outil"] == "gomme" and not self.objet.cles:
                t = AIDES["gomme"]
        self.l_aide.setText(t)
        self.l_aide.setVisible(bool(t) and (self.cherche or not self.p["guide"]))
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
        if k == Qt.Key_F1:
            return self.aide()
        if self.pages.currentIndex() == 2:
            return (self.arreter() if self.lot else self.quitter_file()) if k == Qt.Key_Escape else super().keyPressEvent(e)
        if not self.type:
            return super().keyPressEvent(e)
        if ctrl:
            if k == Qt.Key_Z:
                self.refaire() if e.modifiers() & Qt.ShiftModifier else self.annuler()
            elif k == Qt.Key_Y:
                self.refaire()
            elif k == Qt.Key_S:
                if not self.b_enregistrer.isVisible() or self.enregistre:  # pas de résultat à enregistrer : c'est du travail en cours qu'il s'agit
                    self.enregistrer_projet(bool(e.modifiers() & Qt.ShiftModifier))
                else:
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
            r = QMessageBox.question(self, "Disparitor", "Un calcul est en cours. L'arrêter et quitter ? Il reprendra où il en était la prochaine fois.")
            if r != QMessageBox.Yes:
                return e.ignore()
            self._sauver()
        elif not self._abandonner():
            return e.ignore()
        veille.liberer()
        self.service.fermer()
        self._fermer_video()
        self.sauveur.stop()
        if self.verrou:
            self.verrou.unlock()
        shutil.rmtree(self.dossier, ignore_errors=True)
        e.accept()
