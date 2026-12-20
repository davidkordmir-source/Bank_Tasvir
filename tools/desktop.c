// Unicode GUI host for the private CPython runtime. No shell, browser or server.
#include <windows.h>
#include <wchar.h>

static wchar_t root[32768], home[32768], dll[32768], program[32768], script[32768];

int WINAPI WinMain(HINSTANCE instance, HINSTANCE previous, LPSTR cmd, int show) {
    DWORD size = GetModuleFileNameW(NULL, root, 32768);
    if (!size || size > 32700 || !wcsrchr(root, L'\\')) goto fail;
    *wcsrchr(root, L'\\') = 0;
    if (!SetCurrentDirectoryW(root)) goto fail;
    swprintf(home, 32768, L"%ls\\runtime", root);
    swprintf(program, 32768, L"%ls\\pythonw.exe", home);
    swprintf(dll, 32768, L"%ls\\python313.dll", home);
    swprintf(script, 32768, L"%ls\\desktop.py", root);
    if (!SetDefaultDllDirectories(LOAD_LIBRARY_SEARCH_DEFAULT_DIRS) || !AddDllDirectory(home)) goto fail;
    HMODULE py = LoadLibraryExW(dll, NULL, LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_DEFAULT_DIRS);
    if (!py) goto fail;
    void (*setHome)(const wchar_t *) = (void *)GetProcAddress(py, "Py_SetPythonHome");
    int (*run)(int, wchar_t **) = (void *)GetProcAddress(py, "Py_Main");
    if (!run || !setHome) goto fail;
    setHome(home);
    wchar_t *args[] = {program, L"-E", L"-s", L"-B", script, NULL};
    if (!run(5, args)) return 0;
fail:
    MessageBoxW(NULL, L"Extract the complete package to a short path. Check %LOCALAPPDATA%\\BankTasvir\\desktop.log", L"Bank Tasvir", MB_ICONERROR);
    return 1;
}
