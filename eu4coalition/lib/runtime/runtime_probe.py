"""Passive read-only probe for EU4 1.37.5 runtime strength values.

This module opens eu4.exe with PROCESS_VM_READ | PROCESS_QUERY_INFORMATION
only.  It never writes process memory, allocates executable pages, creates
remote threads, or changes any thread's context.

Examples:
    python runtime_probe.py info
    python runtime_probe.py countries
"""
from __future__ import annotations

import argparse
import ctypes
import pathlib
import struct
from ctypes import wintypes as wt

import psutil

PROCESS_VM_READ = 0x0010
PROCESS_QUERY_INFORMATION = 0x0400

RVA_GAME_STATE_PTR = 0x233FE78
RVA_COUNTRY_MGR_PTR = 0x233D8D0
RVA_CALC_STR_CUR = 0x93C790

OFF_COUNTRY_MGR_ARRAY = 0x118
OFF_COUNTRY_MGR_COUNT = 0x124
OFF_STRENGTH_SUBOBJECT = 0x28C0
OFF_STRENGTH_CACHE = 0x96C0

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
psapi = ctypes.WinDLL("psapi", use_last_error=True)

kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.CloseHandle.argtypes = [wt.HANDLE]
kernel32.CloseHandle.restype = wt.BOOL
kernel32.ReadProcessMemory.argtypes = [
    wt.HANDLE,
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.c_size_t,
    ctypes.POINTER(ctypes.c_size_t),
]
kernel32.ReadProcessMemory.restype = wt.BOOL
psapi.GetModuleFileNameExW.argtypes = [wt.HANDLE, wt.HMODULE, wt.LPWSTR, wt.DWORD]
psapi.GetModuleFileNameExW.restype = wt.DWORD
psapi.EnumProcessModules.argtypes = [
    wt.HANDLE,
    ctypes.POINTER(wt.HMODULE),
    wt.DWORD,
    ctypes.POINTER(wt.DWORD),
]
psapi.EnumProcessModules.restype = wt.BOOL


def _check_win32(ok: bool, what: str) -> None:
    if not ok:
        err = ctypes.get_last_error()
        raise OSError(f"{what} failed: WinError {err}: {ctypes.FormatError(err)}")


def _is_eu4_process(proc: object) -> bool:
    """Match the game name without assuming every process exposes a string."""
    info = getattr(proc, "info", None)
    if not isinstance(info, dict):
        return False
    name = info.get("name")
    return isinstance(name, str) and name.lower() == "eu4.exe"


class Remote:
    def __init__(self, access: int = PROCESS_VM_READ | PROCESS_QUERY_INFORMATION) -> None:
        if access != (PROCESS_VM_READ | PROCESS_QUERY_INFORMATION):
            raise ValueError("runtime_probe.Remote is read-only; refusing extra access rights")
        procs = [
            p
            for p in psutil.process_iter(["pid", "name"])
            if _is_eu4_process(p)
        ]
        if len(procs) != 1:
            raise RuntimeError(f"expected one eu4.exe, found {len(procs)}")
        self.proc = procs[0]
        self.pid = self.proc.pid
        self.handle = kernel32.OpenProcess(access, False, self.pid)
        _check_win32(bool(self.handle), "OpenProcess")
        self.access = access
        try:
            self.base = self._module_base("eu4.exe")
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        if self.handle:
            kernel32.CloseHandle(self.handle)
            self.handle = None

    def __enter__(self) -> "Remote":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _module_base(self, wanted: str) -> int:
        modules = (wt.HMODULE * 2048)()
        needed = wt.DWORD()
        _check_win32(
            psapi.EnumProcessModules(
                self.handle, modules, ctypes.sizeof(modules), ctypes.byref(needed)
            ),
            "EnumProcessModules",
        )
        buf = ctypes.create_unicode_buffer(32768)
        for index in range(needed.value // ctypes.sizeof(wt.HMODULE)):
            psapi.GetModuleFileNameExW(self.handle, modules[index], buf, len(buf))
            if pathlib.PureWindowsPath(buf.value).name.lower() == wanted.lower():
                return modules[index]
        raise RuntimeError(f"module {wanted} not found")

    def read(self, address: int, size: int) -> bytes:
        buf = ctypes.create_string_buffer(size)
        got = ctypes.c_size_t()
        _check_win32(
            kernel32.ReadProcessMemory(
                self.handle, address, buf, size, ctypes.byref(got)
            ),
            f"ReadProcessMemory({address:#x}, {size})",
        )
        if got.value != size:
            raise RuntimeError(f"short read at {address:#x}: {got.value}/{size}")
        return buf.raw

    def u64(self, address: int) -> int:
        return struct.unpack("<Q", self.read(address, 8))[0]

    def i64(self, address: int) -> int:
        return struct.unpack("<q", self.read(address, 8))[0]

    def u32(self, address: int) -> int:
        return struct.unpack("<I", self.read(address, 4))[0]

    def i32(self, address: int) -> int:
        return struct.unpack("<i", self.read(address, 4))[0]

    @property
    def game_state_ptr(self) -> int:
        return self.u64(self.base + RVA_GAME_STATE_PTR)

    @property
    def country_mgr_ptr(self) -> int:
        return self.u64(self.base + RVA_COUNTRY_MGR_PTR)

    def country_ptrs(self) -> list[int]:
        mgr = self.country_mgr_ptr
        array = self.u64(mgr + OFF_COUNTRY_MGR_ARRAY)
        count = self.u32(mgr + OFF_COUNTRY_MGR_COUNT)
        if not array or not (0 < count < 10000):
            raise RuntimeError(f"unexpected CountryMgr array={array:#x} count={count}")
        return list(struct.unpack(f"<{count}Q", self.read(array, count * 8)))

    def strength_cache(self, country_ptr: int) -> int:
        return self.i64(country_ptr + OFF_STRENGTH_CACHE)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["info", "countries"])
    args = parser.parse_args()
    with Remote() as remote:
        if args.command == "info":
            print(f"pid={remote.pid} base={remote.base:#x}")
            print(f"GameState={remote.game_state_ptr:#x}")
            print(f"CountryMgr={remote.country_mgr_ptr:#x}")
            ptrs = remote.country_ptrs()
            print(f"countries={len(ptrs)} nonzero={sum(bool(p) for p in ptrs)}")
            for index, ptr in enumerate(ptrs[:12]):
                if ptr:
                    print(
                        f"  [{index}] {ptr:#x} sub={remote.u64(ptr + OFF_STRENGTH_SUBOBJECT):#x} "
                        f"cache={remote.strength_cache(ptr)}"
                    )
        elif args.command == "countries":
            print("index,ptr,subobject,cache_i64")
            for index, ptr in enumerate(remote.country_ptrs()):
                if ptr:
                    print(
                        f"{index},{ptr:#x},{remote.u64(ptr + OFF_STRENGTH_SUBOBJECT):#x},"
                        f"{remote.strength_cache(ptr)}"
                    )


if __name__ == "__main__":
    main()
