"""Écriture de la vidéo : seuls les passages retouchés sont recalculés, le reste est recopié à l'identique.

Le film est découpé en tronçons. « Copie » : des groupes d'images entiers, repris tels quels du fichier d'origine, sans perte et
presque sans calcul. « Calcul » : les images retouchées et ce qui les entoure jusqu'aux images clés voisines. Les tronçons calculés
sont rangés par blocs d'une vingtaine de secondes dans un dossier de travail : après un arrêt ou une panne, le calcul reprend au
dernier bloc fini. À la fin, tout est réuni dans un seul fichier, relu et comparé avant d'être livré."""
import errno
import json
import math
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import zlib
from fractions import Fraction
from pathlib import Path

import av
import cv2
import numpy as np

from .image import Annulation, Refus

BLOC = float(os.environ.get("DISPARITOR_BLOC", 20))  # durée visée d'un bloc calculé, en secondes
COPIABLES = {"mp4": {"aac", "mp3", "ac3", "eac3", "alac"}, "mov": {"aac", "mp3", "ac3", "eac3", "alac", "pcm_s16le", "pcm_s24le"}}
FORMATS = {  # nom : (extension, encodeur, format d'image, {qualité: options})
    "h264": ("mp4", "libx264", "yuv420p", {"fidele": {"crf": "16", "preset": "veryfast"}, "legere": {"crf": "22", "preset": "fast"}}),
    "hevc": ("mp4", "libx265", "yuv420p", {"fidele": {"crf": "18", "preset": "fast"}, "legere": {"crf": "25", "preset": "fast"}}),
    "prores": ("mov", "prores_ks", "yuv422p10le", {"fidele": {"profile": "3", "vendor": "apl0"}, "legere": {"profile": "1", "vendor": "apl0"}}),
}


# ---------- H.264 : unités et paramètres ----------

def _unites(d):
    """Les unités d'un paquet, quel que soit son emballage (codes de départ ou longueurs)."""
    if d[:4] == b"\0\0\0\1" or d[:3] == b"\0\0\1":
        p = [m.end() for m in re.finditer(b"\0\0\1", d)]
        return [d[x:(p[k + 1] - 3 if k + 1 < len(p) else len(d))].rstrip(b"\0") if k + 1 < len(p) else d[x:] for k, x in enumerate(p)]
    l, i = [], 0
    while i + 4 <= len(d):
        n = int.from_bytes(d[i:i + 4], "big")
        l.append(d[i + 4:i + 4 + n])
        i += 4 + n
    return l


def _emballer(unites):
    return b"".join(len(u).to_bytes(4, "big") + u for u in unites)


def cle_franche(d):
    """Ce paquet H.264 ouvre-t-il un groupe d'images indépendant de tout ce qui précède (image IDR) ?"""
    return any(u and u[0] & 31 == 5 for u in _unites(d))


def _lire_avcc(e):
    """(paramètres de séquence, paramètres d'image, fin) d'un en-tête avcC."""
    def liste(i, n):
        l = []
        for _ in range(n):
            t = int.from_bytes(e[i:i + 2], "big")
            l.append(e[i + 2:i + 2 + t])
            i += 2 + t
        return l, i
    s, i = liste(6, e[5] & 31)
    p, i = liste(i + 1, e[i])
    return s, p, e[i:]


def _golomb(u, champs):
    """Les premiers entiers (codage exponentiel de Golomb) d'une unité, après `champs` octets."""
    bits = "".join(f"{o:08b}" for o in u[champs:champs + 12])
    i, l = 0, []
    while len(l) < 2 and "1" in bits[i:]:
        z = bits.index("1", i) - i
        l.append(int(bits[i + z:i + 2 * z + 1], 2) - 1)
        i += 2 * z + 1
    return l


def _numero_libre(e):
    """Un numéro de paramètres que la source n'emploie pas : le même servira à tout ce qui est recalculé."""
    s, p, _ = _lire_avcc(e)
    pris = {_golomb(u, 4)[0] for u in s} | {n for u in p for n in _golomb(u, 1)}
    return next(k for k in range(31, 0, -1) if k not in pris)


def _reunir_avcc(e, unites):
    s, p, fin = _lire_avcc(e)
    s, p = s + [u for u in unites if u[0] & 31 == 7], p + [u for u in unites if u[0] & 31 == 8]
    if len(s) > 31 or len(p) > 255:
        raise ValueError("trop de paramètres")
    return e[:5] + bytes([0xE0 | len(s)]) + b"".join(len(u).to_bytes(2, "big") + u for u in s) + \
        bytes([len(p)]) + b"".join(len(u).to_bytes(2, "big") + u for u in p) + fin


