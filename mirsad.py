#!/usr/bin/env python3
"""mirsad - a live process and socket viewer for Linux, in the terminal.

    mirsad                       live view, 2 second refresh
    mirsad --interval 1          faster refresh
    mirsad --filter nginx        start filtered
    mirsad --once                print one snapshot and exit (no TUI)
    mirsad --json state.json     write a snapshot to a file and exit

Keys in the live view:
    up/down, j/k    move           enter   details for the selected process
    /               filter text    u       filter by user
    t               tree on/off    r       reset filters
    k               kill (asks)   e       export snapshot to mirsad-snapshot.json
    q               quit

Reads /proc only. Standard library only. Nothing is written except an export
you ask for.
"""

import argparse
import curses
import json
import os
import signal
import sys
import time
from datetime import datetime

import procfs


def human_kb(kb):
    if kb >= 1024 * 1024:
        return "%.1fG" % (kb / 1024.0 / 1024.0)
    if kb >= 1024:
        return "%.1fM" % (kb / 1024.0)
    return "%dK" % kb


def matches(proc, text, user):
    if user and proc.user != user:
        return False
    if not text:
        return True
    text = text.lower()
    return (text in proc.name.lower() or text in proc.cmdline.lower()
            or text in str(proc.pid) or text in proc.user.lower())


def rows_for(procs, text="", user="", tree=True):
    """The visible rows, as (process, depth) pairs."""
    if tree:
        pairs = list(procfs.walk(procs))
    else:
        pairs = [(p, 0) for p in sorted(procs.values(), key=lambda p: p.pid)]
    return [(p, d) for p, d in pairs if matches(p, text, user)]


def totals(procs):
    rss = sum(p.rss_kb for p in procs.values())
    return len(procs), rss


def snapshot_dict(procs, sockets=None):
    """A JSON-ready picture of the whole system at one moment."""
    sockets = sockets if sockets is not None else procfs.sockets()
    out = []
    for proc, depth in procfs.walk(procs):
        files = procfs.open_files(proc.pid, sockets)
        out.append({
            "pid": proc.pid, "ppid": proc.ppid, "depth": depth, "name": proc.name,
            "user": proc.user, "state": proc.state, "cpu_percent": round(proc.cpu_percent, 2),
            "rss_kb": proc.rss_kb, "threads": proc.threads, "cmdline": proc.cmdline,
            "open_files": [{"fd": fd, "target": target, "socket": info}
                           for fd, target, info in files],
        })
    return {"taken_at": datetime.now().isoformat(timespec="seconds"),
            "process_count": len(procs), "processes": out}


class View:
    """Holds the sampling state between frames."""

    def __init__(self, interval, text="", user="", tree=True):
        self.interval = interval
        self.text = text
        self.user = user
        self.tree = tree
        self.procs = {}
        self.previous_ticks = {}
        self.last_sample = time.time()
        self.cursor = 0
        self.offset = 0
        self.message = ""
        self.message_until = 0
        self.swallow_enter_until = 0.0
        self.rows = []

    def sample(self):
        now = time.time()
        interval = max(0.05, now - self.last_sample)
        procs = procfs.snapshot()
        procfs.cpu_percentages(self.previous_ticks, procs, interval, procfs.cpu_count())
        self.previous_ticks = {p.pid: p.ticks for p in procs.values()}
        self.last_sample = now
        self.procs = procs
        self.rows = rows_for(procs, self.text, self.user, self.tree)
        if self.cursor >= len(self.rows):
            self.cursor = max(0, len(self.rows) - 1)

    def selected(self):
        if 0 <= self.cursor < len(self.rows):
            return self.rows[self.cursor][0]
        return None

    def select(self, pid):
        for index, (proc, _depth) in enumerate(self.rows):
            if proc.pid == pid:
                self.cursor = index
                return True
        return False

    def after_prompt(self):
        """A prompt's terminating newline must not also count as a key press."""
        self.swallow_enter_until = time.time() + 0.35

    def say(self, text, seconds=3):
        self.message = text
        self.message_until = time.time() + seconds


