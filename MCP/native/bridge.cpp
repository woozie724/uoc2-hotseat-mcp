// Minimal native bootstrap for the in-process Unity of Command 2 MCP bridge.
//
// This DLL is loaded into the game's own process. It deliberately does almost
// nothing itself: it attaches the already-running bundled Python interpreter,
// imports ../bridge/bridge.py, and exports a way for that Python bridge to ask
// CPython to run a callback on the game's main thread.

#include <windows.h>

#include <cstdio>
#include <string>

namespace {

HMODULE g_self = nullptr;
WCHAR g_log_path[MAX_PATH] = {};

using PyIsInitializedFn = int(__cdecl*)();
using PyGILStateEnsureFn = int(__cdecl*)();
using PyGILStateReleaseFn = void(__cdecl*)(int);
using PyRunSimpleStringFn = int(__cdecl*)(const char*);
using PyErrPrintFn = void(__cdecl*)();
using PyAddPendingCallFn = int(__cdecl*)(int(__cdecl*)(void*), void*);

struct PythonApi {
    PyIsInitializedFn is_initialized = nullptr;
    PyGILStateEnsureFn gil_ensure = nullptr;
    PyGILStateReleaseFn gil_release = nullptr;
    PyRunSimpleStringFn run_simple_string = nullptr;
    PyErrPrintFn err_print = nullptr;
    PyAddPendingCallFn add_pending_call = nullptr;
    HMODULE module = nullptr;
};

void AppendLog(const char* text) {
    HANDLE file = CreateFileW(
        g_log_path, FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE,
        nullptr, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (file == INVALID_HANDLE_VALUE) {
        return;
    }
    DWORD written = 0;
    WriteFile(file, text, static_cast<DWORD>(strlen(text)), &written, nullptr);
    CloseHandle(file);
}

void AppendLogLine(const std::string& text) {
    std::string line = "[native] " + text + "\r\n";
    AppendLog(line.c_str());
}

PythonApi* GetPythonApi() {
    static PythonApi api;
    if (api.run_simple_string != nullptr) {
        return &api;
    }
    api.module = GetModuleHandleW(L"python314.dll");
    if (api.module == nullptr) {
        api.module = LoadLibraryW(L"python314.dll");
    }
    if (api.module == nullptr) {
        return nullptr;
    }
    api.is_initialized = reinterpret_cast<PyIsInitializedFn>(
        GetProcAddress(api.module, "Py_IsInitialized"));
    api.gil_ensure = reinterpret_cast<PyGILStateEnsureFn>(
        GetProcAddress(api.module, "PyGILState_Ensure"));
    api.gil_release = reinterpret_cast<PyGILStateReleaseFn>(
        GetProcAddress(api.module, "PyGILState_Release"));
    api.run_simple_string = reinterpret_cast<PyRunSimpleStringFn>(
        GetProcAddress(api.module, "PyRun_SimpleString"));
    api.err_print = reinterpret_cast<PyErrPrintFn>(
        GetProcAddress(api.module, "PyErr_Print"));
    api.add_pending_call = reinterpret_cast<PyAddPendingCallFn>(
        GetProcAddress(api.module, "Py_AddPendingCall"));
    if (!api.gil_ensure || !api.gil_release || !api.run_simple_string ||
        !api.add_pending_call) {
        api.run_simple_string = nullptr;
        AppendLogLine("missing required python314.dll exports");
        return nullptr;
    }
    return &api;
}

int __cdecl DrainOnMainThread(void*) {
    PythonApi* api = GetPythonApi();
    if (!api || !api->is_initialized || !api->is_initialized()) {
        return 0;
    }
    const int gil = api->gil_ensure();
    const int rc = api->run_simple_string(
        "import _uoc2_mcp_bridge as _b\n"
        "_b._drain_pending_calls()\n");
    if (rc != 0 && api->err_print) {
        api->err_print();
    }
    api->gil_release(gil);
    return 0;
}

DWORD WINAPI Worker(void*) {
    AppendLogLine("worker started");

    // Injection normally happens after the window is up, but polling makes the
    // bootstrap harmless if it is loaded a little earlier.
    PythonApi* api = nullptr;
    for (int attempt = 0; attempt < 600; ++attempt) {
        api = GetPythonApi();
        if (api && api->is_initialized && api->is_initialized()) {
            break;
        }
        Sleep(100);
    }
    if (!api || !api->is_initialized || !api->is_initialized()) {
        AppendLogLine("python314.dll did not become initialized");
        return 0;
    }

    WCHAR path[MAX_PATH] = {};
    const DWORD size = GetModuleFileNameW(g_self, path, MAX_PATH);
    if (size == 0 || size >= MAX_PATH) {
        AppendLogLine("could not resolve own DLL path");
        return 0;
    }
    WCHAR* slash = wcsrchr(path, L'\\');
    if (slash != nullptr) {
        *slash = L'\0';
    }
    wcscat_s(path, MAX_PATH, L"\\..\\bridge\\bridge.py");
    for (WCHAR* cursor = path; *cursor != L'\0'; ++cursor) {
        if (*cursor == L'\\') {
            *cursor = L'/';
        }
    }

    char path_utf8[MAX_PATH * 4] = {};
    const int path_bytes = WideCharToMultiByte(
        CP_UTF8, 0, path, -1, path_utf8, sizeof(path_utf8), nullptr, nullptr);
    if (path_bytes <= 0) {
        AppendLogLine("could not convert bridge script path to UTF-8");
        return 0;
    }

    std::string code;
    code += "import sys, types\n";
    code += "_p = \"";
    code += path_utf8;
    code += "\"\n";
    code += "_m = types.ModuleType('_uoc2_mcp_bridge')\n";
    code += "_m.__file__ = _p\n";
    code += "sys.modules['_uoc2_mcp_bridge'] = _m\n";
    code += "exec(compile(open(_p, 'rb').read(), _p, 'exec'), _m.__dict__)\n";
    code += "_m.install()\n";

    const int gil = api->gil_ensure();
    const int rc = api->run_simple_string(code.c_str());
    if (rc != 0 && api->err_print) {
        api->err_print();
    }
    api->gil_release(gil);
    AppendLogLine(rc == 0 ? "bridge bootstrap returned success"
                          : "bridge bootstrap raised a Python exception");
    return 0;
}

}  // namespace

extern "C" __declspec(dllexport) int __cdecl McpSchedule() {
    PythonApi* api = GetPythonApi();
    if (!api || !api->add_pending_call) {
        return -1;
    }
    return api->add_pending_call(&DrainOnMainThread, nullptr);
}

BOOL APIENTRY DllMain(HMODULE module, DWORD reason, LPVOID) {
    if (reason == DLL_PROCESS_ATTACH) {
        g_self = module;
        DisableThreadLibraryCalls(module);

        WCHAR base[MAX_PATH] = {};
        const DWORD size = GetModuleFileNameW(module, base, MAX_PATH);
        if (size > 0 && size < MAX_PATH) {
            WCHAR* slash = wcsrchr(base, L'\\');
            if (slash != nullptr) {
                *(slash + 1) = L'\0';
                wcscat_s(base, MAX_PATH, L"native.log");
                wcscpy_s(g_log_path, MAX_PATH, base);
            }
        }
        HANDLE thread = CreateThread(nullptr, 0, &Worker, nullptr, 0, nullptr);
        if (thread != nullptr) {
            CloseHandle(thread);
        }
    }
    return TRUE;
}
