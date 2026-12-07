import json
import re
from pathlib import Path

import pytest

from ant_peer_review import cli
from ant_peer_review.store import Store
from ant_peer_review.ui import ScriptedIO
from ant_peer_review.workspace import list_runs

LOCALES = Path(__file__).resolve().parents[1] / "src" / "ant_peer_review" / "locales"
DASHES = re.compile(r"[—–―]")


# @S-writing-gate-022
@pytest.mark.parametrize("raw, want", [
    ("警示（不否決）", "警示 (不否決)"),
    ("| 嚴重事實錯誤（幻覺） |", "| 嚴重事實錯誤 (幻覺) |"),
    ("分享（Share）— 別人的文章", "分享 (Share)，別人的文章"),
    ("2020–2025 年", "2020-2025 年"),
    ("| a | — |", "| a | - |"),
    ("—", "-"),
    ("▋重點", "重點"),
    ("（ 說明 ）、（甲）（乙）", "(說明)、(甲)(乙)"),
    ("見附件（三）。", "見附件 (三)。"),
    ("**（重要）**內容", "**(重要)**內容"),
    ("A — B", "A, B"),
    ("— 開頭", "開頭"),
    ("結尾 —", "結尾"),
    ("比較「原文」（說明）", "比較「原文」(說明)"),
    ("「引文」— 說明", "「引文」，說明"),
    ("網址（https://x.example/a）在此", "網址 (https://x.example/a) 在此"),
])
def test_tidy_parentheses_and_dashes(raw, want):
    from ant_peer_review.tidy import tidy
    assert tidy(raw) == want
    assert tidy(want) == want


# @S-writing-gate-022
@pytest.mark.parametrize("kept, gap", [
    ("「原文（括號）——引述」", ""),       # an opening quote needs no space before it
    ("“他說（大意）—好”", ""),
    ("`a（b）—c`", " "),                   # code and a URL do
    ("```\n代碼（x）— y\n```", " "),
    ("https://x.example/a(b)", " "),
])
def test_tidy_leaves_quotes_code_and_urls(kept, gap):
    from ant_peer_review.tidy import tidy
    assert tidy(kept) == kept
    assert tidy("前文（甲）" + kept) == "前文 (甲)" + gap + kept


# @S-writing-gate-023
def test_locales_hold_no_full_width_parentheses_or_dashes():
    from ant_peer_review.tidy import tidy
    bad = []
    for f in sorted(LOCALES.glob("*.json")):
        for k, v in json.loads(f.read_text(encoding="utf-8")).items():
            if re.search(r"[（）]", v) or DASHES.search(v) or tidy(v) != v:
                bad.append(f"{f.name}:{k}: {v}")
    assert not bad, "\n".join(bad[:20]) + f"\n... {len(bad)} in all"


# @S-writing-gate-024
def test_every_system_prompt_asks_for_plain_words_and_half_width_parentheses(monkeypatch):
    import inspect
    from ant_peer_review import deliver, prompts, readers, share
    rules = prompts.SHARED_RULES.format(lang_name="Traditional Chinese as used in Taiwan")
    for want in ("stock phrase", "no dashes", "a claim nobody made", "triad", "rhetorical questions",
                 "half-width parentheses with one space outside", "keeps the article's punctuation"):
        assert want in rules, want
    builders = [n for n in dir(prompts) if n.endswith("_system")]
    assert len(builders) >= 8, builders
    lacking = [n for n in builders if "SHARED_RULES" not in inspect.getsource(getattr(prompts, n))]
    assert not lacking, lacking
    # evaluation text written outside prompts.py: share analysis, reader views, the summary
    assert prompts.PLAIN_RULES in share.ANALYSIS_SYSTEM.format(language="zh-TW")
    assert prompts.PLAIN_RULES in readers.READER_SYSTEM.format(language="zh-TW")
    seen = {}

    from ant_peer_review.backends.base import BackendError

    class Spy:
        def run(self, model, **kw):
            seen.update(kw)
            raise BackendError("stop")
    deliver.summarize(Spy(), "opus", {"total": 1, "grade": "A", "scores": {}, "red_lines": {},
                                       "findings": []}, "zh-TW")
    assert prompts.PLAIN_RULES in seen.get("system", ""), seen.get("system")


