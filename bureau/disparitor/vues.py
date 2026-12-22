"""Zones dessinées à la main : l'image à retoucher, la frise de la vidéo, la démonstration de l'accueil ; et le fil qui lit les images."""
import threading
import time

import cv2
import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QThread, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QImage, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QSizePolicy, QWidget

from . import style as St
from .image import Refus
from .video import Lecteur


def vers_qimage(a):
    a = np.ascontiguousarray(a)
    h, w = a.shape[:2]
    return QImage(a.data, w, h, w * 3, QImage.Format_RGB888).copy()


def hachures(coul):
    p = QPixmap(12, 12)
    p.fill(St.teinte(coul, 120))
    q = QPainter(p)
    q.setRenderHint(QPainter.Antialiasing)
    q.setPen(QPen(QColor(255, 255, 255, 120), 2))
    for d in (-12, 0, 12):
        q.drawLine(d, 12, d + 12, 0)
    q.end()
    return QBrush(p)


def teinter(m, coul):
    """Masque -> image hachurée transparente."""
    h, w = m.shape
    a = np.ascontiguousarray(m * np.uint8(255))
    im = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
    im.fill(0)
    q = QPainter(im)
    q.fillRect(0, 0, w, h, hachures(coul))
    q.setCompositionMode(QPainter.CompositionMode_DestinationIn)
    q.drawImage(0, 0, QImage(a.data, w, h, w, QImage.Format_Alpha8))
    q.end()
    return im


# ---------- Lecture en fond ----------

class Defileur(QThread):
    """Lit les images de la vidéo (et du résultat) sans jamais bloquer la fenêtre."""
    ouverte = Signal(object)       # dictionnaire de description
    refusee = Signal(str)
    image = Signal(int, object, object)  # numéro, original, résultat ou None
    arretee = Signal()             # fin de la lecture en continu

    def __init__(self, chemin):
        super().__init__()
        self.chemin, self.c = chemin, threading.Condition()
        self.voulu, self.lecture, self.resultat, self.fini = None, None, None, False
        self._r = None

    def aller(self, i):
        with self.c:
            self.voulu, self.lecture = i, None
            self.c.notify()

    def lire(self, a, b):
        with self.c:
            self.lecture, self.voulu = (a, b), None
            self.c.notify()

    def montrer_resultat(self, chemin, decalage=0):
        with self.c:
            self.resultat = (chemin, decalage) if chemin else None

    def fermer(self):
        with self.c:
            self.fini, self.lecture = True, None
            self.c.notify()
        self.wait(5000)

    def _res(self):
        r = self.resultat
        if (self._r and self._r[0]) != r:
            if self._r:
                self._r[1].fermer()
            self._r = (r, Lecteur(r[0])) if r else None
        return self._r

    def _image_res(self, i, cote):
        r = self._res()
        if not r:
            return None
        k = i - r[0][1]
        return r[1].image(k, cote) if 0 <= k < len(r[1]) else None

    def run(self):
        try:
            v = Lecteur(self.chemin)
        except Refus as e:
            return self.refusee.emit(str(e))
        except Exception as e:  # fichier abîmé au-delà de ce que FFmpeg sait dire
            return self.refusee.emit(f"Cette vidéo n'est pas lisible : {e}")
        self.ouverte.emit(dict(w=v.w, h=v.h, ts=v.ts, ips=v.ips, fin=v.fin, son=v.son is not None))
        while True:
            with self.c:
                while self.voulu is None and self.lecture is None and not self.fini:
                    self.c.wait()
                if self.fini:
                    break
                i, plage = self.voulu, self.lecture
                self.voulu = None
            try:
                if plage is None:
                    self.image.emit(i, vers_qimage(v.image(i)), self._q(self._image_res(i, None)))
                else:
                    self._continu(v, plage)
            except Exception as e:
                if plage is not None:
                    self.lecture = None
                    self.arretee.emit()
                print("lecture", repr(e))
        v.fermer()
        if self._r:
            self._r[1].fermer()

    @staticmethod
    def _q(a):
        return None if a is None else vers_qimage(a)

    def _continu(self, v, plage):
        a, b = plage
        t0 = None
        for i, img in v.images(a, b, 1280):
            if self.lecture is not plage:
                return
            if t0 is None:
                t0 = time.perf_counter() - v.ts[i]
            retard = time.perf_counter() - t0 - v.ts[i]
            if retard > 0.12 and i < b and i % 6:  # ordinateur trop lent : on saute des images plutôt que de ralentir
                continue
            r = self._image_res(i, 1280)
            q = vers_qimage(img), self._q(r)
            attente = t0 + v.ts[i] - time.perf_counter()
            if attente > 0:
                time.sleep(min(attente, 1))
            if self.lecture is not plage:
                return
            self.image.emit(i, *q)
        if self.lecture is plage:
            self.lecture = None
            self.arretee.emit()


