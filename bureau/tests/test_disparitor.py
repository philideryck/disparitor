"""Essais de l'application de bureau : python -m pytest bureau/tests (demande le dossier modeles/)."""
import os
import queue
import signal
import sys
import time
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import av  # noqa: E402
from PIL import Image  # noqa: E402
from PySide6.QtCore import QEventLoop, QPoint, QSettings, Qt, QTimer  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from disparitor import image as I  # noqa: E402
from disparitor import photo as Ph  # noqa: E402
from disparitor import video as V  # noqa: E402
from disparitor.fenetre import Fenetre, libre  # noqa: E402
from disparitor.service import Service, deballer, emballer  # noqa: E402

H, W, N = 240, 320, 24


def decor():
    y, x = np.mgrid[:H, :W]
    a = np.dstack([90 + x * 0.3, 120 + y * 0.3, 100 + 30 * np.sin(x / 9) * np.cos(y / 7)])
    return a.clip(0, 255).astype(np.uint8)


def image_video(k):
    a = decor()
    a[90:150, 30 + 8 * k:70 + 8 * k] = (230, 40, 30)
    return a


@pytest.fixture(scope="session")
def clip(tmp_path_factory):
    f = str(tmp_path_factory.mktemp("video") / "carré qui passe.mp4")
    c = av.open(f, "w")
    s, t = c.add_stream("libx264", rate=24), c.add_stream("aac", rate=48000)
    s.width, s.height, s.pix_fmt, s.options = W, H, "yuv420p", {"crf": "12"}
    for k in range(N):
        c.mux(s.encode(av.VideoFrame.from_ndarray(image_video(k), format="rgb24")))
    for k in range(46):
        a = av.AudioFrame.from_ndarray((np.sin(np.arange(1024) / 20) * 0.3).astype(np.float32)[None], format="fltp", layout="mono")
        a.sample_rate, a.pts = 48000, k * 1024
        c.mux(t.encode(a))
    c.mux(s.encode())
    c.mux(t.encode())
    c.close()
    return f


@pytest.fixture(scope="session")
def appli():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def fenetre(appli, tmp_path):
    w = Fenetre(QSettings(str(tmp_path / "r.ini"), QSettings.IniFormat))
    w.messages = []
    w.annoncer = lambda t, *a: w.messages.append(t)
    w.show()
    yield w
    w.enregistre, w.occupe = True, False
    w.close()


def attendre(f, s=60):
    fin = time.time() + s
    while not f():
        b = QEventLoop()
        QTimer.singleShot(20, b.quit)
        b.exec()
        assert time.time() < fin, "trop long"


def tracer(w, x0, y0, x1, y1):
    T = w.toile

    def p(x, y):
        return QPoint(round(T.x + x * T.z), round(T.y + y * T.z))
    QTest.mousePress(T, Qt.LeftButton, Qt.NoModifier, p(x0, y0))
    for k in range(1, 6):
        QTest.mouseMove(T, p(x0 + (x1 - x0) * k / 5, y0 + (y1 - y0) * k / 5))
    QTest.mouseRelease(T, Qt.LeftButton, Qt.NoModifier, p(x1, y1))


def ouvrir_clip(w, clip):
    w.ouvrir(clip)
    attendre(lambda: w.type == "video" and w.q_brut is not None)


def test_masque_emballe():
    m = np.zeros((50, 71), np.uint8)
    m[7:20, 9:64] = 1
    assert (deballer(emballer(m)) == m).all()
    assert emballer(m * 0) is None


def test_photo_conserve_infos(tmp_path):
    im = Image.fromarray(decor())
    ex = im.getexif()
    ex[0x0112], ex[0x0132] = 6, "2024:05:06 07:08:09"
    im.save(tmp_path / "a.jpg", exif=ex)
    p = Ph.ouvrir(tmp_path / "a.jpg")
    assert p.px.shape == (W, H, 3)  # redressée
    Ph.enregistrer(p, tmp_path / "b.jpg")
    e = Image.open(tmp_path / "b.jpg").getexif()
    assert e.get(0x0132) == "2024:05:06 07:08:09" and e.get(0x0112) in (None, 1)
    (tmp_path / "c.jpg").write_bytes(b"rien")
    with pytest.raises(I.Refus):
        Ph.ouvrir(tmp_path / "c.jpg")


def test_nom_libre(tmp_path):
    (tmp_path / "a.png").touch()
    (tmp_path / "a_2.png").touch()
    assert libre(tmp_path / "a.png").name == "a_3.png"


def test_effacement_photo(fenetre, tmp_path):
    w = fenetre
    Image.fromarray(image_video(5)).save(tmp_path / "x.png")
    w.ouvrir(tmp_path / "x.png")
    w.choisir_outil("rect")
    tracer(w, 66, 86, 114, 154)
    w.effacer()
    attendre(lambda: not w.occupe)
    assert w.modifie == 1, w.messages
    assert np.abs(w.photo.px[95:145, 75:105].astype(int) - decor()[95:145, 75:105]).mean() < 14
    w.annuler()
    assert (w.photo.px == image_video(5)).all() and w.objet.cles
    w.refaire()
    assert w.enregistrer_sous(tmp_path / "y.png", "png") and Image.open(tmp_path / "y.png").size == (W, H)
    assert not w.enregistrer_sous(tmp_path / "x.png", "png")  # jamais par-dessus l'original


def test_video_entiere_et_passage(fenetre, clip, tmp_path):
    w = fenetre
    ouvrir_clip(w, clip)
    w.aller(8)
    attendre(lambda: w.i_vue == 8)
    w.cliquer(114, 120)
    attendre(lambda: not w.cherche)
    assert I.iou(w.objet.cles[8], np.pad(np.ones((60, 40), np.uint8), ((90, 90), (94, 186)))) > 0.8
    for sortie, n in (("tout", N), ("passage", 10)):
        w.p["sortie"] = sortie
        w.borner("a", 4)
        w.borner("b", 13)
        w.messages.clear()
        w.effacer()
        attendre(lambda: w.resultat or w.messages)
        assert w.resultat, w.messages
        f = tmp_path / f"{sortie}.mp4"
        assert w.enregistrer_sous(f, "mp4")
        with av.open(str(f)) as c:
            assert len(c.streams.audio) == 1
        v = V.Lecteur(f)
        assert len(v) == n
        k = 8 if sortie == "tout" else 4
        assert np.abs(v.image(k)[95:145, 100:128].astype(int) - decor()[95:145, 100:128]).mean() < 16
        v.fermer()
        w.enregistre = True
        w.retour()


def test_arret_et_panne(fenetre, clip):
    w = fenetre
    ouvrir_clip(w, clip)
    w.choisir_outil("rect")
    tracer(w, 25, 85, 75, 155)
    w.effacer()
    w.arreter()
    attendre(lambda: not w.occupe, 20)
    assert not w.resultat and w.objet.cles
    w.effacer()
    os.kill(w.service.proc.pid, signal.SIGKILL)
    attendre(lambda: not w.occupe, 20)
    assert w.messages and w.objet.cles  # la sélection survit à la panne
    w.effacer()
    attendre(lambda: not w.occupe)
    assert w.resultat


def test_fichier_illisible(tmp_path):
    q = queue.Queue()
    s = Service(lambda *m: q.put(m))
    s.demander("suivre", str(tmp_path / "absent.mp4"), 0, 1, [])
    m = q.get(timeout=60)
    s.fermer()
    assert m[0] == "refus" and "ne s'ouvre pas" in m[2]
