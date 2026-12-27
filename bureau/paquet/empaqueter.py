"""Fabrique les applications prêtes à l'emploi, depuis Linux.

    python bureau/paquet/empaqueter.py mac|windows [atelier]

L'atelier contient : py/ (Python autonomes d'uv), w-win_amd64/, w-macosx_14_0_arm64/ et w-macosx_14_0_x86_64/ (roues téléchargées par
pip download), rcodesign, et un venv avec ziglang et Pillow. makensis et x86_64-w64-mingw32-gcc viennent du système.
"""
import compileall
import plistlib
import re
import shutil
import struct
import subprocess
import sys
import zipfile
from pathlib import Path

ICI = Path(__file__).resolve().parent
RACINE = ICI.parent.parent
VERSION = (RACINE / "bureau" / "disparitor" / "__init__.py").read_text(encoding="utf-8").split('"')[1]
SORTIE = RACINE / "dist" / "bureau"
MODULES_QT = {"QtCore", "QtGui", "QtWidgets", "QtSvg", "QtDBus", "QtNetwork"}  # QtNetwork et QtDBus : seulement si les autres s'y lient
PUCES = {"arm64": ("aarch64", 0x0100000C), "x86_64": ("x86_64", 0x01000007)}


def lancer(*a, **k):
    subprocess.run([str(x) for x in a], check=True, **k)


def utile(n):
    """Trie les fichiers des roues : seul ce que l'application charge est gardé."""
    p = n.split("/")
    b = p[-1]
    if ".dist-info" in p[0]:
        return b.upper().startswith(("LICENSE", "LICENCE", "COPYING", "NOTICE", "THIRDPARTY")) or "licenses" in p
    if p[0] in ("google", "flatbuffers", "sympy", "mpmath", "coloredlogs", "humanfriendly", "isympy.py", "packaging") or ".data" in p[0]:
        return False
    if b.endswith((".pyi", ".h", ".lib", ".a", ".hpp", ".pxd", ".pyx", ".prl", ".json", ".pri", ".cpp", ".f90", ".cmake")) or "tests" in p or "__pycache__" in p:
        return False
    if p[0] == "numpy":
        return p[1] not in ("f2py", "distutils", "doc", "_pyinstaller")
    if p[0] == "onnxruntime":
        return (p[1] == "capi" and "training" not in p or len(p) == 2) and not re.match(r"(lib)?onnxruntime[.\d]*\.(dll|dylib)$", b)  # déjà dans le module Python
    if p[0] == "cv2":
        return "videoio_ffmpeg" not in b and p[1] not in ("data", "qt")
    if p[0] == "av":
        return p[1] != "include"
    if p[0] == "PySide6":
        return qt_utile(p, b)
    if p[0] == "shiboken6":
        return not b.startswith("shiboken6.exe")
    return True


def qt_utile(p, b):
    s = "/".join(p[1:])
    if "plugins/" in s:
        return any(x in s for x in ("platforms/qwindows", "platforms/libqcocoa", "platforms/qoffscreen", "platforms/libqoffscreen", "styles/", "iconengines/",
                                    "imageformats/qsvg", "imageformats/libqsvg")) and ".dSYM" not in s
    if "translations/" in s:
        return b == "qtbase_fr.qm"
    if ".framework/" in s:
        return re.search(r"(Qt\w+)\.framework", s)[1] in MODULES_QT and "/Headers" not in s
    if len(p) == 2:
        if b.endswith(".py"):
            return True
        m = re.match(r"(Qt)6?(\w+?)(\.abi3\.so|\.pyd|\.dll)$", b)
        if m:
            return m[1] + m[2] in MODULES_QT
        return b.startswith(("pyside6.", "libpyside6.", "msvcp", "vcruntime", "concrt")) or b.lower().startswith("icu") and b.endswith(".dll")
    return p[1] == "support"


def installer(roues, vers):
    vers.mkdir(parents=True, exist_ok=True)
    for r in sorted(roues.glob("*.whl")):
        with zipfile.ZipFile(r) as z:
            for i in z.infolist():
                i.filename = re.sub(r"^[^/]+\.data/(platlib|purelib)/", "", i.filename)
                if i.filename and not i.is_dir() and utile(i.filename):
                    z.extract(i, vers)


def bibliotheque(source, vers):
    """Bibliothèque standard de Python, sans ce qui ne sert pas."""
    retirer = {"test", "tests", "idlelib", "tkinter", "turtledemo", "ensurepip", "lib2to3", "site-packages", "__pycache__", "pydoc_data", "sqlite3", "venv",
               "turtle.py", "msilib", "itcl4.3.5"}
    shutil.copytree(source, vers, ignore=lambda d, l: [x for x in l if x in retirer or x.startswith(("config-3", "_tkinter", "_test", "_ctypes_test", "tcl", "tk"))])


