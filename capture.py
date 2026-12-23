"""capture.py - take a picture of the real TUI.

mirsad is a curses program, so the only honest screenshot is what a terminal
actually received. This runs mirsad inside a pseudo terminal at a fixed size,
feeds it the keys a person would press, keeps the bytes the program wrote, and
renders those bytes with a terminal emulator (pyte) into a PNG.

    python3 capture.py out.png [--keys "/nginx"] [--rows 40] [--cols 120] [--wait 3]

pyte and Pillow are needed for the capture only; mirsad itself ships without
them.
"""

import argparse
import os
import pty
import select
import struct
import sys
import time

import pyte
from PIL import Image, ImageDraw, ImageFont

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"
BG = (18, 20, 26)
FG = (215, 219, 228)
BAR = (58, 96, 158)
FONT_SIZE = 14


def run_tui(rows, cols, keys, wait, extra=None):
    """Start mirsad in a pty, press keys, return the bytes the terminal saw."""
    screen = pyte.Screen(cols, rows)
    stream = pyte.ByteStream(screen)
    pid, fd = pty.fork()
    if pid == 0:
        os.environ["TERM"] = "xterm-256color"
        os.environ["LINES"] = str(rows)
        os.environ["COLUMNS"] = str(cols)
        args = [sys.executable, "mirsad.py", "--interval", "1"] + (extra or [])
        os.execv(sys.executable, args)
    # tell the pty how big it is, or curses draws an 80x24 box
    import fcntl
    import termios
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
    collected = bytearray()
    deadline = time.time() + wait
    sent = False
    while time.time() < deadline:
        ready, _, _ = select.select([fd], [], [], 0.2)
        if ready:
            try:
                chunk = os.read(fd, 65536)
            except OSError:
                break
            if not chunk:
                break
            collected.extend(chunk)
            stream.feed(chunk)
        if not sent and keys and time.time() > deadline - wait / 2:
            for char in keys:
                os.write(fd, char.encode())
                time.sleep(0.15)
            sent = True
    os.write(fd, b"q")
    time.sleep(0.4)
    try:
        os.kill(pid, 9)
    except OSError:
        pass
    os.close(fd)
    return screen, bytes(collected)


def render(screen, path):
    font = ImageFont.truetype(FONT, FONT_SIZE)
    bold = ImageFont.truetype(BOLD, FONT_SIZE)
    char_w = font.getbbox("M")[2]
    char_h = FONT_SIZE + 6
    width = screen.columns * char_w + 16
    height = screen.lines * char_h + 16
    image = Image.new("RGB", (width, height), BG)
    draw = ImageDraw.Draw(image)
    for y in range(screen.lines):
        line = screen.buffer[y]
        text = "".join(line[x].data for x in range(screen.columns))
        reversed_row = all(line[x].reverse for x in range(min(6, screen.columns)))
        if reversed_row:
            draw.rectangle([0, 8 + y * char_h, width, 8 + (y + 1) * char_h], fill=BAR)
        draw.text((8, 8 + y * char_h), text.rstrip(), font=bold if reversed_row else font, fill=FG)
    image.save(path)
    return path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--keys", default="")
    ap.add_argument("--rows", type=int, default=40)
    ap.add_argument("--cols", type=int, default=120)
    ap.add_argument("--wait", type=float, default=3.0)
    ap.add_argument("--extra", default="", help="extra mirsad arguments, space separated")
    args = ap.parse_args()
    screen, raw = run_tui(args.rows, args.cols, args.keys, args.wait, args.extra.split())
    render(screen, args.out)
    print("wrote %s (%d bytes from the terminal, %dx%d)" % (args.out, len(raw), args.cols, args.rows))
    print("first line:", "".join(screen.buffer[0][x].data for x in range(args.cols)).rstrip())


if __name__ == "__main__":
    main()
