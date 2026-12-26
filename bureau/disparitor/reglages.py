"""Préférences et diagnostic."""
import os
import platform
import shutil
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QVBoxLayout

from . import __version__, projet
from .guide import bouton, texte

FORMATS = [("h264", "MP4, H.264 (recommandé)", "Se lit partout. Seul le passage retouché est recalculé, si la vidéo d'origine est aussi en H.264."),
           ("hevc", "MP4, H.265", "Fichier plus léger, pour les appareils récents. Toute la vidéo est réécrite : c'est bien plus long."),
           ("prores", "MOV, ProRes 422", "Pour continuer dans un logiciel de montage. Fichier très lourd, toute la vidéo est réécrite.")]


def choix_format():
    c = QComboBox()
    c.setAccessibleName("Format du fichier")
    for k, n, t in FORMATS:
        c.addItem(n, k)
        c.setItemData(c.count() - 1, t, Qt.ToolTipRole)
    return c


def poids(n):
    return f"{n / 1e9:.1f} Go".replace(".", ",") if n > 1e9 else f"{round(n / 1e6)} Mo"


class Preferences(QDialog):
    def __init__(self, w):
        super().__init__(w)
        from .fenetre import Segment
        self.w = w
        self.setWindowTitle("Préférences")
        self.setObjectName("page")
        self.setFixedWidth(600)
        v = QVBoxLayout(self)
        v.setContentsMargins(28, 22, 28, 22)
        v.setSpacing(9)
        v.addWidget(texte("Préférences", "titreaide"))
        v.addWidget(texte("Vidéos enregistrées", "titre2"))
        self.c_format = choix_format()
        self.c_format.setCurrentIndex(max(0, self.c_format.findData(w.p["format"])))
        self.l_format = texte("", "petite")
        self.c_format.currentIndexChanged.connect(self._format)
        v.addWidget(self.c_format)
        v.addWidget(self.l_format)
        self.s_poids = Segment([("fidele", "Fidèle à l'original"), ("legere", "Fichier plus léger")], "Qualité des images recalculées")
        self.s_poids.mettre(w.p["fidelite"])
        self.s_poids.change.connect(lambda x: w._regler("fidelite", x))
        v.addWidget(self.s_poids)
        self.c_recopie = QCheckBox("Recopier sans perte ce qui n'est pas retouché", checked=w.p["recopie"])
        self.c_recopie.toggled.connect(lambda x: w._regler("recopie", x))
        v.addWidget(self.c_recopie)
        v.addWidget(texte("À décocher seulement si un appareil lit mal une vidéo enregistrée par Disparitor : elle sera alors entièrement réécrite.", "petite"))
        v.addSpacing(8)
        v.addWidget(texte("Dossier d'enregistrement", "titre2"))
        self.l_dossier = texte("")
        h = QHBoxLayout()
        self.b_choisir = bouton("Choisir un dossier…", "petit", self._choisir)
        self.b_cote = bouton("À côté de l'original", "petit", lambda: self._dossier(""))
        h.addWidget(self.b_choisir)
        h.addWidget(self.b_cote)
        h.addStretch()
        v.addWidget(self.l_dossier)
        v.addLayout(h)
        v.addSpacing(8)
        v.addWidget(texte("Calculs gardés", "titre2"))
        self.l_place = texte("")
        self.b_liberer = bouton("Libérer cette place", "petit", self._liberer)
        v.addWidget(self.l_place)
        h = QHBoxLayout()
        h.addWidget(self.b_liberer)
        h.addStretch()
        v.addLayout(h)
        v.addSpacing(8)
        self.c_guide = QCheckBox("Montrer le guide pas à pas", checked=w.p["guide"])
        self.c_guide.toggled.connect(w._guide)
        v.addWidget(self.c_guide)
        h = QHBoxLayout()
        h.addStretch()
        h.addWidget(bouton("Fermer", "bleu", self.accept))
        v.addLayout(h)
        self._format()
        self._dossier(w.p["dossierSortie"])
        self._place()
        for l in self.findChildren(QLabel):  # hauteur exacte des textes sur plusieurs lignes
            if l.wordWrap():
                l.setMinimumHeight(l.heightForWidth(600 - 56))
        v.activate()
        self.setFixedHeight(v.minimumSize().height() + 4)

    def _format(self):
        k = self.c_format.currentData()
        self.l_format.setText(next(t for q, _, t in FORMATS if q == k))
        self.c_recopie.setEnabled(k == "h264")
        self.w._regler("format", k)

    def _choisir(self):
        d = QFileDialog.getExistingDirectory(self, "Dossier où enregistrer", self.w.p["dossierSortie"] or str(Path.home()))
        if d:
            self._dossier(d)

    def _dossier(self, d):
        self.w._regler("dossierSortie", d)
        self.l_dossier.setText(f"Les vidéos terminées sont proposées dans « {d} »." if d else "Les vidéos terminées sont proposées dans le dossier de la vidéo d'origine.")
        self.b_cote.setVisible(bool(d))

    def _place(self):
        n = projet.menage(self.w.travaux, sauf=self.w.travaux_utiles())
        self.l_place.setText("Un calcul arrêté est gardé deux semaines, pour reprendre où il en était. " + (f"Place occupée : {poids(n)}." if n else "Il n'y en a aucun pour l'instant."))
        self.b_liberer.setVisible(n > 0 and not self.w.occupe)

    def _liberer(self):
        utiles = self.w.travaux_utiles()
        for d in self.w.travaux.iterdir():
            if str(d) not in utiles:
                shutil.rmtree(d, ignore_errors=True)
        self._place()


