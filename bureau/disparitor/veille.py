"""Empêche l'ordinateur de s'endormir pendant un long calcul."""
import os
import subprocess
import sys

_p = None


def bloquer():
    global _p
    liberer()
    try:
        if sys.platform == "darwin":
            _p = subprocess.Popen(["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())])
        elif sys.platform == "win32":
            import ctypes
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
    except (OSError, AttributeError):
        pass  # sans conséquence : l'ordinateur suit alors ses réglages habituels


def liberer():
    global _p
    try:
        if _p is not None:
            _p.terminate()
            _p.wait(2)
            _p = None
        elif sys.platform == "win32":
            import ctypes
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
    except (OSError, AttributeError, subprocess.TimeoutExpired):
        _p = None
