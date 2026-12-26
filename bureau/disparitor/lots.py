"""File d'attente : plusieurs vidéos préparées d'avance, traitées l'une après l'autre.

Chaque travail est un projet rangé dans un dossier ; la liste survit à la fermeture de l'application."""
import json
import os
import time
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QProgressBar, QScrollArea, QVBoxLayout, QWidget

from . import projet
from .guide import bouton, texte
from .image import Refus

ETATS = {"attente": "En attente", "cours": "En cours", "fini": "Terminé", "echec": "Échec"}


class File:
    def __init__(self, dossier):
        self.dossier, self.travaux = Path(dossier), []
        try:
            for t in json.loads((self.dossier / "file.json").read_text(encoding="utf-8")):
                if t["etat"] in ETATS and isinstance(t["id"], int) and all(isinstance(t[k], str) for k in ("nom", "sortie", "message")):
                    if t["etat"] == "cours":  # l'application s'est arrêtée pendant ce travail
                        t.update(etat="attente", message="Interrompu : il reprendra où il s'était arrêté.")
                    if t["etat"] in ("fini", "echec") or self.projet(t).is_file():
                        self.travaux.append(t)
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def projet(self, t):
        return self.dossier / f"{t['id']}{projet.EXTENSION}"

    def noter(self):
        self.dossier.mkdir(parents=True, exist_ok=True)
        part = self.dossier / "file.json.partiel"
        part.write_text(json.dumps(self.travaux, ensure_ascii=False), encoding="utf-8")
        os.replace(part, self.dossier / "file.json")

    def ajouter(self, etat, sortie):
        self.dossier.mkdir(parents=True, exist_ok=True)
        t = dict(id=max([int(time.time())] + [x["id"] + 1 for x in self.travaux]), nom=etat["nom"], sortie=str(sortie), etat="attente", message="")
        projet.ecrire(etat, self.projet(t))
        self.travaux.append(t)
        self.noter()
        return t

    def lire(self, t):
        return projet.lire(self.projet(t))

    def changer(self, t, etat, message=""):
        t.update(etat=etat, message=message)
        if etat == "fini":
            self.projet(t).unlink(missing_ok=True)
        self.noter()

    def retirer(self, t):
        self.travaux.remove(t)
        self.projet(t).unlink(missing_ok=True)
        self.noter()

    def suivant(self):
        return next((t for t in self.travaux if t["etat"] == "attente"), None)

    def compte(self, *etats):
        return sum(t["etat"] in etats for t in self.travaux)