# ---- every evaluation report goes through the fix-up; the user's text and posts do not ----
MARK = "（註）— 尾"
TEXT = "某公司宣布漲價，下週生效。這是一段比較長的文章內容，用來測試分享與審查的輸出。"


def _inject(monkeypatch, cls):
    """Model text with full-width parentheses and a dash in every free-text string."""
    real = cls.run

    def add(v):
        if isinstance(v, dict):
            return {k: add(x) for k, x in v.items()}
        if isinstance(v, list):
            return [add(x) for x in v]
        if isinstance(v, str) and len(v) > 12 and "\n" not in v and (" " in v.strip()
                                                                       or re.search("[\u4e00-\u9fff]{6}", v)):
            return v + MARK
        return v

    def run(self, model, **kw):
        res = real(self, model, **kw)
        res.data = add(res.data)
        return res
    monkeypatch.setattr(cls, "run", run)


EVAL = re.compile(r"^(06-report\.v\d+\.md|review\.md|readers(\.[\w-]+)?\.md|share-analysis\.md)$")
USER = re.compile(r"^(07-revision/(A|B)\.md|share-[a-z]+-[a-z]+\.md|reply.*\.md|00-response\.md)$")


def _files(run):
    return {str(p.relative_to(run.root)): p.read_text(encoding="utf-8") for p in run.root.rglob("*.md")}


def _check(files, need):
    from ant_peer_review.tidy import SHIELD, tidy
    evals = {k: v for k, v in files.items() if EVAL.match(k)}
    assert set(need) <= set(evals), sorted(files)
    assert any("(註)" in v for v in evals.values()), "the injected text never reached a report"
    for name, text in evals.items():
        assert tidy(text) == text, name
        view = SHIELD.sub(" ", text)
        assert not re.search(r"[（）—–―]", view), (name, re.findall(r".{20}[（）—–―].{5}", view)[:3])
    # the writing gate may still edit these (its dash rule), but never to half-width parentheses
    return [k for k, v in files.items() if USER.match(k) and "（註）" in v]


# @S-writing-gate-022
def test_every_evaluation_report_of_an_audit_is_tidied(tmp_path, monkeypatch):
    from ant_peer_review.backends.fake import FakeBackend
    _inject(monkeypatch, FakeBackend)
    store = Store(tmp_path / "home")
    cli.main(["new", "--yes", "--backend", "fake", "--lang", "zh-TW", "--purpose", "audit",
              "--target", TEXT, "--no-render"], io=ScriptedIO(), store=store)
    kept = _check(_files(list_runs(store.runs_dir)[-1]), ["06-report.v1.md"])
    assert "07-revision/B.md" in kept       # the rewritten article keeps its own punctuation


# @S-writing-gate-022
def test_every_evaluation_report_of_a_share_is_tidied(env, monkeypatch):
    import test_share as TS
    _inject(monkeypatch, TS.CountingFake)
    cli.main(["new", "--yes", "--backend", "fake", "--lang", "zh-TW", "--purpose", "share",
              "--target", TEXT, "--platform", "x,facebook"], io=TS.NoAskIO(), store=env)
    run = list_runs(env.runs_dir)[-1]
    assert cli.main(["decide", run.id, "--yes"], io=TS.NoAskIO(), store=env) == 0
    _check(_files(run), ["06-report.v1.md", "review.md", "readers.md"])


@pytest.fixture
def env(tmp_path, monkeypatch):
    """test_share's offline setup: its counting fake backend and no network."""
    import test_share as TS
    from test_cli import OfflineCrawler
    from ant_peer_review.store import Config
    TS.CountingFake.calls = []
    monkeypatch.setattr(cli, "get_backend", lambda name: TS.CountingFake())
    monkeypatch.setattr(cli, "make_feed_crawler", lambda store: OfflineCrawler())
    store = Store(tmp_path / "home")
    store.save_config(Config())
    return store
