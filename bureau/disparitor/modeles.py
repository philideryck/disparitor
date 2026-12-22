"""Modèles d'IA : lecture des fichiers .pack et calcul avec ONNX Runtime (C++), sur le processeur."""
import json
import os
import tempfile
import threading
from pathlib import Path

import numpy as np
import onnxruntime as ort

_ICI = Path(__file__).resolve()
# Application installée : modèles à côté du code ; dépôt : dossier « modeles » de la racine.
DOSSIER = next((d for d in (_ICI.parent / "modeles", _ICI.parents[2] / "modeles", *(p / "modeles" for p in _ICI.parents[5:6])) if d.is_dir()), _ICI.parent / "modeles")
_sessions, _paquets, _verrou = {}, {}, threading.RLock()


def coeurs():
    """Nombre de fils de calcul : tous les cœurs sur un petit processeur, un de moins sur un gros pour garder l'ordinateur fluide."""
    try:
        n = len(os.sched_getaffinity(0))
    except AttributeError:
        n = os.cpu_count() or 2
    return max(1, n if n <= 4 else min(8, n - 1))


def _deballer(nom):
    """Format .pack (voir outils/preparer_modeles.py) : en-tête JSON, graphes ONNX, poids en 8 bits avec une échelle par canal."""
    u = np.fromfile(DOSSIER / f"{nom}.pack", np.uint8)
    lh = int(u[:4].view("<u4")[0])
    e = json.loads(u[4:4 + lh].tobytes())
    g = 4 + lh
    graphes = {}
    for taille, n in e["graphes"].items():
        graphes[int(taille)] = u[g:g + n].tobytes()
        g += n
    b0 = g + (-(g - 4 - lh)) % 4
    poids, p = np.empty(e["total"] // 4, np.float32), 0
    for t in e["t"]:
        o, n, r = b0 + t["o"], t["n"], t["r"]
        if t["m"] == "f32":
            poids[p:p + n] = np.frombuffer(u, "<f4", n, o)
        else:
            echelle = np.frombuffer(u, "<f4", r, o)
            poids[p:p + n] = (np.frombuffer(u, np.int8, n, o + 4 * r).reshape(r, -1) * echelle[:, None]).ravel()
        p += n
    return graphes, poids.tobytes()


def session(nom, taille):
    with _verrou:
        if (nom, taille) not in _sessions:
            if nom not in _paquets:
                _paquets[nom] = _deballer(nom)
            graphes, poids = _paquets[nom]
            o = ort.SessionOptions()
            o.intra_op_num_threads, o.inter_op_num_threads, o.log_severity_level = coeurs(), 1, 3
            o.enable_cpu_mem_arena = False  # la mémoire est rendue après chaque calcul : indispensable sur un petit ordinateur
            if hasattr(o, "add_external_initializers_from_files_in_memory"):
                o.add_external_initializers_from_files_in_memory(["w.bin"], [poids], [len(poids)])
                _sessions[nom, taille] = ort.InferenceSession(graphes[taille], o, providers=["CPUExecutionProvider"])
            else:  # ONNX Runtime 1.23, dernière version pour les Mac Intel : il faut passer par des fichiers, effacés aussitôt
                with tempfile.TemporaryDirectory(prefix="disparitor-") as d:
                    Path(d, "w.bin").write_bytes(poids)
                    Path(d, "g.onnx").write_bytes(graphes[taille])
                    _sessions[nom, taille] = ort.InferenceSession(str(Path(d, "g.onnx")), o, providers=["CPUExecutionProvider"])
            if nom != "sam_enc":  # seul SlimSAM sert en plusieurs tailles
                del _paquets[nom]
        return _sessions[nom, taille]


def executer(nom, taille, **entrees):
    s = session(nom, taille)
    return dict(zip([x.name for x in s.get_outputs()], s.run(None, entrees)))
