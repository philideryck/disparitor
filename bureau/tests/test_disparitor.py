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
    attendre(lambda: not w.cherche)  # sur une vidéo, la zone tracée est examinée : texte incrusté ou objet de la scène ?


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


def test_gomme(fenetre, clip, tmp_path):
    """La gomme ne fait que retoucher une zone désignée : passée ailleurs, elle ne retient rien et le dit."""
    w = fenetre
    ouvrir_clip(w, clip)
    w._regler("taille", 30)
    w.choisir_outil("gomme")
    assert "Rien à gommer" in w.l_aide.text()
    tracer(w, 40, 100, 120, 140)  # rien n'est désigné : l'objet ne passe pas pour désigné
    assert not w.objet.cles and not w.hist and len(w.messages) == 1 and not w.b_effacer.isEnabled()
    w.choisir_outil("pinceau")
    tracer(w, 400, 300, 450, 300)  # trait hors de l'image : rien non plus
    assert not w.objet.cles and not w.hist
    for y in (100, 115, 130):
        tracer(w, 100, y, 150, y)
    plein, h = int(w.objet.cles[0].sum()), len(w.hist)
    w.choisir_outil("gomme")
    assert not w.l_aide.text()
    tracer(w, 250, 30, 300, 40)  # à côté de la zone : rien ne change, rien à annuler
    assert len(w.hist) == h and len(w.messages) == 1
    tracer(w, 100, 100, 150, 100)
    assert 0 < w.objet.cles[0].sum() < plein and len(w.hist) == h + 1 and w.b_effacer.isEnabled()
    w._regler("taille", 150)
    tracer(w, 80, 115, 170, 115)  # tout est gommé : l'image n'est plus désignée
    assert not w.objet.cles and not w.b_effacer.isEnabled() and "Rien à gommer" in w.l_aide.text()
    w.annuler()
    assert 0 < w.objet.cles[0].sum() < plein and not w.l_aide.text()
    w.aller(6)  # d'une image à l'autre, l'aide dit s'il y a de quoi gommer
    attendre(lambda: w.i_vue == 6)
    assert "Rien à gommer" in w.l_aide.text()
    w._mouvement("fixe")  # objet fixe : gommé en entier plus loin, il y est noté absent
    w.aller(9)
    attendre(lambda: w.i_vue == 9)
    assert not w.l_aide.text()
    tracer(w, 80, 115, 170, 115)
    assert set(w.objet.cles) == {0, 9} and not w.objet.cles[9].any() and w.b_effacer.isEnabled()
    w.aller(0)
    attendre(lambda: w.i_vue == 0)
    tracer(w, 80, 115, 170, 115)  # plus rien nulle part : aucune image vide ne traîne
    assert not w.objet.cles and not w.b_effacer.isEnabled()
    w.annuler()
    assert set(w.objet.cles) == {0, 9} and w.objet.cles[0].any()
    w.refaire()
    assert not w.objet.cles
    Image.fromarray(image_video(5)).save(tmp_path / "x.png")  # sur une photo
    w.ouvrir(tmp_path / "x.png")
    tracer(w, 66, 86, 114, 154)
    assert w.type == "image" and not w.objet.cles and not w.hist
    w.choisir_outil("pinceau")
    tracer(w, 66, 100, 114, 100)
    w.choisir_outil("gomme")
    tracer(w, 66, 100, 114, 100)
    assert not w.objet.cles and len(w.hist) == 2


