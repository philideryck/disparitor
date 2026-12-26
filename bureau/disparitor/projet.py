"""Projets : tout le travail en cours (ce qui est désigné, le passage, les réglages) dans un seul fichier .disparitor.

C'est une archive zip : `projet.json`, `masques.bin` (tous les masques, bout à bout) et, pour une photo déjà retouchée, ses images.
Rien n'y est exécutable : un projet reçu d'ailleurs ne peut que contenir des dessins et des nombres. La vidéo n'y est pas copiée."""
import io
import json
import os
import zipfile
from pathlib import Path

import numpy as np

from .image import Refus

EXTENSION = ".disparitor"
VERSION = 1
MAXI = 2_000_000_000  # octets décompressés acceptés


class _Masques:
    """Les masques emballés (voir service.emballer) remplacés par leur place dans masques.bin."""

    def __init__(self, donnees=b""):
        self.d, self.vus = io.BytesIO(donnees), {}

    def ranger(self, e):
        if e is None:
            return None
        if id(e) not in self.vus:  # un masque partagé par toutes les images n'est écrit qu'une fois
            x, y, w, h, forme, bits = e
            self.vus[id(e)] = [int(q) for q in (x, y, w, h, forme[0], forme[1], self.d.tell(), len(bits))], e
            self.d.write(bits)
        return self.vus[id(e)][0]

    def sortir(self, r):
        if r is None:
            return None
        cle = tuple(r)
        if cle not in self.vus:
            x, y, w, h, H, W, place, n = (int(q) for q in r)
            if not (0 < H <= 20000 and 0 < W <= 20000 and x >= 0 and y >= 0 and w >= 0 and h >= 0 and x + w <= W and y + h <= H and n == (w * h + 7) // 8):
                raise ValueError("masque incohérent")
            self.d.seek(place)
            bits = self.d.read(n)
            if len(bits) != n:
                raise ValueError("masque incomplet")
            self.vus[cle] = x, y, w, h, (H, W), bits
        return self.vus[cle]


def _simple(x):
    if isinstance(x, np.generic):
        return x.item()
    if isinstance(x, np.ndarray):
        return x.tolist()
    raise TypeError(type(x).__name__)


def ecrire(etat, chemin):
    """etat : {type, nom, chemin, …, objets : [{cles, piste, inc, …}], photo : {px, alpha, avant} ou None}, voir Fenetre._etat."""
    m = _Masques()
    objets = []
    for o in etat["objets"]:
        inc = o["inc"] and dict(o["inc"], encre=m.ranger(o["inc"]["encre"]))
        objets.append(dict(o, cles=[[i, m.ranger(e)] for i, e in o["cles"].items()], inc=inc,
                           piste=o["piste"] and [o["piste"][0], [m.ranger(e) for e in o["piste"][1]]]))
    d = dict({k: x for k, x in etat.items() if k != "photo"}, objets=objets, version=VERSION)
    chemin = Path(chemin)
    part = chemin.with_name(f".{chemin.stem}-{os.getpid()}.partiel")
    try:
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, compresslevel=3) as z:
            z.writestr("projet.json", json.dumps(d, ensure_ascii=False, default=_simple))
            z.writestr("masques.bin", m.d.getvalue())
            for nom, px in (etat.get("photo") or {}).items():
                if px is not None:
                    import cv2
                    z.writestr(zipfile.ZipInfo(f"{nom}.png"), cv2.imencode(".png", px if px.ndim == 2 else px[..., ::-1], [cv2.IMWRITE_PNG_COMPRESSION, 1])[1].tobytes())
        os.replace(part, chemin)
    finally:
        part.unlink(missing_ok=True)


