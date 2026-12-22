// Démarre l'interpréteur Python livré dans l'application. Le même programme sert au calcul séparé (arguments commençant par « - »).
#include <dlfcn.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#ifdef __arm64__
#define PUCE "arm64"
#else
#define PUCE "x86_64"
#endif

static int alerte(const char *detail) {
    setenv("DISPARITOR_ERREUR", detail ? detail : "", 1);
    execl("/usr/bin/osascript", "osascript", "-e",
          "display alert \"Disparitor ne peut pas démarrer\" message (system attribute \"DISPARITOR_ERREUR\") as critical", (char *)0);
    return 1;
}

int main(int argc, char **argv) {
    char brut[PATH_MAX], exe[PATH_MAX], base[PATH_MAX], lib[PATH_MAX + 64];
    uint32_t n = sizeof brut;
    if (_NSGetExecutablePath(brut, &n) || !realpath(brut, exe)) return alerte("Chemin introuvable.");
    strcpy(base, exe);
    *strrchr(base, '/') = 0;   // …/Contents/MacOS
    *strrchr(base, '/') = 0;   // …/Contents
    strncat(base, "/Resources/moteur-" PUCE, sizeof base - strlen(base) - 1);
    setenv("PYTHONHOME", base, 1);
    setenv("PYTHONNOUSERSITE", "1", 1);
    setenv("PYTHONDONTWRITEBYTECODE", "1", 1);
    setenv("PYTHONUTF8", "1", 1);
    setenv("DISPARITOR_EXE", exe, 1);
    unsetenv("PYTHONPATH");
    unsetenv("PYTHONSTARTUP");
    unsetenv("QT_PLUGIN_PATH");
    snprintf(lib, sizeof lib, "%s/lib/libpython3.12.dylib", base);
    void *py = dlopen(lib, RTLD_NOW | RTLD_GLOBAL);
    if (!py) return alerte(dlerror());
    int (*lancer)(int, char **) = (int (*)(int, char **))dlsym(py, "Py_BytesMain");
    if (!lancer) return alerte(dlerror());
    int enfant = argc > 1 && argv[1][0] == '-' && strncmp(argv[1], "-psn", 4);
    char **a = calloc(argc + 4, sizeof *a);
    int k = 0;
    a[k++] = exe;
    if (!enfant) { a[k++] = "-m"; a[k++] = "disparitor"; }
    for (int i = 1; i < argc; i++) a[k++] = argv[i];
    return lancer(k, a);
}
