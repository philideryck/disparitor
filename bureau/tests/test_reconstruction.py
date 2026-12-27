"""Essais du module de reconstruction : le décor d'un plan repris derrière un texte incrusté, au fil de la caméra."""
import av
import cv2
import numpy as np
import pytest
from test_disparitor import ETIQ, H, NT, W, calque_titre, clip_titre, fond_titre  # noqa: F401

from disparitor import image as I
from disparitor import rebouchage
from disparitor import reconstruction as R
from disparitor import video as V


def ecrire(f, images):
    with av.open(str(f), "w") as c:
        s = c.add_stream("libx264", rate=24)
        s.width, s.height, s.pix_fmt, s.options = W, H, "yuv420p", {"crf": "12"}
        for a in images:
            c.mux(s.encode(av.VideoFrame.from_ndarray(a, format="rgb24")))
        c.mux(s.encode())
    return str(f)


def etiquette(a):
    c, o = calque_titre()[1]
    return (a * (1 - o[..., None]) + c * o[..., None]).astype(np.uint8)


def trou():
    return I.dilater((calque_titre()[1][1] > 0.5).astype(np.uint8), 4)


def test_morceaux_de_plan():
    assert R.morceaux(10, 50, []) == [(10, 50)]
    assert R.morceaux(10, 50, [5, 30, 60]) == [(10, 29), (30, 50)]
    l = R.morceaux(0, 2 * R.MAX + 9, [])
    assert len(l) == 3 and l[0][0] == 0 and l[-1][1] == 2 * R.MAX + 9 and all(b[0] == a[1] + 1 for a, b in zip(l, l[1:]))


def test_vrai_decor_du_plan(clip_titre):
    """L'étiquette n'est affichée qu'un moment : le décor est pris sur une image du même plan où elle n'est pas là."""
    v = V.Lecteur(clip_titre)
    m = trou()
    d = R.Decor(v, m, ETIQ[0], ETIQ[1], ETIQ[0], ETIQ[1], (0, NT - 1))
    assert d.ok and d.vrai and [t for t, _, _ in d.refs] == [ETIQ[1] + 1, ETIQ[0] - 1], (d.ok, d.vrai, [t for t, _, _ in d.refs])
    for k in (ETIQ[0], 20, 35, ETIQ[1]):
        src = v.image(k)
        px = src.copy()
        assert d.poser(k, px)
        e = np.abs(px.astype(int) - fond_titre(k)).mean(2)
        loin = I.dilater(m, 5) == 0  # le raccord s'estompe sur quelques pixels autour du texte ; au-delà, rien ne change
        assert e[m > 0].mean() < 8 and (px[loin] == src[loin]).all(), (k, e[m > 0].mean())  # le décor nu, à peu de chose près
    assert d.inventes == 0
    v.fermer()


def test_decor_invente_une_fois(tmp_path):
    """L'étiquette dure tout le plan : ce que le défilement découvre est repris, le reste est inventé une fois et suit la caméra."""
    v = V.Lecteur(ecrire(tmp_path / "tout.mp4", [etiquette(fond_titre(k)) for k in range(30)]))
    m = trou()
    t = rebouchage.Incrustation(v, m, 0, 29)
    rendus = {}
    for k in range(30):
        px = v.image(k)
        assert t.retirer(k, px)
        rendus[k] = px
        e = np.abs(px.astype(int) - fond_titre(k)).mean(2)
        assert e[m > 0].mean() < 32, (k, e[m > 0].mean())  # un décor de hasard ne se devine pas : seul le plus gros est attendu
    # en fin de plan, le décor caché est sorti de l'image de référence : ces images-là sont rebouchées une à une
    assert t.decor.ok and not t.decor.vrai and t.decor.poses >= 20 and t.r.appels <= 10, (t.decor.poses, t.r.appels)
    # d'une image à la suivante, le rebouchage glisse avec le décor (3 pixels) sans se réinventer
    c = cv2.erode(m, np.ones((9, 9), np.uint8)) > 0
    for k in (11, 14, 17):
        glisse = np.abs(rendus[k][:, 3:].astype(int) - rendus[k + 1][:, :-3])[c[:, 3:] & c[:, :-3]].mean()
        assert glisse < 4, (k, glisse)
    v.fermer()


def test_sans_suivi_possible(tmp_path):
    """Un décor qui change du tout au tout à chaque image ne se suit pas : le rebouchage image par image reprend la main."""
    r = np.random.default_rng(3)
    v = V.Lecteur(ecrire(tmp_path / "bruit.mp4", [etiquette(cv2.resize(r.integers(0, 256, (12, 16, 3)).astype(np.uint8), (W, H), interpolation=cv2.INTER_CUBIC)) for k in range(12)]))
    t = rebouchage.Incrustation(v, trou(), 0, 11)
    for k in range(12):
        px = v.image(k)
        assert t.retirer(k, px)
    assert t.r.appels >= 6 and (t.decor is None or not t.decor.ok)
    v.fermer()


def test_lumiere_malgre_l_ombre():
    """Un mur clair dont plus de la moitié du pourtour est assombrie (ombre portée, objet qui passe) garde sa vraie teinte."""
    r = np.random.default_rng(1)
    w = np.clip(np.where(np.arange(200)[None, :, None] < 140, 236, 90) + r.normal(0, 3, (120, 200, 3)), 0, 255).astype(np.float32)
    cible = w.copy()
    cible[:75] -= np.linspace(15, 70, 75)[:, None, None]  # une ombre dégradée sur 62 % de la surface
    ou = np.ones(w.shape[:2], bool)
    assert np.abs(R.Decor._eclairer(w.copy(), np.clip(cible, 0, 255), ou).astype(int) - w)[:, :140].mean() < 4
    # un vrai changement de lumière, lui, est suivi
    cible = 0.7 * w + 15
    assert np.abs(R.Decor._eclairer(w.copy(), cible, ou) - cible).mean() < 2