def lire(chemin):
    """L'état enregistré ; la vidéo ou la photo d'origine y est désignée par son chemin (voir `retrouver`)."""
    try:
        with zipfile.ZipFile(chemin) as z:
            if sum(i.file_size for i in z.infolist()) > MAXI:
                raise ValueError("trop gros")
            d = json.loads(z.read("projet.json"))
            if d["version"] > VERSION:
                raise Refus("Ce projet a été fait avec une version plus récente de Disparitor.")
            m = _Masques(z.read("masques.bin"))
            noms, photo = set(z.namelist()), {}
            for nom in ("px", "alpha", "avant"):
                if f"{nom}.png" in noms:
                    import cv2
                    px = cv2.imdecode(np.frombuffer(z.read(f"{nom}.png"), np.uint8), cv2.IMREAD_UNCHANGED)
                    photo[nom] = px if px.ndim == 2 else px[..., ::-1].copy()
        for o in d["objets"]:
            o["cles"] = {int(i): m.sortir(r) for i, r in o["cles"]}
            if o["inc"]:
                o["inc"]["encre"] = m.sortir(o["inc"]["encre"])
            if o["piste"]:
                o["piste"] = int(o["piste"][0]), [m.sortir(r) for r in o["piste"][1]]
        if d["type"] not in ("video", "image") or not d["objets"] or not all(isinstance(d[k], int) for k in ("W", "H", "mw", "mh", "a", "i", "actif")) \
                or not all(d[k] is None or isinstance(d[k], int) for k in ("n", "b")):  # b vaut None pour « jusqu'à la fin », n quand la vidéo n'a pas encore été ouverte
            raise ValueError("état incomplet")
        if d["type"] == "image" and photo and "px" not in photo:
            raise ValueError("photo absente")
        d["photo"] = photo or None
        return d
    except Refus:
        raise
    except FileNotFoundError:
        raise Refus("Ce projet n'existe plus.")
    except Exception as e:
        raise Refus("Ce projet est abîmé, je ne peux pas l'ouvrir.") from e


def retrouver(etat, projet):
    """Le fichier d'origine du projet : à sa place, ou à côté du projet s'ils ont été déplacés ensemble. None s'il est introuvable."""
    if not etat["chemin"]:
        return None
    nom = etat["chemin"].replace("\\", "/").rsplit("/", 1)[-1]
    for f in (Path(etat["chemin"]), Path(projet).parent / nom):
        if f.is_file():
            return f
    return None


def demande(etat, sortie, travaux, dossier=None):
    """Ce que le moteur doit savoir pour traiter ce projet de bout en bout (voir service._Moteur.traiter)."""
    p, a, b = etat["reglages"], etat["a"], etat["b"]
    objets = []
    for o in etat["objets"]:
        if not any(e and e[5].strip(b"\0") for e in o["cles"].values()):
            continue
        piste = o["piste"]
        if not o["a_jour"] or b is None or not piste or piste[0] > a or piste[0] + len(piste[1]) <= b:
            piste = None
        else:
            piste = piste[1][a - piste[0]:b - piste[0] + 1]
        x = o["inc"]
        objets.append(dict(fixe=o["fixe"], cles={i: e for i, e in o["cles"].items() if o["fixe"] or b is None or a <= i <= b}, piste=piste,
                           inc=(x["a"], x["b"], x["encre"], x["vifs"]) if x else None))
    return dict(chemin=str(etat["chemin"]), a=a, b=b, forme=(etat["W"], etat["H"]), objets=objets, sortie=str(sortie), marge=p["margeVideo"], ia_seule=etat["change"],
                qualite=p["qualite"], extrait=p["sortie"] == "passage", son=p["son"],
                ecriture=dict(format=p["format"], fidelite=p["fidelite"], recopie=p["recopie"], travaux=str(travaux) if travaux else None))


# ---------- Dossiers de travail ----------

def menage(travaux, jours=14, garder=6, sauf=()):
    """Efface les calculs interrompus trop anciens. Renvoie la place encore occupée, en octets."""
    import shutil
    import time
    travaux, total = Path(travaux), 0
    if not travaux.is_dir():
        return 0
    l = sorted((d for d in travaux.iterdir() if d.is_dir()), key=lambda d: d.stat().st_mtime, reverse=True)
    for k, d in enumerate(l):
        if str(d) not in sauf and (k >= garder or time.time() - d.stat().st_mtime > jours * 86400):
            shutil.rmtree(d, ignore_errors=True)
        else:
            total += sum(f.stat().st_size for f in d.rglob("*") if f.is_file())
    return total
