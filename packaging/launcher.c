#define UNICODE
#define _UNICODE
#define _WIN32_WINNT 0x0601
#include <windows.h>
#include <strsafe.h>

static int fail(LPCWSTR message) {
    if (!GetEnvironmentVariableW(L"MINIAGENT_SELFTEST", NULL, 0))
        MessageBoxW(NULL, message, L"MiniAgent", MB_OK | MB_ICONERROR);
    return 1;
}

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE previous, LPWSTR args, int show) {
    WCHAR app[MAX_PATH], python[MAX_PATH], script[MAX_PATH], command[2 * MAX_PATH + 64];
    STARTUPINFOW si = { sizeof(si) };
    PROCESS_INFORMATION pi = {0};
    DWORD exitCode = 1;
    DWORD length = GetModuleFileNameW(NULL, app, MAX_PATH);
    if (!length || length >= MAX_PATH)
        return fail(L"路径过长，请把 MiniAgent 解压到更短的路径。");
    while (length && app[length - 1] != L'\\') --length;
    if (!length || FAILED(StringCchCopyW(app + length, MAX_PATH - length, L"app")) ||
        FAILED(StringCchPrintfW(python, MAX_PATH, L"%s\\python\\pythonw.exe", app)) ||
        FAILED(StringCchPrintfW(script, MAX_PATH, L"%s\\desktop.py", app)))
        return fail(L"启动路径无效，请将整个文件夹移到较短的路径。");

    if (GetFileAttributesW(python) == INVALID_FILE_ATTRIBUTES ||
        GetFileAttributesW(script) == INVALID_FILE_ATTRIBUTES)
        return fail(L"缺少程序文件。请先完整解压 ZIP，保留 MiniAgent.exe 旁的 app 文件夹。");

    // 固定解释器和脚本路径，不通过命令行外壳，也不透传外部参数。
    StringCchPrintfW(command, ARRAYSIZE(command), L"\"%s\" -B -E -s \"%s\"", python, script);
    // 使用随包 Tcl/Tk，避免系统中其他版本覆盖内置库。
    SetEnvironmentVariableW(L"TCL_LIBRARY", NULL);
    SetEnvironmentVariableW(L"TK_LIBRARY", NULL);
    SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOOPENFILEERRORBOX);
    if (!CreateProcessW(python, command, NULL, NULL, FALSE, 0, NULL, app, &si, &pi))
        return fail(L"无法启动 MiniAgent，请检查安装目录和 Windows 运行库。");
    CloseHandle(pi.hThread);
    WaitForSingleObject(pi.hProcess, INFINITE);
    GetExitCodeProcess(pi.hProcess, &exitCode);
    CloseHandle(pi.hProcess);
    if (exitCode)
        return fail(L"MiniAgent 未正常退出，请检查程序文件和用户目录下的 .miniagent\\desktop.log。");
    return 0;
}