def test_guide(fenetre, clip, tmp_path):
    """Le fil des étapes suit le travail, la consigne dit quoi faire, et les aides s'ouvrent sans jamais gêner un geste."""
    from PySide6.QtCore import QEvent
    w = fenetre
    assert not w.etapes.isVisible() and not w.g_recents.isVisible()
    Image.fromarray(image_video(5)).save(tmp_path / "x.png")
    w.ouvrir(tmp_path / "x.png")
    assert w.etapes.isVisible() and w.etapes.c == 0 and w.l_num.text() == "Étape 1 sur 4" and "hachures" in w.l_consigne.text()
    w.choisir_outil("rect")
    assert w.fiche.isVisible() and w.fiche.outil == "rect"  # la fiche d'un outil s'ouvre d'elle-même les deux premières fois
    tracer(w, 66, 86, 114, 154)
    assert not w.fiche.isVisible() and w.etapes.c == 1 and "Effacer" in w.l_consigne.text()  # le geste commence : la fiche s'efface
    w.choisir_outil("rect")
    assert w.fiche.isVisible()
    w.choisir_outil("rect")
    assert not w.fiche.isVisible()
    QApplication.sendEvent(w.b_outils["gomme"], QEvent(QEvent.Enter))  # la souris s'attarde sur un outil
    attendre(lambda: w.fiche.isVisible() and w.fiche.outil == "gomme")
    QApplication.sendEvent(w.b_outils["gomme"], QEvent(QEvent.Leave))
    assert not w.fiche.isVisible() and w.p["outil"] == "rect"
    assert not w.b_effacer.toolTip().startswith("Rien")
    w.effacer()
    assert w.etapes.c == 1 and "Calcul en cours" in w.l_consigne.text()
    attendre(lambda: not w.occupe)
    assert w.etapes.c == 2 and "Comparer" in w.l_consigne.text() and w.b_effacer.toolTip().startswith("Rien")
    assert w.enregistrer_sous(tmp_path / "y.png", "png") and w.etapes.c == 4 and w.l_num.text() == "Terminé"
    w.visiter()  # sur une photo : ni barre de temps ni liste d'objets
    v = w.visite
    assert v.isVisible() and len(v.pas) == 7 and v.l_titre.text() == "Bienvenue dans l'atelier"
    QTest.keyClick(v, Qt.Key_Right)
    assert v.n == 1 and v.l_titre.text() == "Les outils" and v.bulle.geometry().left() > w.f_outils.width()
    QTest.keyClick(v, Qt.Key_S)  # pendant la visite, le clavier ne change pas d'outil
    QTest.keyClick(v, Qt.Key_Left)
    assert v.n == 0 and w.p["outil"] == "rect"
    for _ in range(7):
        v.aller(v.n + 1)
    assert w.visite is None and w.reglages.value("visite", False, bool)
    w.ouvrir_guide(3)
    g = w.guide
    assert g.isVisible() and g.n == 3 and "liseré" in g.texte.toPlainText()
    for k in range(len(g.chapitres)):
        g.montrer(k)
        assert g.b[k].isChecked() and len(g.texte.toPlainText()) > 300
    g.c_explications.setChecked(False)  # sans les explications : fenêtre sobre, bulles ordinaires
    assert not w.f_consigne.isVisible() and not w.n_qualite.isVisible() and w.b_outils["clic"].toolTip() and w.etapes.isVisible()
    w.choisir_outil("lasso")
    assert not w.fiche.isVisible()
    g.c_explications.setChecked(True)
    assert w.f_consigne.isVisible() and w.n_qualite.isVisible() and not w.b_outils["clic"].toolTip()
    g.close()
    ouvrir_clip(w, clip)
    assert w.etapes.c == 0 and "image" in w.l_consigne.text()
    w.choisir_outil("rect")
    tracer(w, 26, 86, 74, 154)
    assert w.etapes.c == 1 and "poignées rouges" in w.l_consigne.text() and w.n_mouvement.text().startswith("Suivi")
    w._mouvement("fixe")
    assert "même place" in w.l_consigne.text() and w.n_mouvement.text().startswith("Collé")
    w.visiter()
    assert len(w.visite.pas) == 9
    w.visite.finir()
    assert w.visite is None
    w.accueil()  # les derniers fichiers ouverts sont proposés sur l'accueil, le plus récent d'abord
    assert w.g_recents.isVisible() and w._recents() == [str(Path(clip).resolve()), str((tmp_path / "x.png").resolve())]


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


# ---------- Passage : bornes, barre de temps, longs passages traités par morceaux ----------

N2 = 64


