"""Couleurs, polices, icônes et feuille de style."""
from pathlib import Path

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QFontDatabase, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

DOSSIER = Path(__file__).resolve().parent / "ressources"
BLEU, BLEU2, CLAIR, PALE, ROUGE, TEXTE, DOUX, BORD = "#1e3a5f", "#2f5d94", "#dbeafe", "#eef4fb", "#c0392b", "#1a202c", "#4a5568", "#d6e0ec"
OBJETS = ["#d64531", "#0d8a72", "#7a3fb5", "#c27803", "#1f6fd1", "#c2286b"]

ICONES = {
    "clic": '<path d="M12 3v3M12 18v3M3 12h3M18 12h3"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>',
    "pinceau": '<path d="M20 4 10.5 13.5M13 16l-3-3c-3 0-4 2-4 4s-1 3-3 3c2 1.500 9 2 10-4zM20 4c1 1 .5 2 0 2.500L13 16"/>',
    "gomme": '<path d="m4 15 9-10 7 6-8 9H8zM9 10l7 6M12 20h8"/>',
    "rect": '<rect x="4" y="6" width="16" height="12" rx="1" stroke-dasharray="3 2.500"/>',
    "lasso": '<path d="M7 16c-6-3-4-11 5-11s12 7 5 10c-3 1.300-7 1.500-10 1-2-.3-3 1-2 2s3 0 2-2M5 18c0 2-1 3-2 3"/>',
    "main": '<path d="M12 3v18M3 12h18M9 6l3-3 3 3M9 18l3 3 3-3M6 9l-3 3 3 3M18 9l3 3-3 3"/>',
    "annuler": '<path d="M9 14 4 9l5-5M4 9h10a6 6 0 0 1 0 12h-3"/>',
    "refaire": '<path d="m15 14 5-5-5-5M20 9H10a6 6 0 0 0 0 12h3"/>',
    "lire": '<path d="M7 4v16l13-8z" fill="COULEUR"/>',
    "pause": '<path d="M7 4h3v16H7zM14 4h3v16h-3z" fill="COULEUR"/>',
    "avant": '<path d="m15 5-7 7 7 7"/>',
    "apres": '<path d="m9 5 7 7-7 7"/>',
    "croix": '<path d="m6 6 12 12M18 6 6 18"/>',
    "cadrer": '<path d="M4 9V5h4M20 9V5h-4M4 15v4h4M20 15v4h-4"/><rect x="9" y="9" width="6" height="6" rx="1"/>',
    "etendre": '<path d="M3 12h18M7 8l-4 4 4 4M17 8l4 4-4 4"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "moins": '<path d="M5 12h14"/>',
    "marge": '<circle cx="12" cy="12" r="4.500" fill="COULEUR" fill-opacity=".25"/><circle cx="12" cy="12" r="9" stroke-dasharray="3 2.500"/>',
    "loupe": '<circle cx="10.500" cy="10.500" r="6.500"/><path d="m15.500 15.500 5 5"/>',
    "retour": '<path d="M4 12a8 8 0 1 0 2.500-5.800M4 4v4.500h4.500"/>',
    "eau": '<path d="M3 8c2-2 4-2 6 0s4 2 6 0 4-2 6 0M3 13c2-2 4-2 6 0s4 2 6 0 4-2 6 0M3 18c2-2 4-2 6 0s4 2 6 0 4-2 6 0"/>',
    "objet": '<circle cx="12" cy="6.500" r="3"/><path d="M5.500 20c0-5 2.500-8 6.500-8s6.500 3 6.500 8"/>',
    "titre": '<path d="M5 6h14M12 6v11M4 20.500h16"/>',
    "logo": '<rect x="3" y="5" width="18" height="14" rx="2"/><circle cx="16.500" cy="9.500" r="2" fill="COULEUR"/>',
    "photo": '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="m4 17 5-5 4 4 3-3 4 4"/><circle cx="15.500" cy="9" r="1.200"/>',
    "aide": '<circle cx="12" cy="12" r="9"/><path d="M9.500 9.500c0-3.300 5-3.300 5 0 0 2-2.500 2-2.500 4M12 16.800v.2"/>',
    "file": '<path d="M4 6h16M4 12h16M4 18h9"/><path d="m16 15 5 3-5 3z" fill="COULEUR"/>',
    "essai": '<circle cx="12" cy="13" r="8"/><path d="M12 9v4l2.500 2M9.500 2.500h5"/>',
}
LOGO = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">FOND<circle cx="13" cy="16" r="10" fill="#1e3a5f"/>'
        '<circle cx="20" cy="16" r="9" fill="none" stroke="#c0392b" stroke-width="2.500" stroke-dasharray="4 3.500"/></svg>')


