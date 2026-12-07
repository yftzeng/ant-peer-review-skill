import json
import re
import os
import select
import subprocess
import sys
import time
from pathlib import Path

import pytest

from ant_peer_review.i18n import T
from ant_peer_review.ui import ScriptedIO, checkbox, disp_width, radio, render_menu, MenuState

t = T("en")


class FakeTerm:
    """A terminal-capable IO fed with key tokens and typed lines."""

    def __init__(self, keys, texts=(), cols=80):
        self.keys, self.texts, self.cols = list(keys), list(texts), cols
        self.buf, self.out = [], []

    def interactive(self):
        return True

    def columns(self):
        return self.cols

    def read_key(self):
        if not self.keys:
            raise EOFError
        return self.keys.pop(0)

    def write(self, s):
        self.buf.append(s)

    def say(self, text=""):
        self.out.append(text)
        self.buf.append(text + "\n")

    def ask(self, prompt):
        self.buf.append(prompt)
        return self.texts.pop(0)

    @property
    def screen(self):
        return "".join(self.buf)


PURPOSE = [("audit", "Audit"), ("drafting", "Drafting")]
MODELS = [("opus", "opus"), ("sonnet", "sonnet"), ("fable", "fable")]


# @S-menus-001
def test_down_enter_picks_second():
    assert radio(FakeTerm(["down", "enter"]), t, "Purpose:", PURPOSE, default="audit") == "drafting"


def test_up_wraps_and_number_selects():
    assert radio(FakeTerm(["up", "enter"]), t, "P:", PURPOSE, default="audit") == "drafting"
    assert radio(FakeTerm(["2"]), t, "P:", PURPOSE, default="audit") == "drafting"


# @S-menus-002
def test_space_and_numbers_toggle():
    got = checkbox(FakeTerm(["down", "space", "3", "enter"]), t, "Models:", MODELS, ["opus"])
    assert got == ["opus", "sonnet", "fable"]


# @S-menus-003
def test_c_adds_custom():
    term = FakeTerm(["c", "enter"], texts=["regulators"])
    got = checkbox(term, t, "(c) Lens:", [("consumer", "Consumer")], [], allow_custom=True)
    assert got == ["custom:regulators"]


# @S-menus-004
def test_min_selected_reason_then_stays():
    term = FakeTerm(["enter", "down", "space", "enter"])
    got = checkbox(term, t, "Models:", MODELS, ["opus"], min_selected=2)
    assert got == ["opus", "sonnet"]
    assert term.screen.count("at least 2") >= 1


# @S-menus-005
def test_collapses_to_summary():
    term = FakeTerm(["enter"])
    radio(term, t, "Purpose:", PURPOSE, default="audit")
    assert "\x1b[J" in term.screen                     # menu erased in place
    assert term.screen.rstrip().endswith("? Purpose: Audit")


# @S-menus-006
def test_esc_cancels():
    with pytest.raises(KeyboardInterrupt):
        radio(FakeTerm(["esc"]), t, "Purpose:", PURPOSE, default="audit")


# @S-menus-007
def test_wide_labels_cut_to_width():
    st = MenuState(values=["a"], labels=["測" * 30], multi=False, cursor=0, chosen=[])
    for line in render_menu(st, "標題：" * 10, t, width=20):
        assert disp_width(line) <= 20


# @N-menus-001
def test_plain_io_never_reads_keys():
    io = ScriptedIO(["2"])
    assert radio(io, t, "Purpose:", PURPOSE, default="audit") == "drafting"
    assert not hasattr(io, "read_key")


