"""Terminal interaction: radio, checkbox, free text, multi-line target entry.

All prompts go through an IO object so tests can script the answers.
"""
from __future__ import annotations

import contextlib
import os
import re
import shutil
import sys
import unicodedata
from dataclasses import dataclass, field
from typing import Callable, Protocol, Sequence

from .i18n import T

END_TOKENS = {"/done"}
NEXT_TOKENS = {"/next"}


# ---- styling: symbols always, ANSI colour only on a real terminal ------------
def _use_color() -> bool:
    return sys.stdout.isatty() and not os.environ.get("NO_COLOR") \
        and os.environ.get("TERM") != "dumb"


def _c(code: str, text: str) -> str:
    return f"\x1b[{code}m{text}\x1b[0m" if _use_color() else text


def question(text: str) -> str:
    """A question opens a new block so consecutive questions never run together."""
    return "\n" + _c("1;36", "? " + text)


def prompt(text: str) -> str:
    return _c("36", "› ") + text + " "


def info(text: str) -> str:
    return _c("33", "ℹ " + text)


def warn(text: str) -> str:
    return _c("33", "⚠ " + text)


def dim(text: str) -> str:
    return _c("2", text)


def section(text: str) -> str:
    return "\n" + _c("1", text)


def ask_text(io: "IO", title: str) -> str:
    """A free-text question: its own block, then a bare input marker."""
    io.say(question(title))
    return io.ask(_c("36", "› "))


def phase_line(text: str) -> str:
    return "\n" + _c("1;35", f"━━ {text} ━━")


class IO(Protocol):
    def say(self, text: str = "") -> None: ...
    def ask(self, prompt: str) -> str: ...  # raises EOFError on Ctrl-D


def clean_input(s: str) -> str:
    """Bytes the terminal could not decode arrive as lone surrogates (surrogateescape under a
    C or UTF-8 locale): put back what forms a valid character, replace the rest with U+FFFD,
    so a pasted text can always be written as UTF-8. Raw bracketed-paste markers are dropped
    (S-menus-013): ESC is never typed text, so nothing a user wrote is lost."""
    s = s.encode("utf-8", "surrogateescape").decode("utf-8", "replace")
    return s.replace("\x1b[200~", "").replace("\x1b[201~", "")


def _line_editing() -> bool:
    """On a terminal, input() goes through readline: without it the tty echoes a whole paste
    at once and each later prompt lands after it ("› › ›", S-menus-012). Not when piped."""
    if sys.stdin.isatty() and sys.stdout.isatty():
        if sys.platform != "win32":
            # Bracketed-paste mode off: GNU readline would join a bracketed paste into one
            # answer, libedit would leave "00~"/"01~" in it (S-menus-013). Shells turn it on again.
            sys.stdout.write("\x1b[?2004l")
            sys.stdout.flush()
        try:
            import readline  # noqa: F401  (importing it is what hooks input())
            return True
        except ImportError:  # Windows: the console echoes line by line already
            pass
    return False