class PageFile(QWidget):
    """La liste des travaux, avec l'avancement de celui qui est en cours."""

    def __init__(self, fenetre):
        super().__init__(objectName="page")
        self.w = fenetre
        v = QVBoxLayout(self)
        v.setContentsMargins(40, 24, 40, 20)
        v.setSpacing(12)
        v.addWidget(texte("File d'attente", "titreaide"))
        self.l_mot = texte("")
        v.addWidget(self.l_mot)
        s = QScrollArea(widgetResizable=True, horizontalScrollBarPolicy=Qt.ScrollBarAlwaysOff)
        c = QWidget(objectName="page")
        self.liste = QVBoxLayout(c)
        self.liste.setContentsMargins(0, 0, 8, 0)
        self.liste.setSpacing(10)
        self.liste.addStretch()
        s.setWidget(c)
        v.addWidget(s, 1)
        self.l_dit = texte("", "discret")
        v.addWidget(self.l_dit)
        h = QHBoxLayout()
        self.b_retour = bouton("Retour", None, fenetre.quitter_file)
        self.b_nettoyer = bouton("Retirer les terminés", None, self._nettoyer)
        self.b_arreter = bouton("Arrêter", None, fenetre.arreter, "Le calcul reprendra où il en était")
        self.b_lancer = bouton("Lancer la file", "bleu", fenetre.lancer_file)
        for b in (self.b_retour, self.b_nettoyer):
            h.addWidget(b)
        h.addStretch()
        for b in (self.b_arreter, self.b_lancer):
            h.addWidget(b)
        v.addLayout(h)
        self.barre = self.l_part = None

    def _nettoyer(self):
        for t in [t for t in self.w.file.travaux if t["etat"] == "fini"]:
            self.w.file.retirer(t)
        self.w.montrer_file()

    def dire(self, t):
        self.l_dit.setText(t)

    def montrer(self):
        f, cours = self.w.file, self.w.lot is not None
        while self.liste.count() > 1:
            x = self.liste.takeAt(0).widget()
            x.hide()
            x.deleteLater()
        self.barre = self.l_part = None
        for k, t in enumerate(f.travaux):
            self.liste.insertWidget(k, self._ligne(t))
        n = f.compte("attente")
        if cours:
            m = "Le traitement est en cours. Vous pouvez utiliser autre chose pendant ce temps : je vous préviens à la fin."
        elif not f.travaux:
            m = ("La file est vide. Ouvrez une vidéo, désignez ce qu'il faut effacer, puis choisissez « Mettre en file d'attente ». "
                 "Recommencez avec d'autres vidéos, et lancez le tout le soir : elles seront traitées pendant la nuit.")
        elif n:
            m = f"{n} vidéos attendent" if n > 1 else "Une vidéo attend"
            m += ". Lancez la file : elles seront traitées l'une après l'autre, sans autre question." if n > 1 else ". Lancez la file, ou ajoutez-en d'autres."
        else:
            m = "Tout est traité."
        self.l_mot.setText(m)
        self.b_lancer.setVisible(not cours)
        self.b_lancer.setEnabled(n > 0 and not self.w.occupe)
        self.b_arreter.setVisible(cours)
        self.b_arreter.setEnabled(cours and self.w.b_arreter.isEnabled())
        self.b_retour.setEnabled(not cours)
        self.b_nettoyer.setVisible(f.compte("fini") > 0)

    def _ligne(self, t):
        f = QFrame(objectName="carte")
        h = QHBoxLayout(f)
        h.setContentsMargins(16, 12, 12, 12)
        h.setSpacing(10)
        g = QVBoxLayout()
        g.setSpacing(4)
        g.addWidget(texte(t["nom"], "gras"))
        if t["etat"] == "cours":
            self.l_part = texte("Préparation")
            self.barre = QProgressBar(textVisible=False)
            self.barre.setAccessibleName("Avancement")
            self.barre.setRange(0, 0)
            g.addWidget(self.l_part)
            g.addWidget(self.barre)
        else:
            d = {"attente": t["message"] or f"En attente. Sera enregistré sous « {Path(t['sortie']).name} ».", "fini": f"Terminé : « {Path(t['sortie']).name} ». {t['message']}",
                 "echec": f"Échec. {t['message']}"}[t["etat"]]
            g.addWidget(texte(d))
        h.addLayout(g, 1)
        libre = self.w.lot is None
        if t["etat"] == "fini" and os.path.isfile(t["sortie"]):
            h.addWidget(bouton("Lire", "petit", lambda: self.w.lire_dehors(t["sortie"])))
            h.addWidget(bouton("Afficher le fichier", "petit", lambda: self.w.montrer_fichier(t["sortie"])))
        elif t["etat"] == "echec":
            h.addWidget(bouton("Réessayer", "petit", lambda: self._reessayer(t)))
        if t["etat"] in ("attente", "echec") and libre:
            h.addWidget(bouton("Modifier", "petit", lambda: self.w.reprendre_travail(t), "Rouvrir cette vidéo telle que vous l'avez préparée"))
        if t["etat"] != "cours":
            h.addWidget(bouton("Retirer", "petit", lambda: self._retirer(t), "Retirer de la liste. Le fichier déjà enregistré n'est pas effacé." if t["etat"] == "fini" else "Retirer de la liste"))
        return f

    def _reessayer(self, t):
        self.w.file.changer(t, "attente")
        self.w.montrer_file()

    def _retirer(self, t):
        if t in self.w.file.travaux and t["etat"] != "cours":
            self.w.file.retirer(t)
        self.w.montrer_file()

    def avancer(self, nom, part, reste):
        if self.barre is not None:
            self.barre.setRange(0, 1000)
            self.barre.setValue(round(part * 1000))
            self.l_part.setText(f"{nom} : {round(part * 100)} %{reste}")


def taille(chemin):
    """Largeur et hauteur affichées d'une vidéo, d'après son en-tête seulement."""
    import av
    try:
        with av.open(str(chemin)) as c:
            s = c.streams.video[0]
            return s.width * float(s.sample_aspect_ratio or 1), s.height
    except (av.FFmpegError, IndexError, OSError) as e:
        raise Refus("illisible") from e
