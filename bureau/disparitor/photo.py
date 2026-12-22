"""Lecture et enregistrement des photos : orientation, transparence, profil de couleurs et date de prise de vue conservés."""
from dataclasses import dataclass, field

import numpy as np
from PIL import Image, ImageOps

from .image import Refus

EXTENSIONS = "jpg jpeg jfif png webp bmp tif tiff gif heic heif avif".split()
Image.MAX_IMAGE_PIXELS = 300_000_000


@dataclass
class Photo:
    px: np.ndarray
    alpha: np.ndarray = None
    infos: dict = field(default_factory=dict)


def ouvrir(source):
    try:
        import pillow_heif
        pillow_heif.register_heif_opener()
    except ImportError:
        pass
    try:
        im = Image.open(source)
        im.load()
    except Image.DecompressionBombError:
        raise Refus("Cette photo est trop grande (plus de 300 millions de pixels).")
    except MemoryError:
        raise
    except Exception:
        raise Refus("Cette photo est abîmée ou d'un format que je ne sais pas lire. Essayez un JPEG, un PNG ou un HEIC.")
    im = ImageOps.exif_transpose(im)
    infos = {k: im.info[k] for k in ("icc_profile", "dpi") if im.info.get(k)}
    exif = im.getexif()
    if len(exif):
        exif.pop(0x0112, None)
        infos["exif"] = exif.tobytes()
    if im.mode.startswith("I") or im.mode == "F":  # photo 16 bits en niveaux de gris
        a = np.asarray(im).astype(np.float32)
        im = Image.fromarray((a / max(1, 65535 if a.max() > 255 else 255) * 255).clip(0, 255).astype(np.uint8))
    if im.mode in ("CMYK", "LAB", "L", "1", "P", "PA", "LA"):
        infos.pop("icc_profile", None)
    alpha = None
    if "A" in im.getbands() or "transparency" in im.info:
        im = im.convert("RGBA")
        a = np.array(im.getchannel("A"))
        alpha = a if a.min() < 255 else None
    return Photo(np.array(im.convert("RGB")), alpha, infos)


def enregistrer(photo, chemin):
    chemin = str(chemin)
    im = Image.fromarray(photo.px)
    if chemin.lower().endswith((".jpg", ".jpeg")):
        if photo.alpha is not None:
            im = Image.composite(im, Image.new("RGB", im.size, "white"), Image.fromarray(photo.alpha))
        im.save(chemin, "JPEG", quality=95, subsampling=0, **photo.infos)
    else:
        if photo.alpha is not None:
            im.putalpha(Image.fromarray(photo.alpha))
        im.save(chemin, "PNG", compress_level=4, **photo.infos)
