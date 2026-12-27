"""Les calculs tournent dans un programme séparé : s'il tombe (mémoire pleine, fichier abîmé), la fenêtre reste ouverte,
le travail en cours est conservé et le calcul redémarre tout seul."""
import multiprocessing as mp
import os
import sys
import threading
import time
import traceback


def emballer(m):
    """Masque réduit à son cadre et à un bit par pixel."""
    import numpy as np
    from .image import cadre
    c = None if m is None else cadre(m)
    if c is None:
        return None
    x, y, w, h = c
    return x, y, w, h, m.shape, np.packbits(m[y:y + h, x:x + w]).tobytes()


def deballer(e):
    import numpy as np
    if e is None:
        return None
    x, y, w, h, forme, d = e
    m = np.zeros(forme, np.uint8)
    m[y:y + h, x:x + w] = np.unpackbits(np.frombuffer(d, np.uint8), count=w * h).reshape(h, w)
    return m


def empreinte(*x):
    """Un nom qui ne dépend que du contenu : deux demandes identiques partagent le même dossier de travail."""
    import hashlib
    h = hashlib.sha256()

    def lire(x):
        if isinstance(x, dict):
            h.update(b"d%d" % len(x))
            for k in sorted(x, key=repr):
                lire(k)
                lire(x[k])
        elif isinstance(x, (list, tuple)):
            h.update(b"l%d" % len(x))
            for y in x:
                lire(y)
        elif isinstance(x, bytes):
            h.update(b"b%d" % len(x) + x)
        else:
            h.update(repr(x).encode() + b";")
    lire(x)
    return h.hexdigest()[:24]


# ---------- Côté calcul ----------

