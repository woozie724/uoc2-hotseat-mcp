"""Load MCP's own bridge DLL into an already-running UOC2 process."""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BRIDGE_DLL = ROOT / "native" / "bridge.dll"

PROCESS_CREATE_THREAD = 0x0002
PROCESS_VM_OPERATION = 0x0008
PROCESS_VM_WRITE = 0x0020
PROCESS_QUERY_INFORMATION = 0x0400
MEM_COMMIT = 0x1000
MEM_RESERVE = 0x2000
MEM_RELEASE = 0x8000
PAGE_READWRITE = 0x04
WAIT_TIMEOUT = 0x00000102
INFINITE = 0xFFFFFFFF


class InjectionError(RuntimeError):
    pass


def _kernel32():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    kernel.VirtualAllocEx.argtypes = [
        wintypes.HANDLE,
        wintypes.LPVOID,
        ctypes.c_size_t,
        wintypes.DWORD,
        wintypes.DWORD,
    ]
    kernel.VirtualAllocEx.restype = wintypes.LPVOID
    kernel.VirtualFreeEx.argtypes = [
        wintypes.HANDLE,
        wintypes.LPVOID,
        ctypes.c_size_t,
        wintypes.DWORD,
    ]
    kernel.VirtualFreeEx.restype = wintypes.BOOL
    kernel.WriteProcessMemory.argtypes = [
        wintypes.HANDLE,
        wintypes.LPVOID,
        wintypes.LPCVOID,
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    kernel.WriteProcessMemory.restype = wintypes.BOOL
    kernel.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel.GetModuleHandleW.restype = wintypes.HMODULE
    kernel.GetProcAddress.argtypes = [wintypes.HMODULE, wintypes.LPCSTR]
    kernel.GetProcAddress.restype = ctypes.c_void_p
    kernel.CreateRemoteThread.argtypes = [
        wintypes.HANDLE,
        wintypes.LPVOID,
        ctypes.c_size_t,
        ctypes.c_void_p,
        wintypes.LPVOID,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel.CreateRemoteThread.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.GetExitCodeThread.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel.GetExitCodeThread.restype = wintypes.BOOL
    return kernel


def _last_error(kernel, prefix: str) -> InjectionError:
    error = ctypes.get_last_error()
    message = ctypes.FormatError(error).strip()
    return InjectionError(f"{prefix}: Windows error {error}: {message}")


def inject_bridge(pid: int, dll_path: Path = BRIDGE_DLL, timeout: float = 15.0) -> None:
    """Load bridge.dll into the target process using CreateRemoteThread.

    The DLL's DllMain starts a worker thread and returns immediately, so the
    remote LoadLibrary call can finish even while Python bootstraps the bridge.
    """
    if os.name != "nt":
        raise InjectionError("the game bridge currently supports Windows only")
    dll_path = dll_path.resolve()
    if not dll_path.is_file():
        raise InjectionError(f"bridge DLL not found: {dll_path}")
    kernel = _kernel32()
    access = (
        PROCESS_CREATE_THREAD
        | PROCESS_VM_OPERATION
        | PROCESS_VM_WRITE
        | PROCESS_QUERY_INFORMATION
    )
    process = kernel.OpenProcess(access, False, int(pid))
    if not process:
        raise _last_error(kernel, f"cannot open game process {pid}")
    remote_memory = None
    try:
        encoded = (str(dll_path) + "\0").encode("utf-16-le")
        remote_memory = kernel.VirtualAllocEx(
            process, None, len(encoded), MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE
        )
        if not remote_memory:
            raise _last_error(kernel, "VirtualAllocEx failed")
        written = ctypes.c_size_t(0)
        if not kernel.WriteProcessMemory(
            process, remote_memory, encoded, len(encoded), ctypes.byref(written)
        ) or written.value != len(encoded):
            raise _last_error(kernel, "WriteProcessMemory failed")

        kernel_base = kernel.GetModuleHandleW("kernel32.dll")
        load_library = kernel.GetProcAddress(kernel_base, b"LoadLibraryW")
        if not load_library:
            raise _last_error(kernel, "cannot resolve LoadLibraryW")
        thread_id = wintypes.DWORD(0)
        thread = kernel.CreateRemoteThread(
            process, None, 0, load_library, remote_memory, 0, ctypes.byref(thread_id)
        )
        if not thread:
            raise _last_error(kernel, "CreateRemoteThread failed")
        try:
            wait = kernel.WaitForSingleObject(thread, int(timeout * 1000))
            if wait == WAIT_TIMEOUT:
                raise InjectionError("timed out waiting for remote LoadLibraryW")
            exit_code = wintypes.DWORD(0)
            if not kernel.GetExitCodeThread(thread, ctypes.byref(exit_code)):
                raise _last_error(kernel, "GetExitCodeThread failed")
            # HMODULE is pointer-sized, while GetExitCodeThread yields a DWORD.
            # LoadLibraryW's low 32 bits are sufficient for a diagnostic only;
            # bridge availability is checked via its authenticated session file.
            if exit_code.value == 0:
                raise InjectionError(
                    "LoadLibraryW returned NULL; see native/native.log for details"
                )
        finally:
            kernel.CloseHandle(thread)
    finally:
        if remote_memory:
            kernel.VirtualFreeEx(process, remote_memory, 0, MEM_RELEASE)
        kernel.CloseHandle(process)
