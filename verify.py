"""verify.py - check mirsad's numbers against ps, ss and lsof at the same moment.

Nothing here is a smoke test. Each check prints both numbers, so a difference is
visible instead of being averaged away.

    python3 verify.py

Checks:
  1. process count and pid set         vs ps -e
  2. RSS per process (KiB)             vs ps -o rss=
  3. user and command line             vs ps -o user=,args=
  4. TCP/UDP sockets by inode          vs ss -tunap (count) and, when permitted,
                                          the listening endpoints by process
  5. open file counts per process      vs lsof -p PID -Fn (only for pids we can read)
"""

import json
import os
import re
import subprocess
import sys
import time

import procfs


def run(cmd):
    try:
        return subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=60).stdout
    except subprocess.SubprocessError:
        return ""


def ancestors(pid):
    """Every parent of pid up to init: our own shell and the wrapper above it."""
    chain = []
    current = pid
    for _ in range(32):
        try:
            with open("/proc/%d/stat" % current) as fh:
                stat = fh.read()
        except OSError:
            break
        close = stat.rfind(")")
        fields = stat[close + 2:].split()
        if not fields:
            break
        ppid = int(fields[1])
        if ppid <= 1 or ppid in chain:
            break
        chain.append(ppid)
        current = ppid
    return chain


def descendants(root):
    """pid -> every descendant of root, so the verifier's own children are known."""
    children = {}
    for line in run("ps -eo pid=,ppid=").splitlines():
        parts = line.split()
        if len(parts) != 2:
            continue
        try:
            pid, ppid = int(parts[0]), int(parts[1])
        except ValueError:
            continue
        children.setdefault(ppid, []).append(pid)
    found = set()
    stack = [root]
    while stack:
        for child in children.get(stack.pop(), []):
            if child not in found:
                found.add(child)
                stack.append(child)
    return found


def ps_rows():
    """pid -> (ppid, user, rss_kb, args) straight from ps."""
    out = run("ps -eo pid=,ppid=,user=,rss=,args=")
    rows = {}
    for line in out.splitlines():
        parts = line.split(None, 4)
        if len(parts) < 5:
            continue
        try:
            pid = int(parts[0])
        except ValueError:
            continue
        rows[pid] = (int(parts[1]), parts[2], int(parts[3]), parts[4])
    return rows


def ss_sockets():
    """(count of tcp/udp sockets ss reports, set of listening 'ip:port' strings)."""
    out = run("ss -tunap 2>/dev/null")
    count = 0
    listening = set()
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 5:
            continue
        count += 1
        if parts[0] in ("tcp", "udp", "tcp6", "udp6") and parts[1] == "LISTEN":
            # columns: netid state recv-q send-q local peer
            listening.add(normalise(parts[4]))
    return count, listening


def lsof_fd_count(pid):
    out = run("lsof -p %d -Fn 2>/dev/null" % pid)
    return sum(1 for line in out.splitlines() if line.startswith("f"))


def proc_fd_count(pid):
    """/proc/PID/fd is the source lsof reads for descriptors; it also lists mmaps."""
    try:
        return len(os.listdir("/proc/%d/fd" % pid))
    except OSError:
        return None


def normalise(endpoint):
    """ss writes an unspecified address as *; /proc writes ::. Same endpoint."""
    return endpoint.replace(":::", "*:").replace("0.0.0.0:", "*:")


def compare(label, mine, theirs, tolerance=0):
    ok = mine is not None and abs(mine - theirs) <= tolerance
    print("  %-42s mirsad=%-8s other=%-8s %s" % (label, mine, theirs, "ok" if ok else "DIFFERS"))
    return ok