class ConsoleIO:
    def say(self, text: str = "") -> None:
        print(text, flush=True)

    def ask(self, prompt: str) -> str:
        if _line_editing():
            # Color codes marked non-printing: some libedit builds drop a bare ESC and show
            # "[36m" (S-menus-014); GNU readline and libedit both honour \x01..\x02.
            prompt = re.sub(r"(\x1b\[[0-9;]*m)", "\x01\\1\x02", prompt)
        return clean_input(input(prompt))

    # ---- arrow-key menus (only on a real terminal) ----
    def interactive(self) -> bool:
        return (sys.stdin.isatty() and sys.stdout.isatty()
                and os.environ.get("TERM") != "dumb"
                and not os.environ.get("ANT_PEER_REVIEW_PLAIN"))

    def columns(self) -> int:
        return shutil.get_terminal_size((80, 24)).columns

    def write(self, s: str) -> None:
        sys.stdout.write(s)
        sys.stdout.flush()

    def read_key(self) -> str:
        return read_key_windows() if sys.platform == "win32" else read_key_posix()

    # ---- the content editor (S-menus-015..018) ----
    _pushback: bytes = b""

    def rows(self) -> int:
        return shutil.get_terminal_size((80, 24)).lines

    @contextlib.contextmanager
    def edit_session(self):
        """cbreak for the whole article, so no byte of a paste is echoed between two keys,
        and bracketed paste on, so a pasted "/done" stays text. Both undone on the way out."""
        if sys.platform == "win32":  # pragma: no cover
            yield
            return
        import termios
        import tty
        fd = sys.stdin.fileno()
        old = termios.tcgetattr(fd)
        tty.setcbreak(fd, termios.TCSANOW)
        self.write("\x1b[?2004h")
        try:
            yield
        finally:
            self.write("\x1b[?2004l")
            termios.tcsetattr(fd, termios.TCSANOW, old)

    def pending(self) -> bool:
        if sys.platform == "win32":  # pragma: no cover
            import msvcrt
            return msvcrt.kbhit()
        import select
        return bool(self._pushback) or bool(select.select([sys.stdin.fileno()], [], [], 0)[0])

    def read_edit_key(self) -> str:
        if sys.platform == "win32":  # pragma: no cover
            return read_edit_key_windows()
        return read_edit_key_posix(self)



_ESC_SEQ = {"[A": "up", "[B": "down", "OA": "up", "OB": "down", "[C": "right", "[D": "left"}


def read_key_posix() -> str:
    """One key in cbreak mode (Ctrl-C still raises). TCSANOW: never drop typed-ahead input."""
    import select
    import termios
    import tty
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd, termios.TCSANOW)
        ch = os.read(fd, 1)
        if not ch:
            raise EOFError
        if ch == b"\x1b":
            seq = b""
            while len(seq) < 2 and select.select([fd], [], [], 0.05)[0]:
                seq += os.read(fd, 1)
            return _ESC_SEQ.get(seq.decode("ascii", "replace"), "esc" if not seq else "other")
        if ch in (b"\r", b"\n"):
            return "enter"
        if ch == b" ":
            return "space"
        if ch == b"\x04":
            raise EOFError
        if ch[0] >= 0x80:  # rest of a UTF-8 character
            while select.select([fd], [], [], 0.01)[0] and len(ch) < 4:
                ch += os.read(fd, 1)
        return ch.decode("utf-8", "replace")
    finally:
        termios.tcsetattr(fd, termios.TCSANOW, old)


_EDIT_SEQ = {"[A": "up", "[B": "down", "[C": "right", "[D": "left",
             "OA": "up", "OB": "down", "OC": "right", "OD": "left",
             "[H": "home", "[F": "end", "OH": "home", "OF": "end", "[1~": "home", "[4~": "end",
             "[7~": "home", "[8~": "end", "[3~": "delete",
             "[200~": "paste_start", "[201~": "paste_end"}


def read_edit_key_posix(io) -> str:
    """One key of the content editor, read inside io.edit_session() (cbreak already on)."""
    import select
    fd = sys.stdin.fileno()

    def byte(timeout=None) -> bytes:
        if io._pushback:
            b, io._pushback = io._pushback[:1], io._pushback[1:]
            return b
        if timeout is not None and not select.select([fd], [], [], timeout)[0]:
            return b""
        b = os.read(fd, 1)
        if not b:
            raise EOFError
        return b

    ch = byte()
    if ch == b"\x1b":
        lead = byte(0.05)
        if not lead:
            return "esc"
        if lead not in (b"[", b"O"):
            return "other"                      # Alt+key
        seq = lead
        while len(seq) < 8:
            c = byte(0.05)
            if not c:
                break
            seq += c
            if len(seq) > 1 and 0x40 <= c[0] <= 0x7E:
                break
        return _EDIT_SEQ.get(seq.decode("ascii", "replace"), "other")
    if ch == b"\r":
        nxt = byte(0)
        if nxt and nxt != b"\n":
            io._pushback = nxt + io._pushback
        return "enter"
    if ch == b"\n":
        return "enter"
    if ch in (b"\x7f", b"\x08"):
        return "backspace"
    if ch == b"\x04":
        raise EOFError
    if ch == b"\x01":
        return "home"
    if ch == b"\x05":
        return "end"
    if ch == b"\t":
        return "\t"
    if ch[0] < 0x20:
        return "other"
    if ch[0] >= 0xC0:                           # the rest of a UTF-8 character
        need = 1 if ch[0] < 0xE0 else 2 if ch[0] < 0xF0 else 3
        for _ in range(need):
            ch += byte()
    return clean_input(ch.decode("utf-8", "surrogateescape"))