MOTIF = np.kron(np.random.default_rng(3).integers(0, 2, (12, 8, 1)), np.ones((5, 5, 1))) * (60, 30, 30) + (180, 30, 20)


def image_longue(k):
    """Un carré rouge à motif (le suivi s'appuie sur ses détails) qui traverse le décor."""
    a = decor()
    a[90:150, 30 + 3 * k:70 + 3 * k] = MOTIF
    return a


@pytest.fixture(scope="session")
def clip_long(tmp_path_factory):
    f = str(tmp_path_factory.mktemp("video") / "long.mp4")
    c = av.open(f, "w")
    s = c.add_stream("libx264", rate=24)
    s.width, s.height, s.pix_fmt, s.options = W, H, "yuv420p", {"crf": "12"}
    for k in range(N2):
        c.mux(s.encode(av.VideoFrame.from_ndarray(image_longue(k), format="rgb24")))
    c.mux(s.encode())
    c.close()
    return f


@pytest.fixture
def morceaux(monkeypatch):
    """Des morceaux de 16 images, dans la fenêtre comme dans le programme de calcul."""
    monkeypatch.setenv("DISPARITOR_MORCEAU", "16")
    monkeypatch.setattr(V, "MAX_IMAGES", 16)
    monkeypatch.setattr("disparitor.fenetre.MAX_IMAGES", 16)


def carre(k):
    m = np.zeros((H, W), np.uint8)
    m[90:150, 30 + 3 * k:70 + 3 * k] = 1
    return m


def test_bornes_du_passage(fenetre, clip):
    w = fenetre
    ouvrir_clip(w, clip)
    assert (w.a, w.b) == (0, N - 1)
    w.borner("a", 4)
    w.borner("b", 13)
    assert (w.a, w.b) == (4, 13) and not w.messages
    w.borner("a", 20)  # début placé après la fin : le passage repart de là, sans se réduire à une image
    assert (w.a, w.b) == (20, N - 1) and len(w.messages) == 1
    w.borner("b", 6)   # fin placée avant le début
    assert (w.a, w.b) == (3, 6) and len(w.messages) == 2
    w.borner("b", N + 50)
    assert (w.a, w.b) == (3, N - 1)
    w._borner_glisse("a", N + 5)  # une poignée glissée bute sur l'autre
    assert (w.a, w.b) == (N - 1, N - 1)
    assert w.l_passage.text() == "De 0:01,0 à 0:01,0 (1 image)"


def test_barre_de_temps_zoom(fenetre, clip_long):
    w = fenetre
    ouvrir_clip(w, clip_long)
    f = w.frise
    assert not f.zoomee and (f.debut, f.n) == (0, N2)
    w.borner("a", 30)
    w.borner("b", 33)   # passage trop étroit pour être réglé : la barre zoome dessus
    assert f.zoomee and f.debut <= 30 and f.debut + f.n > 33 and f.height() == 74 + f.CARTE
    assert f._x(33) - f._x(30) > 40
    w.aller(60)         # la vue suit la tête de lecture
    assert f.debut <= 60 < f.debut + f.n
    vue = f.debut, f.n
    f.zoomer(2)
    assert f.n > vue[1]
    f.tout_voir()
    assert not f.zoomee and f.height() == 74
    QTest.mouseClick(f, Qt.LeftButton, Qt.NoModifier, QPoint(round(f._x(10)), 40))
    attendre(lambda: w.i_vue == 10)
    QTest.keyClick(w, Qt.Key_O, Qt.ShiftModifier)
    attendre(lambda: w.i == 33)
    attendre(lambda: w.vig is not None and all(im is not None for im in f.images))


def _ouvrir(v, vus):
    def ouvrir(a, b, progres, exact):
        an = V.Passage(v, a, b, lambda e, p: None, lambda: None) if exact else V.morceau(v, a, b, lambda e, p: None, lambda: None)
        vus.append((an.a, an.b))
        return an
    return ouvrir