class Vignettes(QThread):
    prete = Signal(int, object)

    def __init__(self, chemin, indices, cote):
        super().__init__()
        self.chemin, self.indices, self.cote, self.stop = chemin, indices, cote, False

    def run(self):
        try:
            v = Lecteur(self.chemin)
            for n, i in enumerate(self.indices):
                if self.stop:
                    break
                self.prete.emit(n, vers_qimage(v.image(i, self.cote)))
            v.fermer()
        except Exception as e:
            print("vignettes", repr(e))


# ---------- Image à retoucher ----------

class Toile(QWidget):
    clic = Signal(float, float)
    encadre = Signal(float, float, float, float)
    peint = Signal(object, bool)   # nouveau masque de l'objet actif, terminé
    zoome = Signal(int)

    def __init__(self):
        super().__init__()
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setAccessibleName("Image à retoucher")
        self.outil, self.taille, self.actif = "clic", 40, True
        self.W = self.H = 1
        self.img = self.avant = None
        self.calques = []          # images hachurées des sélections
        self.masque = None         # masque de l'objet actif, pour le pinceau
        self.couleur = St.OBJETS[0]
        self.comparer, self.split = False, 0.5
        self.z, self.x, self.y, self.auto = 1.0, 0.0, 0.0, True
        self.geste = self.pts = None
        self.souris, self.espace = None, False

    # vue
    def definir(self, w, h):
        self.W, self.H, self.auto = w, h, True
        self.ajuster()

    def ajuster(self):
        m = 24
        self.z = max(0.01, min((self.width() - 2 * m) / self.W, (self.height() - 2 * m) / self.H, 4))
        self.x, self.y, self.auto = (self.width() - self.W * self.z) / 2, (self.height() - self.H * self.z) / 2, True
        self._vue()

    def _vue(self):
        self.zoome.emit(round(self.z * 100))
        self.update()

    def zoomer(self, f, c=None):
        c = c or QPointF(self.width() / 2, self.height() / 2)
        z = min(32.0, max(0.02, self.z * f))
        k = z / self.z
        self.x, self.y, self.z, self.auto = c.x() - (c.x() - self.x) * k, c.y() - (c.y() - self.y) * k, z, False
        self._vue()

    def resizeEvent(self, e):
        if self.auto:
            self.ajuster()

    def _pt(self, p):
        return (p.x() - self.x) / self.z, (p.y() - self.y) / self.z

    def _sur_trait(self, p):
        return self.comparer and self.avant is not None and abs(p.x() - self.x - self.W * self.split * self.z) < 24

    # souris
    def mousePressEvent(self, e):
        if self.img is None:
            return
        p = e.position()
        if self._sur_trait(p) and e.button() == Qt.LeftButton:
            self.geste = "split"
        elif e.button() == Qt.MiddleButton or self.espace or self.outil == "main" or not self.actif:
            self.geste, self.prise = "vue", p
        elif e.button() == Qt.LeftButton:
            self.geste, self.pts, self.prise = self.outil, [self._pt(p)], p
            if self.outil in ("pinceau", "gomme"):
                self._coup(self.pts[0], self.pts[0])
        self._curseur(p)

    def mouseMoveEvent(self, e):
        p = self.souris = e.position()
        if self.geste == "split":
            self.split = min(1.0, max(0.0, self._pt(p)[0] / self.W))
        elif self.geste == "vue":
            d = p - self.prise
            self.x, self.y, self.prise, self.auto = self.x + d.x(), self.y + d.y(), p, False
        elif self.geste:
            if self.geste == "clic" and (p - self.prise).manhattanLength() > 11:
                self.geste = "cadre"  # un clic étiré devient un cadre autour de l'objet
            if self.geste in ("pinceau", "gomme"):
                self._coup(self.pts[-1], self._pt(p))
            self.pts.append(self._pt(p))
        self._curseur(p)
        self.update()

    def mouseReleaseEvent(self, e):
        g, pts, self.geste, self.pts = self.geste, self.pts, None, None
        self._curseur(e.position())
        if g in ("pinceau", "gomme"):
            self.peint.emit(self.masque, True)
        elif g == "clic":
            if 0 <= pts[0][0] < self.W and 0 <= pts[0][1] < self.H:
                self.clic.emit(*pts[0])
        elif g == "cadre":
            (a, b), (c, d) = pts[0], pts[-1]
            self.encadre.emit(max(0, min(a, c)), max(0, min(b, d)), min(self.W, max(a, c)), min(self.H, max(b, d)))
        elif g in ("rect", "lasso") and len(pts) > 1:
            m = self._masque()
            q = np.array(pts if g == "lasso" else [pts[0], (pts[-1][0], pts[0][1]), pts[-1], (pts[0][0], pts[-1][1])])
            cv2.fillPoly(m, [np.rint(q * [m.shape[1] / self.W, m.shape[0] / self.H] - 0.5).astype(np.int32)], 1)
            self.peint.emit(m, True)
        self.update()

    def leaveEvent(self, e):
        self.souris = None
        self.update()

    def wheelEvent(self, e):
        d = e.pixelDelta()
        if not d.isNull() and not e.modifiers() & (Qt.ControlModifier | Qt.MetaModifier):  # pavé tactile : on déplace
            self.x, self.y, self.auto = self.x + d.x(), self.y + d.y(), False
            return self._vue()
        self.zoomer(1.0015 ** e.angleDelta().y(), e.position())

    def event(self, e):
        if e.type() == e.Type.NativeGesture and e.gestureType() == Qt.ZoomNativeGesture:
            self.zoomer(1 + e.value(), e.position())
            return True
        return super().event(e)

    def _curseur(self, p):
        if self.geste == "split" or (not self.geste and self._sur_trait(p)):
            c = Qt.SplitHCursor
        elif self.geste == "vue":
            c = Qt.ClosedHandCursor
        elif self.espace or self.outil == "main" or not self.actif:
            c = Qt.OpenHandCursor
        else:
            c = Qt.BlankCursor if self.outil in ("pinceau", "gomme") else Qt.CrossCursor
        self.setCursor(c)

    def _masque(self):
        m = self.masque.copy() if self.masque is not None else np.zeros(self.forme, np.uint8)
        return m

    def _coup(self, a, b):
        """Trait de pinceau ou de gomme ; la taille est celle vue à l'écran."""
        if self.geste and len(self.pts) == 1 and a == b:
            self.masque = self._masque()
        m, k = self.masque, self.forme[1] / self.W
        ep = max(1, round(self.taille / self.z * k))
        cv2.line(m, *[(round(x * k - 0.5), round(y * self.forme[0] / self.H - 0.5)) for x, y in (a, b)], 0 if self.outil == "gomme" else 1, ep)
        self.peint.emit(m, False)

    def paintEvent(self, _):
        q = QPainter(self)
        q.fillRect(self.rect(), QColor("#e4ecf5"))
        if self.img is None:
            return
        q.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        r = QRectF(self.x, self.y, self.W * self.z, self.H * self.z)
        if self.z >= 3:
            q.setRenderHint(QPainter.SmoothPixmapTransform, False)
        q.drawImage(r, self._reduite("img", self.img, r))
        if self.comparer and self.avant is not None:
            t = r.x() + r.width() * self.split
            q.save()
            q.setClipRect(QRectF(r.x(), r.y(), t - r.x(), r.height()))
            q.drawImage(r, self._reduite("avant", self.avant, r))
            q.restore()
            self._trait(q, r, t)
        else:
            q.setRenderHint(QPainter.SmoothPixmapTransform)
            for c in self.calques:
                q.drawImage(r, c)
        if self.geste in ("rect", "cadre", "lasso") and self.pts:
            p = QPolygonF([QPointF(self.x + a * self.z, self.y + b * self.z) for a, b in self.pts])
            q.setBrush(St.teinte(self.couleur, 45))
            for pen in (QPen(QColor("#ffffff"), 3), QPen(QColor(self.couleur), 1.5, Qt.DashLine)):
                q.setPen(pen)
                q.drawPolygon(p) if self.geste == "lasso" else q.drawRect(QRectF(p.first(), p.last()).normalized())
        if self.souris and self.actif and self.outil in ("pinceau", "gomme") and not self.espace and self.geste != "vue":
            q.setBrush(Qt.NoBrush)
            for pen in (QPen(QColor(St.BLEU), 3), QPen(QColor("#ffffff"), 1.3)):
                q.setPen(pen)
                q.drawEllipse(self.souris, self.taille / 2, self.taille / 2)

    _petits = {}

    def _reduite(self, nom, im, r):
        """Une grande photo est d'abord réduite proprement à la taille de l'écran, puis gardée : affichage net et fluide."""
        l = int(r.width() * self.devicePixelRatioF())
        if l * 1.3 > im.width():
            return im
        cle = im.cacheKey(), l
        if self._petits.get(nom, (None,))[0] != cle:
            self._petits[nom] = cle, im.scaledToWidth(max(1, l), Qt.SmoothTransformation)
        return self._petits[nom][1]

    @staticmethod
    def _trait(q, r, t):
        q.setPen(QPen(QColor("#ffffff"), 3))
        q.drawLine(QPointF(t, r.top()), QPointF(t, r.bottom()))
        c = QPointF(t, r.center().y())
        q.setPen(QPen(QColor(St.BLEU), 2))
        q.setBrush(QColor("#ffffff"))
        q.drawEllipse(c, 17, 17)
        for s in (-1, 1):
            q.drawPolyline([c + QPointF(4 * s, -5), c + QPointF(9 * s, 0), c + QPointF(4 * s, 5)])
        q.setFont(QFont("DM Sans", 11, QFont.Bold))
        for txt, droite in (("Avant", False), ("Après", True)):
            b = QRectF(r.right() - 72 if droite else r.left() + 10, r.top() + 10, 62, 26)
            if (t < b.left()) if droite else (t > b.right()):
                q.setPen(Qt.NoPen)
                q.setBrush(QColor(255, 255, 255, 230))
                q.drawRoundedRect(b, 7, 7)
                q.setPen(QColor(St.BLEU))
                q.drawText(b, Qt.AlignCenter, txt)