def read_edit_key_windows() -> str:  # pragma: no cover - no Windows CI here
    import msvcrt
    ch = msvcrt.getwch()
    if ch in ("\x00", "\xe0"):
        return {"H": "up", "P": "down", "K": "left", "M": "right", "G": "home", "O": "end",
                "S": "delete"}.get(msvcrt.getwch(), "other")
    if ch == "\x03":
        raise KeyboardInterrupt
    if ch == "\x1a":
        raise EOFError
    return {"\r": "enter", "\n": "enter", "\x08": "backspace", "\x1b": "esc"}.get(ch, ch)


def read_key_windows() -> str:  # pragma: no cover - no Windows CI here
    import msvcrt
    ch = msvcrt.getwch()
    if ch in ("\x00", "\xe0"):
        return {"H": "up", "P": "down", "K": "left", "M": "right"}.get(msvcrt.getwch(), "other")
    if ch == "\x03":
        raise KeyboardInterrupt
    if ch == "\x1a":
        raise EOFError
    return {"\r": "enter", "\n": "enter", " ": "space", "\x1b": "esc"}.get(ch, ch)


# ---- menu state and drawing (pure, testable without a terminal) -------------
_ANSI = __import__("re").compile(r"\x1b\[[0-9;]*[A-Za-z]")


def disp_width(s: str) -> int:
    w = 0
    for ch in _ANSI.sub("", s):
        if unicodedata.combining(ch):
            continue
        w += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return w


def cut(s: str, width: int) -> str:
    """Cut plain text to a display width, marking the cut with an ellipsis."""
    if disp_width(s) <= width:
        return s
    out, w = "", 0
    for ch in s:
        cw = 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
        if w + cw > width - 1:
            break
        out += ch
        w += cw
    return out + "…"