def test_long_passage_par_morceaux(clip_long, tmp_path, monkeypatch):
    v = V.Lecteur(clip_long)
    a, b = 2, 61
    objets = [{"fixe": False, "cles": {40: carre(40)}}]
    rien = lambda *x: None  # noqa: E731
    un = V.suivre_tout(v, a, b, objets, _ouvrir(v, []), rien, rien)[0]
    monkeypatch.setattr(V, "MAX_IMAGES", 16)
    vus = []
    plusieurs = V.suivre_tout(v, a, b, objets, _ouvrir(v, vus), rien, rien)[0]
    assert len(vus) >= 5 and vus[0][0] == a and max(f for _, f in vus) == b
    assert all(f - d < 16 for d, f in vus)
    for k in range(a, b + 1):  # le suivi traverse les morceaux, vers la fin comme vers le début
        m = plusieurs[k - a]
        assert m is not None, k
        vrai = I.redim_masque(carre(k), m.shape[1], m.shape[0])
        assert I.iou(m, vrai) > 0.7, (k, I.iou(m, vrai))
        assert I.iou(m, I.redim_masque(un[k - a], m.shape[1], m.shape[0])) > 0.7, k
    sortie, vus = str(tmp_path / "long.mp4"), []
    etapes = []
    V.rendre(v, a, b, _ouvrir(v, vus), lambda an: [I.redim_masque(plusieurs[k], an.w, an.h) for k in range(an.a - a, an.b - a + 1)],
             sortie, 11, False, "rapide", True, False, lambda e, p: etapes.append((e, p)), lambda: None)
    assert [d for d, _ in vus] == sorted(d for d, _ in vus) and vus[0][0] == a and vus[-1][1] == b
    assert all(vus[k][1] + 1 == vus[k + 1][0] for k in range(len(vus) - 1))
    assert {e for e, _ in etapes} == {"rendu"} and [p for _, p in etapes] == sorted(p for _, p in etapes) and etapes[-1][1] == 1
    r = V.Lecteur(sortie)
    assert len(r) == b - a + 1
    for k in range(a, b + 1):
        x = 30 + 3 * k
        assert np.abs(r.image(k - a)[95:145, x + 5:x + 35].astype(int) - decor()[95:145, x + 5:x + 35]).mean() < 16, k
    r.fermer()
    v.fermer()


def test_long_passage_dans_la_fenetre(morceaux, fenetre, clip_long, tmp_path):
    w = fenetre
    ouvrir_clip(w, clip_long)
    assert (w.a, w.b) == (0, 15)
    w.aller(20)
    attendre(lambda: w.i_vue == 20)
    w.cliquer(110, 120)
    attendre(lambda: not w.cherche)
    w.borner("a", 5)
    w.borner("b", 58)
    assert (w.a, w.b) == (5, 58)
    w.p["sortie"] = "passage"
    w.messages.clear()
    w.effacer()
    attendre(lambda: w.resultat or w.messages, 180)
    assert w.resultat, w.messages
    f = tmp_path / "long.mp4"
    assert w.enregistrer_sous(f, "mp4")
    v = V.Lecteur(f)
    assert len(v) == 54
    for k in (5, 20, 21, 36, 37, 58):
        x = 30 + 3 * k
        assert np.abs(v.image(k - 5)[95:145, x + 5:x + 35].astype(int) - decor()[95:145, x + 5:x + 35]).mean() < 16, k
    v.fermer()
    w.enregistre = True


# ---------- Logo incrusté ----------

VOILE = np.zeros((H, W, 1), np.float32)   # un « T » et un cadre blancs, à demi transparents, en haut à droite
VOILE[22:30, 232:262], VOILE[30:54, 243:251] = 0.5, 0.5
VOILE[22:54, 270:300] = 0.5
VOILE[30:46, 278:292] = 0
NL = 240                                  # 40 plans de 6 images : le décor change sans cesse derrière le logo


