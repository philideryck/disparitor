"""Lecture des textes d'une image par IA (PP-OCRv5, Apache-2.0) : où sont les lignes de texte, et ce qu'elles disent.

Sert à la recherche automatique : un texte incrusté se lit, une façade d'immeuble ou une étagère ne se lit pas. Sert aussi à
nommer les objets par ce qui est écrit dessus."""
import json
import re

import cv2
import numpy as np

from . import modeles

_lettres = None


def _alphabet():
    global _lettres
    if _lettres is None:
        _lettres = ["", *json.loads((modeles.DOSSIER / "lettres.json").read_text("utf-8")), " "]
    return _lettres


def disponible():
    return all((modeles.DOSSIER / f).is_file() for f in ("texte_det.pack", "texte_lec.pack", "lettres.json"))


def lignes(img, cote=960, seuil=0.55):
    """Les lignes de texte de l'image : liste de (4 coins dans le sens de la lecture, confiance)."""
    H, W = img.shape[:2]
    e = min(1.0, cote / max(H, W))
    h, w = max(32, round(H * e / 32) * 32), max(32, round(W * e / 32) * 32)
    x = cv2.resize(img, (w, h), interpolation=cv2.INTER_AREA if e < 1 else cv2.INTER_LINEAR)[..., ::-1].astype(np.float32) / 255
    x = ((x - np.float32([0.485, 0.456, 0.406])) / np.float32([0.229, 0.224, 0.225])).transpose(2, 0, 1)[None]
    p = next(iter(modeles.executer("texte_det", 0, x=x).values()))[0, 0]
    b = (p > 0.3).astype(np.uint8)
    sortie = []
    for c in cv2.findContours(b, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)[0]:
        (cx, cy), (a, d), t = cv2.minAreaRect(c)
        if min(a, d) < 3:
            continue
        x0, y0, bw, bh = cv2.boundingRect(c)
        m = np.zeros((bh, bw), np.uint8)
        cv2.fillPoly(m, [c - (x0, y0)], 1)
        note = float(p[y0:y0 + bh, x0:x0 + bw][m > 0].mean())
        if note < seuil:
            continue
        g = 1.5 * a * d / (2 * (a + d))  # le modèle voit le cœur des lignes : on rend les bords
        q = cv2.boxPoints(((cx, cy), (a + 2 * g, d + 2 * g), t))
        q = q[np.argsort(q[:, 0])]
        hg, bg = sorted(q[:2], key=lambda k: k[1])
        hd, bd = sorted(q[2:], key=lambda k: k[1])
        q = np.float32([hg, hd, bd, bg]) * (W / w, H / h)
        sortie.append((q, note))
    return sorted(sortie, key=lambda r: (r[0][:, 1].mean(), r[0][:, 0].mean()))


def lire(img, coins):
    """Le texte d'une ligne, et la confiance moyenne de la lecture (0 à 1)."""
    w = int(max(np.linalg.norm(coins[1] - coins[0]), np.linalg.norm(coins[2] - coins[3])))
    h = int(max(np.linalg.norm(coins[3] - coins[0]), np.linalg.norm(coins[2] - coins[1])))
    if w < 4 or h < 4:
        return "", 0.0
    z = cv2.warpPerspective(img, cv2.getPerspectiveTransform(np.float32(coins), np.float32([[0, 0], [w, 0], [w, h], [0, h]])), (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    if h > 1.5 * w:
        z = np.rot90(z)
        w, h = h, w
    l = int(np.clip(round(48 * w / h), 16, 2400))
    x = cv2.resize(z, (l, 48))[..., ::-1].astype(np.float32) / 127.5 - 1
    if l < 320:
        x = np.concatenate([x, np.zeros((48, 320 - l, 3), np.float32)], 1)
    s = next(iter(modeles.executer("texte_lec", 0, x=x.transpose(2, 0, 1)[None].astype(np.float32)).values()))[0]
    k, n, a = s.argmax(1), s.max(1), _alphabet()
    pris = [j for j in range(len(k)) if k[j] and (j == 0 or k[j] != k[j - 1])]
    return "".join(a[k[j]] for j in pris).strip(), float(n[pris].mean()) if pris else 0.0


def lisible(texte, note):
    """Est-ce bien un mot ? Une texture prise pour du texte donne un ou deux signes, ou une lecture hésitante."""
    return note > 0.6 and len(re.findall(r"[^\W_]", texte)) >= (2 if note > 0.9 else 3)