def ajouter_disparitor(site):
    shutil.copytree(ICI.parent / "disparitor", site / "disparitor", ignore=shutil.ignore_patterns("__pycache__", "modeles"))
    shutil.copytree(RACINE / "modeles", site / "disparitor" / "modeles")


def compiler(dossier):
    # empreinte du contenu : le fichier compilé reste valable quelles que soient les dates données par l'archive
    compileall.compile_dir(dossier, quiet=2, workers=4, invalidation_mode=compileall.py_compile.PycInvalidationMode.UNCHECKED_HASH, stripdir=dossier)


def icone(cote):
    import os
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PIL import Image
    from PySide6.QtCore import QByteArray, QRectF
    from PySide6.QtGui import QGuiApplication, QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer
    sys.path.insert(0, str(ICI.parent))
    from disparitor.style import LOGO
    global _app
    _app = QGuiApplication.instance() or QGuiApplication([])
    im = QImage(cote, cote, QImage.Format_RGBA8888)
    im.fill(0)
    q = QPainter(im)
    q.setRenderHint(QPainter.Antialiasing)
    m = cote * 0.08
    svg = LOGO.replace("FOND", '<rect width="32" height="32" rx="7.2" fill="#dbeafe"/>').replace('viewBox="0 0 32 32"', 'viewBox="0 0 32 32" width="32" height="32"')
    QSvgRenderer(QByteArray(svg.encode())).render(q, QRectF(m, m, cote - 2 * m, cote - 2 * m))
    q.end()
    return Image.frombytes("RGBA", (cote, cote), bytes(im.constBits()))


# ---------- Mac ----------

def tranches(b):
    """Architectures d'un binaire Mac : {type de processeur: (début, taille)}."""
    if b[:4] == b"\xca\xfe\xba\xbe" and struct.unpack(">I", b[4:8])[0] < 20:
        return {c: (o, t) for c, _, o, t, _ in struct.iter_unpack(">5I", b[8:8 + 20 * struct.unpack(">I", b[4:8])[0]])}
    if b[:4] == b"\xcf\xfa\xed\xfe":
        return {struct.unpack("<I", b[4:8])[0]: (0, len(b))}
    return {}


def machos(dossier):
    for f in dossier.rglob("*"):
        if f.is_file() and not f.is_symlink():
            with open(f, "rb") as x:
                if x.read(4) in (b"\xca\xfe\xba\xbe", b"\xcf\xfa\xed\xfe") and tranches(f.read_bytes()):
                    yield f


def alleger(dossier, cpu):
    for f in list(machos(dossier)):
        b = f.read_bytes()
        t = tranches(b)
        assert cpu in t, f"{f} n'existe pas pour ce processeur"
        if len(t) > 1:
            o, n = t[cpu]
            f.write_bytes(b[o:o + n])


def reunir(fichiers, sortie):
    """Un seul binaire pour les deux processeurs."""
    d = [f.read_bytes() for f in fichiers]
    o, entete, corps = 0x4000, struct.pack(">2I", 0xCAFEBABE, len(d)), b""
    for b in d:
        cpu, sous = struct.unpack("<2I", b[4:12])
        entete += struct.pack(">5I", cpu, sous, o + len(corps), len(b), 14)
        corps += b + bytes(-len(b) % 0x4000)
    sortie.write_bytes(entete.ljust(o, b"\0") + corps)
    sortie.chmod(0o755)


def commandes(b):
    """Bibliothèques et chemins de recherche inscrits dans un binaire."""
    n, p, libs, rp = struct.unpack("<I", b[16:20])[0], 32, [], []
    for _ in range(n):
        c, t = struct.unpack("<2I", b[p:p + 8])
        if c & 0x7FFFFFFF in (0xC, 0x18, 0x1F, 0x1C) or c == 0x8000001C:
            o = struct.unpack("<I", b[p + 8:p + 12])[0]
            (rp if c == 0x8000001C else libs).append(b[p + o:p + t].split(b"\0")[0].decode())
        p += t
    return libs, rp


def version_minimale(b):
    p = 32
    for _ in range(struct.unpack("<I", b[16:20])[0]):
        c, t = struct.unpack("<2I", b[p:p + 8])
        if c in (0x24, 0x32):
            return struct.unpack("<I", b[p + (8 if c == 0x24 else 12):][:4])[0] >> 16
        p += t
    return 0


