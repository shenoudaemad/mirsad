"""procfs.py - read Linux process state out of /proc, standard library only.

Everything mirsad shows comes from here. Nothing is guessed: if a field cannot
be read (a process died, permissions), it comes back as None and the UI shows
"-" rather than a made-up number.

Three things /proc makes easy and one it makes awkward:

    easy      /proc/PID/stat      pid, ppid, state, utime, stime, rss, threads
    easy      /proc/PID/cmdline   the full command line, NUL separated
    easy      /proc/PID/fd        one symlink per open file, target is the path
    awkward   sockets             /proc/PID/fd only gives "socket:[inode]";
                                  the inode -> address mapping lives in
                                  /proc/net/{tcp,tcp6,udp,udp6}
"""

import os
import pwd
import socket
import struct

CLOCK_TICKS = os.sysconf("SC_CLK_TCK") or 100
PAGE_SIZE = os.sysconf("SC_PAGE_SIZE") or 4096

TCP_STATES = {
    "01": "ESTABLISHED", "02": "SYN_SENT", "03": "SYN_RECV", "04": "FIN_WAIT1",
    "05": "FIN_WAIT2", "06": "TIME_WAIT", "07": "CLOSE", "08": "CLOSE_WAIT",
    "09": "LAST_ACK", "0A": "LISTEN", "0B": "CLOSING", "0C": "NEW_SYN_RECV",
}


def list_pids():
    """Every numeric entry in /proc, i.e. every process the kernel shows us."""
    try:
        names = os.listdir("/proc")
    except OSError:
        return []
    return sorted(int(n) for n in names if n.isdigit())


def _read(path, mode="r"):
    try:
        with open(path, mode, **({} if "b" in mode else {"errors": "replace"})) as fh:
            return fh.read()
    except (OSError, UnicodeDecodeError):
        return None


def boot_time():
    text = _read("/proc/stat") or ""
    for line in text.splitlines():
        if line.startswith("btime "):
            try:
                return int(line.split()[1])
            except (IndexError, ValueError):
                return 0
    return 0


def cpu_totals():
    """Aggregate jiffies across all CPUs: (busy, total)."""
    text = _read("/proc/stat") or ""
    busy = total = 0
    for line in text.splitlines():
        if not line.startswith("cpu") or line.startswith("cpu "):
            continue
        parts = line.split()
        if len(parts) < 8:
            continue
        values = [int(v) for v in parts[1:9]]
        idle = values[3] + values[4]
        busy += sum(values) - idle
        total += sum(values)
    return busy, total


def cpu_count():
    text = _read("/proc/stat") or ""
    return sum(1 for line in text.splitlines()
               if line.startswith("cpu") and not line.startswith("cpu "))


class Process:
    """One row of the table: what /proc says about a single process right now."""

    __slots__ = ("pid", "ppid", "name", "state", "uid", "user", "rss_kb", "threads",
                 "cmdline", "ticks", "start_time", "cpu_percent", "children")

    def __init__(self, pid):
        self.pid = pid
        self.ppid = 0
        self.name = "?"
        self.state = "?"
        self.uid = None
        self.user = "-"
        self.rss_kb = 0
        self.threads = 0
        self.cmdline = ""
        self.ticks = 0            # utime + stime, in clock ticks
        self.start_time = 0       # seconds since boot
        self.cpu_percent = 0.0
        self.children = []

    @property
    def short_command(self):
        return self.cmdline or "[%s]" % self.name

    def __repr__(self):
        return "Process(pid=%d, ppid=%d, name=%r)" % (self.pid, self.ppid, self.name)


def read_process(pid):
    """Read one process. Returns None when it is already gone."""
    base = "/proc/%d" % pid
    stat = _read(base + "/stat")
    if stat is None:
        return None
    # the command name is in parentheses and may itself contain spaces or ')'
    close = stat.rfind(")")
    open_ = stat.find("(")
    if close < 0 or open_ < 0:
        return None
    proc = Process(pid)
    proc.name = stat[open_ + 1:close]
    fields = stat[close + 2:].split()
    if len(fields) < 22:
        return None
    proc.state = fields[0]
    proc.ppid = int(fields[1])
    proc.ticks = int(fields[11]) + int(fields[12])       # utime + stime
    proc.threads = int(fields[17])
    proc.start_time = int(fields[19]) / float(CLOCK_TICKS)
    proc.rss_kb = int(fields[21]) * PAGE_SIZE // 1024

    status = _read(base + "/status") or ""
    for line in status.splitlines():
        if line.startswith("Uid:"):
            try:
                proc.uid = int(line.split()[1])
                proc.user = pwd.getpwuid(proc.uid).pw_name
            except (KeyError, IndexError, ValueError):
                proc.user = str(proc.uid)
        elif line.startswith("VmRSS:"):
            # the same number ps reports; stat's rss field leaves pages out
            try:
                proc.rss_kb = int(line.split()[1])
            except (IndexError, ValueError):
                pass

    raw = _read(base + "/cmdline", "rb") or b""
    if raw:
        parts = [p.decode("utf-8", "replace") for p in raw.split(b"\x00") if p]
        proc.cmdline = " ".join(parts)
    return proc