class _Moteur:
    def __init__(self, envoyer, arret):
        self.envoyer, self.arret = envoyer, arret
        self.v = self.an = self.cle = None
        self._t, self._debut = 0, {}

    def verifier(self):
        if self.arret.is_set():
            from .image import Annulation
            raise Annulation

    def progres(self, etape, part):
        t = time.monotonic()
        d = self._debut.setdefault(etape, (t, part))
        if t - self._t > 0.12 or part >= 1:
            self._t = t
            f = part - d[1]
            self.envoyer("progres", etape, part, (t - d[0]) / f * (1 - part) if f > 0.03 and t - d[0] > 2 else None)

    def prechauffer(self):
        from . import image, modeles
        import numpy as np
        modeles.session("sam_dec", 0)
        modeles.session("sam_enc", 672)
        image.peindre(np.zeros((256, 256, 3), np.float32), np.zeros((256, 256), np.uint8), "lama")

    def preparer(self, cle, img, W, H):
        from . import image
        image.vue(cle, img, W, H)

    def selectionner(self, cle, img, points, w, h, W, H):
        from . import image
        return [(emballer(m), s) for m, s in image.selectionner(cle, img, points, w, h, W, H)]

    def effacer(self, px, masque, marge, qualite):
        import numpy as np
        from . import image
        m = deballer(masque)
        H, W = px.shape[:2]
        x, y, w, h = image.cadre(m)
        s = W / m.shape[1]
        p = max(400, max(w, h) * s * 0.8) + marge * s  # on ne travaille que sur la partie utile de la photo
        x0, y0, x1, y1 = max(0, int(x * s - p)), max(0, int(y * s - p)), min(W, int((x + w) * s + p) + 1), min(H, int((y + h) * s + p) + 1)
        d = image.redim(image.distance(m), W, H)[y0:y1, x0:x1] if m.shape != (H, W) else image.distance(m)[y0:y1, x0:x1]
        z = px[y0:y1, x0:x1].copy()
        image.effacer_dans(z, (d <= marge + 0.5).astype(np.uint8), qualite, lambda p: self.progres("effacement", p), self.verifier, fin=True)
        return x0, y0, z

    def _video(self, chemin):
        from . import image, video
        if self.v is None or self.v.chemin != chemin:
            image.oublier()
            self.fermer()
            self.v = video.Lecteur(chemin)

    def fermer(self):
        if self.v is not None:
            self.v.fermer()
        self.v = self.an = None

    def _ouvrir(self, a, b, progres, exact):
        """Le morceau de passage qui commence en a ; le dernier lu reste en mémoire, pour passer du suivi à l'effacement."""
        from . import video
        cle = (a, b, exact)
        if self.an is None or self.cle != cle:
            self.an = None
            self.an = video.Passage(self.v, a, b, lambda e, p: progres(p), self.verifier) if exact else \
                video.morceau(self.v, a, b, lambda e, p: progres(p), self.verifier)
            self.cle = cle
        return self.an

    def suivre(self, chemin, a, b, objets):
        from . import video
        self._video(chemin)
        objets = [{"fixe": o["fixe"], "cles": {i: deballer(m) for i, m in o["cles"].items() if m is not None}} for o in objets]
        vu = [None, None]  # un objet fixe garde le même masque : on ne l'emballe qu'une fois

        def emballe(m):
            if m is not vu[0]:
                vu[:] = m, emballer(m)
            return vu[1]
        return video.suivre_tout(self.v, a, b, objets, self._ouvrir, self.progres, self.verifier, emballe)

    def reperer(self, chemin):
        """Les incrustations permanentes de la vidéo (logo de chaîne…), en masques emballés."""
        from . import logo
        self._video(chemin)
        return [emballer(m) for m in logo.reperer(self.v, self.verifier)]

    def examiner(self, chemin, i, zone, w, h, clic=False):
        """La zone (x0, y0, x1, y1) de l'image i est-elle un texte ou une étiquette incrustés ? None si non, sinon
        {a, b : images où l'incrustation est affichée ; encre : son tracé exact, emballé ; masque : le même à la taille
        w × h de l'affichage ; permanent : elle dure toute la vidéo ; texte : ce qui y est écrit ; vifs : voir incruste}.
        clic : la zone vient d'un simple clic ; toutes les lignes du titre cliqué sont prises."""
        import numpy as np
        from . import image, incruste
        self._video(chemin)
        v = self.v
        x0, y0, x1, y1 = (int(round(c)) for c in zone)
        m = np.zeros((v.h, v.w), np.uint8)
        m[max(0, y0):min(v.h, y1), max(0, x0):min(v.w, x1)] = 1
        if not m.any():
            return None
        try:
            img = v.image(i)
            lignes = incruste.lignes_touchees(img, (x0, y0, x1, y1), clic)
            texte, lisible = incruste.dire(img, lignes) if lignes else ("", False)
            if not lisible:
                lignes = []
            x0, y0, x1, y1 = incruste.zone_de(lignes, (x0, y0, x1, y1), v.w, v.h) if lignes else (x0, y0, x1, y1)
            m[max(0, y0):min(v.h, y1), max(0, x0):min(v.w, x1)] = 1
            r = incruste.examiner(v, i, m, lambda p: None, self.verifier, lignes=lignes)
        except image.Annulation:
            raise
        except Exception:  # un examen qui échoue ne doit pas gêner la sélection ordinaire
            return None
        if r is None:
            return None
        return dict(a=r["a"], b=r["b"], permanent=r["permanent"], texte=texte, vifs=[r["vif"]] if r["vif"] else [], encre=emballer(r["encre"]), masque=emballer(image.redim_masque(r["encre"], w, h)))

    def textes(self, chemin, a, b, w, h, logos=()):
        """Les textes et étiquettes affichés un moment entre a et b. Liste de {a, b, i, sur, texte, vifs, encre, masque (w × h), vignette}.
        logos : masques emballés des incrustations permanentes, à laisser de côté."""
        import numpy as np
        from . import image, incruste
        self._video(chemin)
        v, l = self.v, []
        exclus = [image.redim_masque(deballer(m), v.w, v.h) for m in logos if m]
        for r in incruste.reperer(v, a, b, lambda p: self.progres("textes", p), self.verifier, exclus):
            e = min(1, 640 / max(v.w, v.h))
            t = max(2, round(v.w * e)), max(2, round(v.h * e))
            vue, m = image.redim(v.image(r["i"]), *t).astype(np.float32), image.redim_masque(r["encre"], *t) > 0
            vue[~m] *= 0.5  # ce qui sera effacé ressort sur une image assombrie
            vue[m] = vue[m] * 0.4 + np.float32([255, 74, 52]) * 0.6
            l.append(dict(a=r["a"], b=r["b"], i=r["i"], sur=r["sur"], texte=r["texte"], vifs=[r["vif"]] if r["vif"] else [], encre=emballer(r["encre"]), masque=emballer(image.redim_masque(r["encre"], w, h)),
                          vignette=vue.clip(0, 255).astype(np.uint8)))
        return sorted(l, key=lambda r: r["a"])

    def rendre(self, chemin, a, b, pistes, sortie, marge, ia_seule, qualite, extrait, son, fixes=(), incrustes=(), ecriture=None):
        """incrustes[q] : None, ou (première image, dernière image, tracé emballé, vifs) si l'objet q est un texte ou une étiquette
        incrustés, reconnus par examiner.
        ecriture : {format, fidelite, recopie, travaux}, voir le module ecriture ; travaux : dossier où garder le calcul en cours."""
        from . import __version__, image, incruste, logo, rebouchage, video
        self._video(chemin)
        reglages = dict(ecriture or {})
        travaux, dossier = reglages.pop("travaux", None), None
        if travaux:
            f = os.stat(chemin)
            dossier = os.path.join(travaux, empreinte(__version__, os.path.abspath(chemin), f.st_size, f.st_mtime_ns, a, b, pistes, marge, ia_seule, qualite, extrait,
                                                      fixes, incrustes, {k: x for k, x in reglages.items() if k != "recopie"}))
            os.makedirs(dossier, exist_ok=True)
            os.utime(dossier)
        if not any(m is not None for p in pistes for m in p):
            raise image.Refus("Rien n'est sélectionné sur ce passage. Désignez d'abord l'objet à effacer.")
        elargi = max(0, marge - 11) * self.v.w / 1000  # au-delà de la marge habituelle, le tracé des textes s'élargit aussi (ombre portée)

        def large(e):
            return image.dilater(e, elargi) if elargi >= 1 else e
        # ce qui reste fixe à l'écran est retiré à part : on ne retrouve pas son décor en suivant la caméra
        logos, mobiles, textes = [], [], []
        for q, p in enumerate(pistes):
            if q < len(incrustes) and incrustes[q]:
                ia, ib, encre, *vifs = incrustes[q]
                ia, ib, encre = max(a, ia), min(b, ib), deballer(encre)
                if ia <= ib and encre is not None and encre.shape == (self.v.h, self.v.w):
                    # rebouchée d'après ce qui l'entoure, image par image : aucune autre image ne montre le décor qu'elle cache
                    textes.append(rebouchage.Incrustation(self.v, large(encre), ia, ib, self.verifier, vifs[0] if vifs else ()))
                continue
            if q < len(fixes) and fixes[q]:
                m = None
                for e in {id(e): e for e in p if e is not None}.values():
                    m = deballer(e) if m is None else m | image.redim_masque(deballer(e), m.shape[1], m.shape[0])
                if m is not None and m.any():
                    l = logo.etudier(self.v, m, a, b, lambda x, k=q: self.progres("logo", (k + x) / len(pistes)), self.verifier)
                    if l and all(g.mode == "film" for g in l):  # logo de chaîne : son voile se lève
                        logos += l
                        continue
                    # fixe mais affiché un moment seulement (titre désigné à la main) : mêmes soins qu'une incrustation reconnue
                    k0 = next(k for k, e in enumerate(p) if e is not None)
                    M = image.redim_masque(m, self.v.w, self.v.h)
                    try:
                        r = incruste.examiner(self.v, a + k0, M, lambda x: None, self.verifier)
                    except image.Annulation:
                        raise
                    except Exception:
                        r = None
                    ia, ib, encre = (max(a, r["a"]), min(b, r["b"]), r["encre"]) if r else (a, b, image.dilater(M, max(3, self.v.w / 380)))
                    textes.append(rebouchage.Incrustation(self.v, large(encre), ia, ib, self.verifier))
                    continue
            mobiles.append(p)  # un objet de la scène, même immobile : son décor se retrouve dans les autres images
        pistes = mobiles
        vus = [any(p[k] is not None for p in pistes) for k in range(b - a + 1)]

        def unions_de(an):
            unions = []
            for k in range(an.a - a, an.b - a + 1):
                u = None
                for p in pistes:
                    m = deballer(p[k])
                    if m is not None:
                        m = image.redim_masque(m, an.w, an.h)
                        u = m if u is None else u | m
                unions.append(u)
            return unions

        def apercu(i, px):
            e = 480 / max(px.shape[:2])
            self.envoyer("apercu", image.redim(px, max(1, round(px.shape[1] * e)), max(1, round(px.shape[0] * e))))
        r = video.rendre(self.v, a, b, self._ouvrir, unions_de if pistes else None, sortie, marge, ia_seule, qualite, extrait, son, self.progres,
                            self.verifier, apercu, logos, textes, vus, dossier=dossier, reprise=lambda p: self.envoyer("reprise", p), **reglages)
        return dict(r, travail=dossier)

    def traiter(self, d):
        """Un travail de la file d'attente, du suivi à l'écriture. d : voir projet.demande."""
        from . import image
        if not os.path.isfile(d["chemin"]):
            raise image.Refus("La vidéo d'origine est introuvable. A-t-elle été déplacée, ou son disque débranché ?")
        if d["ecriture"].get("travaux"):
            os.makedirs(d["ecriture"]["travaux"], exist_ok=True)
        self._video(d["chemin"])
        n = len(self.v)
        a, b = max(0, d["a"]), n - 1 if d["b"] is None else d["b"]
        if b >= n or a > b or d["forme"] and abs(self.v.w * d["forme"][1] - self.v.h * d["forme"][0]) > 0.02 * self.v.w * d["forme"][1]:
            raise image.Refus("La vidéo d'origine n'est plus la même que lorsque ce travail a été préparé.")
        objets = d["objets"]
        faire = [k for k, o in enumerate(objets) if o["piste"] is None]
        pistes = [o["piste"] for o in objets]
        if faire:
            for k, p in zip(faire, self.suivre(d["chemin"], a, b, [{"fixe": objets[k]["fixe"], "cles": objets[k]["cles"]} for k in faire])):
                pistes[k] = p
        return self.rendre(d["chemin"], a, b, pistes, d["sortie"], d["marge"], d["ia_seule"], d["qualite"], d["extrait"], d["son"], [o["fixe"] for o in objets],
                           [o["inc"] for o in objets], d["ecriture"])


