import multiprocessing
import os
import sys
import traceback
from pathlib import Path


def principal():
    from PySide6.QtCore import QEvent, QLibraryInfo, QLocale, QStandardPaths, Qt, QTimer, QTranslator
    from PySide6.QtGui import QFont, QIcon, QPalette, QColor
    from PySide6.QtWidgets import QApplication

    from . import style as St

    class Appli(QApplication):
        fenetre = None
        attente = None

        def event(self, e):
            if e.type() == QEvent.FileOpen:  # « Ouvrir avec Disparitor » dans le Finder
                if self.fenetre:
                    self.fenetre.ouvrir(e.file())
                else:
                    self.attente = e.file()
                return True
            return super().event(e)

    if sys.platform == "win32":
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Disparitor")
    app = Appli(sys.argv[:1])
    app.setApplicationName("Disparitor")
    app.setOrganizationName("Disparitor")
    QLocale.setDefault(QLocale(QLocale.French))
    tr = QTranslator(app)
    if tr.load("qtbase_fr", QLibraryInfo.path(QLibraryInfo.TranslationsPath)):
        app.installTranslator(tr)
    app.setStyle("Fusion")
    app.styleHints().setColorScheme(Qt.ColorScheme.Light)
    St.charger_polices()
    f = QFont("DM Sans")
    f.setPixelSize(14)
    app.setFont(f)
    p = app.palette()
    p.setColor(QPalette.Window, QColor("#ffffff"))
    p.setColor(QPalette.WindowText, QColor(St.TEXTE))
    app.setPalette(p)
    app.setWindowIcon(QIcon(St.logo(256, True)))
    app.setStyleSheet(St.QSS.replace("COCHE", (St.DOSSIER / "coche.svg").as_posix()))

    d = Path(QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation))
    journal = d / "journal.txt"
    try:
        d.mkdir(parents=True, exist_ok=True)
        if journal.exists() and journal.stat().st_size > 500_000:
            journal.unlink()
        sortie = open(journal, "a", encoding="utf-8", errors="replace", buffering=1)
        if sys.stderr is None or not sys.stderr.isatty():  # lancée en double-clic : pas de terminal
            sys.stdout = sys.stderr = sortie
    except OSError:
        journal = None

    from .fenetre import Fenetre
    w = Fenetre(journal=journal and str(journal))
    app.fenetre = w

    def imprevu(t, e, tb):  # une erreur imprévue ne ferme jamais la fenêtre
        traceback.print_exception(t, e, tb)
        QTimer.singleShot(0, lambda: w.annoncer(f"Une erreur imprévue est survenue ({e or t.__name__}). Votre travail est conservé."))
    sys.excepthook = imprevu
    w.show()
    f = app.attente or next((a for a in sys.argv[1:] if os.path.isfile(a)), None)
    if f:
        QTimer.singleShot(0, lambda: w.ouvrir(f))
    return app.exec()


def alerter(message):
    """Fenêtre d'erreur du système, quand la nôtre n'a pas pu s'ouvrir."""
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, message, "Disparitor", 0x10)
    elif sys.platform == "darwin":
        import subprocess
        subprocess.run(["osascript", "-e", 'display alert "Disparitor ne peut pas démarrer" message (system attribute "DISPARITOR_ERREUR") as critical'],
                       env={**os.environ, "DISPARITOR_ERREUR": message})
    else:
        print(message, file=sys.stderr)


if __name__ == "__main__":
    multiprocessing.freeze_support()
    try:
        code = principal()
    except Exception:
        traceback.print_exc()
        alerter(traceback.format_exc()[-900:])
        code = 1
    sys.exit(code)
