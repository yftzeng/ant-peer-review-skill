import pytest

from ant_peer_review.i18n import T
from ant_peer_review.intake import (ask_audience, build_intake_from_args, collect_targets)
from ant_peer_review.ui import ScriptedIO

t = T("en")


# @S-intake-001
def test_targets_classified_and_echoed(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "notes").mkdir()
    io = ScriptedIO(["https://example.com/a", "/next", "notes", "/next", "Some pasted text", "/done"])
    got = collect_targets(io, t)
    assert [x["kind"] for x in got] == ["url", "path", "text"]
    assert got[1]["value"] == str(tmp_path / "notes")
    assert "#1" in io.text and "#2" in io.text and "#3" in io.text


# @S-intake-002
def test_eof_or_done_end_and_empty_lines_do_not():
    io = ScriptedIO(["https://example.com/a", "", "", "/done", "never read"])
    assert len(collect_targets(io, t)) == 1 and io.answers == ["never read"]
    assert len(collect_targets(ScriptedIO(["https://example.com/a"]), t)) == 1


# @S-intake-003
def test_consecutive_text_lines_merge():
    got = collect_targets(ScriptedIO(["", "Line one", "Line two", "", "Line three", "", "/done"]), t)
    assert got == [{"kind": "text", "value": "Line one\nLine two\n\nLine three"}]


# @S-intake-017
def test_an_entry_of_urls_and_paths_splits_by_line(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "notes").mkdir()
    pasted = ["Our statement", "https://example.com/source", "ends here"]
    got = collect_targets(ScriptedIO(["https://example.com/a", "notes", "/next", *pasted, "/done"]), t)
    assert [x["kind"] for x in got] == ["url", "path", "text"]
    assert got[2]["value"] == "\n".join(pasted)


# @S-intake-002 on a terminal: Ctrl-D in the editor with nothing entered ends the intake too
def test_ctrl_d_in_the_editor_with_nothing_entered_ends_the_intake():
    import pytest
    from test_menus import FakeEditTerm
    with pytest.raises(EOFError):
        collect_targets(FakeEditTerm([]), t)
    assert collect_targets(FakeEditTerm(list("hi")), t) == [{"kind": "text", "value": "hi"}]


# @S-intake-004
def test_empty_list_asks_again():
    io = ScriptedIO(["/done", "https://example.com/a", "/done"])
    got = collect_targets(io, t)
    assert "at least one target" in io.text
    assert got == [{"kind": "url", "value": "https://example.com/a"}]


# @S-intake-005
def test_audience_layers_multi_custom_and_skip():
    io = ScriptedIO(["4 5", "",          # a: expert + scholar
                     "",                 # b: nothing ticked = skip
                     "1", "c", "regulators", "",   # c: consumer + custom
                     "1", "",            # d: stranger
                     "3", "",            # e: trend
                     "1"])               # card: confirm
    aud = ask_audience(io, t)
    assert aud == {"expertise": ["expert", "scholar"], "role": [],
                   "lens": ["consumer", "custom:regulators"], "trust": ["stranger"],
                   "purpose": ["trend"]}
    assert "[x] Expert" in io.text and "regulators" in io.text


# @S-intake-006
def test_audience_card_edit():
    io = ScriptedIO(["4", "", "", "", "", "",   # a: expert; b-e skipped
                     "2", "2", "",              # card: edit a, tick beginner too
                     "1"])
    aud = ask_audience(io, t)
    assert aud["expertise"] == ["beginner", "expert"]


# @S-intake-007
def test_non_interactive_intake():
    got = build_intake_from_args("audit", ["https://example.com/a", "plain text"],
                                 "expertise=expert+scholar,purpose=trend", lang="en")
    assert got["purpose"] == "audit"
    assert got["targets"] == [{"kind": "url", "value": "https://example.com/a"},
                              {"kind": "text", "value": "plain text"}]
    assert got["audience"] == {"expertise": ["expert", "scholar"], "role": [], "lens": [],
                               "trust": [], "purpose": ["trend"]}


# @N-intake-001
@pytest.mark.parametrize("bad", ["level=expert", "expertise=guru", "expertise=expert+guru"])
def test_unknown_audience_rejected(bad):
    with pytest.raises(ValueError):
        build_intake_from_args("audit", ["x"], bad, lang="en")


def test_custom_audience_from_args():
    got = build_intake_from_args("drafting", ["x"], "lens=custom:regulators", lang="en")
    assert got["audience"]["lens"] == ["custom:regulators"]


# @S-intake-008
def test_old_audience_normalized():
    from ant_peer_review.intake import normalize_audience
    assert normalize_audience({"expertise": "expert", "role": None}) == {
        "expertise": ["expert"], "role": [], "lens": [], "trust": [], "purpose": []}


# @S-intake-002
def test_ctrl_d_with_nothing_entered_ends_the_intake():
    import pytest
    with pytest.raises(EOFError):          # it used to ask for a target again, forever
        collect_targets(ScriptedIO([]), t)



# @S-intake-015
def test_long_pasted_line_is_text_not_a_crash():
    from ant_peer_review.intake import classify_target
    line = "深度學習中，神經網絡權重通常靠梯度下降調整。" * 10 + " https://blog.example/post/"
    assert len(line.encode()) > 255
    assert classify_target(line) == {"kind": "text", "value": line}
    io = ScriptedIO([line, "/done"])
    assert collect_targets(io, T("zh-TW")) == [{"kind": "text", "value": line}]


# @S-intake-015
def test_slug_of_a_long_line_and_one_path_check():
    import re
    from pathlib import Path
    from ant_peer_review.cli import slug_for
    line = "深度學習中，神經網絡權重通常靠梯度下降調整。" * 10 + " https://blog.example/post/"
    assert slug_for(line) == line[:40]
    src = Path(__file__).parents[1] / "src" / "ant_peer_review"
    direct = re.compile(r"Path\([^()]*\)(?:\.expanduser\(\))?\.exists\(")
    hits = [f"{f.relative_to(src)}:{i}" for f in src.rglob("*.py")
            for i, l in enumerate(f.read_text().splitlines(), 1) if direct.search(l)]
    assert hits == [], f"check typed paths with intake.existing_path: {hits}"