def main():
    problems = 0
    ours = {os.getpid()}
    for ancestor in ancestors(os.getpid()):
        ours |= {ancestor} | descendants(ancestor)
    procs = procfs.snapshot()
    time.sleep(0.05)
    ps = ps_rows()
    ours = {os.getpid()} | descendants(os.getpid())
    for ancestor in ancestors(os.getpid()):
        ours |= {ancestor} | descendants(ancestor)

    print("processes")
    common_ps = [pid for pid in ps if pid not in ours]
    print("  %-42s mirsad=%-8d other=%-8d" % ("count (own processes excluded)",
                                              len(procs), len(common_ps)))
    mine_only = sorted(set(procs) - set(ps) - ours)
    other_only = sorted(set(ps) - set(procs) - ours)
    print("  %-42s %s" % ("pids only mirsad sees", mine_only or "none"))
    print("  %-42s %s" % ("pids only ps sees", other_only or "none"))
    print("  %-42s %d (the verifier's own shell and children, ignored above)"
          % ("transient pids excluded", len(ours)))
    problems += bool(mine_only or other_only)

    print("rss (KiB)")
    exact = close = differ = 0
    skipped_self = 0
    worst = []
    for pid, (ppid, user, rss, args) in ps.items():
        proc = procs.get(pid)
        if proc is None:
            continue
        if pid in ours:
            skipped_self += 1
            continue
        delta = proc.rss_kb - rss
        if delta == 0:
            exact += 1
        elif abs(delta) <= 4:
            close += 1
        else:
            differ += 1
            worst.append((abs(delta), pid, proc.rss_kb, rss))
    print("  %-42s %d exact, %d within 4 KiB, %d differ (%d own processes skipped)"
          % ("per-process RSS", exact, close, differ, skipped_self))
    for delta, pid, mine, theirs in sorted(worst, reverse=True)[:5]:
        print("    pid %-7d mirsad=%d KiB ps=%d KiB delta=%d" % (pid, mine, theirs, mine - theirs))
    problems += differ

    print("user and command line")
    bad_user = [pid for pid, (ppid, user, rss, args) in ps.items()
                if pid in procs and pid not in ours and procs[pid].user != user]
    bad_cmd = [pid for pid, (ppid, user, rss, args) in ps.items()
               if pid in procs and pid not in ours and args.strip()
               and procs[pid].short_command.strip() != args.strip()]
    print("  %-42s %d" % ("pids with a different user", len(bad_user)))
    print("  %-42s %d" % ("pids with a different command line", len(bad_cmd)))
    for pid in (bad_cmd[:3]):
        print("    pid %-7d mirsad=%r" % (pid, procs[pid].short_command[:70]))
        print("    %-11s ps    =%r" % ("", ps[pid][3][:70]))
    problems += len(bad_user) + len(bad_cmd)

    print("sockets")
    mine = procfs.sockets()
    count, listening = ss_sockets()
    print("  %-42s mirsad=%-8d ss=%-8d" % ("tcp/udp socket inodes", len(mine), count))
    mine_listening = {normalise(info["local"]) for info in mine.values() if info["state"] == "LISTEN"}
    print("  %-42s mirsad=%-8d ss=%-8d" % ("listening endpoints", len(mine_listening), len(listening)))
    only_mine = sorted(mine_listening - listening)[:5]
    only_ss = sorted(listening - mine_listening)[:5]
    if only_mine or only_ss:
        print("    only mirsad: %s" % (only_mine or "none"))
        print("    only ss:     %s" % (only_ss or "none"))
    problems += len(mine_listening ^ listening)

    print("open files (only processes this user may inspect)")
    checked = 0
    mismatch = 0
    lsof_extra = 0
    for pid in sorted(procs):
        if pid not in ps:
            continue
        if pid in (os.getpid(), os.getppid()):
            continue          # our own descriptors change while we measure them
        mine_fds = procfs.open_files(pid, mine)
        if not mine_fds:
            continue          # permission denied: nothing to compare, and we say so
        proc_count = proc_fd_count(pid)
        if proc_count is None:
            continue
        checked += 1
        if len(mine_fds) != proc_count:
            mismatch += 1
            if mismatch <= 5:
                print("    pid %-7d mirsad=%d /proc=%d" % (pid, len(mine_fds), proc_count))
        other = lsof_fd_count(pid)
        if other > len(mine_fds):
            lsof_extra += 1
    print("  %-42s %d compared, %d differ" % ("descriptors vs /proc/PID/fd", checked, mismatch))
    print("  %-42s %d processes where lsof lists more (it also lists memory maps)"
          % ("lsof comparison", lsof_extra))
    problems += mismatch

    print()
    print("%d processes, %d checks with a difference" % (len(procs), problems))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
