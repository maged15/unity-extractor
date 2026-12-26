"""How many processes fit into the memory that is free."""
import os, subprocess, sys

UNKNOWN = 8 << 30           # taken as free where the system does not say


def windows():
    """(free, used by this process) in bytes."""
    import ctypes
    from ctypes import wintypes

    class Status(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('load', wintypes.DWORD), *((n, ctypes.c_ulonglong) for n in ('all', 'free', 'pages', 'free_pages', 'virtual', 'free_virtual', 'extended'))]

    class Counters(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('faults', wintypes.DWORD), *((n, ctypes.c_size_t) for n in ('peak', 'now', 'a', 'b', 'c', 'd', 'committed', 'peak_committed'))]
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    s, c = Status(), Counters()
    s.size, c.size = ctypes.sizeof(s), ctypes.sizeof(c)
    k.GetCurrentProcess.restype = wintypes.HANDLE
    k.K32GetProcessMemoryInfo.argtypes = wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD
    if not k.GlobalMemoryStatusEx(ctypes.byref(s)) or not k.K32GetProcessMemoryInfo(k.GetCurrentProcess(), ctypes.byref(c), c.size):
        raise OSError(ctypes.get_last_error())
    return min(s.free, s.free_pages), max(c.now, c.committed)


def linux():
    with open('/proc/meminfo', encoding='ascii') as f:
        free = next(int(x.split()[1]) << 10 for x in f if x.startswith('MemAvailable'))
    with open('/proc/self/statm', encoding='ascii') as f:
        size, resident, shared = map(int, f.read().split()[:3])
    return free, (resident - shared) * os.sysconf('SC_PAGE_SIZE')             # a game's files are shared by all that read them


def mac():
    import resource
    total = int(subprocess.run(['sysctl', '-n', 'hw.memsize'], capture_output=True, encoding='ascii', timeout=10).stdout)
    return total // 2, resource.getrusage(resource.RUSAGE_SELF).ru_maxrss


def now():
    try:
        return windows() if os.name == 'nt' else mac() if sys.platform == 'darwin' else linux()
    except Exception:  # noqa: BLE001 -- a system that does not say it that way
        return UNKNOWN, 0


def fitting(jobs, times=1.0, now=now):
    """(how many of `jobs` processes fit, bytes that one needs): each takes `times` what this one has; a fifth of what is free stays free."""
    free, own = now()
    need = max(int(own * times), 200 << 20)
    return max(min(jobs, int(free * 0.8) // need), 1), need