def _pixmap(svg, cote, echelle=3):
    p = QPixmap(cote * echelle, cote * echelle)
    p.fill(Qt.transparent)
    q = QPainter(p)
    QSvgRenderer(QByteArray(svg.encode())).render(q, QRectF(0, 0, cote * echelle, cote * echelle))
    q.end()
    p.setDevicePixelRatio(echelle)
    return p


def icone(nom, couleur=BLEU, cote=22, actif=None):
    def p(c):
        return _pixmap(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{c}" stroke-width="1.8" '
                       f'stroke-linecap="round" stroke-linejoin="round">{ICONES[nom].replace("COULEUR", c)}</svg>', cote)
    i = QIcon(p(couleur))
    i.addPixmap(p("#a9b7c8"), QIcon.Disabled)
    if actif:
        i.addPixmap(p(actif), QIcon.Normal, QIcon.On)
    return i


def logo(cote, fond=False):
    return _pixmap(LOGO.replace("FOND", '<rect width="32" height="32" rx="7" fill="#fff"/>' if fond else ""), cote)


def charger_polices():
    for f in DOSSIER.glob("*.ttf"):
        QFontDatabase.addApplicationFont(str(f))


def feuille():
    """La feuille de style, avec le chemin de ses images."""
    return QSS.replace("COCHE", (DOSSIER / "coche.svg").as_posix()).replace("FLECHE", (DOSSIER / "fleche.svg").as_posix())


def teinte(c, a):
    q = QColor(c)
    q.setAlpha(a)
    return q