def _boucle(tuyau, arret, journal):
    if sys.platform == "win32":  # priorité un peu réduite : l'ordinateur reste agréable pendant un long calcul
        import ctypes
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x4000)
    else:
        os.nice(5)
    if journal:
        import faulthandler
        f = open(journal, "a", encoding="utf-8", errors="replace")
        faulthandler.enable(f)
    verrou = threading.Lock()

    def envoyer(*m):
        with verrou:
            try:
                tuyau.send(m)
            except (BrokenPipeError, OSError):
                os._exit(0)  # la fenêtre est fermée
    moteur = _Moteur(envoyer, arret)
    while True:
        try:
            num, action, args = tuyau.recv()
        except (EOFError, OSError):
            return
        moteur._debut.clear()
        try:
            envoyer("fini", num, getattr(moteur, action)(*args))
        except BaseException as e:
            from .image import Annulation, Refus
            if isinstance(e, Annulation):
                envoyer("annule", num)
            elif isinstance(e, Refus):
                envoyer("refus", num, str(e))
            else:
                if journal:
                    traceback.print_exc(file=f)
                    f.flush()
                plein = isinstance(e, MemoryError) or any(t in str(e).lower() for t in ("bad_alloc", "failed to allocate", "bad allocation", "out of memory", "insufficient memory"))
                envoyer("refus", num, "La mémoire est insuffisante. Choisissez un passage plus court ou fermez d'autres applications."
                        if plein else f"L'opération a échoué : {e or type(e).__name__}")


