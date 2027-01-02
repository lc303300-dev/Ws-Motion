"""Read local memory pressure once per multi-process job. Never sample extra frames."""
import os
from pathlib import Path

MIB = 1024 ** 2


def resident_bytes():
    """RSS of this renderer only. Unsupported platforms use the static estimate."""
    try:
        if os.name == "nt":
            from ctypes import Structure, c_uint32, c_size_t, c_void_p, sizeof, byref, windll
            class Counters(Structure):
                _fields_ = [("cb",c_uint32),("faults",c_uint32)] + [
                    (key,c_size_t) for key in ("peak","working","pp","p","np","n","page","pagePeak")]
            counters=Counters()
            counters.cb=sizeof(counters)
            process=c_void_p(-1)
            if windll.psapi.GetProcessMemoryInfo(process,byref(counters),counters.cb):
                return counters.working
        elif os.name=="posix":
            return int(Path("/proc/self/statm").read_text(encoding="ascii").split()[1])*os.sysconf("SC_PAGE_SIZE")
    except (OSError,ValueError,IndexError,AttributeError):
        pass
    return None


def cpu_limit(host):
    """Respect Linux runner limits instead of scheduling by the host's full CPU count."""
    if os.name!="posix" or host<=1:
        return host
    try:
        host=min(host,len(os.sched_getaffinity(0)))
    except (OSError,AttributeError):
        pass
    try:
        quota,period=Path("/sys/fs/cgroup/cpu.max").read_text(encoding="ascii").split()
        if quota.isdecimal() and int(period)>0:
            host=min(host,(int(quota)+int(period)-1)//int(period))
    except (OSError,ValueError):
        pass
    return max(1,host)


def available_bytes():
    try:
        if os.name == "nt":
            from ctypes import Structure, c_uint32, c_uint64, sizeof, byref, windll
            class Status(Structure):
                _fields_ = [("size",c_uint32),("load",c_uint32)] + [
                    (name,c_uint64) for name in ("total","free","page","pageFree","virtual","virtFree","extended")]
            state = Status()
            state.size = sizeof(state)
            return state.free if windll.kernel32.GlobalMemoryStatusEx(byref(state)) else None
        pages = os.sysconf("SC_AVPHYS_PAGES")
        size = os.sysconf("SC_PAGE_SIZE")
        if pages < 0 or size <= 0:
            return None
        free = pages * size
        # A container can be capped far below host memory.
        try:
            group = Path("/sys/fs/cgroup")
            limit = (group/"memory.max").read_text(encoding="ascii").strip()
            if limit.isdecimal():
                current = int((group/"memory.current").read_text(encoding="ascii"))
                free = min(free,max(0,int(limit)-current))
        except (OSError, ValueError):
            pass
        return free
    except (OSError, ValueError, AttributeError):
        return None


def constrain(width, height, workers, budget, available, *, temporal=False, observed_growth=0):
    """Conservative admission estimate. The single-process path uses no shared frame pool."""
    stride = width * height * 4
    if available is not None:
        # Leave space for the host, encoder, media decoders, filesystem cache
        # and other jobs. Temporal accumulation adds a full-frame float surface.
        budget = min(budget, available // 8)
        per_worker = 128*MIB + max(stride * (12 if temporal else 6), observed_growth)
        capacity = max(0, available*2//3 - budget - 256*MIB)
        workers = min(workers, max(1, capacity // per_worker))
    if os.name == "posix" and os.path.isdir("/dev/shm"):
        try:
            stats = os.statvfs("/dev/shm")
            budget = min(budget, stats.f_bavail * stats.f_frsize // 2)
        except OSError:
            workers = 1
    workers = max(1,min(workers,budget // stride - 1))
    return workers, budget if workers > 1 else 0
