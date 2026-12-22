// Démarre l'interpréteur Python livré à côté. Le même programme sert au calcul séparé (arguments commençant par « - »).
#include <windows.h>
#include <shellapi.h>
#include <stdlib.h>
#include <wchar.h>

static int alerte(const wchar_t *m) {
    MessageBoxW(0, m, L"Disparitor", MB_ICONERROR);
    return 1;
}

int WINAPI wWinMain(HINSTANCE h, HINSTANCE p, PWSTR l, int s) {
    static wchar_t exe[32768], base[32768], dll[32768];
    GetModuleFileNameW(0, exe, 32768);
    wcscpy(base, exe);
    *wcsrchr(base, L'\\') = 0;
    wcscat(base, L"\\moteur");
    SetEnvironmentVariableW(L"PYTHONHOME", base);
    SetEnvironmentVariableW(L"PYTHONNOUSERSITE", L"1");
    SetEnvironmentVariableW(L"PYTHONDONTWRITEBYTECODE", L"1");
    SetEnvironmentVariableW(L"PYTHONUTF8", L"1");
    SetEnvironmentVariableW(L"DISPARITOR_EXE", exe);
    SetEnvironmentVariableW(L"PYTHONPATH", 0);
    SetEnvironmentVariableW(L"PYTHONSTARTUP", 0);
    SetEnvironmentVariableW(L"QT_PLUGIN_PATH", 0);
    SetDllDirectoryW(base);
    wcscpy(dll, base);
    wcscat(dll, L"\\python312.dll");
    HMODULE py = LoadLibraryExW(dll, 0, LOAD_WITH_ALTERED_SEARCH_PATH);
    if (!py) return alerte(L"Des fichiers de Disparitor manquent ou sont bloqués par l'antivirus. Réinstallez l'application.");
    int (*lancer)(int, wchar_t **) = (int (*)(int, wchar_t **))(void *)GetProcAddress(py, "Py_Main");
    int argc, k = 0;
    wchar_t **argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    wchar_t **a = calloc(argc + 4, sizeof *a);
    a[k++] = exe;
    if (argc < 2 || argv[1][0] != L'-') { a[k++] = L"-m"; a[k++] = L"disparitor"; }
    for (int i = 1; i < argc; i++) a[k++] = argv[i];
    return lancer(k, a);
}