def draw(stdscr, view):
    stdscr.erase()
    height, width = stdscr.getmaxyx()
    count, rss = totals(view.procs)
    stamp = datetime.now().strftime("%H:%M:%S")
    filter_text = " ".join(x for x in (
        ("filter=%s" % view.text) if view.text else "",
        ("user=%s" % view.user) if view.user else "",
    ) if x) or "no filter"
    title = "mirsad  %s  %d processes  %s resident  %s  tree=%s" % (
        stamp, count, human_kb(rss), filter_text, "on" if view.tree else "off")
    stdscr.addnstr(0, 0, title.ljust(width - 1), width - 1, curses.A_REVERSE)

    header = "  PID   PPID USER       CPU%     RSS  THR  COMMAND"
    stdscr.addnstr(1, 0, header.ljust(width - 1), width - 1, curses.A_BOLD)
    body = height - 3
    if view.cursor < view.offset:
        view.offset = view.cursor
    if view.cursor >= view.offset + body:
        view.offset = view.cursor - body + 1
    for index in range(body):
        row = view.offset + index
        if row >= len(view.rows):
            break
        proc, depth = view.rows[row]
        indent = "  " * depth if view.tree else ""
        command = indent + (proc.short_command if depth or not view.tree else proc.short_command)
        line = "%5d  %5d %-9.9s %5.1f %7s %4d  %s" % (
            proc.pid, proc.ppid, proc.user, proc.cpu_percent, human_kb(proc.rss_kb),
            proc.threads, command)
        attr = curses.A_REVERSE if row == view.cursor else curses.A_NORMAL
        stdscr.addnstr(2 + index, 0, line.ljust(width - 1), width - 1, attr)

    if view.message and time.time() < view.message_until:
        footer = view.message
    else:
        footer = "enter details  / filter  u user  t tree  r reset  k kill  e export  q quit"
    stdscr.addnstr(height - 1, 0, footer.ljust(width - 1), width - 1, curses.A_REVERSE)
    stdscr.refresh()


def details(stdscr, view, proc):
    """Files and sockets of one process, paged with up/down."""
    sockets = procfs.sockets()
    files = procfs.open_files(proc.pid, sockets)
    stdscr.erase()
    height, width = stdscr.getmaxyx()
    head = "pid %d  %s  user %s  %d open files" % (proc.pid, proc.name, proc.user, len(files))
    stdscr.addnstr(0, 0, head.ljust(width - 1), width - 1, curses.A_REVERSE)
    stdscr.addnstr(1, 0, proc.short_command[:width - 1], width - 1, curses.A_BOLD)
    offset = 0
    while True:
        stdscr.erase()
        stdscr.addnstr(0, 0, head.ljust(width - 1), width - 1, curses.A_REVERSE)
        stdscr.addnstr(1, 0, proc.short_command[:width - 1], width - 1, curses.A_BOLD)
        stdscr.addnstr(2, 0, "  FD  TYPE        TARGET / SOCKET".ljust(width - 1), width - 1)
        body = height - 4
        for index in range(body):
            position = offset + index
            if position >= len(files):
                break
            fd, target, info = files[position]
            if info:
                kind = "socket"
                shown = "%s %s -> %s %s" % (info["proto"], info["local"], info["remote"], info["state"])
            elif target.startswith("pipe:"):
                kind, shown = "pipe", target
            elif target.startswith("/"):
                kind, shown = "file", target
            else:
                kind, shown = "other", target
            stdscr.addnstr(3 + index, 0, ("%4s  %-10s  %s" % (fd, kind, shown))[:width - 1],
                           width - 1)
        stdscr.addnstr(height - 1, 0, ("up/down scroll  %d-%d of %d  q back"
                                      % (offset, min(offset + body, len(files)), len(files))
                                      ).ljust(width - 1), width - 1, curses.A_REVERSE)
        stdscr.refresh()
        key = stdscr.getch()
        if key in (ord("q"), 27):
            return
        if key in (curses.KEY_DOWN, ord("j")):
            offset = min(max(0, len(files) - body), offset + 1)
        elif key in (curses.KEY_UP, ord("k")):
            offset = max(0, offset - 1)
        elif key == curses.KEY_NPAGE:
            offset = min(max(0, len(files) - body), offset + body)
        elif key == curses.KEY_PPAGE:
            offset = max(0, offset - body)


def prompt(stdscr, label):
    height, width = stdscr.getmaxyx()
    stdscr.addnstr(height - 1, 0, (" " * (width - 1)), width - 1, curses.A_REVERSE)
    stdscr.addnstr(height - 1, 0, label, width - 1, curses.A_REVERSE)
    curses.echo()
    curses.curs_set(1)
    try:
        raw = stdscr.getstr(height - 1, len(label), 60)
    finally:
        curses.noecho()
        curses.curs_set(0)
        curses.flushinp()          # the newline that ended the prompt is not a key press
    return raw.decode("utf-8", "replace").strip()


def confirm(stdscr, question):
    answer = prompt(stdscr, question + " [y/N] ")
    return answer.lower().startswith("y")