def verifier_mac(moteur):
    """Chaque bibliothèque demandée doit exister dans l'application ou appartenir au système, et accepter macOS 14.

    L'étiquette d'une roue peut mentir : PySide6 6.12 annonce macOS 14 mais ses modules exigent macOS 26, 6.10 et 6.11 macOS 15. D'où PySide6 6.9.3."""
    manque = []
    for f in machos(moteur):
        b = f.read_bytes()
        libs, rp = commandes(b)
        v = version_minimale(b)
        if v > 14:
            manque.append(f"{f.relative_to(moteur)} exige macOS {v}")
        for l in libs:
            if l.startswith(("/usr/lib/", "/System/")):
                continue
            cherche = [l.replace("@loader_path", str(f.parent))] if "@rpath" not in l else [l.replace("@rpath", r.replace("@loader_path", str(f.parent))) for r in rp]
            if not any(Path(c).resolve().exists() for c in cherche):
                manque.append(f"{f.relative_to(moteur)} -> {l} {rp}")
    return manque


def mac(atelier):
    app = SORTIE / "mac" / "Disparitor.app"
    shutil.rmtree(app.parent, ignore_errors=True)
    C = app / "Contents"
    (C / "MacOS").mkdir(parents=True)
    lanceurs = []
    for puce, (nom, cpu) in PUCES.items():
        M = C / "Resources" / f"moteur-{puce}"
        py = next((atelier / "py").glob(f"cpython-3.12.*-macos-{nom}-none"))
        bibliotheque(py / "lib" / "python3.12", M / "lib" / "python3.12")
        shutil.copy2(py / "lib" / "libpython3.12.dylib", M / "lib")
        site = M / "lib" / "python3.12" / "site-packages"
        installer(atelier / f"w-macosx_14_0_{puce}", site)
        alleger(M, cpu)
        ajouter_disparitor(site)
        compiler(M / "lib")
        x = SORTIE / "mac" / f"lanceur-{puce}"
        lancer(sys.executable, "-m", "ziglang", "cc", "-target", f"{nom}-macos.14.0", "-O2", "-o", x, ICI / "lanceur_mac.c")
        lanceurs.append(x)
        m = verifier_mac(M)
        print(puce, "problèmes :", m or "aucun")
    # les modèles ne sont présents qu'une fois
    commun = C / "Resources" / "modeles"
    for k, puce in enumerate(PUCES):
        d = C / "Resources" / f"moteur-{puce}" / "lib" / "python3.12" / "site-packages" / "disparitor" / "modeles"
        d.rename(commun) if k == 0 else shutil.rmtree(d)
    reunir(lanceurs, C / "MacOS" / "Disparitor")
    for x in lanceurs:
        x.unlink()
    icone(1024).save(C / "Resources" / "Disparitor.icns")
    ext = "jpg jpeg png webp heic heif tif tiff bmp mp4 mov m4v mkv webm avi".split()
    (C / "PkgInfo").write_text("APPL????")
    (C / "Info.plist").write_bytes(plistlib.dumps({
        "CFBundleName": "Disparitor", "CFBundleDisplayName": "Disparitor", "CFBundleIdentifier": "fr.disparitor.app", "CFBundleExecutable": "Disparitor",
        "CFBundleIconFile": "Disparitor.icns", "CFBundlePackageType": "APPL", "CFBundleShortVersionString": VERSION, "CFBundleVersion": VERSION,
        "CFBundleDevelopmentRegion": "fr", "CFBundleLocalizations": ["fr"], "LSMinimumSystemVersion": "14.0", "NSHighResolutionCapable": True,
        "NSRequiresAquaSystemAppearance": True, "LSApplicationCategoryType": "public.app-category.photography", "CFBundleSupportedPlatforms": ["MacOSX"],
        "CFBundleDocumentTypes": [{"CFBundleTypeName": "Photo ou vidéo", "CFBundleTypeRole": "Editor", "LSHandlerRank": "Alternate", "CFBundleTypeExtensions": ext},
                                  {"CFBundleTypeName": "Projet Disparitor", "CFBundleTypeRole": "Editor", "LSHandlerRank": "Owner", "LSItemContentTypes": ["fr.disparitor.projet"]}],
        "UTExportedTypeDeclarations": [{"UTTypeIdentifier": "fr.disparitor.projet", "UTTypeDescription": "Projet Disparitor", "UTTypeConformsTo": ["public.data"],
                                        "UTTypeTagSpecification": {"public.filename-extension": ["disparitor"]}}]}))
    rc = next(atelier.rglob("rcodesign"))
    fichiers = [f for f in machos(C / "Resources")]
    for f in fichiers:
        f.chmod(0o755)
        lancer(rc, "sign", f, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    lancer(rc, "sign", app, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    z = SORTIE / "Disparitor-Mac.zip"
    z.unlink(missing_ok=True)
    lancer("zip", "-qry9", z, app.name, cwd=app.parent)
    return z


# ---------- Windows ----------

def verifier_windows(moteur):
    presents = {f.name.lower() for f in moteur.rglob("*") if f.suffix.lower() in (".dll", ".pyd")}
    systeme = {f.name.lower() for d in ("/usr/lib/x86_64-linux-gnu/wine/x86_64-windows",) for f in Path(d).glob("*.dll")}
    manque = set()
    for f in moteur.rglob("*"):
        if f.suffix.lower() in (".dll", ".pyd"):
            t = subprocess.run(["x86_64-w64-mingw32-objdump", "-p", f], capture_output=True, text=True).stdout
            for d in re.findall(r"DLL Name: (\S+)", t):
                if d.lower() not in presents and d.lower() not in systeme and not d.lower().startswith("api-ms-"):
                    manque.add(f"{f.name} -> {d}")
    return sorted(manque)


def windows(atelier):
    D = SORTIE / "windows" / "Disparitor"
    shutil.rmtree(D.parent, ignore_errors=True)
    M = D / "moteur"
    M.mkdir(parents=True)
    py = next((atelier / "py").glob("cpython-3.12.*-windows-x86_64-none"))
    for n in ("python312.dll", "python3.dll", "vcruntime140.dll", "vcruntime140_1.dll", "LICENSE.txt"):
        shutil.copy2(py / n, M)
    bibliotheque(py / "Lib", M / "Lib")
    shutil.copytree(py / "DLLs", M / "DLLs", ignore=shutil.ignore_patterns("_test*", "tcl*", "tk*", "_tkinter*", "_ctypes_test*", "sqlite3*", "_sqlite3*"))
    site = M / "Lib" / "site-packages"
    installer(atelier / "w-win_amd64", site)
    ajouter_disparitor(site)
    for f in site.glob("PySide6/*140*.dll"):  # bibliothèques de Microsoft : à côté du programme, tous les modules les trouvent
        shutil.copy2(f, D)
    compiler(M / "Lib")
    print("bibliothèques manquantes :", verifier_windows(M) or "aucune")
    t = D.parent
    ico = t / "disparitor.ico"
    icone(256).save(ico, sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
    (t / "d.manifest").write_text('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><assembly xmlns="urn:schemas-microsoft-com:asm.v1" manifestVersion="1.0">'
                                  '<trustInfo xmlns="urn:schemas-microsoft-com:asm.v3"><security><requestedPrivileges><requestedExecutionLevel level="asInvoker" uiAccess="false"/>'
                                  '</requestedPrivileges></security></trustInfo><compatibility xmlns="urn:schemas-microsoft-com:compatibility.v1"><application>'
                                  '<supportedOS Id="{8e0f7a12-bfb3-4fe8-b9a5-48fd50a15a9a}"/></application></compatibility><application xmlns="urn:schemas-microsoft-com:asm.v3">'
                                  '<windowsSettings><longPathAware xmlns="http://schemas.microsoft.com/SMI/2016/WindowsSettings">true</longPathAware></windowsSettings></application></assembly>')
    (t / "d.rc").write_text('1 ICON "disparitor.ico"\n1 24 "d.manifest"\n1 VERSIONINFO\nFILEVERSION 6,1,0,0\nPRODUCTVERSION 6,1,0,0\nBEGIN\nBLOCK "StringFileInfo"\nBEGIN\n'
                            'BLOCK "040c04b0"\nBEGIN\nVALUE "FileDescription", "Disparitor"\nVALUE "ProductName", "Disparitor"\nVALUE "FileVersion", "2.0"\nEND\nEND\n'
                            'BLOCK "VarFileInfo"\nBEGIN\nVALUE "Translation", 0x40c, 1200\nEND\nEND\n')
    lancer("x86_64-w64-mingw32-windres", "d.rc", "-O", "coff", "d.res", cwd=t)
    lancer("x86_64-w64-mingw32-gcc", "-O2", "-municode", "-mwindows", "-s", "-static", "-o", D / "Disparitor.exe", ICI / "lanceur_windows.c", "d.res", cwd=t)
    s = SORTIE / "Disparitor-Windows.exe"
    lancer("makensis", "-V2", f"-DSORTIE={s}", f"-DDOSSIER={D}", f"-DICONE={ico}", ICI / "installeur.nsi")
    return s


if __name__ == "__main__":
    SORTIE.mkdir(parents=True, exist_ok=True)
    f = {"mac": mac, "windows": windows}[sys.argv[1]](Path(sys.argv[2] if len(sys.argv) > 2 else "/home/user/pk"))
    print(f, round(f.stat().st_size / 1e6), "Mo")
