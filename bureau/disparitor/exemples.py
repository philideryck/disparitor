"""La vidéo d'exemple des leçons : une plage qui défile, avec un titre affiché un moment."""
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter

L, H, N, IPS = 960, 540, 125, 25
TITRE = 28, 96          # première et dernière image où le titre est affiché
TEXTE = "Un été à la mer"


def _image(decor, k):
    im = QImage(L, H, QImage.Format_RGB888)
    q = QPainter(im)
    q.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
    q.drawImage(QRectF(0, 0, L, H), decor, QRectF(20 + 2.0 * k, 330, L, H))
    if TITRE[0] <= k <= TITRE[1]:
        for texte, police, taille, y in ((TEXTE, "Syne", 58, 215), ("premier épisode", "DM Sans", 27, 290)):
            f = QFont(police)
            f.setPixelSize(taille)
            f.setWeight(QFont.ExtraBold if police == "Syne" else QFont.Bold)
            q.setFont(f)
            r = QRectF(0, y - 30, L, 90)
            q.setPen(QColor(10, 30, 60, 150))
            q.drawText(r.translated(2, 3), Qt.AlignHCenter | Qt.AlignTop, texte)
            q.setPen(QColor("#ffffff"))
            q.drawText(r, Qt.AlignHCenter | Qt.AlignTop, texte)
    q.end()
    return im


def video(demo, f):
    """Écrit la vidéo d'exemple dans f (une seconde environ)."""
    import av
    import numpy as np
    decor = demo.rendu(1, 1260, 1050)
    c = av.open(str(f), "w", format="mp4")
    try:
        s = c.add_stream("libx264", rate=IPS)
        s.width, s.height, s.pix_fmt, s.options = L, H, "yuv420p", {"crf": "16", "preset": "veryfast"}
        for k in range(N):
            im = _image(decor, k)
            a = np.frombuffer(im.constBits(), np.uint8).reshape(H, im.bytesPerLine())[:, :L * 3].reshape(H, L, 3)
            c.mux(s.encode(av.VideoFrame.from_ndarray(np.ascontiguousarray(a), format="rgb24")))
        c.mux(s.encode())
    finally:
        c.close()
    return f