# ---------- Découpage ----------

def pourquoi_pas_copier(v, fmt):
    """La raison pour laquelle ce fichier ne peut pas être recopié par morceaux, ou None s'il s'y prête."""
    if fmt != "h264":
        return "le format choisi demande de tout réécrire"
    s = v.source
    if s["codec"] != "h264" or not s["tete"] or s["tete"][0] != 1 or s["tete"][4] & 3 != 3 or not s["tete"][5] & 31:
        return "la vidéo d'origine n'est pas en H.264"
    if s["pix"] != "yuv420p" or not v.directe:
        return "la vidéo d'origine est tournée, entrelacée ou dans un format d'image particulier"
    if len(v.cles) < 2:
        return "la vidéo d'origine ne contient pas assez d'images clés"
    return None


def planifier(v, debut, fin, touche, recopie):
    """[(genre, première image, dernière image)] : ce qui se recopie et ce qui se calcule entre debut et fin."""
    if not recopie:
        return [("calcul", debut, fin)]
    bornes = [k for k in v.cles if debut <= k <= fin]
    if fin == len(v) - 1 or fin + 1 in v.cles_set:
        bornes.append(fin + 1)
    cumul = np.concatenate([[0], np.cumsum(touche)])
    copies = []
    for x, y in zip(bornes, bornes[1:]):
        if cumul[y - debut] == cumul[x - debut]:
            if copies and copies[-1][1] == x:
                copies[-1][1] = y
            else:
                copies.append([x, y])
    if sum(y - x for x, y in copies) < max(12, 0.05 * (fin - debut + 1)):
        return [("calcul", debut, fin)]
    plan, i = [], debut
    for x, y in copies:
        if x > i:
            plan.append(("calcul", i, x - 1))
        plan.append(("copie", x, y - 1))
        i = y
    if i <= fin:
        plan.append(("calcul", i, fin))
    return plan


# ---------- Lecture en avance, encodage en retrait ----------

class _Devant:
    """Lit les images dans un fil à part, quelques images d'avance."""

    def __init__(self, v, i0, i1, voulue):
        self.q, self.fini = queue.Queue(5), threading.Event()

        def lire():
            try:
                for i, f in v.cadres(i0, i1):
                    self._poser((i, f, v.rvb(f) if voulue(i) or not v.directe else None))
                    if self.fini.is_set():
                        return
                self._poser(None)
            except BaseException as e:
                self._poser(e)
        self.fil = threading.Thread(target=lire, daemon=True)
        self.fil.start()

    def _poser(self, x):
        while not self.fini.is_set():
            try:
                return self.q.put(x, timeout=0.2)
            except queue.Full:
                pass

    def __iter__(self):
        while True:
            x = self.q.get()
            if x is None:
                return
            if isinstance(x, BaseException):
                raise x
            yield x

    def fermer(self):
        self.fini.set()
        self.fil.join()


class _Bloc:
    """Un bloc d'images encodées, écrit au fil de l'eau dans un fil à part."""

    def __init__(self, dossier, i0, encodeur):
        self.i0, self.base = i0, Path(dossier) / f"{i0:09d}"
        self.cc, self.paquets, self.erreur, self.reperes = encodeur, [], None, {}
        self.fichier, self.crc = open(f"{self.base}.partiel", "wb"), 0
        self.q = queue.Queue(6)
        self.fil = threading.Thread(target=self._ecrire, daemon=True)
        self.fil.start()

    def _ecrire(self):
        while True:
            x = self.q.get()
            if self.erreur is None:
                try:
                    f = x() if callable(x) else None
                    for p in self.cc.encode(f):
                        d = bytes(p)
                        self.fichier.write(d)
                        self.crc = zlib.crc32(d, self.crc)
                        self.paquets.append([p.pts, bool(p.is_keyframe), len(d)])
                except BaseException as e:
                    self.erreur = e
            if x is None:
                return

    def ajouter(self, x):
        self._verifier()
        self.q.put(x)

    def _verifier(self):
        if self.erreur is not None:
            raise self.erreur

    def finir(self, i1):
        self.q.put(None)
        self.fil.join()
        self._verifier()
        self.fichier.close()
        os.replace(f"{self.base}.partiel", f"{self.base}.bloc")
        tete = self.cc.extradata
        r = dict(debut=self.i0, fin=i1, paquets=self.paquets, crc=self.crc, tete=tete.hex() if tete else "", reperes=self.reperes)
        with open(f"{self.base}.tmp", "w") as f:
            json.dump(r, f)
        os.replace(f"{self.base}.tmp", f"{self.base}.json")  # le bloc ne compte qu'une fois cette fiche écrite
        return r

    def abandonner(self):
        if self.fil.is_alive():
            self.erreur = self.erreur or Annulation()
            self.q.put(None)
            self.fil.join()
        self.fichier.close()
        Path(f"{self.base}.partiel").unlink(missing_ok=True)