@dataclass
class MenuState:
    values: list
    labels: list[str]
    multi: bool
    cursor: int
    chosen: list
    custom: bool = False      # a "+ custom…" row and the c key
    skip: bool = False        # radio only: a "skip" row
    message: str = ""
    page_size: int = 0        # 0 = one page; else options shown this many at a time
    status: str = ""          # a line under the title, before the page number
    select_all: bool = False  # checkbox only: a "select all" row and the a key

    @property
    def page(self) -> int:
        return self.cursor // self.page_size if self.page_size else 0

    @property
    def pages(self) -> int:
        return max(1, -(-len(self.values) // self.page_size)) if self.page_size else 1

    def on_page(self, i: int) -> bool:
        """Is row i drawn? Extra rows (custom, skip) show on every page."""
        return not self.page_size or i >= len(self.values) or i // self.page_size == self.page

    def rows(self) -> list:
        extra = ((["__all__"] if self.select_all else []) + (["__custom__"] if self.custom else [])
                 + (["__skip__"] if self.skip else []))
        return list(self.values) + extra

    def handle(self, key: str):
        """Returns None (keep going) or (action, value): select / confirm / custom / cancel."""
        rows = self.rows()
        self.message = ""
        if key in ("up", "k"):
            self.cursor = (self.cursor - 1) % len(rows)
        elif key in ("down", "j"):
            self.cursor = (self.cursor + 1) % len(rows)
        elif key in ("right", "left") and self.pages > 1:
            step = 1 if key == "right" else -1
            page = (self.page + step) % self.pages
            self.cursor = min(page * self.page_size + self.cursor % self.page_size,
                              len(self.values) - 1)
        elif key.isdigit() and 1 <= self.page * self.page_size + int(key) <= len(self.values):
            i = self.page * self.page_size + int(key) - 1
            if not self.multi:
                return ("select", self.values[i])
            self.cursor = i
            self._toggle(self.values[i])
        elif key == "space" and self.multi and self.cursor < len(self.values):
            self._toggle(self.values[self.cursor])
        elif self.select_all and (key.lower() == "a" or key == "space" and rows[self.cursor] == "__all__"):
            self.chosen[:] = toggle_all(self.values, self.chosen)
        elif key.lower() == "c" and self.custom:
            return ("custom", None)
        elif key == "esc":
            return ("cancel", None)
        elif key == "enter":
            row = rows[self.cursor]
            if row == "__custom__":
                return ("custom", None)
            if row == "__skip__":
                return ("select", None)
            return ("confirm", list(self.chosen)) if self.multi else ("select", row)
        return None

    def _toggle(self, v) -> None:
        if v in self.chosen:
            self.chosen.remove(v)
        else:
            self.chosen.append(v)
        self.chosen.sort(key=self.values.index)


def all_chosen(values: Sequence, chosen: Sequence) -> bool:
    return bool(values) and set(values) <= set(chosen)


def toggle_all(values: Sequence, chosen: Sequence) -> list:
    """Select all, or, when all are already selected, none."""
    return [] if all_chosen(values, chosen) else list(values)


def render_menu(st: MenuState, title: str, t: T, width: int) -> list[str]:
    lines = ["", _c("1;36", cut("? " + title, width))]
    if st.status or st.pages > 1:
        lines.append(_c("2", cut(" · ".join(x for x in (
            st.status, t("ui.page", p=st.page + 1, n=st.pages) if st.pages > 1 else "") if x),
            width)))
    for i, row in enumerate(st.rows()):
        if not st.on_page(i):
            continue
        cur = i == st.cursor
        if row == "__all__":
            label = ("◉ " if all_chosen(st.values, st.chosen) else "◯ ") + t("ui.select_all")
        elif row == "__custom__":
            label = "+ " + t("ui.custom")
        elif row == "__skip__":
            label = t("ui.skip")
        else:
            label = st.labels[i]
            if st.multi:
                label = ("◉ " if row in st.chosen else "◯ ") + label
        text = cut(("❯ " if cur else "  ") + label, width)
        lines.append(_c("36", text) if cur else text)
    hint = t("ui.keys_multi" if st.multi else "ui.keys_radio")
    if st.pages > 1:
        hint += t("ui.keys_page")
    if st.select_all:
        hint += t("ui.keys_all")
    if st.custom:
        hint += t("ui.keys_custom")
    lines.append(_c("2", cut(hint, width)))
    if st.message:
        lines.append(_c("31", cut(st.message, width)))
    return lines


def run_menu(io, t: T, title: str, st: MenuState, *, min_selected: int = 0,
             validate: Callable[[list[str]], str | None] | None = None):
    """Draw, read keys, redraw in place; collapse to one summary line at the end."""
    drawn = 0

    def draw():
        nonlocal drawn
        if drawn:
            io.write(f"\x1b[{drawn}F\x1b[J")
        lines = render_menu(st, title, t, max(20, io.columns() - 1))
        io.write("\n".join(lines) + "\n")
        drawn = len(lines)

    def erase():
        if drawn:
            io.write(f"\x1b[{drawn}F\x1b[J")

    draw()
    while True:
        try:
            act = st.handle(io.read_key())
        except KeyboardInterrupt:
            erase()
            raise
        if act is None:
            draw()
            continue
        kind, value = act
        if kind == "cancel":
            erase()
            raise KeyboardInterrupt
        if kind == "custom":
            erase()
            drawn = 0
            txt = " ".join(io.ask(prompt(t("ui.custom_prompt"))).split())
            io.write("\x1b[1F\x1b[J")  # drop the typed line; the menu shows it
            if txt and not st.multi:
                value = txt
                kind = "select"
            else:
                if txt and f"custom:{txt}" not in st.values:
                    st.values.append(f"custom:{txt}")
                    st.labels.append(txt)
                    st.chosen.append(f"custom:{txt}")
                    st.cursor = len(st.values) - 1
                draw()
                continue
        if kind == "confirm":
            if len(value) < min_selected:
                st.message = t("ui.min_selected", n=min_selected)
                draw()
                continue
            err = validate(value) if validate else None
            if err:
                st.message = err
                draw()
                continue
        erase()
        if st.multi:
            answer = "、".join(st.labels[st.values.index(v)] for v in value) or t("ui.skip")
        elif value is None:
            answer = t("ui.skip")
        else:
            answer = st.labels[st.values.index(value)] if value in st.values else value
        io.say(_c("1;36", "? " + title) + " " + _c("36", answer))
        return value


def _menu_capable(io) -> bool:
    fn = getattr(io, "interactive", None)
    return bool(fn and fn() and hasattr(io, "read_key"))


class ScriptedIO:
    """Feeds pre-set answers; records everything shown. EOFError when exhausted."""

    def __init__(self, answers: Sequence[str] = ()):
        self.answers = list(answers)
        self.out: list[str] = []

    def say(self, text: str = "") -> None:
        self.out.append(text)

    def ask(self, prompt: str) -> str:
        self.out.append(prompt)
        if not self.answers:
            raise EOFError
        return self.answers.pop(0)

    @property
    def text(self) -> str:
        return "\n".join(self.out)


# ---- versions shown whole before a choice (S-menus-019..020) ------------------
def _page(text: str) -> bool:
    """Show text in $PAGER (default less -R). False when no pager could start."""
    import shlex
    import subprocess
    cmd = shlex.split(os.environ.get("PAGER") or "less -R")
    try:
        env = {"LESSCHARSET": "utf-8", **os.environ}   # S-menus-021: we send UTF-8
        subprocess.run(cmd, input=text.encode("utf-8"), env=env, check=False)
    except (OSError, ValueError):
        return False
    return True


def _screen_lines(text: str, cols: int) -> int:
    return sum(max(1, -(-disp_width(ln) // max(1, cols))) for ln in text.splitlines())


def show_versions(io: IO, t: T, versions: Sequence[tuple[str, str]]) -> None:
    """Every version in full before a choice, each between its own "═" rules. On a real
    terminal a version taller than the screen goes through the pager, one at a time."""
    for name, body in versions:
        head = _c("1;35", f"{'═' * 12} {name} {'═' * 12}")
        tail = _c("1;35", f"{'═' * 12} {t('ui.version.end', name=name)} {'═' * 12}")
        block = f"{head}\n\n{body.strip(chr(10))}\n\n{tail}"
        rows = getattr(io, "rows", None)
        if _menu_capable(io) and rows and \
                _screen_lines(block, io.columns()) > rows() - 2 and \
                _page(block + "\n" + dim(t("ui.version.pager_hint"))):
            continue
        io.say("\n" + block)


def radio(io: IO, t: T, title: str, options: Sequence[tuple[str, str]],
          *, default: str | None = None, allow_custom: bool = False,
          allow_skip: bool = False) -> str | None:
    """options: (value, label). Returns value, custom text, or None for skip."""
    opts = list(options)
    if _menu_capable(io):
        vals = [v for v, _ in opts]
        st = MenuState(values=vals, labels=[lb for _, lb in opts], multi=False,
                       cursor=vals.index(default) if default in vals else 0, chosen=[],
                       custom=allow_custom, skip=allow_skip)
        return run_menu(io, t, title, st)
    while True:
        io.say(question(title))
        for i, (val, label) in enumerate(opts, 1):
            mark = " *" if val == default else ""
            io.say(f"  {i}) {label}{mark}")
        extra = []
        if allow_custom:
            io.say(f"  c) {t('ui.custom')}")
            extra.append("c")
        if allow_skip:
            io.say(f"  s) {t('ui.skip')}")
            extra.append("s")
        ans = io.ask(prompt(t("ui.choose"))).strip()
        if not ans and default is not None:
            return default
        if ans.isdigit() and 1 <= int(ans) <= len(opts):
            return opts[int(ans) - 1][0]
        if allow_custom and ans.lower() == "c":
            txt = io.ask(prompt(t("ui.custom_prompt"))).strip()
            if txt:
                return txt
            continue
        if allow_skip and ans.lower() == "s":
            return None
        io.say(t("ui.invalid"))


def checkbox(io: IO, t: T, title: str, options: Sequence[tuple[str, str]],
             selected: Sequence[str], *, min_selected: int = 0,
             validate: Callable[[list[str]], str | None] | None = None,
             allow_custom: bool = False, page_size: int = 0, status: str = "",
             select_all: bool = False) -> list[str]:
    """Toggle by number; empty line confirms. Keeps option order in the result.
    With allow_custom, 'c' adds a free-text option, returned as 'custom:<text>'.
    With select_all, 'a' (or its row) selects every option, or none when all are selected.
    With page_size, options show that many at a time (Left/Right, or n/p in line mode)."""
    options = list(options)
    chosen = [v for v, _ in options if v in set(selected)]
    if _menu_capable(io):
        st = MenuState(values=[v for v, _ in options], labels=[lb for _, lb in options],
                       multi=True, cursor=0, chosen=chosen, custom=allow_custom,
                       page_size=page_size, status=status, select_all=select_all)
        return run_menu(io, t, title, st, min_selected=min_selected, validate=validate)
    page = 0
    while True:
        pages = max(1, -(-len(options) // page_size)) if page_size else 1
        page = min(page, pages - 1)
        lo, hi = (page * page_size, (page + 1) * page_size) if page_size else (0, len(options))
        io.say(question(title))
        if status or pages > 1:
            io.say(dim("  " + " · ".join(x for x in (
                status, t("ui.page", p=page + 1, n=pages) if pages > 1 else "") if x)))
        for i, (val, label) in enumerate(options[lo:hi], lo + 1):
            box = "[x]" if val in chosen else "[ ]"
            io.say(f"  {i}) {box} {label}")
        if select_all:
            box = "[x]" if all_chosen([v for v, _ in options], chosen) else "[ ]"
            io.say(f"  a) {box} {t('ui.select_all')}")
        hint = t("ui.toggle_custom" if allow_custom else "ui.toggle")
        if select_all:
            hint = t("ui.toggle_all") + " " + hint
        if pages > 1:
            hint = t("ui.toggle_page") + " " + hint
        ans = io.ask(prompt(hint)).strip()
        if pages > 1 and ans.lower() in ("n", "p"):
            page = (page + (1 if ans.lower() == "n" else -1)) % pages
            continue
        if allow_custom and ans.lower() == "c":
            txt = " ".join(io.ask(prompt(t("ui.custom_prompt"))).split())
            if txt and f"custom:{txt}" not in chosen:
                options.append((f"custom:{txt}", txt))
                chosen.append(f"custom:{txt}")
            continue
        if not ans:
            if len(chosen) < min_selected:
                io.say(t("ui.min_selected", n=min_selected))
                continue
            if validate:
                err = validate(chosen)
                if err:
                    io.say(err)
                    continue
            return chosen
        changed = False
        for tok in ans.replace(",", " ").split():
            if select_all and tok.lower() == "a":
                chosen[:] = toggle_all([v for v, _ in options], chosen)
                changed = True
            elif tok.isdigit() and 1 <= int(tok) <= len(options):
                val = options[int(tok) - 1][0]
                if val in chosen:
                    chosen.remove(val)
                else:
                    chosen.append(val)
                changed = True
        if not changed:
            io.say(t("ui.invalid"))
        order = [v for v, _ in options]
        chosen.sort(key=order.index)


def confirm(io: IO, t: T, question: str, default: bool = True) -> bool:
    hint = "Y/n" if default else "y/N"
    while True:
        ans = io.ask(prompt(f"{question} [{hint}]")).strip().lower()
        if not ans:
            return default
        if ans in ("y", "yes", "是", "好"):
            return True
        if ans in ("n", "no", "否", "不"):
            return False
        io.say(t("ui.invalid"))


def collect_lines(io: IO, t: T, prompt: str, on_entry: Callable[[str], str | None]) -> list[str]:
    """Read entries until '/done', two empty lines in a row, or EOF (Ctrl-D).

    on_entry returns an acknowledgement to echo, or None to reject the entry.
    """
    entries: list[str] = []
    empty_run = 0
    while True:
        try:
            line = io.ask(prompt)
        except EOFError:
            break
        s = line.strip()
        if s in END_TOKENS:
            break
        if not s:
            empty_run += 1
            if empty_run >= 2:
                break
            continue
        empty_run = 0
        ack = on_entry(s)
        if ack is None:
            continue
        entries.append(s)
        io.say(ack)
    return entries


# ---- the content editor: one "›" per article (S-menus-015..018) -------------
@dataclass
class ArticleBuffer:
    """The article being entered: its lines and the cursor (row, column in characters)."""
    lines: list = field(default_factory=lambda: [""])
    row: int = 0
    col: int = 0
    goal: int | None = None   # the display column Up/Down aim for, kept across short lines

    def text(self) -> str:
        return "\n".join(self.lines)

    def insert(self, s: str) -> None:
        for i, part in enumerate(s.replace("\t", "    ").split("\n")):
            if i:
                self.newline()
            line = self.lines[self.row]
            self.lines[self.row] = line[:self.col] + part + line[self.col:]
            self.col += len(part)

    def newline(self) -> None:
        line = self.lines[self.row]
        self.lines[self.row:self.row + 1] = [line[:self.col], line[self.col:]]
        self.row, self.col = self.row + 1, 0

    def _to_row(self, row: int) -> None:
        """Up/Down keep the display column, so CJK and Latin lines line up as seen."""
        if self.goal is None:
            self.goal = disp_width(self.lines[self.row][:self.col])
        line, col = self.lines[row], 0
        while col < len(line) and disp_width(line[:col + 1]) <= self.goal:
            col += 1
        self.row, self.col = row, col

    def key(self, k: str) -> None:
        line, last = self.lines[self.row], len(self.lines) - 1
        if k not in ("up", "down"):
            self.goal = None
        if k == "left":
            if self.col:
                self.col -= 1
            elif self.row:
                self.row -= 1
                self.col = len(self.lines[self.row])
        elif k == "right":
            if self.col < len(line):
                self.col += 1
            elif self.row < last:
                self.row, self.col = self.row + 1, 0
        elif k == "up" and self.row:
            self._to_row(self.row - 1)
        elif k == "down" and self.row < last:
            self._to_row(self.row + 1)
        elif k == "home":
            self.col = 0
        elif k == "end":
            self.col = len(line)
        elif k == "backspace":
            if self.col:
                self.lines[self.row] = line[:self.col - 1] + line[self.col:]
                self.col -= 1
            elif self.row:
                self.row -= 1
                self.col = len(self.lines[self.row])
                self.lines[self.row:self.row + 2] = [self.lines[self.row] + line]
        elif k == "delete":
            if self.col < len(line):
                self.lines[self.row] = line[:self.col] + line[self.col + 1:]
            elif self.row < last:
                self.lines[self.row:self.row + 2] = [line + self.lines[self.row + 1]]
        elif k == "enter":
            self.newline()
        elif len(k) == 1 and (k == "\t" or k.isprintable()):
            self.insert(k)


def _wrap(s: str, width: int) -> list[str]:
    """Cut a line into pieces of at most width display columns (an empty line is one piece)."""
    out, cur, w = [], "", 0
    for ch in s:
        cw = disp_width(ch)
        if w + cw > width and cur:
            out.append(cur)
            cur, w = "", 0
        cur += ch
        w += cw
    return out + [cur]


def _mark(i: int) -> str:
    return _c("36", "› ") if i == 0 else "  "


def render_article(buf: ArticleBuffer, width: int, height: int) -> tuple[list[str], int, int]:
    """The article as screen rows (only its first row carries "›", N-menus-002), cut to the
    terminal and scrolled to keep the cursor in view; with the cursor's row and column."""
    avail = max(4, width - 2)
    rows: list[str] = []
    cur_row = cur_col = 0
    for i, line in enumerate(buf.lines):
        pieces = _wrap(line, avail)
        if i == buf.row:
            before, j = buf.col, 0
            while j < len(pieces) - 1 and before >= len(pieces[j]):
                before -= len(pieces[j])
                j += 1
            cur_row, cur_col = len(rows) + j, 2 + disp_width(pieces[j][:before])
        rows += [(_mark(i) if k == 0 else "  ") + p for k, p in enumerate(pieces)]
    room = max(3, height - 2)
    if len(rows) > room:
        top = min(max(0, cur_row - room // 2), len(rows) - room)
        rows, cur_row = rows[top:top + room], cur_row - top
    return rows, cur_row, cur_col


def _trim_blank_ends(lines: list[str]) -> str:
    lines = [x.rstrip() for x in lines]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines)


def edit_article(io, t: T) -> tuple[str, str]:
    """Edit one article in place until "/next" or "/done" on a line of its own (or Ctrl-D).
    Returns (text, "next" | "done" | "eof"); the article is then left on screen under one "›"."""
    buf, pasting, above = ArticleBuffer(), False, 0
    hint = t("ui.editor_keys")

    def draw() -> None:
        nonlocal above
        width = max(20, io.columns() - 1)
        rows, cr, cc = render_article(buf, width, getattr(io, "rows", lambda: 24)() - 1)
        io.write("\r" + (f"\x1b[{above}A" if above else "") + "\x1b[J"
                 + "\r\n".join(rows + [_c("2", cut(hint, width))])
                 + f"\x1b[{len(rows) - cr}A\r" + (f"\x1b[{cc}C" if cc else ""))
        above = cr

    def erase() -> None:
        nonlocal above
        io.write("\r" + (f"\x1b[{above}A" if above else "") + "\x1b[J")
        above = 0

    session = getattr(io, "edit_session", None)
    with (session() if session else contextlib.nullcontext()):
        draw()
        action = "eof"
        while True:
            try:
                k = io.read_edit_key()
            except EOFError:
                break
            except KeyboardInterrupt:
                erase()
                raise
            if k == "paste_start":
                pasting = True
            elif k == "paste_end":
                pasting = False
            elif k == "enter" and not pasting and \
                    buf.lines[buf.row].strip() in END_TOKENS | NEXT_TOKENS:
                action = "done" if buf.lines[buf.row].strip() in END_TOKENS else "next"
                del buf.lines[buf.row]
                break
            elif k not in ("esc", "other"):
                buf.key(k)
            if not getattr(io, "pending", lambda: False)():
                draw()
        erase()
    text = _trim_blank_ends(buf.lines)
    for i, line in enumerate(text.split("\n") if text else []):
        io.say(_mark(i) + line)
    return text, action


def _plain_article(io) -> tuple[str, str]:
    """Without a terminal: lines until "/next" or "/done"; only the first gets a "›"."""
    lines: list[str] = []
    while True:
        try:
            line = io.ask(prompt("").rstrip() + " " if not lines else "  ")
        except EOFError:
            return _trim_blank_ends(lines), "eof"
        s = line.strip()
        if s in END_TOKENS | NEXT_TOKENS:
            return _trim_blank_ends(lines), "done" if s in END_TOKENS else "next"
        if s or lines:
            lines.append(line)


def collect_articles(io, t: T, on_entry: Callable[[str], None] | None = None) -> list[str]:
    """Articles one by one: "/next" closes one and opens the next, "/done" or Ctrl-D ends.
    On a terminal each is edited in place with the arrow keys (S-menus-015..017). Ctrl-D with
    nothing entered raises EOFError: asking again would never end (S-intake-002)."""
    editor = _menu_capable(io) and hasattr(io, "read_edit_key")
    out: list[str] = []
    while True:
        text, action = edit_article(io, t) if editor else _plain_article(io)
        if text:
            out.append(text)
            if on_entry:
                on_entry(text)
        if action == "eof" and not out:
            raise EOFError
        if action != "next":
            return out


def is_tty() -> bool:
    return sys.stdin.isatty()
