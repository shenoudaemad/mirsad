# Changelog

## v1.0.0 - 2026-12-23

First release.

- Live terminal view of every process on a Linux box, built from `/proc` only:
  parent/child tree, CPU% over the sampling interval, resident memory, user,
  thread count and the full command line.
- Details view per process: every open file descriptor, with sockets resolved
  from `/proc/net/{tcp,tcp6,udp,udp6}` so a connection shows as proto, local
  address, peer and TCP state.
- Filter by text or user, switch the tree off, kill a process after a
  confirmation, export the whole state as JSON.
- `--once` prints one snapshot without the UI; `--json FILE` writes a snapshot;
  `--select PID --details` opens straight onto one process.
- `verify.py` compares the numbers against `ps`, `ss` and `lsof` in the same
  moment and prints both sides; the differences are listed in the README.
- `capture.py` (needs pyte and Pillow, not needed by mirsad itself) renders the
  real terminal output into a PNG, which is how the screenshots are made.
- Linux only in v1.0.0.