def blocs_faits(dossier):
    """Les blocs déjà calculés et intacts d'un dossier de travail : {première image: fiche}."""
    l = {}
    for f in sorted(Path(dossier).glob("*.json")):
        try:
            r = json.loads(f.read_text())
            if r["fin"] - r["debut"] + 1 == len(r["paquets"]) and f.with_suffix(".bloc").stat().st_size == sum(p[2] for p in r["paquets"]):
                l[r["debut"]] = r
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return l


def _repere(f):
    """L'image en tout petit, pour vérifier plus tard que c'est bien elle qui figure dans le fichier fini."""
    return cv2.resize(_plan_y(f), (16, 9), interpolation=cv2.INTER_AREA).ravel().astype(int).tolist()


def _plan_y(f):
    p = f.planes[0]
    return np.frombuffer(p, np.uint8).reshape(p.height, p.line_size)[:, :p.width]


# ---------- Images ----------

def retoucher(f, avant, apres, matrice):
    """L'image d'origine f, telle que le fichier la contient, où seuls les points qui ont changé sont remplacés."""
    d = cv2.absdiff(avant, apres)
    d = cv2.max(cv2.max(d[..., 0], d[..., 1]), d[..., 2])
    x, y, w, h = cv2.boundingRect(d)
    if not w:
        return f
    H, W = d.shape
    x0, y0, x1, y1 = max(0, (x & ~1) - 4), max(0, (y & ~1) - 4), min(W, (x + w + 5) & ~1), min(H, (y + h + 5) & ~1)
    z = av.VideoFrame.from_ndarray(np.ascontiguousarray(apres[y0:y1, x0:x1]), format="rgb24").reformat(
        format="yuv420p", dst_colorspace=matrice, dst_color_range=1, interpolation="BICUBIC").to_ndarray().reshape(-1)
    a = f.to_ndarray(format="yuv420p")
    u = a.reshape(-1)
    m = d[y0:y1, x0:x1] > 0
    h, w = m.shape
    a[y0:y1, x0:x1][m] = z[:w * h].reshape(h, w)[m]
    mc = m[::2, ::2] | m[1::2, ::2] | m[::2, 1::2] | m[1::2, 1::2]
    t, tc = W * H, w * h
    for k in (0, 1):
        plan = u[t + k * t // 4:t + (k + 1) * t // 4].reshape(H // 2, W // 2)
        plan[y0 // 2:y1 // 2, x0 // 2:x1 // 2][mc] = z[tc + k * tc // 4:tc + (k + 1) * tc // 4].reshape(h // 2, w // 2)[mc]
    return av.VideoFrame.from_ndarray(a, format="yuv420p")


def _encodeur(v, fmt, qualite, cc=None, niveau=None, numero=None):
    _, nom, pix, options = FORMATS[fmt]
    cc = cc or av.CodecContext.create(nom, "w")
    cc.width, cc.height, cc.pix_fmt, cc.time_base = v.w & ~1, v.h & ~1, pix, v.base
    cc.framerate = min(Fraction(v.ips).limit_denominator(1001) or Fraction(25), Fraction(240))
    prim, trc, mat, _ = v.couleurs
    cc.color_primaries, cc.color_trc, cc.colorspace, cc.color_range = prim, trc, mat, 1
    o = dict(options[qualite])
    if fmt != "prores":
        cc.gop_size = max(12, round(v.ips * 2))
    if fmt == "h264":
        o["profile"] = "high"
        if numero is not None:
            o["level"], o["x264-params"] = str(niveau / 10), f"sps-id={numero}"
    elif fmt == "hevc":
        cc.codec_tag = "hvc1"  # sans quoi QuickTime ne l'ouvre pas
        cc.flags |= 1 << 22    # paramètres dans l'en-tête du fichier
        o["x265-params"] = "log-level=error:open-gop=0"
    cc.options = o
    return cc


# ---------- Son, sous-titres ----------

class _Piste:
    """Une piste de son ou de sous-titres de la source, recopiée si le format le permet, convertie sinon."""

    def __init__(self, sortie, v, index, ext, t0, t1):
        self.v, self.t0, self.t1, self.c = v, t0, t1, av.open(v.chemin)
        self.attente = None
        e = self.e = self.c.streams[index]
        nom = e.codec_context.name if e.codec_context else ""
        try:
            if e.type == "audio":
                self.copie = nom in COPIABLES[ext]
                if self.copie:
                    self.s = sortie.add_stream_from_template(e)
                elif nom:
                    self.s = sortie.add_stream("aac", rate=e.codec_context.sample_rate or 48000)
                    self.s.bit_rate = 192000
                else:
                    raise ValueError("son illisible")
                self.suite = self._copier() if self.copie else self._convertir()
            else:
                if nom == "mov_text":
                    self.s = sortie.add_stream_from_template(e)
                    self.suite = self._copier()
                elif nom in ("subrip", "srt", "ass", "ssa", "webvtt", "text"):
                    self.s = piste_de_texte(sortie)
                    self.suite = self._sous_titres(nom in ("ass", "ssa"))
                else:
                    raise ValueError("sous-titres en images")
            for k in ("language", "title", "handler_name"):
                if e.metadata.get(k):
                    self.s.metadata[k] = e.metadata[k]
        except Exception:
            self.c.close()
            raise

    def _placer(self, marge=0.5):
        if self.t0 > 0:
            self.c.seek(int(max(0, self.t0 - marge) / self.e.time_base), stream=self.e)

    def _copier(self):
        e = self.e
        self._placer(0.5 if e.type == "audio" else 15)
        d = round(self.t0 / e.time_base)
        for q in self.c.demux(e):
            if q.pts is None or q.dts is None or q.pts < d - (q.duration or 0) / 2:
                continue
            if q.pts * e.time_base >= self.t1:
                break
            q.pts, q.dts = max(0, q.pts - d), max(0, q.dts - d)
            t = float(q.pts * e.time_base)
            q.stream = self.s
            yield t, q

    def _convertir(self):
        self._placer()
        cc, n = self.s.codec_context, 0
        r = av.AudioResampler(format=cc.format or "fltp", layout=cc.layout or "stereo", rate=cc.sample_rate)
        for f in self.c.decode(self.e):
            if f.time is None or f.time < self.t0 - 0.02:
                continue
            if f.time >= self.t1:
                break
            for g in r.resample(f):
                g.pts, g.time_base = n, Fraction(1, cc.sample_rate)
                n += g.samples
                for q in self.s.encode(g):
                    yield n / cc.sample_rate, q
        for q in self.s.encode(None):
            yield n / cc.sample_rate, q

    def _sous_titres(self, ass):
        self._placer(15)
        fin = 0

        def paquet(t, dur, texte):
            d = texte.encode("utf-8")[:60000]
            q = av.Packet(len(d).to_bytes(2, "big") + d)
            q.pts = q.dts = t
            q.duration, q.time_base, q.stream, q.is_keyframe = dur, Fraction(1, 1000), self.s, True
            return t / 1000, q
        for q in self.c.demux(self.e):
            if q.pts is None or not q.size:
                continue
            a, b = (float(x * self.e.time_base) for x in (q.pts, q.pts + (q.duration or 0)))
            if a >= self.t1:
                break
            t = bytes(q).decode("utf-8", "replace")
            if ass:
                t = t.split(",", 8)[-1].replace("\\N", "\n").replace("\\n", "\n").replace("\\h", " ")
            t = re.sub(r"\{[^}]*\}|</?[a-zA-Z][^>]*>", "", t).strip()
            x, y = max(fin, round((a - self.t0) * 1000)), round((min(b, self.t1) - self.t0) * 1000)
            if not t or y <= x:
                continue
            if x > fin:
                yield paquet(fin, x - fin, "")  # entre deux répliques, l'écran reste vide
            yield paquet(x, y - x, t)
            fin = y

    def avancer(self, sortie, t):
        while True:
            if self.attente is None:
                self.attente = next(self.suite, None)
            if self.attente is None or self.attente[0] > t:
                return
            sortie.mux(self.attente[1])
            self.attente = None


def piste_de_texte(sortie):
    """Une piste de sous-titres MP4 ; les paquets y sont posés tout faits, l'en-tête ne sert qu'à décrire le style."""
    s = sortie.add_stream("mov_text")
    s.codec_context.subtitle_header = (
        b"[Script Info]\r\nScriptType: v4.00+\r\nPlayResX: 384\r\nPlayResY: 288\r\n\r\n[V4+ Styles]\r\n"
        b"Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
        b"ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\r\n"
        b"Style: Default,Arial,16,&Hffffff,&Hffffff,&H0,&H0,0,0,0,0,100,100,0,0,1,1,0,2,10,10,10,1\r\n\r\n[Events]\r\n"
        b"Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\r\n\0")
    s.time_base = s.codec_context.time_base = Fraction(1, 1000)
    return s


# ---------- Assemblage ----------

def assembler(v, plan, blocs, dossier, sortie, fmt, qualite, debut, fin, son, entete=None, progres=lambda p: None, verifier=lambda: None):
    """Réunit tronçons recopiés, blocs calculés, son, sous-titres, chapitres et informations du fichier. Renvoie les pistes perdues."""
    ext = FORMATS[fmt][0]
    p0, t0 = v.pts[debut], v.ts[debut]
    t1 = v.ts[fin + 1] if fin + 1 < len(v) else v.fin + 1
    # l'ordre des paquets, puis l'instant où chacun doit être décodé
    ordre = []
    for genre, x, y in plan:
        if genre == "copie":
            k = v.rang[v.pts[x]]
            ordre += v.ordre[k:k + y - x + 1]
        else:
            for r in blocs[x, y]:
                ordre += [p[0] for p in r["paquets"]]
    tri = sorted(ordre)
    if tri != v.pts[debut:fin + 1]:
        raise ValueError("des images manquent")
    place = {p: k for k, p in enumerate(tri)}
    retard = max(k - place[p] for k, p in enumerate(ordre))
    pas = max(1, (tri[-1] - tri[0]) // max(1, len(tri) - 1)) if len(tri) > 1 else round(1 / v.ips / v.base)
    c = src = None
    pistes, perdu = [], dict(son=False, sous_titres=0)
    try:
        c = av.open(str(sortie), "w", format=ext, options={"movflags": "+faststart+write_colr"})
        if entete:
            src = av.open(v.chemin)
            modele = src.streams[v.piste]
            s = c.add_stream_from_template(modele)
            s.codec_context.extradata = entete
        else:
            s = c.add_stream(FORMATS[fmt][1], rate=min(Fraction(v.ips).limit_denominator(1001) or Fraction(25), Fraction(240)))
            _encodeur(v, fmt, qualite, s.codec_context)
        s.time_base = v.base
        if son:
            for i in v.sons:
                try:
                    pistes.append(_Piste(c, v, i, ext, t0, t1))
                except Exception:
                    perdu["son"] = True
        for i in v.sous_titres:
            try:
                pistes.append(_Piste(c, v, i, ext, t0, t1))
            except Exception:
                perdu["sous_titres"] += 1
        for k, x in v.infos.items():
            c.metadata[k] = x
        ch = [dict(q, start=max(0, q["start"] - round(t0 / q["time_base"])), end=min(q["end"], round(t1 / q["time_base"])) - round(t0 / q["time_base"]))
              for q in v.chapitres if q["start"] * q["time_base"] < t1 and q["end"] * q["time_base"] > t0]
        if ch:
            c.set_chapters(ch)
        k = 0

        def poser(q, pts, cle):
            nonlocal k
            j = place[pts]
            q.pts, q.dts = pts - p0, (tri[k - retard] if k >= retard else tri[0] - (retard - k) * pas) - p0
            q.duration = tri[j + 1] - pts if j + 1 < len(tri) else pas
            q.time_base, q.is_keyframe, q.stream = v.base, cle, s
            c.mux(q)
            for t in pistes:
                t.avancer(c, float((pts - p0) * v.base) + 0.3)
            k += 1
            if k % 200 == 0:
                verifier()
                progres(k / len(tri))
        for genre, x, y in plan:
            if genre == "copie":
                a, attendu = v.pts[x], y - x + 1
                src.seek(a, stream=modele, backward=True, any_frame=False)
                dedans = 0
                for q in src.demux(modele):
                    if q.pts is None or not dedans and q.pts != a:
                        continue
                    d = av.Packet(bytes(q))
                    poser(d, q.pts, q.is_keyframe)
                    dedans += 1
                    if dedans == attendu:
                        break
                if dedans != attendu:
                    raise ValueError("copie incomplète")
            else:
                for r in blocs[x, y]:
                    crc = 0
                    with open(Path(dossier) / f"{r['debut']:09d}.bloc", "rb") as f:
                        for pts, cle, n in r["paquets"]:
                            d = f.read(n)
                            crc = zlib.crc32(d, crc)
                            if entete:
                                d = _emballer(u for u in _unites(d) if u and u[0] & 31 != 9)
                            poser(av.Packet(d), pts, cle)
                    if crc != r["crc"]:
                        raise BlocAbime(r["debut"])
        for t in pistes:
            t.avancer(c, math.inf)
        c.close()
        c = None
        return perdu
    finally:
        for x in [src, c] + [t.c for t in pistes]:
            if x is not None:
                try:
                    x.close()
                except (av.FFmpegError, OSError):
                    pass


class BlocAbime(ValueError):
    """Un bloc du dossier de travail ne correspond plus à sa fiche."""


# ---------- Contrôle ----------

def _ecart(a, b):
    return float(np.abs(np.asarray(a, np.float32) - np.asarray(b, np.float32)).mean())


def controler(v, sortie, plan, blocs, debut, fin, maxi=14):
    """Relit le fichier fini : nombre d'images, durée, et images prises de part et d'autre des raccords. Lève ValueError au moindre écart."""
    from .video import Lecteur
    r = Lecteur(sortie)
    try:
        if len(r) != fin - debut + 1:
            raise ValueError(f"{len(r)} images au lieu de {fin - debut + 1}")
        if abs((r.ts[-1] - r.ts[0]) - (v.ts[fin] - v.ts[debut])) > 0.05:
            raise ValueError("durée différente")
        a_voir = {}
        for genre, x, y in plan:
            if genre == "copie":
                a_voir.update({x: None, y: None})
            else:
                for b in blocs[x, y]:
                    a_voir.update({int(k): q for k, q in b["reperes"].items()})
        l = sorted(a_voir)
        if len(l) > maxi:
            l = [l[round(k * (len(l) - 1) / (maxi - 1))] for k in range(maxi)]
        for i in l:
            _, f = next(r.cadres(i - debut, i - debut))
            f = f.reformat(format="yuv420p")
            if a_voir[i] is None:
                _, g = next(v.cadres(i, i))
                if not np.array_equal(_plan_y(f), _plan_y(g)):
                    raise ValueError(f"l'image {i} recopiée diffère")
            elif _ecart(_repere(f), a_voir[i]) > 5:
                raise ValueError(f"l'image {i} recalculée diffère")
        return len(l)
    finally:
        r.fermer()


AVCONVERT = os.environ.get("DISPARITOR_AVCONVERT", "/usr/bin/avconvert" if sys.platform == "darwin" else "")
_essais = {}


def raccord_sur(v, qualite, verifier=lambda: None):
    """Fabrique un tout petit film avec un raccord (un groupe recopié, un recalculé, un recopié) et vérifie qu'il se lit bien :
    avec FFmpeg partout, et sur Mac avec le lecteur d'Apple, celui de QuickTime. Renvoie None si tout va bien, sinon la raison."""
    cle = v.chemin, v.octets, qualite
    if cle not in _essais:
        _essais[cle] = _essayer_raccord(v, qualite, verifier)
    return _essais[cle]


def _essayer_raccord(v, qualite, verifier):
    c = v.cles + [len(v)]
    court = [k for k in range(len(c) - 2) if c[k + 2] - c[k] <= 40 * v.ips]
    if not court:
        return "les images clés de la vidéo d'origine sont trop espacées"
    k = min(court, key=lambda k: abs(c[k] - len(v) / 3) / v.ips + (c[k + 2] - c[k]) / v.ips * 5)
    x, y, z = c[k], c[k + 1], c[k + 2]
    plan = [("copie", x, y - 1), ("calcul", y, z - 1)]
    if k + 3 < len(c) and c[k + 3] - z <= 20 * v.ips:
        plan.append(("copie", z, c[k + 3] - 1))
    fin = plan[-1][2]
    d = tempfile.mkdtemp(prefix="disparitor-raccord-")
    try:
        f = Path(d) / "raccord.mp4"
        num = _numero_libre(v.source["tete"])
        blocs, tete = _calculer(v, plan, x, np.zeros(fin - x + 1, bool), None, d, "h264", qualite, num, lambda n, deja: None, verifier)
        assembler(v, plan, blocs, d, f, "h264", qualite, x, fin, False, tete, verifier=verifier)
        controler(v, f, plan, blocs, x, fin)
        if AVCONVERT:
            _controle_apple(v, f, Path(d) / "apple.mp4", x, fin)
    except Annulation:
        raise
    except Exception as e:
        return f"l'essai de raccord n'est pas concluant ({e})"
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _controle_apple(v, f, g, debut, fin):
    from .video import Lecteur
    p = subprocess.run([AVCONVERT, "--source", str(f), "--output", str(g), "--preset", "Preset640x480", "--replace"],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=120)
    if p.returncode or not g.exists():
        raise ValueError("lecteur d'Apple : " + (p.stderr.decode("utf-8", "replace").strip()[-120:] or f"code {p.returncode}"))
    r = Lecteur(g)
    try:
        if abs((r.ts[-1] - r.ts[0]) - (v.ts[fin] - v.ts[debut])) > 0.3:
            raise ValueError("lecteur d'Apple : durée différente")
        for q in np.linspace(0.03, 0.97, 12):
            i = debut + round(q * (fin - debut))
            t = v.ts[i] - v.ts[debut]
            j = min(range(len(r)), key=lambda j: abs(r.ts[j] - r.ts[0] - t))
            a, b = (cv2.resize(x.image(k), (32, 18), interpolation=cv2.INTER_AREA) for x, k in ((r, j), (v, i)))
            voisines = [cv2.resize(v.image(k), (32, 18), interpolation=cv2.INTER_AREA) for k in (max(debut, i - 1), min(fin, i + 1))]
            if min(_ecart(a, x) for x in [b] + voisines) > 14:
                raise ValueError("lecteur d'Apple : image abîmée")
    finally:
        r.fermer()


# ---------- Calcul ----------

def _calculer(v, plan, debut, touche, traiter, dossier, fmt, qualite, numero, fait, verifier):
    """Calcule les blocs manquants des tronçons à calculer. Renvoie ({tronçon: fiches}, en-tête réuni pour la recopie ou None)."""
    from .video import Lecteur
    cible, blocs, tete = max(24, round(BLOC * v.ips)), {}, None
    deja, lecteur = blocs_faits(dossier), Lecteur(v.chemin, v)
    pix, matrice = FORMATS[fmt][2], v.couleurs[2]
    direct = v.directe

    def cadre(i, f, avant, apres):
        """L'image i prête à encoder ; appelée dans le fil d'encodage."""
        if direct:
            g = f if apres is None else retoucher(f, avant, apres, matrice)
            if g.format.name != pix:
                g = g.reformat(format=pix, src_colorspace=matrice, dst_colorspace=matrice, src_color_range=1, dst_color_range=1)
        else:
            px = avant if apres is None else apres
            g = av.VideoFrame.from_ndarray(np.ascontiguousarray(px[:v.h & ~1, :v.w & ~1]), format="rgb24").reformat(
                format=pix, dst_colorspace=matrice, dst_color_range=1, interpolation="BICUBIC")
        g.pts, g.time_base, g.pict_type = v.pts[i], v.base, 0
        return g
    bloc = devant = None
    try:
        for genre, x, y in plan:
            if genre == "copie":
                continue
            l, i = blocs.setdefault((x, y), []), x
            while i <= y:
                r = deja.get(i)
                if r and r["fin"] <= y:
                    l.append(r)
                    fait(r["fin"] - r["debut"] + 1, True)
                    i = r["fin"] + 1
                    continue
                devant = _Devant(lecteur, i, min([y] + [k - 1 for k in deja if k > i]), lambda j: touche[j - debut])
                for j, f, avant in devant:
                    if bloc is None:
                        bloc = _Bloc(dossier, j, _encodeur(v, fmt, qualite, niveau=v.source["niveau"], numero=numero))
                    try:
                        verifier()
                        apres = traiter(j, avant) if touche[j - debut] and traiter else None
                    except Annulation:
                        if j - bloc.i0 >= v.ips:  # on ne perd pas ce qui est déjà fait
                            bloc.finir(j - 1)
                            bloc = None
                        raise
                    if j == bloc.i0 or j % 97 == 0:
                        garde = bloc

                        def avec_repere(j=j, f=f, avant=avant, apres=apres, garde=garde):
                            g = cadre(j, f, avant, apres)
                            garde.reperes[j] = _repere(g if g.format.name == "yuv420p" else g.reformat(format="yuv420p"))
                            return g
                        bloc.ajouter(avec_repere)
                    else:
                        bloc.ajouter(lambda j=j, f=f, avant=avant, apres=apres: cadre(j, f, avant, apres))
                    n = j - bloc.i0 + 1
                    if n >= cible and (n >= 3 * cible or not touche[j - debut] or not touche[min(len(touche) - 1, j + 1 - debut)]) and y - j > 12:
                        l.append(bloc.finir(j))
                        bloc = None
                    fait(1, False)
                    i = j + 1
                devant.fermer()
                if bloc is not None:
                    l.append(bloc.finir(i - 1))
                    bloc = None
        if numero is not None:
            t = v.source["tete"]
            ajouts = []
            for l in blocs.values():
                for r in l:
                    with open(Path(dossier) / f"{r['debut']:09d}.bloc", "rb") as f:
                        for u in _unites(f.read(r["paquets"][0][2])):
                            if u and u[0] & 31 in (7, 8) and u not in ajouts:
                                ajouts.append(u)
            if len(ajouts) > 2:
                raise ValueError("les blocs n'ont pas les mêmes paramètres")
            tete = _reunir_avcc(t, ajouts)
        return blocs, tete
    finally:
        if bloc is not None:
            bloc.abandonner()
        if devant is not None:
            devant.fermer()
        lecteur.fermer()


def ecrire(v, debut, fin, touche, traiter, sortie, fmt="h264", qualite="fidele", son=True, recopie=True, dossier=None,
           progres=lambda etape, p, repris=0: None, verifier=lambda: None):
    """Écrit les images debut à fin dans `sortie`. touche[k] : l'image debut + k est à retoucher, par traiter(i, rvb) qui renvoie
    l'image retouchée ou None. dossier : dossier de travail, gardé même après un arrêt ou une
    panne ; à effacer une fois la vidéo en lieu sûr (None : rien n'est gardé).
    Renvoie {images, recalculees, reprises, sans_copie: raison ou None, son_perdu, sous_titres_perdus}."""
    raison = pourquoi_pas_copier(v, fmt) if recopie else "vous avez demandé de tout réécrire"
    travail = Path(dossier) if dossier else Path(tempfile.mkdtemp(prefix="blocs-", dir=str(Path(sortie).parent)))
    provisoire = Path(f"{sortie}.partiel")
    try:
        travail.mkdir(parents=True, exist_ok=True)
        plan = planifier(v, debut, fin, touche, raison is None)
        if any(g == "copie" for g, _, _ in plan):
            progres("raccord", 0)
            raison = raccord_sur(v, qualite, verifier)
            if raison:
                plan = planifier(v, debut, fin, touche, False)
        while True:
            copie = any(g == "copie" for g, _, _ in plan)
            sous = travail / ("mixte" if copie else "entier")  # les blocs des deux méthodes ne se mélangent pas
            sous.mkdir(exist_ok=True)
            total, vus, repris = sum(y - x + 1 for g, x, y in plan if g == "calcul"), 0, 0

            def fait(n, deja):
                nonlocal vus, repris
                vus, repris = vus + n, repris + (n if deja else 0)
                progres("ecriture", vus / total, repris)
            numero = _numero_libre(v.source["tete"]) if copie else None
            try:
                blocs, tete = _calculer(v, plan, debut, touche, traiter, sous, fmt, qualite, numero, fait, verifier)
                progres("assemblage", 0)
                perdu = assembler(v, plan, blocs, sous, provisoire, fmt, qualite, debut, fin, son, tete, lambda p: progres("assemblage", p), verifier)
                progres("controle", 0)
                controler(v, provisoire, plan, blocs, debut, fin)
                break
            except BlocAbime as e:
                k = e.args[0]
                (sous / f"{k:09d}.json").unlink(missing_ok=True)  # seul ce bloc sera recalculé
            except ValueError as e:
                if not copie:
                    raise Refus(f"Le contrôle du fichier fini a échoué ({e}). Relancez l'effacement.") from e
                raison = f"le contrôle du fichier fini a échoué ({e})"
                plan = planifier(v, debut, fin, touche, False)
        os.replace(provisoire, sortie)
        return dict(images=fin - debut + 1, recalculees=total, reprises=repris, sans_copie=raison, son_perdu=perdu["son"], sous_titres_perdus=perdu["sous_titres"])
    except OSError as e:
        if e.errno in (errno.ENOSPC, errno.EDQUOT):
            raise Refus("Le disque est plein." + (" Ce qui est déjà calculé est gardé : libérez de la place, puis relancez, le calcul reprendra." if dossier else
                                                  " Libérez de la place, puis relancez.")) from e
        raise
    finally:
        provisoire.unlink(missing_ok=True)
        if not dossier:
            shutil.rmtree(travail, ignore_errors=True)