def snapshot():
    """Every process we can read, keyed by pid, with the tree links built."""
    procs = {}
    for pid in list_pids():
        proc = read_process(pid)
        if proc is not None:
            procs[pid] = proc
    for proc in procs.values():
        parent = procs.get(proc.ppid)
        if parent is not None:
            parent.children.append(proc)
    return procs


def build_tree(procs):
    """Roots are processes whose parent we cannot see (pid 1, or another user's)."""
    roots = [p for p in procs.values() if p.ppid not in procs]
    for root in roots:
        root.children.sort(key=lambda p: p.pid)
    roots.sort(key=lambda p: p.pid)
    return roots


def walk(procs):
    """Depth-first (pid, depth) over the whole tree."""
    for root in build_tree(procs):
        yield from _walk_one(root, 0)


def _walk_one(proc, depth):
    yield proc, depth
    for child in sorted(proc.children, key=lambda p: p.pid):
        yield from _walk_one(child, depth + 1)


def parse_net_table(path):
    """inode -> (proto, local, remote, state) from one /proc/net table."""
    text = _read(path) or ""
    rows = {}
    lines = text.splitlines()
    if not lines:
        return rows
    for line in lines[1:]:
        parts = line.split()
        if len(parts) < 10:
            continue
        local, remote, state, inode = parts[1], parts[2], parts[3], parts[9]
        try:
            rows[int(inode)] = (local, remote, state)
        except ValueError:
            continue
    return rows


def _decode_addr(text, ipv6=False):
    """'0100007F:1F90' -> ('127.0.0.1', 8080)."""
    try:
        addr, port = text.split(":")
        port = int(port, 16)
        if ipv6:
            packed = bytes.fromhex(addr)
            groups = struct.unpack(">4I", packed)
            # /proc writes IPv6 as four little-endian dwords
            raw = b"".join(struct.pack("<I", g) for g in groups)
            ip = socket.inet_ntop(socket.AF_INET6, raw)
        else:
            packed = struct.pack("<I", int(addr, 16))
            ip = socket.inet_ntop(socket.AF_INET, packed)
        return ip, port
    except (ValueError, OSError, struct.error):
        return text, 0


def sockets():
    """inode -> dict describing the socket, from all four /proc/net tables."""
    table = {}
    for name, proto, ipv6 in (("tcp", "tcp", False), ("tcp6", "tcp6", True),
                              ("udp", "udp", False), ("udp6", "udp6", True)):
        for inode, (local, remote, state) in parse_net_table("/proc/net/" + name).items():
            lip, lport = _decode_addr(local, ipv6)
            rip, rport = _decode_addr(remote, ipv6)
            table[inode] = {
                "proto": proto,
                "local": "%s:%d" % (lip, lport),
                "remote": "%s:%d" % (rip, rport) if rport else "*",
                "state": TCP_STATES.get(state, state) if proto.startswith("tcp") else "-",
            }
    return table


def open_files(pid, socket_table=None):
    """Every entry in /proc/PID/fd: (fd, target, socket-info-or-None)."""
    socket_table = socket_table if socket_table is not None else {}
    base = "/proc/%d/fd" % pid
    try:
        names = os.listdir(base)
    except OSError:
        return []
    out = []
    for name in sorted(names, key=lambda n: int(n) if n.isdigit() else 0):
        try:
            target = os.readlink(os.path.join(base, name))
        except OSError:
            continue
        info = None
        if target.startswith("socket:["):
            try:
                inode = int(target[8:-1])
            except ValueError:
                inode = None
            if inode is not None:
                info = socket_table.get(inode)
        out.append((name, target, info))
    return out


def cpu_percentages(previous, procs, interval, ncpu):
    """CPU% per process over the sampling interval, like top's Irix mode.

    A process used `delta_ticks` ticks of one CPU's time; the wall clock moved
    `interval` seconds, so it used delta/(interval*ticks_per_second) of one CPU.
    Multiply by 100 for a percentage, and do NOT divide by ncpu: a process that
    saturates two cores reads 200%, which is what people expect from top.
    """
    for proc in procs.values():
        old = previous.get(proc.pid)
        if old is None or interval <= 0:
            proc.cpu_percent = 0.0
            continue
        delta = proc.ticks - old
        if delta < 0:
            delta = 0
        proc.cpu_percent = 100.0 * delta / (interval * CLOCK_TICKS)
    return procs