def diagnostic(w):
    """Un compte rendu à joindre à une demande d'aide. Il ne contient ni nom de fichier, ni image."""
    import av
    import cv2
    import numpy
    import onnxruntime
    from PySide6 import __version__ as qt
    from PySide6.QtGui import QGuiApplication
    l = [f"Disparitor {__version__}", f"Système : {platform.platform()}, {platform.machine()}, {os.cpu_count()} processeurs, mémoire {poids(memoire())}",
         f"Python {platform.python_version()}, Qt {qt}, FFmpeg {'.'.join(map(str, av.library_versions['libavcodec']))}, OpenCV {cv2.__version__}, "
         f"ONNX Runtime {onnxruntime.__version__} ({', '.join(onnxruntime.get_available_providers())}), NumPy {numpy.__version__}"]
    e = QGuiApplication.primaryScreen()
    if e:
        l.append(f"Écran : {e.size().width()} × {e.size().height()}, échelle {e.devicePixelRatio():g} ; fenêtre {w.width()} × {w.height()}")
    try:
        l.append(f"Place libre : {poids(shutil.disk_usage(w.travaux if w.travaux.is_dir() else w.dossier).free)} ; calculs gardés : {poids(projet.menage(w.travaux, sauf=w.travaux_utiles()))}")
    except OSError:
        pass
    l.append("Réglages : " + ", ".join(f"{k} {w.p[k]}" for k in ("qualite", "marge", "margeVideo", "sortie", "format", "fidelite", "recopie")))
    if w.type == "video":
        l.append(f"Vidéo ouverte : {w.W} × {w.H}, {len(w.ts)} images, {w.ips:.3f} images/s, {w.codec}, " + ("recopie possible" if not w.sans_copie else f"pas de recopie : {w.sans_copie}"))
    elif w.type:
        l.append(f"Photo ouverte : {w.W} × {w.H}")
    l.append(f"Objets : {sum(bool(o.cles) for o in w.objets)} ; file d'attente : {len(w.file.travaux)}")
    l += ["", "Journal :"]
    try:
        with open(w.journal, encoding="utf-8", errors="replace") as f:
            j = f.read()[-20000:]
        noms = {str(Path.home()): "~"}
        for f in [str(w.chemin or "")] + w._lire_recents():
            if f:
                noms[Path(f).stem] = "(fichier)"
        for a, b in sorted(noms.items(), key=lambda x: -len(x[0])):
            j = j.replace(a, b)
        l.append(j.strip() or "vide")
    except (OSError, TypeError):
        l.append("absent")
    return "\n".join(l) + "\n"


def memoire():
    try:
        if sys.platform == "win32":
            import ctypes

            class M(ctypes.Structure):
                _fields_ = [("l", ctypes.c_ulong), ("c", ctypes.c_ulong)] + [(k, ctypes.c_ulonglong) for k in "abdefgh"]
            m = M()
            m.l = ctypes.sizeof(m)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return m.a
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (OSError, ValueError, AttributeError):
        return 0
