"""Small inline terminal picker, adapted from agent-orca's role picker."""
from __future__ import annotations

import codecs
import os
import select
import signal
import sys
import unicodedata
from contextlib import contextmanager

from .platform import WINDOWS
from .ui import tr


def available():
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        return False
    if WINDOWS:
        return True  # Use the line-based menu without POSIX terminal controls.
    if os.name != "posix" or os.getenv("TERM", "") in ("", "dumb"):
        return False
    try:
        size = os.get_terminal_size(sys.stdout.fileno())
        "┌●◆".encode(sys.stdout.encoding or "ascii")
        return size.columns >= 32 and size.lines >= 6
    except (OSError, UnicodeError, ValueError):
        return False


def style(code, text):
    if WINDOWS or os.getenv("NO_COLOR"):
        return text
    return f"\033[{code}m{text}\033[0m"


def clip(text, width):
    text = "".join(c if c.isprintable() else " " for c in text)
    used = 0
    for i, c in enumerate(text):
        used += 0 if unicodedata.combining(c) else 2 if unicodedata.east_asian_width(c) in "WF" else 1
        if used > width - 1:
            return text[:i] + "…"
    return text


def summary(title, value):
    print(style("32", "◇"), title, "·", style("36", clip(value, len(value) * 2 + 1)), flush=True)


@contextmanager
def _keyboard(fd):
    import termios
    import tty
    saved = termios.tcgetattr(fd)
    original = signal.getsignal(signal.SIGTERM)

    def terminate(signum, frame):
        raise SystemExit(128 + signum)

    try:
        if original == signal.SIG_DFL:
            signal.signal(signal.SIGTERM, terminate)
        # Discard queued returns from the preceding prompt before exposing a default.
        tty.setcbreak(fd, termios.TCSAFLUSH)
        print("\033[?25l\033[?2004h", end="", flush=True)
        yield
    finally:
        try:
            termios.tcsetattr(fd, termios.TCSANOW, saved)
            print("\033[?2004l\033[?25h", end="", flush=True)
        finally:
            if original == signal.SIG_DFL:
                signal.signal(signal.SIGTERM, original)


def _keys(fd):
    decoder = codecs.getincrementaldecoder("utf-8")("ignore")
    while True:
        raw = os.read(fd, 1)
        if not raw or raw == b"\x04":
            raise EOFError
        if raw != b"\x1b":
            char = decoder.decode(raw)
            if char:
                yield char
            continue
        decoder.reset()
        seq = b""
        while len(seq) < 16 and select.select([fd], [], [], 0.08)[0]:
            part = os.read(fd, 1)
            if not part:
                raise EOFError
            seq += part
            if len(seq) == 1 and seq in (b"[", b"O"):
                continue
            if 64 <= part[0] <= 126:
                break
        if seq == b"[200~":
            # Pasted newlines must never confirm a launch.
            tail = b""
            while tail != b"\x1b[201~":
                if not select.select([fd], [], [], 1)[0]:
                    raise EOFError
                part = os.read(fd, 1)
                if not part or part == b"\x04":
                    raise EOFError
                tail = tail[-5:] + part
            continue
        yield {b"": "ESC", b"[A": "UP", b"OA": "UP", b"[B": "DOWN",
               b"OB": "DOWN", b"[D": "LEFT", b"OD": "LEFT", b"[H": "HOME", b"OH": "HOME"}.get(seq, "")


def pick(title, options, default=1, *, search_terms=None, root=False):
    """Return the original one-based option index, or None for Back."""
    if WINDOWS:
        print(title)
        for number, label in enumerate(options, 1):
            print(f"  {number}. {label}")
        choices = {str(i): i for i in range(1, len(options) + 1)}
        hint = tr("输入编号，b 返回，q 取消")
        while True:
            value = input(f"{hint} [{default}] > ").strip().lower()
            if value in ("q", "quit", "退出", "取消"):
                raise KeyboardInterrupt
            if value in ("b", "返回"):
                return None
            if not value:
                return default
            if value in choices:
                return choices[value]

    fd = sys.stdin.fileno()
    cursor = default - 1
    query = ""
    visible = list(range(len(options)))
    rendered = 0
    searchable = search_terms is not None
    invalid = False
    hint = tr("↑↓ 选择 · Enter 确认")
    if searchable:
        hint += tr(" · 输入筛选")
    hint += tr(" · Esc 取消") if root else tr(" · Esc 返回")
    hint += tr(" · Ctrl+C 取消")

    def clear():
        if rendered:
            print(f"\r\033[{rendered}A\033[J", end="", flush=True)

    with _keyboard(fd):
        keys = _keys(fd)
        try:
            while True:
                cols, rows = os.get_terminal_size(sys.stdout.fileno())
                width = max(2, cols - 5)
                page = max(1, min(10, rows - 3))
                start = max(0, min(cursor - page // 2, len(visible) - page))
                heading = title + (f"  / {query}" if query else "")
                if len(visible) > page:
                    heading = f"{cursor + 1}/{len(visible)}  {heading}"
                lines = [style("36", "◆") + " " + style("1", clip(heading, width))]
                for pos, i in enumerate(visible[start:start + page], start):
                    current = pos == cursor
                    mark = style("32", "●") if current else style("2", "○")
                    label = clip(options[i], width)
                    lines.append(style("2", "│") + " " + mark + " " +
                                 (style("1;36", label) if current else label))
                if not visible:
                    lines.append("│ " + clip(tr("无匹配项，Esc 清空"), width))
                footer = tr("无效输入，请用方向键重新选择") if invalid else hint
                lines.append(style("33" if invalid else "2", "└ " + clip(footer, width)))
                clear()
                rendered = len(lines)
                print("\n".join(lines), flush=True)
                key = next(keys)
                if key in ("\n", "\r") and visible and not invalid:
                    result = visible[cursor]
                    break
                if key in ("UP", "DOWN") and visible:
                    invalid = False
                    cursor = (cursor + (1 if key == "DOWN" else -1)) % len(visible)
                elif key == "HOME" and visible:
                    invalid = False
                    cursor = 0
                elif key == "LEFT" or (key == "ESC" and not query) or (not searchable and key == "b"):
                    return None
                elif not searchable and key in ("q", "Q"):
                    raise KeyboardInterrupt
                elif searchable:
                    if key == "ESC":
                        query = ""
                    elif key in ("\x7f", "\b"):
                        query = query[:-1]
                    elif len(key) == 1 and key.isprintable() and len(query) < 80:
                        query += key
                    else:
                        continue
                    visible = [i for i, label in enumerate(options)
                               if query.casefold() in (label + " " + search_terms[i]).casefold()]
                    cursor = 0
                elif key not in ("", "\n", "\r"):
                    invalid = True
        finally:
            clear()
    if not root:
        summary(title, options[result])
    return result + 1