# @S-menus-008
@pytest.mark.skipif(sys.platform == "win32", reason="pty is POSIX only")
def test_real_pty_arrow_keys(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.toml").write_text('lang = "en"\nbackend = "claude-cli"\nmodels = ["opus", "sonnet"]\n')
    env = dict(os.environ, ANT_PEER_REVIEW_HOME=str(home), TERM="xterm",
               PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
    env.pop("NO_COLOR", None)
    # openpty + Popen instead of pty.fork(): forking a multi-threaded pytest can deadlock.
    fd, slave = os.openpty()
    proc = subprocess.Popen([sys.executable, "-m", "ant_peer_review", "--backend", "fake"],
                            stdin=slave, stdout=slave, stderr=slave, env=env,
                            start_new_session=True)
    os.close(slave)
    seen = b""

    def wait_for(marker, timeout=15):
        nonlocal seen
        end = time.time() + timeout
        while marker.encode() not in seen:
            if time.time() > end:
                raise AssertionError(f"never saw {marker!r}; tail: {seen[-400:]!r}")
            r, _, _ = select.select([fd], [], [], 0.2)
            if r:
                try:
                    seen += os.read(fd, 65536)
                except OSError:
                    break
        seen_at = seen.index(marker.encode()) + len(marker)
        seen = seen[seen_at:]

    try:
        wait_for("Purpose:")
        time.sleep(0.2)
        os.write(fd, b"\x1b[B")
        time.sleep(0.2)
        os.write(fd, b"\r")
        wait_for("Enter targets")
        os.write(fd, b"hello world text\n/done\n")
        wait_for("Final output languages")
        time.sleep(0.15)
        os.write(fd, b"\r")
        for layer in ("(a) Expertise", "(b) Decision", "(c) Industry", "(d) Trust", "(e) Reading"):
            wait_for(layer)
            time.sleep(0.15)
            os.write(fd, b"\r")
        wait_for("Audience card")
        time.sleep(0.15)
        os.write(fd, b"\r")
        wait_for("Extra fact-check sources")
        time.sleep(0.15)
        os.write(fd, b"\r")
        wait_for("Brand")
        os.write(fd, b"\n")
        wait_for("Phase sources")
    finally:
        proc.terminate()
        proc.wait(timeout=10)
        os.close(fd)
    run = next((home / "runs").iterdir())
    assert json.loads((run / "00-intake.json").read_text())["purpose"] == "drafting"


MANY = [(f"o{i}", f"Option {i}") for i in range(1, 24)]


# @S-menus-009
def test_checkbox_pages_keep_ticks():
    term = FakeTerm(["space", "right", "space", "left", "enter"])
    got = checkbox(term, t, "Articles:", MANY, [], page_size=10)
    assert got == ["o1", "o11"]
    frames = [f for f in term.screen.split("\x1b[J") if "Articles:" in f]
    assert all(sum(1 for ln in f.splitlines() if "Option " in ln) <= 10 for f in frames[:-1])
    assert "page 1/3" in term.screen and "page 2/3" in term.screen
    st = MenuState(values=[v for v, _ in MANY], labels=[lb for _, lb in MANY], multi=True,
                   cursor=22, chosen=[], page_size=10)
    lines = render_menu(st, "Articles:", t, 80)
    assert sum("Option " in ln for ln in lines) == 3 and any("page 3/3" in ln for ln in lines)


# @S-menus-010
def test_line_mode_pages_with_global_numbers():
    io = ScriptedIO(["n", "12", ""])
    got = checkbox(io, t, "Articles:", MANY, [], page_size=10)
    assert got == ["o12"]
    assert "11) [ ] Option 11" in io.text and "20) [ ] Option 20" in io.text
    first_page = io.text.split("page 2/3")[0]
    assert "Option 11" not in first_page and "10) [ ] Option 10" in first_page


# @S-menus-011
def test_broken_utf8_in_pasted_text_is_cleaned(monkeypatch):
    import builtins
    from ant_peer_review.ui import ConsoleIO
    monkeypatch.setattr(builtins, "input", lambda prompt="": "a\udce4\udcb8\udcad b\udcff\udcf0\udc9f")
    got = ConsoleIO().ask("? ")
    assert got == "a中 b\ufffd\ufffd" and got.encode("utf-8")


# @S-cli-022
def test_checkbox_select_all_row_in_menu_mode():
    opts = [("x", "X"), ("y", "Y"), ("z", "Z")]
    # a = select all, then the bottom "select all" row unticks all, then tick 2
    io = FakeTerm(["a", "up", "space", "2", "enter"])
    assert checkbox(io, t, "Pick", opts, [], select_all=True) == ["y"]
    io = FakeTerm(["a", "1", "enter"])
    assert checkbox(io, t, "Pick", opts, [], select_all=True) == ["y", "z"]
    st = MenuState(values=["x", "y"], labels=["X", "Y"], multi=True, cursor=0, chosen=["x", "y"],
                   select_all=True)
    assert any("◉ Select all" in ln for ln in render_menu(st, "Pick", t, 80))
    st.chosen = ["x"]
    assert any("◯ Select all" in ln for ln in render_menu(st, "Pick", t, 80))


# @S-cli-022
def test_checkbox_select_all_key_ignores_case():
    assert checkbox(FakeTerm(["A", "enter"]), t, "Pick", [("x", "X")], [], select_all=True) == ["x"]


# @S-cli-022
def test_checkbox_enter_on_select_all_row_confirms():
    opts = [("x", "X"), ("y", "Y")]
    # cursor down to the "select all" row, space ticks all, Enter submits them
    io = FakeTerm(["down", "down", "space", "enter"])
    assert checkbox(io, t, "Pick", opts, [], select_all=True) == ["x", "y"]


_PASTE_CHILD = """
import json
from ant_peer_review.i18n import T
from ant_peer_review.ui import ConsoleIO, collect_lines, prompt
got = collect_lines(ConsoleIO(), T("en"), prompt(""), lambda s: "")
print("RESULT=" + json.dumps(got))
"""


# @S-menus-012
@pytest.mark.skipif(sys.platform == "win32", reason="pty is POSIX only")
@pytest.mark.parametrize("bracketed", [False, True])
def test_multiline_paste_keeps_one_prompt_per_line(bracketed):
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
           "TERM": "xterm-256color", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"}
    fd, slave = os.openpty()
    proc = subprocess.Popen([sys.executable, "-c", _PASTE_CHILD], stdin=slave, stdout=slave,
                            stderr=slave, env=env, start_new_session=True)
    os.close(slave)
    seen = b""

    def read_until(marker, timeout=15):
        nonlocal seen
        end = time.time() + timeout
        while marker not in seen:
            if time.time() > end:
                raise AssertionError(f"never saw {marker!r}; got: {seen!r}")
            if select.select([fd], [], [], 0.1)[0]:
                try:
                    seen += os.read(fd, 65536)
                except OSError:
                    break

    try:
        read_until("› ".encode())
        time.sleep(0.2)
        paste = "第一行\n第二行\n第三行\n".encode()
        # A terminal brackets a paste only when the program turned the mode on, as one would.
        if bracketed and b"\x1b[?2004h" in seen:
            paste = b"\x1b[200~" + paste + b"\x1b[201~"
        os.write(fd, paste)
        time.sleep(0.5)
        os.write(fd, b"/done\n")
        read_until(b"RESULT=")
        read_until(b"]")
    finally:
        proc.kill()
        proc.wait()
        os.close(fd)
    text = seen.decode("utf-8", "replace")
    result = json.loads(text.split("RESULT=", 1)[1].split("\n", 1)[0].strip())
    assert result == ["第一行", "第二行", "第三行"]
    import re
    echo = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", text).split("RESULT=")[0]
    for line in ("第一行", "第二行", "第三行", "/done"):
        assert re.search(rf"› +{line}", echo), echo
    assert not re.search(r"› +›", echo), echo
    assert not re.search(r"(?<!\x1b)\[(36|0)m", text), text  # @S-menus-014: no raw color codes


def _paste_session(paste_lines, stuck_on):
    """Run collect_lines on ConsoleIO in a pty that acts as a terminal: it brackets a paste while
    bracketed-paste mode is on, and follows the program's \\e[?2004h / \\e[?2004l."""
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
           "TERM": "xterm-256color", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"}
    fd, slave = os.openpty()
    proc = subprocess.Popen([sys.executable, "-c", _PASTE_CHILD], stdin=slave, stdout=slave,
                            stderr=slave, env=env, start_new_session=True)
    os.close(slave)
    seen = b""

    def read_until(marker, timeout=15):
        nonlocal seen
        end = time.time() + timeout
        while marker not in seen:
            if time.time() > end:
                raise AssertionError(f"never saw {marker!r}; got: {seen!r}")
            if select.select([fd], [], [], 0.1)[0]:
                try:
                    seen += os.read(fd, 65536)
                except OSError:
                    break

    def mode_on():
        on, off = seen.rfind(b"\x1b[?2004h"), seen.rfind(b"\x1b[?2004l")
        return stuck_on if on == off == -1 else on > off

    try:
        read_until("› ".encode())
        time.sleep(0.2)
        paste = "".join(f"{x}\n" for x in paste_lines).encode()
        if mode_on():
            paste = b"\x1b[200~" + paste + b"\x1b[201~"
        os.write(fd, paste)
        time.sleep(0.5)
        os.write(fd, b"/done\n")
        read_until(b"RESULT=", timeout=5)
        read_until(b"]")
    finally:
        proc.kill()
        proc.wait()
        os.close(fd)
    text = seen.decode("utf-8", "replace")
    return json.loads(text.split("RESULT=", 1)[1].split("\n", 1)[0].strip())


# @S-menus-013
@pytest.mark.skipif(sys.platform == "win32", reason="pty is POSIX only")
def test_terminal_stuck_in_bracketed_paste_sends_no_markers():
    assert _paste_session(["第一行", "第二行", "第三行"], stuck_on=True) == ["第一行", "第二行", "第三行"]


# @S-menus-013
def test_raw_bracketed_paste_markers_are_dropped_from_a_line():
    from ant_peer_review.ui import clean_input
    assert clean_input("\x1b[200~第一行") == "第一行"
    assert clean_input("\x1b[201~/done") == "/done"
    assert clean_input("a\x1b[201~") == "a"
    assert clean_input("00~ 不是標記") == "00~ 不是標記"


# @S-menus-014
def test_prompt_color_codes_are_marked_non_printing_for_the_line_editor(monkeypatch):
    import builtins
    from ant_peer_review import ui
    seen = []
    monkeypatch.setattr(ui, "_use_color", lambda: True)
    monkeypatch.setattr(ui, "_line_editing", lambda: True)
    monkeypatch.setattr(builtins, "input", lambda p: seen.append(p) or "ok")
    assert ui.ConsoleIO().ask(ui.prompt("")) == "ok"
    assert seen == ["\x01\x1b[36m\x02› \x01\x1b[0m\x02 "], seen
    monkeypatch.setattr(ui, "_line_editing", lambda: False)  # piped: no line editor, no marks
    ui.ConsoleIO().ask(ui.prompt(""))
    assert seen[-1] == ui.prompt(""), seen


# ---- the content editor: one "›" per article (S-menus-015..018) -------------
class FakeEditTerm(FakeTerm):
    """FakeTerm whose editor keys are the same scripted key tokens."""

    def read_edit_key(self):
        return self.read_key()


def _typed(s):
    return ["enter" if ch == "\n" else ch for ch in s]


def _articles(keys):
    from ant_peer_review.ui import collect_articles
    io = FakeEditTerm(keys)
    return collect_articles(io, t), io


# @S-menus-015 @N-menus-002
def test_an_article_has_one_prompt_mark_however_many_lines():
    from ant_peer_review.ui import ArticleBuffer, render_article
    got, io = _articles(_typed("第一行\n\n第二行\n第三行\n/done\n"))
    assert got == ["第一行\n\n第二行\n第三行"]
    marks = [x for x in io.out if x.lstrip().startswith("›")]
    assert len(marks) == 1 and marks[0].endswith("第一行"), io.out
    assert "  第二行" in io.out and "  第三行" in io.out, io.out
    buf = ArticleBuffer()
    buf.insert("第一行\n\n第二行")
    rows, _, _ = render_article(buf, 40, 24)
    assert rows[0].startswith("› ") and all("›" not in r for r in rows[1:]), rows


# @S-menus-016
def test_arrow_keys_edit_anywhere_in_the_article():
    keys = _typed("第一行\n第二行") + ["up", "left", "X", "down", "end", "Y",
                                       "down", "up", "up", "up"] + _typed("\n/done\n")
    got, _ = _articles(keys)
    # after Y: Down on the last line stays; Up lands on line 1, Up on line 1 stays; the
    # Enter there opens the line "/done" is typed on, and that line leaves with it
    assert got == ["第一X行\n第二行Y"], got
    from ant_peer_review.ui import ArticleBuffer
    b = ArticleBuffer()
    b.insert("第一行\n第二行")
    for k in ("up", "left", "X", "down", "end", "Y", "down", "down"):
        b.key(k)
    assert b.text() == "第一X行\n第二行Y" and b.row == 1
    b.key("up"); b.key("up")
    assert b.row == 0
    b.key("down"); b.key("home"); b.key("backspace")
    assert b.text() == "第一X行第二行Y" and (b.row, b.col) == (0, 4)


# @S-menus-017
def test_next_opens_the_next_article_and_done_ends():
    got, io = _articles(_typed("第一篇\n第一篇第二行\n/next\n第二篇\n/done\n"))
    assert got == ["第一篇\n第一篇第二行", "第二篇"]
    marks = [x for x in io.out if x.lstrip().startswith("›")]
    assert len(marks) == 2, io.out
    assert not any("/next" in x or "/done" in x for x in io.out if "›" in x or x.startswith("  "))


# @S-menus-017
def test_pasted_done_is_text_ctrl_d_ends_esc_changes_nothing():
    keys = ["paste_start"] + _typed("一\n/done\n/next\n二") + ["paste_end", "esc"] + _typed("\n/done\n")
    got, _ = _articles(keys)
    assert got == ["一\n/done\n/next\n二"]
    got, _ = _articles(_typed("只有一篇"))           # EOF (Ctrl-D) after the text
    assert got == ["只有一篇"]
    got, _ = _articles(_typed("/next\n/done\n"))     # nothing entered: no empty article
    assert got == []


_EDITOR_CHILD = """
import json
import re
from ant_peer_review.i18n import T
from ant_peer_review.ui import ConsoleIO, collect_articles
got = collect_articles(ConsoleIO(), T("en"))
print("RESULT=" + json.dumps(got, ensure_ascii=False))
"""


# @S-menus-018
@pytest.mark.skipif(sys.platform == "win32", reason="pty is POSIX only")
def test_pty_pastes_a_multiline_article_edits_it_then_next_and_done():
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
           "TERM": "xterm-256color", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"}
    env.pop("ANT_PEER_REVIEW_PLAIN", None)
    fd, slave = os.openpty()
    proc = subprocess.Popen([sys.executable, "-c", _EDITOR_CHILD], stdin=slave, stdout=slave,
                            stderr=slave, env=env, start_new_session=True)
    os.close(slave)
    seen = b""

    def read_until(marker, timeout=15):
        nonlocal seen
        end = time.time() + timeout
        while marker not in seen:
            if time.time() > end:
                raise AssertionError(f"never saw {marker!r}; got: {seen!r}")
            if select.select([fd], [], [], 0.1)[0]:
                try:
                    seen += os.read(fd, 65536)
                except OSError:
                    break

    try:
        read_until(b"\x1b[?2004h")             # the editor asks the terminal to bracket pastes
        time.sleep(0.2)
        os.write(fd, b"\x1b[200~" + "第一行\r\r第二行".encode() + b"\x1b[201~")
        time.sleep(0.3)
        for k in (b"\x1b[A", b"\x1b[A", b"\x1b[F", "X".encode(), b"\x1b[B", b"\x1b[B"):
            os.write(fd, k)
            time.sleep(0.1)
        os.write(fd, b"\r/next\r")
        time.sleep(0.3)
        os.write(fd, b"https://example.com/a\r/done\r")
        read_until(b"RESULT=")
        read_until(b"]")
    finally:
        proc.kill()
        proc.wait()
        os.close(fd)
    text = seen.decode("utf-8", "replace")
    result = json.loads(text.split("RESULT=", 1)[1].split("\n", 1)[0].strip())
    assert result == ["第一行X\n\n第二行", "https://example.com/a"], result
    # What stays on screen after each article: its lines, one "›" at its head.
    final = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", text.split("RESULT=")[0])
    assert b"\x1b[?2004l" in seen                # and turns bracketing off again
    assert final.count("› 第一行X") >= 1 and "› https://example.com/a" in final, final
    assert "›   " not in final and not re.search(r"›\s*第二行", final), final


# ---- versions shown whole before a choice (S-menus-019..020) -----------------
def _rules(text):
    return [ln for ln in text.splitlines() if "═" in ln]


# @S-menus-019
def test_versions_are_shown_whole_each_fenced_by_its_rules():
    from ant_peer_review.ui import show_versions
    io = ScriptedIO()
    show_versions(io, T("en"), [("A 方案", "A 全文\n第二行\n"), ("B 方案", "B 全文\n")])
    out = io.text
    rules = _rules(out)
    assert len(rules) == 4, out
    assert "A 方案" in rules[0] and "end" not in rules[0].lower()
    assert "A 方案" in rules[1] and "end" in rules[1].lower()
    assert "B 方案" in rules[2] and "B 方案" in rules[3] and "end" in rules[3].lower()
    pos = [out.index(s) for s in (rules[0], "A 全文", "第二行", rules[1], rules[2], "B 全文", rules[3])]
    assert pos == sorted(pos), out


class _PagerTerm(FakeTerm):
    def __init__(self, rows=24):
        super().__init__([])
        self._rows = rows

    def rows(self):
        return self._rows


# @S-menus-020
def test_a_version_taller_than_the_terminal_goes_through_the_pager(monkeypatch):
    from ant_peer_review import ui
    paged = []
    monkeypatch.setattr(ui, "_page", lambda text: paged.append(text) or True)
    io = _PagerTerm(rows=24)
    long = "\n".join(f"第 {i} 行" for i in range(100))
    ui.show_versions(io, T("en"), [("A 方案", long), ("B 方案", "B 全文")])
    assert len(paged) == 1, paged
    assert "第 0 行" in paged[0] and "第 99 行" in paged[0] and "B 全文" not in paged[0]
    assert len(_rules(paged[0])) == 2 and "q" in paged[0].splitlines()[-1]
    shown = "\n".join(io.out)
    assert "第 50 行" not in shown and "B 全文" in shown and len(_rules(shown)) == 2


# @S-menus-020
def test_when_the_pager_cannot_start_the_version_is_printed(monkeypatch):
    from ant_peer_review import ui
    monkeypatch.setattr(ui, "_page", lambda text: False)
    io = _PagerTerm(rows=24)
    long = "\n".join(f"第 {i} 行" for i in range(100))
    ui.show_versions(io, T("en"), [("A 方案", long)])
    shown = "\n".join(io.out)
    assert "第 99 行" in shown and len(_rules(shown)) == 2


# @S-menus-020
def test_page_runs_the_pager_and_reports_one_that_is_missing(monkeypatch, tmp_path):
    from ant_peer_review import ui
    out = tmp_path / "paged.txt"
    monkeypatch.setenv("PAGER", f"sh -c 'cat > {out}'")
    assert ui._page("第一行\n第二行") is True
    assert out.read_text(encoding="utf-8").startswith("第一行\n第二行")
    monkeypatch.setenv("PAGER", str(tmp_path / "no-such-pager"))
    assert ui._page("x") is False


# @S-menus-021
def test_the_pager_is_told_the_text_is_utf8(monkeypatch, tmp_path):
    from ant_peer_review import ui
    out = tmp_path / "env.txt"
    monkeypatch.setenv("PAGER", f"sh -c 'echo \"$LESSCHARSET\" > {out}; cat > /dev/null'")
    monkeypatch.delenv("LESSCHARSET", raising=False)
    assert ui._page("═ 中文") is True
    assert out.read_text().strip() == "utf-8"
    monkeypatch.setenv("LESSCHARSET", "latin1")
    ui._page("x")
    assert out.read_text().strip() == "latin1"
