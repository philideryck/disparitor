"""Essais de la version professionnelle : recopie sans perte, reprise, formats, projets, file d'attente."""
import errno
import hashlib
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path

import av
import numpy as np
import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from test_disparitor import appli, attendre, clip, fenetre, ouvrir_clip  # noqa: F401

from disparitor import ecriture as X
from disparitor import projet
from disparitor import video as V
from disparitor.fenetre import Fenetre
from disparitor.image import Annulation, Refus

L, H, N = 320, 192, 300


def image(k):
    y, x = np.mgrid[:H, :L]
    a = np.dstack([(x + 3 * k) % 256, (y * 2 + k) % 256, (x + y) // 3 + 40]).astype(np.uint8)
    a[60:120, 20 + k % 200:60 + k % 200] = (220, 40, 30)
    return a


@pytest.fixture(scope="module")
def film(tmp_path_factory):
    """Dix secondes avec images B, deux pistes son, des sous-titres, des chapitres et un titre."""
    d = tmp_path_factory.mktemp("film")
    f = d / "film.mp4"
    with av.open(str(d / "v.mp4"), "w") as c:
        s = c.add_stream("libx264", rate=30, options={"crf": "18", "g": "30", "bf": "3", "preset": "veryfast"})
        s.width, s.height, s.pix_fmt = L, H, "yuv420p"
        for k in range(N):
            c.mux(s.encode(av.VideoFrame.from_ndarray(image(k), format="rgb24")))
        c.mux(s.encode(None))
    with av.open(str(f), "w") as c:
        v0 = av.open(str(d / "v.mp4"))
        sv = c.add_stream_from_template(v0.streams.video[0])
        sons = [c.add_stream("aac", rate=48000) for _ in range(2)]
        for q in sons:
            q.layout = "stereo"
        st = X.piste_de_texte(c)
        c.metadata["title"] = "Mon film"
        c.set_chapters([dict(id=1, start=0, end=4000, time_base=Fraction(1, 1000), metadata={"title": "Début"}), dict(id=2, start=4000, end=10000, time_base=Fraction(1, 1000), metadata={"title": "Suite"})])
        for q in v0.demux(video=0):
            if q.dts is not None:
                q.stream = sv
                c.mux(q)
        for n, q in enumerate(sons):
            for k in range(0, 480000, 1024):
                t = np.arange(k, k + 1024) / 48000
                a = av.AudioFrame.from_ndarray(np.tile(0.2 * np.sin(2 * np.pi * (300 + 300 * n) * t), (2, 1)).astype(np.float32), format="fltp", layout="stereo")
                a.sample_rate, a.pts, a.time_base = 48000, k, Fraction(1, 48000)
                c.mux(q.encode(a))
            c.mux(q.encode(None))
        for debut, fin, mot in ((1000, 2000, "Bonjour"), (6000, 7500, "Au revoir")):
            b = mot.encode()
            q = av.Packet(len(b).to_bytes(2, "big") + b)
            q.pts = q.dts = debut
            q.duration, q.time_base, q.stream = fin - debut, Fraction(1, 1000), st
            c.mux(q)
        v0.close()
    return f


def touches(a, b, n=N):
    t = np.zeros(n, bool)
    t[a:b + 1] = True
    return t


def rouge(i, px):
    px = px.copy()
    px[10:50, 200:300] = (250, 10, 10)
    return px


def paquets(f):
    with av.open(str(f)) as c:
        return {round(float(q.pts * q.time_base) * 1000): hashlib.sha1(bytes(q)).hexdigest() for q in c.demux(video=0) if q.pts is not None}


def propre(f):
    """FFmpeg relit tout le fichier sans la moindre remarque."""
    if shutil.which("ffmpeg"):
        r = subprocess.run(["ffmpeg", "-v", "warning", "-i", str(f), "-map", "0:v", "-map", "0:a?", "-f", "null", "-"], capture_output=True, text=True)
        assert r.returncode == 0 and not r.stderr.strip(), r.stderr[-800:]


def verifier_images(f, a, b, decalage=0, tolerance=6):
    r = V.Lecteur(f)
    for k in (0, a - 1, a, (a + b) // 2, b, b + 1, N - 1):
        if 0 <= k - decalage < len(r):
            vu, vrai = r.image(k - decalage), rouge(k, image(k)) if a <= k <= b else image(k)
            assert np.abs(vu.astype(int) - vrai).mean() < tolerance, k
    n = len(r)
    r.fermer()
    return n


def test_recopie_sans_perte(film, tmp_path):
    v, f = V.Lecteur(film), tmp_path / "x.mp4"
    assert 8 <= len(v.cles) <= 10 and len(v.sons) == 2 and len(v.sous_titres) == 1 and v.directe
    r = X.ecrire(v, 0, N - 1, touches(100, 130), rouge, f)
    assert r["sans_copie"] is None and not r["son_perdu"] and not r["sous_titres_perdus"]
    assert 31 <= r["recalculees"] <= 75
    assert verifier_images(f, 100, 130) == N
    propre(f)
    a, b = paquets(film), paquets(f)
    assert list(sorted(a)) == list(sorted(b))
    pareils = sum(a[t] == b[t] for t in a)
    assert pareils == N - r["recalculees"]  # octet pour octet
    w = V.Lecteur(f)
    assert len(w.sons) == 2 and len(w.sous_titres) == 1 and w.infos["title"] == "Mon film" and [c["metadata"]["title"] for c in w.chapitres] == ["Début", "Suite"]
    assert np.allclose(np.array(w.ts) - w.ts[0], np.array(v.ts) - v.ts[0], atol=0.002)
    w.fermer()
    with av.open(str(f)) as c:
        mots = [bytes(q)[2:].decode() for q in c.demux(subtitles=0) if q.size > 2]
        assert mots == ["Bonjour", "Au revoir"]
    # le passage seul : il commence au milieu d'un groupe d'images, le son et les chapitres suivent
    g = tmp_path / "y.mp4"
    r = X.ecrire(v, 95, 250, touches(100, 130)[95:251], rouge, g)
    assert verifier_images(g, 100, 130, 95) == 156 and r["recalculees"] < 156
    propre(g)
    w = V.Lecteur(g)
    assert abs(w.fin - 156 / 30) < 0.15 and len(w.chapitres) == 2
    w.fermer()
    v.fermer()


def test_son_et_sous_titres_convertis(film, tmp_path):
    """Un MKV : son FLAC et sous-titres SRT, que le MP4 n'accepte pas tels quels."""
    m, f = tmp_path / "x.mkv", tmp_path / "x.mp4"
    with av.open(str(m), "w") as c, av.open(str(film)) as v0:
        sv, sa, st = c.add_stream_from_template(v0.streams.video[0]), c.add_stream("flac", rate=48000), c.add_mux_stream("subrip")
        sa.layout = "stereo"
        st.time_base = Fraction(1, 1000)
        for q in v0.demux(video=0):
            if q.dts is not None:
                q.stream = sv
                c.mux(q)
        for k in range(0, 480000, 4096):
            a = av.AudioFrame.from_ndarray((8000 * np.sin(np.arange(k, k + 4096) / 20)).astype(np.int16).repeat(2)[None], format="s16", layout="stereo")
            a.sample_rate, a.pts, a.time_base = 48000, k, Fraction(1, 48000)
            c.mux(sa.encode(a))
        c.mux(sa.encode(None))
        for debut, fin, mot in ((1000, 2000, "<i>Bonjour</i>"), (6000, 7500, "Au revoir")):
            q = av.Packet(mot.encode())
            q.pts = q.dts = debut
            q.duration, q.time_base, q.stream = fin - debut, Fraction(1, 1000), st
            c.mux(q)
    v = V.Lecteur(m)
    r = X.ecrire(v, 0, N - 1, touches(100, 130), rouge, f)
    assert r["sans_copie"] is None and not r["son_perdu"] and not r["sous_titres_perdus"], r
    assert verifier_images(f, 100, 130) == N
    propre(f)
    with av.open(str(f)) as c:
        assert c.streams.audio[0].codec_context.name == "aac" and abs(float(c.streams.audio[0].duration * c.streams.audio[0].time_base) - 10) < 0.2
        mots = [(round(float(q.pts * q.time_base), 1), bytes(q)[2:].decode()) for q in c.demux(subtitles=0) if q.size > 2]
        assert mots == [(1.0, "Bonjour"), (6.0, "Au revoir")]
    v.fermer()


def test_reprise_bloc_abime_et_disque_plein(film, tmp_path, monkeypatch):
    monkeypatch.setattr(X, "BLOC", 1)
    v, f, d, vus = V.Lecteur(film), tmp_path / "x.mp4", tmp_path / "travail", []

    def lent(i, px):
        vus.append(i)
        return rouge(i, px)

    def arret():
        if len(vus) >= 130:
            raise Annulation
    with pytest.raises(Annulation):
        X.ecrire(v, 0, N - 1, touches(0, N - 1), lent, f, dossier=d, verifier=arret)
    assert not f.exists() and not Path(f"{f}.partiel").exists() and list(d.rglob("*.bloc"))
    (next(d.rglob("*.bloc")).parent / "000000270.partiel").write_bytes(b"reste d'une panne")
    vus.clear()
    r = X.ecrire(v, 0, N - 1, touches(0, N - 1), lent, f, dossier=d)
    assert r["reprises"] >= 90 and len(vus) == N - r["reprises"]
    assert verifier_images(f, 0, N - 1) == N
    propre(f)
    # un bloc abîmé sur le disque est refait, lui seul
    b = sorted(d.rglob("*.bloc"))[2]
    x = bytearray(b.read_bytes())
    x[len(x) // 2] ^= 0x55
    b.write_bytes(x)
    vus.clear()
    X.ecrire(v, 0, N - 1, touches(0, N - 1), lent, f, dossier=d)
    assert 0 < len(vus) <= 100
    assert verifier_images(f, 0, N - 1) == N

    def plein(*a, **k):
        raise OSError(errno.ENOSPC, "plein")
    monkeypatch.setattr(X, "assembler", plein)
    with pytest.raises(Refus, match="disque est plein.*reprendra"):
        X.ecrire(v, 0, N - 1, touches(0, N - 1), lent, f, dossier=d)
    assert list(d.rglob("*.bloc"))
    v.fermer()


def test_recopie_seulement_si_le_lecteur_du_systeme_suit(film, tmp_path, monkeypatch):
    """Sur Mac, un essai de raccord passe par le lecteur d'Apple ; s'il échoue, tout est réécrit, sans rien demander."""
    v = V.Lecteur(film)
    for nom, corps, copie in (("bon", 'cp "$2" "$4"', True), ("mauvais", "echo illisible >&2; exit 1", False), ("noir", 'ffmpeg -v error -y -i "$2" -vf drawbox=c=black:t=fill "$4"', False)):
        if "ffmpeg" in corps and not shutil.which("ffmpeg"):
            continue
        s = tmp_path / nom
        s.write_text(f"#!/bin/bash\n{corps}\n")
        s.chmod(0o755)
        monkeypatch.setattr(X, "AVCONVERT", str(s))
        monkeypatch.setattr(X, "_essais", {})
        f = tmp_path / f"{nom}.mp4"
        r = X.ecrire(v, 0, N - 1, touches(100, 130), rouge, f)
        assert (r["sans_copie"] is None) == copie, (nom, r)
        assert copie or "Apple" in r["sans_copie"] and r["recalculees"] == N
        assert verifier_images(f, 100, 130) == N
    r = X.ecrire(v, 0, N - 1, touches(100, 130), rouge, tmp_path / "tout.mp4", recopie=False)
    assert r["recalculees"] == N
    v.fermer()


@pytest.mark.parametrize("fmt,qualite,codec", [("hevc", "legere", "hevc"), ("prores", "fidele", "prores")])
def test_formats(film, tmp_path, fmt, qualite, codec):
    v, f = V.Lecteur(film), tmp_path / f"x.{X.FORMATS[fmt][0]}"
    r = X.ecrire(v, 60, 180, touches(100, 130)[60:181], rouge, f, fmt, qualite)
    assert r["recalculees"] == 121 and r["sans_copie"] and not r["son_perdu"] and not r["sous_titres_perdus"]
    assert verifier_images(f, 100, 130, 60) == 121
    propre(f)
    w = V.Lecteur(f)
    assert w.source["codec"] == codec and len(w.sons) == 2
    w.fermer()
    if fmt == "hevc":
        assert b"hvc1" in f.read_bytes()  # la seule étiquette que QuickTime accepte
    v.fermer()


# ---------- Projets et file d'attente ----------

@pytest.fixture
def atelier(appli, tmp_path):  # noqa: F811
    """Des fenêtres successives qui partagent leurs données, comme d'un lancement à l'autre."""
    l = []

    def ouvrir():
        for w in l:
            if w.isVisible():
                w.enregistre, w.occupe = True, False
                w.close()
        w = Fenetre(QSettings(str(tmp_path / "r.ini"), QSettings.IniFormat), donnees=tmp_path / "donnees")
        w.messages = []
        w.annoncer = lambda t, *a: w.messages.append(t)
        w.show()
        l.append(w)
        return w
    (tmp_path / "donnees").mkdir()
    yield ouvrir
    for w in l:
        if w.isVisible():
            w.enregistre, w.occupe, w.projet = True, False, None
            w.close()


def carre(w):
    m = np.zeros((w.mh, w.mw), np.uint8)
    m[20:60, 40:90] = 1
    return m


def test_projet_et_reprise(atelier, clip, tmp_path):  # noqa: F811
    w = atelier()
    ouvrir_clip(w, clip)
    w.aller(5)
    attendre(lambda: w.i_vue == 5)
    w.poser(carre(w))
    w.borner("a", 2)
    w.borner("b", 20)
    w._regler("margeVideo", 17)
    o = w.objet
    o.inc = dict(a=3, b=9, encre=w._emballer(carre(w)), i=5, m=o.cles[5], texte="Émile « é »", vifs=[dict(portee=2.5, clair=True, ton=[1.0, 2.0, 3.0], ht=12.0, vues=[(None, [[[0.0, 1.0]] * 4])])])
    o.fixe = o.auto = True
    f = tmp_path / "mon projet.disparitor"
    assert w.ecrire_projet(f) and w._abandonner()
    w.ajouter_objet()
    w.poser(carre(w))
    w._sauver()
    assert w.f_reprise.exists()
    w.projet = None
    w = atelier()  # relancée : le dernier travail est proposé à l'accueil
    assert w.c_reprise.isVisible() and "2 objets" in w.l_reprise.text()
    w.reprendre()
    attendre(lambda: w.type == "video" and w.q_brut is not None)
    assert [len(o.cles) for o in w.objets] == [1, 1] and w.projet is None
    w.ouvrir(f)
    attendre(lambda: w.type == "video" and w.q_brut is not None and w.projet == f)
    o, x = w.objets[0], w.incruste(w.objets[0])
    assert (w.a, w.b, w.i, len(w.objets), w.p["margeVideo"]) == (2, 20, 5, 1, 17) and np.array_equal(o.cles[5], carre(w))
    assert (x["a"], x["b"], x["texte"]) == (3, 9, "Émile « é »") and x["vifs"][0]["ton"] == [1, 2, 3]
    # projet abîmé, ou dont la vidéo a disparu : on le dit, rien ne casse
    (tmp_path / "faux.disparitor").write_bytes(f.read_bytes()[:300])
    w.ouvrir(tmp_path / "faux.disparitor")
    assert "abîmé" in w.messages[-1] and w.type == "video"
    e = projet.lire(f)
    assert projet.retrouver(dict(e, chemin="/nulle/part/autre.mp4"), f) is None
    shutil.copy(clip, tmp_path / Path(clip).name)
    assert projet.retrouver(dict(e, chemin=f"C:\\Users\\x\\{Path(clip).name}"), f) == tmp_path / Path(clip).name


def test_projet_photo_retouchee(atelier, tmp_path):
    w = atelier()
    w.exemple()
    w.fichier_exemple = False
    w.objet.cles[0] = carre(w)
    avant = w.photo.px.copy()
    w.photo.px[100:200, 100:300] = 7
    w.modifie, w.enregistre = 1, False
    w.photo.infos["dpi"] = (300, 300)
    f = tmp_path / "photo.disparitor"
    assert w.ecrire_projet(f)
    w.enregistre = True
    w.ouvrir(f)
    assert w.type == "image" and w.modifie == 1 and (w.photo.px[100:200, 100:300] == 7).all() and np.array_equal(w.objet.cles[0], carre(w))
    from disparitor.fenetre import de_qimage
    assert np.array_equal(de_qimage(w.q_avant), avant)


def test_file_d_attente(atelier, clip, film, tmp_path):  # noqa: F811
    d = tmp_path / "videos"
    d.mkdir()
    un, deux, trois = (shutil.copy(clip, d / f"{n}.mp4") for n in ("un", "deux", "trois"))
    w = atelier()
    for f in (un, deux):
        ouvrir_clip(w, f)
        w.poser(carre(w))
        w.objet.fixe = True
        w.b = min(w.b, 11)
        w.p["qualite"] = "rapide"
        w.actualiser()
        w.mettre_en_file()
        assert "file d'attente" in w.messages[-1], w.messages
        w.enregistre = True
        w.type = None
    assert w.file.compte("attente") == 2 and w.b_file.text() == "File d'attente (2)"
    ouvrir_clip(w, un)
    w.poser(carre(w))
    w.objet.fixe = True
    w.b = 11
    w.ajouter_autres([str(trois), str(film), str(tmp_path / "r.ini")])  # la même zone ailleurs ; mauvaise forme et illisible laissées de côté
    assert w.file.compte("attente") == 3 and "Une vidéo ajoutée" in w.page_file.l_dit.text() and "forme" in w.page_file.l_dit.text()
    Path(deux).unlink()
    w = atelier()  # la file survit à la fermeture
    assert w.file.compte("attente") == 3
    w.montrer_file()
    QTest.mouseClick(w.page_file.b_lancer, Qt.LeftButton)
    assert w.occupe and w.file.travaux[0]["etat"] == "cours"
    w.arreter()
    attendre(lambda: not w.occupe and w.lot is None)
    assert w.file.travaux[0]["etat"] == "attente" and "reprendra" in w.file.travaux[0]["message"]
    w.lancer_file()
    attendre(lambda: w.lot is None, 240)
    assert [t["etat"] for t in w.file.travaux] == ["fini", "echec", "fini"], [t["message"] for t in w.file.travaux]
    assert "introuvable" in w.file.travaux[1]["message"] and "n'a pas pu" in w.page_file.l_dit.text()
    v = V.Lecteur(un)
    for t in (w.file.travaux[0], w.file.travaux[2]):
        r = V.Lecteur(t["sortie"])
        assert len(r) == len(v) and Path(t["sortie"]).parent == d
        r.fermer()
    v.fermer()
    assert not any(w.travaux.iterdir())


def test_arret_puis_reprise_dans_la_fenetre(atelier, film, monkeypatch):
    monkeypatch.setenv("DISPARITOR_BLOC", "0.2")
    w = atelier()
    ouvrir_clip(w, film)
    w.poser(carre(w))
    w.objet.fixe = True
    w.actualiser()
    w.effacer()
    attendre(lambda: w.occupe and w.ecrit and any(w.travaux.rglob("*.json")) or w.resultat, 200)
    assert not w.resultat
    w.arreter()
    attendre(lambda: not w.occupe)
    assert "reprendra" in w.messages[-1]
    w.messages.clear()
    w.effacer()
    dits = set()
    attendre(lambda: dits.add(w.reprise_dite) or w.resultat or w.messages, 200)
    assert w.resultat, w.messages
    assert any("déjà faits" in t for t in dits)
    assert "images" in w.l_resultat.text()


def test_preferences_menus_diagnostic(atelier, clip, tmp_path):  # noqa: F811
    from disparitor import reglages as Re
    w = atelier()
    A = w.actions
    assert A["ouvrir"].isEnabled() and not A["effacer"].isEnabled() and not A["enregistrer"].isEnabled()
    ouvrir_clip(w, clip)
    assert A["textes"].isEnabled() and not A["en_file"].isEnabled()
    w.poser(carre(w))
    assert A["effacer"].isEnabled() and A["en_file"].isEnabled() and A["projet"].isEnabled()
    p = Re.Preferences(w)
    p.c_format.setCurrentIndex(p.c_format.findData("prores"))
    p._dossier(str(tmp_path))
    assert w.p["format"] == "prores" and w._demande_sortie(w.chemin) == tmp_path / f"{Path(clip).stem}-disparitor.mov"
    w.actualiser()
    assert w.c_format.currentData() == "prores" and "réécrite" in w.m_format.text()
    (w.travaux / "vieux").mkdir(parents=True)
    (w.travaux / "vieux" / "a").write_bytes(b"0" * 2_000_000)
    p._place()
    assert "2 Mo" in p.l_place.text()
    p._liberer()
    assert not any(w.travaux.iterdir())
    w.journal = str(tmp_path / "journal.txt")
    Path(w.journal).write_text(f"erreur sur {clip}")
    t = Re.diagnostic(w)
    assert Path(clip).stem not in t.split("Journal")[1] and "recopie" in t