QSS = f"""
* {{ font-family: 'DM Sans'; font-size: 14px; color: {TEXTE}; outline: 0; }}
QMainWindow, #page, #accueil, #panneau, #corps {{ background: #ffffff; }}
QToolTip {{ background: {BLEU}; color: #ffffff; border: 0; padding: 5px 8px; }}
#barre {{ background: #ffffff; border-bottom: 1px solid {BORD}; }}
#marque {{ font-family: 'Syne'; font-weight: 800; font-size: 20px; color: {BLEU}; border: 0; background: transparent; padding: 4px 6px; text-align: left; }}
#fichier, #discret {{ color: {DOUX}; }}
#titre {{ font-family: 'Syne'; font-weight: 800; font-size: 40px; color: {BLEU}; }}
#intro {{ font-size: 17px; color: {DOUX}; }}
QLabel[titre="1"] {{ font-family: 'Syne'; font-weight: 700; font-size: 16px; color: {BLEU}; }}
#depot {{ background: {PALE}; border: 2px dashed {BLEU2}; border-radius: 12px; }}
#depot:hover, #depot[survol="1"] {{ background: {CLAIR}; }}
#depot QLabel {{ background: transparent; }}
#depotTitre {{ font-size: 18px; font-weight: 700; color: {BLEU}; }}
QPushButton {{ border: 0; border-radius: 9px; padding: 9px 16px; font-weight: 700; background: {CLAIR}; color: {BLEU}; }}
QPushButton:hover {{ background: #c5dcfb; }}
QPushButton:disabled {{ background: #edf1f6; color: #a9b7c8; }}
QPushButton:focus {{ border: 2px solid #6aa5ea; padding: 7px 14px; }}
QPushButton[genre="rouge"] {{ background: {ROUGE}; color: #ffffff; font-size: 16px; padding: 12px; }}
QPushButton[genre="rouge"]:hover {{ background: #a52f23; }}
QPushButton[genre="rouge"]:disabled {{ background: #ecc6c1; color: #ffffff; }}
QPushButton[genre="bleu"] {{ background: {BLEU}; color: #ffffff; font-size: 15px; padding: 11px; }}
QPushButton[genre="bleu"]:hover {{ background: {BLEU2}; }}
QPushButton[genre="lien"] {{ background: transparent; color: {BLEU2}; padding: 4px 0; text-decoration: underline; font-weight: 500; text-align: left; }}
QPushButton[genre="lien"]:focus {{ border: 0; padding: 4px 0; color: {ROUGE}; }}
QPushButton[genre="petit"] {{ padding: 6px 11px; font-size: 13px; }}
QPushButton[genre="petit"]:focus {{ padding: 4px 9px; }}
QPushButton[genre="petitbleu"]:focus {{ padding: 6px 12px; }}
QToolButton {{ border: 0; border-radius: 9px; background: transparent; padding: 7px; color: {BLEU}; }}
QToolButton:hover {{ background: {CLAIR}; }}
QToolButton:focus {{ border: 2px solid #6aa5ea; padding: 5px; }}
#outils {{ background: {PALE}; border-right: 1px solid {BORD}; }}
#outils QToolButton {{ font-size: 12px; font-weight: 500; min-width: 62px; padding: 7px 2px; }}
#outils QToolButton:checked {{ background: {BLEU}; color: #ffffff; }}
#lire {{ background: {BLEU}; }}
#lire:hover {{ background: {BLEU2}; }}
#segment {{ background: {PALE}; border-radius: 10px; }}
#segment QPushButton {{ background: transparent; font-weight: 500; padding: 8px 6px; border-radius: 8px; }}
#segment QPushButton:hover {{ background: {CLAIR}; }}
#segment QPushButton:checked {{ background: #ffffff; border: 1px solid #b9cfe8; font-weight: 700; padding: 7px 5px; }}
#objet {{ background: #ffffff; border: 1px solid {BORD}; font-weight: 500; text-align: left; }}
#objet:checked {{ background: {CLAIR}; border-color: {BLEU2}; font-weight: 700; }}
#panneau {{ border-left: 1px solid {BORD}; }}
#pied {{ background: #ffffff; border-top: 1px solid {BORD}; }}
#temps {{ background: {PALE}; border-top: 1px solid {BORD}; }}
#flottant {{ background: #ffffff; border: 1px solid {BORD}; border-radius: 11px; }}
#flottant QLabel {{ background: transparent; }}
#aide {{ background: {BLEU}; color: #ffffff; border-radius: 15px; padding: 7px 16px; font-weight: 500; }}
#annonce {{ background: {BLEU}; border-radius: 11px; }}
#annonce QLabel {{ color: #ffffff; background: transparent; }}
#travail {{ background: #ffffff; border: 1px solid {BORD}; border-radius: 14px; }}
#travail QLabel {{ background: transparent; }}
#fil {{ background: #fffaf2; border-bottom: 1px solid #f0dfc4; }}
#fil QLabel {{ background: transparent; }}
#phrase {{ font-size: 15px; }}
#discretbouton {{ background: transparent; color: {DOUX}; font-weight: 500; font-size: 12px; padding: 3px 8px; }}
#discretbouton:hover {{ color: {BLEU}; background: #f6ead6; }}
QPushButton[genre="petitbleu"] {{ background: {BLEU}; color: #ffffff; padding: 8px 14px; }}
QPushButton[genre="petitbleu"]:hover {{ background: {BLEU2}; }}
QPushButton[genre="petitbleu"]:disabled {{ background: #a9b7c8; }}
QPushButton[genre="lienclair"] {{ background: transparent; color: {CLAIR}; padding: 6px 0; font-weight: 500; font-size: 13px; text-decoration: underline; }}
#carte {{ background: {PALE}; border: 1px solid {BORD}; border-radius: 11px; }}
#carte QLabel, #choix QLabel {{ background: transparent; }}
#gras {{ font-weight: 700; font-size: 15px; color: {BLEU}; }}
#choix {{ background: #ffffff; border: 1px solid {BORD}; border-radius: 12px; padding: 0; text-align: left; font-weight: 500; }}
#choix:hover {{ background: {PALE}; border-color: {BLEU2}; }}
#choix:focus {{ border: 2px solid #6aa5ea; padding: 0; }}
#titreaide {{ font-family: 'Syne'; font-weight: 800; font-size: 24px; color: {BLEU}; padding-bottom: 4px; }}
#titrebloc {{ font-family: 'Syne'; font-weight: 700; font-size: 18px; color: {BLEU}; }}
#menuaide {{ background: {PALE}; border: 0; border-right: 1px solid {BORD}; padding: 14px 8px; font-weight: 500; }}
#menuaide::item {{ padding: 10px 12px; border-radius: 9px; margin: 2px 0; }}
#menuaide::item:hover {{ background: {CLAIR}; }}
#menuaide::item:selected {{ background: {BLEU}; color: #ffffff; }}
#touche {{ background: #ffffff; border: 1px solid #b9cbe0; border-bottom: 2px solid #9fb4cc; border-radius: 6px; padding: 3px 9px; font-weight: 700; color: {BLEU}; }}
#vignette {{ background: transparent; padding: 0; border-radius: 6px; }}
#bulle {{ background: {BLEU}; border: 2px solid #ffffff; border-radius: 14px; }}
#bulle QLabel {{ color: #ffffff; background: transparent; font-size: 15px; }}
#bulle #bullen {{ color: #bcd3ee; font-size: 12px; font-weight: 700; }}
#repli {{ background: transparent; text-align: left; padding: 2px 0; font-family: 'Syne'; font-weight: 700; font-size: 16px; color: {BLEU}; }}
#repli:hover {{ color: {BLEU2}; }}
#petite {{ color: {DOUX}; font-size: 13px; }}
#recent {{ background: transparent; font-weight: 500; color: {BLEU2}; text-align: left; padding: 6px 8px; }}
#recent:hover {{ background: {PALE}; }}
QMenuBar {{ background: #ffffff; border-bottom: 1px solid {BORD}; padding: 2px 8px; }}
QMenuBar::item {{ background: transparent; padding: 6px 11px; border-radius: 6px; }}
QMenuBar::item:selected {{ background: {CLAIR}; }}
QMenu::item:disabled {{ color: #a9b7c8; }}
QComboBox {{ background: {PALE}; border: 1px solid {BORD}; border-radius: 9px; padding: 8px 12px; font-weight: 500; }}
QComboBox:hover {{ background: {CLAIR}; }}
QComboBox:focus {{ border: 2px solid #6aa5ea; padding: 7px 11px; }}
QComboBox:disabled {{ color: #a9b7c8; }}
QComboBox::drop-down {{ border: 0; width: 30px; }}
QComboBox::down-arrow {{ image: url(FLECHE); width: 14px; height: 14px; }}
QComboBox QAbstractItemView {{ background: #ffffff; border: 1px solid {BORD}; padding: 4px; selection-background-color: {CLAIR}; selection-color: {TEXTE}; }}
#reprise {{ background: #fffaf2; border: 1px solid #f0dfc4; border-radius: 12px; }}
#reprise QLabel {{ background: transparent; }}
QMenu {{ background: #ffffff; border: 1px solid {BORD}; padding: 6px; }}
QMenu::item {{ padding: 8px 20px 8px 12px; border-radius: 6px; }}
QMenu::item:selected {{ background: {CLAIR}; }}
QMenu::separator {{ height: 1px; background: {BORD}; margin: 5px 8px; }}
QProgressBar {{ border: 0; border-radius: 5px; background: {CLAIR}; max-height: 10px; min-height: 10px; }}
QProgressBar::chunk {{ background: {BLEU}; border-radius: 5px; }}
QSlider {{ min-height: 22px; }}
QSlider::groove:horizontal {{ height: 6px; background: #cfdcec; border-radius: 3px; }}
QSlider::sub-page:horizontal {{ background: {BLEU}; border-radius: 3px; }}
QSlider::handle:horizontal {{ width: 18px; height: 18px; margin: -6px 0; border-radius: 9px; background: {BLEU}; }}
QSlider::handle:horizontal:focus {{ background: {ROUGE}; }}
QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 18px; height: 18px; border: 2px solid #8fa6c2; border-radius: 5px; background: #ffffff; }}
QCheckBox::indicator:checked {{ background: {BLEU}; border-color: {BLEU}; image: url(COCHE); }}
QScrollArea {{ border: 0; background: #ffffff; }}
QScrollBar:vertical {{ width: 9px; background: transparent; }}
QScrollBar::handle:vertical {{ background: #c3d2e4; border-radius: 4px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ height: 0; background: transparent; }}
"""