class Demo(QWidget):
    """Scène d'accueil : un trait que l'on fait glisser entre avant et après."""

    def __init__(self):
        super().__init__()
        self.split = 0.56
        self.svg = [QSvgRenderer(str(St.DOSSIER / f"scene-{n}.svg")) for n in ("avant", "apres")]
        for s in self.svg:
            s.setAspectRatioMode(Qt.KeepAspectRatioByExpanding)
        self.cache = None
        self.setMouseTracking(True)
        self.setCursor(Qt.SplitHCursor)
        self.setAccessibleName("Démonstration avant et après")

    def rendu(self, k, w, h):
        im = QImage(w, h, QImage.Format_RGB32)
        im.fill(Qt.white)
        q = QPainter(im)
        q.setRenderHint(QPainter.Antialiasing)
        e = max(w / 1200, h / 1000)
        self.svg[k].render(q, QRectF((w - 1200 * e) / 2, (h - 1000 * e) / 2, 1200 * e, 1000 * e))
        q.end()
        return im

    def mouseMoveEvent(self, e):
        if e.buttons():
            self.split = min(1.0, max(0.0, e.position().x() / self.width()))
            self.update()

    mousePressEvent = mouseMoveEvent

    def paintEvent(self, _):
        d = self.devicePixelRatioF()
        t = int(self.width() * d), int(self.height() * d)
        if not self.cache or self.cache[0] != t:
            self.cache = t, self.rendu(0, *t), self.rendu(1, *t)
        q = QPainter(self)
        q.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect())
        q.drawImage(r, self.cache[2])
        x = r.width() * self.split
        q.save()
        q.setClipRect(QRectF(0, 0, x, r.height()))
        q.drawImage(r, self.cache[1])
        q.restore()
        Toile._trait(q, r, x)