# ---------- Côté fenêtre ----------

class Service:
    """Lance les calculs et rapporte leurs réponses à `recevoir(genre, ...)`, appelé depuis un fil à part."""

    def __init__(self, recevoir, journal=None):
        self.recevoir, self.journal, self.num, self.ferme = recevoir, journal, 0, False
        self.ctx = mp.get_context("spawn")
        if os.environ.get("DISPARITOR_EXE"):  # application empaquetée : son programme sert aussi au calcul
            mp.set_executable(os.environ["DISPARITOR_EXE"])
        self._demarrer()

    def _demarrer(self):
        self.tuyau, enfant = self.ctx.Pipe()
        self.arret = self.ctx.Event()
        self.proc = self.ctx.Process(target=_boucle, args=(enfant, self.arret, self.journal), daemon=True, name="Disparitor-calcul")
        self.proc.start()
        enfant.close()
        threading.Thread(target=self._ecouter, args=(self.tuyau, self.proc), daemon=True).start()

    def _ecouter(self, tuyau, proc):
        while True:
            try:
                m = tuyau.recv()
            except (EOFError, OSError):
                break
            self.recevoir(*m)
        proc.join(2)
        if not self.ferme and proc is self.proc:
            self.recevoir("tombe", proc.exitcode)

    def demander(self, action, *args):
        self.num += 1
        try:
            self.tuyau.send((self.num, action, args))
        except (BrokenPipeError, OSError):
            pass  # le fil d'écoute signale la chute
        return self.num

    def redemarrer(self):
        self._tuer()
        self._demarrer()

    def _tuer(self):
        p, self.proc = self.proc, None
        if p.is_alive():
            p.terminate()
        self.tuyau.close()

    def fermer(self):
        self.ferme = True
        self.arret.set()
        self._tuer()