def kill_process(stdscr, view):
    proc = view.selected()
    if proc is None:
        return
    if not confirm(stdscr, "send SIGTERM to %d (%s)?" % (proc.pid, proc.name)):
        view.say("kill cancelled")
        return
    try:
        os.kill(proc.pid, signal.SIGTERM)
        view.say("SIGTERM sent to %d" % proc.pid)
    except OSError as exc:
        view.say("kill failed: %s" % exc)


def export(view, path="mirsad-snapshot.json"):
    data = snapshot_dict(view.procs)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1)
    view.say("wrote %s (%d processes)" % (path, data["process_count"]))


def run_tui(stdscr, view):
    curses.curs_set(0)
    stdscr.nodelay(True)
    stdscr.keypad(True)
    last = 0.0
    while True:
        now = time.time()
        if now - last >= view.interval:
            view.sample()
            last = now
        draw(stdscr, view)
        key = stdscr.getch()
        if key == -1:
            time.sleep(0.05)
            continue
        if key in (ord("q"), 27):
            return
        if key in (curses.KEY_DOWN, ord("j")):
            view.cursor = min(len(view.rows) - 1, view.cursor + 1)
        elif key in (curses.KEY_UP, ord("k")):
            view.cursor = max(0, view.cursor - 1)
        elif key == curses.KEY_NPAGE:
            view.cursor = min(len(view.rows) - 1, view.cursor + 10)
        elif key == curses.KEY_PPAGE:
            view.cursor = max(0, view.cursor - 10)
        elif key in (10, 13, curses.KEY_ENTER) and time.time() >= view.swallow_enter_until:
            proc = view.selected()
            if proc is not None:
                details(stdscr, view, proc)
                stdscr.nodelay(True)
                stdscr.keypad(True)
        elif key == ord("/"):
            view.text = prompt(stdscr, "filter: ")
            view.after_prompt()
            view.cursor = 0
        elif key == ord("u"):
            view.user = prompt(stdscr, "user: ")
            view.after_prompt()
            view.cursor = 0
        elif key == ord("t"):
            view.tree = not view.tree
        elif key == ord("r"):
            view.text = view.user = ""
            view.tree = True
        elif key == ord("k"):
            kill_process(stdscr, view)
        elif key == ord("e"):
            export(view)
            stdscr.nodelay(True)
            stdscr.keypad(True)


def print_once(procs, text="", user="", tree=True):
    rows = rows_for(procs, text, user, tree)
    count, rss = totals(procs)
    print("%d processes, %s resident" % (count, human_kb(rss)))
    print("%6s %6s %-10s %6s %8s %5s  %s" % ("PID", "PPID", "USER", "CPU%", "RSS", "THR", "COMMAND"))
    for proc, depth in rows:
        print("%6d %6d %-10.10s %6.1f %8s %5d  %s%s" % (
            proc.pid, proc.ppid, proc.user, proc.cpu_percent, human_kb(proc.rss_kb),
            proc.threads, "  " * depth, proc.short_command))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="mirsad", description="live process and socket viewer for Linux")
    ap.add_argument("--interval", type=float, default=2.0, help="refresh seconds (default 2)")
    ap.add_argument("--filter", default="", help="only processes matching this text")
    ap.add_argument("--user", default="", help="only this user")
    ap.add_argument("--flat", action="store_true", help="no tree, sort by pid")
    ap.add_argument("--once", action="store_true", help="print one snapshot and exit")
    ap.add_argument("--json", metavar="FILE", help="write a snapshot to FILE and exit")
    ap.add_argument("--select", type=int, metavar="PID", help="start with this process selected")
    ap.add_argument("--details", action="store_true", help="open the details view for it at once")
    args = ap.parse_args(argv)

    tree = not args.flat
    if args.once or args.json:
        view = View(args.interval, args.filter, args.user, tree)
        view.sample()
        time.sleep(min(0.3, args.interval))
        view.sample()
        if args.json:
            data = snapshot_dict(view.procs)
            with open(args.json, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=1)
            print("wrote %s (%d processes)" % (args.json, data["process_count"]))
        else:
            print_once(view.procs, args.filter, args.user, tree)
        return 0

    if not sys.stdout.isatty():
        print("mirsad needs a terminal for the live view; use --once or --json here", file=sys.stderr)
        return 2
    view = View(args.interval, args.filter, args.user, tree)
    view.sample()
    if args.select:
        view.select(args.select)
    if args.details and args.select:
        def opener(stdscr):
            curses.curs_set(0)
            proc = view.selected()
            if proc is not None:
                details(stdscr, view, proc)
            run_tui(stdscr, view)
        curses.wrapper(opener)
        return 0
    curses.wrapper(run_tui, view)
    return 0


if __name__ == "__main__":
    sys.exit(main())
