"""Windows-Job-Objekte für Kindprozesse (Server). Eigenes Modul, damit `prozesse.py` und das Startfenster es teilen."""

import subprocess
import sys

WINDOWS = sys.platform == "win32"


if WINDOWS:
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    kernel32.SetInformationJobObject.restype = wintypes.BOOL
    kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel32.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
    kernel32.TerminateJobObject.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.SetThreadExecutionState.argtypes = (wintypes.DWORD,)
    kernel32.SetThreadExecutionState.restype = wintypes.DWORD

    class _BasicLimits(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _IoCounters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ulonglong) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
        )]

    class _ExtendedLimits(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _BasicLimits),
            ("IoInfo", _IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

_JOB_EXTENDED_LIMITS = 9
_KILL_ON_JOB_CLOSE = 0x2000


class Job:
    """Windows-Job-Objekt je Kindprozess.

    `python.exe` einer venv ist nur ein Starter, der echte Interpreter läuft als dessen Kind. TerminateProcess träfe
    nur den Starter. Über den Job endet der ganze Baum, auch wenn das Startfenster selbst abstürzt.
    """

    def __init__(self, prozess: subprocess.Popen) -> None:
        handle = kernel32.CreateJobObjectW(None, None)
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        grenzen = _ExtendedLimits()
        grenzen.BasicLimitInformation.LimitFlags = _KILL_ON_JOB_CLOSE
        if not kernel32.SetInformationJobObject(
            handle, _JOB_EXTENDED_LIMITS, ctypes.byref(grenzen), ctypes.sizeof(grenzen)
        ) or not kernel32.AssignProcessToJobObject(handle, int(prozess._handle)):
            fehler = ctypes.WinError(ctypes.get_last_error())
            kernel32.CloseHandle(handle)
            raise fehler
        self._handle = handle

    def beende(self) -> None:
        kernel32.TerminateJobObject(self._handle, 1)

    def schliesse(self) -> None:
        if self._handle:
            kernel32.CloseHandle(self._handle)
            self._handle = None