# ---------- Frise ----------

class Frise(QWidget):
    deplacee = Signal(int)
    bornee = Signal(str, int)

    def __init__(self):
        super().__init__()
        self.setFixedHeight(74)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName("Frise de la vidéo")
        self.n = 1
        self.i = self.a = self.b = 0
        self.debut = 0
        self.images, self.reperes, self.editable, self.prise = [], [], True, None

    M = 12

    def _x(self, i):
        return self.M + (self.width() - 2 * self.M) * (i - self.debut) / max(1, self.n - 1)

    def _i(self, x):
        return self.debut + max(0, min(self.n - 1, round((x - self.M) / max(1, self.width() - 2 * self.M) * (self.n - 1))))

    def mousePressEvent(self, e):
        x = e.position().x()
        self.prise = "tete"
        if self.editable:
            da, db = abs(x - self._x(self.a) + 5), abs(x - self._x(self.b) - 5)
            if min(da, db) < 11:
                self.prise = "a" if da < db or (da == db and x < self._x(self.a)) else "b"
        self._bouger(x)

    def mouseMoveEvent(self, e):
        if self.prise:
            self._bouger(e.position().x())

    def mouseReleaseEvent(self, _):
        self.prise = None

    def _bouger(self, x):
        self.deplacee.emit(self._i(x)) if self.prise == "tete" else self.bornee.emit(self.prise, self._i(x))

    def paintEvent(self, _):
        q = QPainter(self)
        q.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        r = QRectF(self.M, 10, self.width() - 2 * self.M, 54)
        p = QPainterPath()
        p.addRoundedRect(r, 7, 7)
        q.save()
        q.setClipPath(p)
        q.fillRect(r, QColor("#c9d7e8"))
        if self.images:
            l = r.width() / len(self.images)
            for k, im in enumerate(self.images):
                if im is not None:
                    c = QRectF(r.x() + k * l, r.y(), l + 1, r.height())
                    e = max(c.width() / im.width(), c.height() / im.height())
                    s = QRectF((im.width() - c.width() / e) / 2, (im.height() - c.height() / e) / 2, c.width() / e, c.height() / e)
                    q.drawImage(c, im, s)
        xa, xb = self._x(self.a), self._x(self.b)
        if self.editable:
            q.fillRect(QRectF(r.x(), r.y(), xa - r.x(), r.height()), QColor(255, 255, 255, 185))
            q.fillRect(QRectF(xb, r.y(), r.right() - xb, r.height()), QColor(255, 255, 255, 185))
        q.restore()
        if self.editable:
            q.setPen(QPen(QColor(St.ROUGE), 3))
            q.setBrush(Qt.NoBrush)
            q.drawRect(QRectF(xa, r.y(), max(1, xb - xa), r.height()))
            q.setPen(Qt.NoPen)
            q.setBrush(QColor(St.ROUGE))
            for x, s in ((xa, -1), (xb, 1)):
                b = QRectF(x - (11 if s < 0 else 0), r.y() - 2, 11, r.height() + 4)
                q.drawRoundedRect(b, 4, 4)
                q.fillRect(QRectF(b.center().x() - 1, b.center().y() - 8, 2, 16), QColor("#ffffff"))
        for i, c in self.reperes:
            if self.debut <= i < self.debut + self.n:
                q.setPen(QPen(QColor("#ffffff"), 1.5))
                q.setBrush(QColor(c))
                q.drawEllipse(QPointF(self._x(i), r.bottom() + 3), 5, 5)
        x = self._x(self.i)
        q.setPen(QPen(QColor("#ffffff"), 5))
        q.drawLine(QPointF(x, 3), QPointF(x, 71))
        q.setPen(QPen(QColor(St.BLEU), 3))
        q.drawLine(QPointF(x, 3), QPointF(x, 71))