def image_film(k, logo=True):
    import cv2
    r = np.random.default_rng(100 + k // 6)
    a = cv2.resize(r.integers(0, 256, (5, 7, 3)).astype(np.float32), (W + 40, H), interpolation=cv2.INTER_CUBIC)[:, k % 6 * 4:k % 6 * 4 + W]
    a = np.clip(a, 0, 255)
    return (a * (1 - VOILE) + 255 * VOILE if logo else a).astype(np.uint8)


@pytest.fixture(scope="session")
def film_logo(tmp_path_factory):
    f = str(tmp_path_factory.mktemp("video") / "film.mp4")
    c = av.open(f, "w")
    s = c.add_stream("libx264", rate=24)
    s.width, s.height, s.pix_fmt, s.options = W, H, "yuv420p", {"crf": "14", "g": "6"}
    for k in range(NL):
        c.mux(s.encode(av.VideoFrame.from_ndarray(image_film(k), format="rgb24")))
    c.mux(s.encode())
    c.close()
    return f


def ecart_logo(px, k):
    """Écart moyen à l'image sans logo, sur les pixels du logo puis ailleurs."""
    d = np.abs(px.astype(int) - image_film(k, False)).mean(2)
    return d[VOILE[..., 0] > 0].mean(), d[VOILE[..., 0] == 0].mean()


def test_logo_repere_et_retire(film_logo):
    from disparitor import logo
    v = V.Lecteur(film_logo)
    blocs = logo.reperer(v)
    assert len(blocs) == 1
    m = I.redim_masque(blocs[0], W, H)
    assert m[VOILE[..., 0] > 0].mean() > 0.95 and m.sum() < 5 * (VOILE > 0).sum()
    lg = logo.Logo(v, m, 0, 23)
    assert lg.mode == "film"
    assert abs(float(np.median(lg.p[lg.voile])) - 0.5) < 0.08   # la transparence du logo est retrouvée
    for k in (3, 100, 200):
        px = v.image(k)
        avant, _ = ecart_logo(px, k)
        lg._etat = None
        apres, ailleurs = ecart_logo(lg.retirer(px.copy()), k)
        assert apres < max(4, avant / 5) and ailleurs < 3, (k, avant, apres, ailleurs)
    # une image où le logo manque (publicité) n'est pas abîmée
    lg._etat = None
    sans = image_film(50, False)
    assert np.abs(lg.retirer(sans.copy()).astype(int) - sans).mean() < 0.5
    # une zone sans rien de permanent n'est pas prise pour un logo
    m = np.zeros((H, W), np.uint8)
    m[150:190, 40:100] = 1
    assert logo.Logo(v, m, 0, 23).mode is None
    v.fermer()


def test_logo_dans_la_fenetre(fenetre, film_logo, tmp_path):
    w = fenetre
    ouvrir_clip(w, film_logo)
    attendre(lambda: w.logos)
    assert "logo" in w.messages[-1]
    w.borner("b", 30)
    w.cliquer(247, 40)   # sur le « T » : tout le logo est pris d'un coup, fixe, sur toute la vidéo
    attendre(lambda: w.objet.cles)
    o = w.objet
    assert o.fixe and (w.a, w.b) == (0, NL - 1)
    m = I.redim_masque(o.cles[0], W, H)
    assert m[VOILE[..., 0] > 0].mean() > 0.95
    w.annuler()
    assert not o.cles and not o.fixe
    w.refaire()
    w.cliquer(247, 40)   # un second clic au même endroit retire la sélection
    assert not o.cles and not o.fixe
    w.choisir_logos()
    assert o.fixe and o.cles
    w.messages.clear()
    w.effacer()
    attendre(lambda: w.resultat or w.messages, 180)
    assert w.resultat, w.messages
    f = tmp_path / "sans logo.mp4"
    assert w.enregistrer_sous(f, "mp4")
    v, src = V.Lecteur(f), V.Lecteur(film_logo)
    assert len(v) == NL
    for k in (2, 121, 236):
        avant, _ = ecart_logo(src.image(k), k)
        apres, ailleurs = ecart_logo(v.image(k), k)
        assert apres < max(5, avant / 4) and ailleurs < 4, (k, avant, apres, ailleurs)
    v.fermer()
    src.fermer()


# ---------- Textes et étiquettes incrustés ----------

NT, TITRE, ETIQ = 72, (20, 55), (8, 50)   # le titre et l'étiquette ne sont affichés qu'un moment, sur un décor qui défile


def fond_titre(k):
    import cv2
    r = np.random.default_rng(7)
    a = cv2.resize(r.integers(30, 226, (9, 30, 3)).astype(np.float32), (W + 3 * NT, H), interpolation=cv2.INTER_CUBIC)
    a += cv2.resize(r.integers(-25, 26, (60, 200, 3)).astype(np.float32), (W + 3 * NT, H), interpolation=cv2.INTER_CUBIC)
    return np.clip(a[:, 3 * k:3 * k + W], 0, 255).astype(np.uint8)


def calque_titre():
    """(couleurs, opacité) du titre, puis de l'étiquette."""
    import cv2
    t = np.zeros((H, W), np.uint8)
    cv2.putText(t, "TITRE", (56, 82), cv2.FONT_HERSHEY_SIMPLEX, 1.6, 255, 2, cv2.LINE_AA)
    e = np.zeros((H, W, 3), np.uint8)
    e[160:196, 180:290] = (240, 200, 30)
    cv2.putText(e, "Nom", (196, 187), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (40, 30, 30), 2, cv2.LINE_AA)
    return (np.full((H, W, 3), 250, np.uint8), t / 255.0), (e, (e.sum(2) > 0).astype(float))


def image_titre(k):
    a = fond_titre(k).astype(np.float32)
    for (c, o), (d, f) in zip(calque_titre(), (TITRE, ETIQ)):
        if d <= k <= f:
            a = a * (1 - o[..., None]) + c * o[..., None]
    return a.astype(np.uint8)


@pytest.fixture(scope="session")
def clip_titre(tmp_path_factory):
    f = str(tmp_path_factory.mktemp("video") / "titre.mp4")
    c = av.open(f, "w")
    s = c.add_stream("libx264", rate=24)
    s.width, s.height, s.pix_fmt, s.options = W, H, "yuv420p", {"crf": "12"}
    for k in range(NT):
        c.mux(s.encode(av.VideoFrame.from_ndarray(image_titre(k), format="rgb24")))
    c.mux(s.encode())
    c.close()
    return f


def ecart_titre(px, k, o):
    """Écart moyen au décor nu, sur les pixels de l'incrustation puis ailleurs."""
    d = np.abs(px.astype(int) - fond_titre(k)).mean(2)
    return d[o > 0.5].mean(), d[o == 0].mean()


def test_incrustation_reconnue(clip_titre, clip):
    from disparitor import incruste
    (_, ot), (_, oe) = calque_titre()
    v = V.Lecteur(clip_titre)
    m = np.zeros((H, W), np.uint8)
    m[40:92, 50:210] = 1
    r = incruste.examiner(v, 36, m)                      # le titre, désigné au milieu de sa durée
    assert r and abs(r["a"] - TITRE[0]) <= 1 and abs(r["b"] - TITRE[1]) <= 1 and not r["permanent"], r and (r["a"], r["b"])
    assert r["encre"][ot > 0.5].mean() > 0.97 and r["encre"].sum() < 4 * (ot > 0.5).sum()
    # rebouché image par image, sans rien emprunter aux autres : le texte disparaît, le reste de l'image ne change pas
    from disparitor import rebouchage
    t = rebouchage.Incrustation(v, r["encre"], r["a"], r["b"])
    for k in range(18, 41):
        src = v.image(k)
        px = src.copy()
        assert t.retirer(k, px) == (r["a"] <= k <= r["b"])
        if k in (19, 21, 30, 40):
            avant, _ = ecart_titre(src, k, ot)
            apres, _ = ecart_titre(px, k, ot)
            ailleurs = np.abs(px.astype(int) - src)[r["encre"] == 0].mean()
            assert (apres < avant / 3 if k > 20 else apres < 6) and ailleurs < 0.5, (k, avant, apres, ailleurs)
    assert t.r.appels >= 15                               # le décor défile : chaque image est recalculée
    m[:] = 0
    m[152:204, 172:298] = 1
    r = incruste.examiner(v, 30, m)                      # l'étiquette : un aplat, pris en entier avec son texte
    assert r and abs(r["a"] - ETIQ[0]) <= 1 and abs(r["b"] - ETIQ[1]) <= 1, r and (r["a"], r["b"])
    assert r["encre"][oe > 0.5].mean() > 0.97 and r["encre"].sum() < 2 * oe.sum()
    m[:] = 0
    m[100:150, 20:120] = 1
    assert incruste.examiner(v, 36, m) is None           # du décor qui défile : rien d'incrusté
    v.fermer()
    v = V.Lecteur(clip)
    m[:] = 0
    m[84:156, 24 + 80:76 + 80] = 1
    assert incruste.examiner(v, 10, m) is None           # un objet de la scène, qui se déplace
    v.fermer()


def test_incrustation_dans_la_fenetre(fenetre, clip_titre, tmp_path):
    w = fenetre
    (_, ot), (_, oe) = calque_titre()
    ouvrir_clip(w, clip_titre)
    w.aller(36)
    attendre(lambda: w.i_vue == 36)
    w.encadrer(50, 40, 210, 92)                          # un cadre autour du titre : reconnu seul, passage réglé sur sa durée
    attendre(lambda: not w.cherche)
    o = w.objet
    inc = w.incruste(o)
    assert inc and o.fixe and (w.a, w.b) == (inc["a"], inc["b"]) and abs(w.a - TITRE[0]) <= 1 and abs(w.b - TITRE[1]) <= 1, (inc, w.messages)
    assert "incrusté" in w.messages[-1]
    assert w.masque_de(o, 36) is not None
    w.aller(30)
    attendre(lambda: w.i_vue == 30)
    w.p["outil"] = "rect"                                # l'étiquette, à l'outil Cadre et sur une autre image : un second objet,
    m = np.zeros((w.mh, w.mw), np.uint8)                 # le passage s'étend
    m[round(152 * w.mh / H):round(204 * w.mh / H), round(172 * w.mw / W):round(298 * w.mw / W)] = 1
    w._peint(m | w.masque_de(w.objet, 30), True)         # la toile rend la sélection entière de l'objet courant
    attendre(lambda: not w.cherche)
    assert len(w.objets) == 2 and w.incruste(w.objets[1]) and w.incruste(o)
    assert abs(w.a - ETIQ[0]) <= 1 and abs(w.b - TITRE[1]) <= 1
    assert w.masque_de(o, 12) is None and w.masque_de(w.objets[1], 12) is not None   # chacune n'est montrée que là où elle figure
    w.annuler()
    assert not w.incruste(w.objets[1])
    w.refaire()
    assert w.incruste(w.objets[1]) and w.objets[1].fixe
    w.messages.clear()
    w.effacer()
    attendre(lambda: w.resultat or w.messages, 400)
    assert w.resultat, w.messages
    f = tmp_path / "sans titre.mp4"
    assert w.enregistrer_sous(f, "mp4")
    v, src = V.Lecteur(f), V.Lecteur(clip_titre)
    assert len(v) == NT
    for k in (22, 38, 53):
        avant, _ = ecart_titre(src.image(k), k, ot)
        apres, ailleurs = ecart_titre(v.image(k), k, ot + oe * (k <= ETIQ[1]))
        # le décor de l'essai est du bruit coloré : l'IA ne peut pas le deviner au plus juste
        assert apres < avant / 3 and ailleurs < 7, (k, avant, apres, ailleurs)
    for k in (12, 30, 48):
        avant, _ = ecart_titre(src.image(k), k, oe)
        apres, _ = ecart_titre(v.image(k), k, oe)
        assert apres < avant / 2, (k, avant, apres)       # l'étiquette a disparu ; ce qu'elle cachait est inventé
    for k in (3, 62):                                    # hors de leur durée, l'image n'est pas touchée
        assert np.abs(v.image(k).astype(int) - src.image(k)).mean() < 2.5
    v.fermer()
    src.fermer()
