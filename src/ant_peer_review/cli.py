"""ant-peer-review command line."""
from __future__ import annotations

import argparse
import re
import shutil
import sys
from datetime import datetime

from . import __version__
from .backends.base import get_backend
from .articles import article_key, feed_of, latest_feed_run, oldest_first, reviewed_articles
from .decision import Postponed, run_decision
from .i18n import T
from .intake import (STATUS_PURPOSES, ask_audience, check_source_status, status_fields, ask_fact_sources, ask_output_langs,
                     ask_purpose, ask_share, ask_source_status, build_intake_from_args,
                     collect_targets, parse_share)
from .jsonio import read_json, read_jsonl, write_json
from .lessons import add_lesson, all_lessons, archive_lesson, lessons_for, promote_if_repeated
from .onboarding import banner, choose_backend, choose_lang, choose_models, effective_models, first_use
from .pipeline import Ctx, run_pipeline
from .refresh import factcheck_continue
from .store import BACKENDS, LANGS, Config, Store
from .ui import (END_TOKENS, IO, ConsoleIO, ask_text, checkbox, confirm, dim, info, prompt,
                 question, radio, section)
from .workspace import PHASES, RUNNING, Run, create_run, list_runs, unfinished_runs

EXIT_OK, EXIT_PAUSED, EXIT_USAGE, EXIT_INTERRUPTED = 0, 3, 2, 130


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ant-peer-review",
                                description="Multi-model article drafting and audit workflow.")
    p.add_argument("--version", action="version", version=__version__)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--models", help="one-off reviewer list, e.g. opus,fable (not saved)")
    common.add_argument("--backend", choices=BACKENDS + ["fake"], help="one-off backend")
    common.add_argument("--lang", choices=LANGS, help="one-off interface language")
    common.add_argument("--yes", "-y", action="store_true",
                        help="non-interactive: accept defaults, never prompt")
    sub = p.add_subparsers(dest="cmd")

    n = sub.add_parser("new", parents=[common], help="start a new run (default command)")
    n.add_argument("--purpose", choices=["audit", "drafting", "share"])
    n.add_argument("--output-lang", help="languages to write the delivered text in: en, zh-TW, "
                   "zh-CN, comma-separated (default: --lang); US English, Taiwan, mainland usage")
    n.add_argument("--platform", help="share: facebook,threads,instagram,x,linkedin,line (default: facebook)")
    n.add_argument("--angle", help="share: comment (default; reuse, extend or critique the "
                   "article) or distill (no names; the underlying logic, developed on your own)")
    n.add_argument("--no-credit", action="store_true",
                   help="share, distill: no source line at the end of the posts (default: one)")
    n.add_argument("--credit", action="store_true", help=argparse.SUPPRESS)  # the old opt-in
    n.add_argument("--stance", help="share: recommend (default), extend, reserved, rebut")
    n.add_argument("--take", help="share: your own experience or view, the only one the posts may use")
    n.add_argument("--share-style", help="share: e.g. x=summary+pick,linkedin=insight "
                                         "(default: your voice's most used style)")
    n.add_argument("--source-status", help="audit, share: public (default), preprint, under_review "
                   "(a manuscript sent to you to review) or embargoed")
    n.add_argument("--confidential-ok", action="store_true",
                   help="under_review or embargoed: the editor or the author allowed an outside AI service")
    n.add_argument("--target", action="append", default=[], help="URL, path or text (repeat)")
    n.add_argument("--audience", help="e.g. expertise=expert+scholar,purpose=trend,lens=custom:regulators "
                        "(several values per layer joined with +)")
    n.add_argument("--brand", help="brand name for the Style Guide")
    n.add_argument("--context", help="trusted note for the reviewers, text or a file: the source "
                   "(e.g. an RSS feed that strips punctuation) or the setting; not part of the piece")
    n.add_argument("--no-revision", action="store_true",
                   help="review only: stop at the report, no revision plans or decision")
    n.add_argument("--weights", help="e.g. macro=30,accuracy=40,micro=10,impact=20")
    n.add_argument("--academic", action="store_true",
                   help="also verify DOIs and arXiv ids against doi.org, Crossref and arXiv")
    n.add_argument("--archive-on-block", action="store_true",
                   help="when a site refuses us (403 or a bot challenge), read its Wayback copy")
    n.add_argument("--no-render", action="store_true",
                   help="never use the headless browser for JavaScript-rendered pages")
    n.add_argument("--feed-limit", type=int, default=None,
                   help="for an RSS/Atom target: review the newest N articles, one run each "
                        "(default 1 with --yes)")

    vo = sub.add_parser("voice", parents=[common],
                        help="learn your voice on a platform from your past posts, or list voices")
    vo.add_argument("platform", help="x, facebook, threads, instagram, linkedin, line, or list")

    mo = sub.add_parser("more", parents=[common],
                        help="pick more articles from an earlier run's feed, with its intake answers")
    mo.add_argument("run", nargs="?", help="default: the latest run made from a feed")
    mo.add_argument("--feed-limit", type=int, default=None,
                    help="with --yes: review the newest N articles (default 1)")

    r = sub.add_parser("resume", parents=[common], help="continue a run")
    r.add_argument("run")
    rr = sub.add_parser("rerun", parents=[common], help="redo a run from a phase")
    rr.add_argument("run")
    rr.add_argument("--from", dest="phase", choices=PHASES, required=True)

    f = sub.add_parser("factcheck", parents=[common], help="retry unfinished fact checks")
    f.add_argument("run")
    f.add_argument("--continue", dest="cont", action="store_true", required=True)
    f.add_argument("--finalize", action="store_true",
                   help="with --yes: finalize instead of saving for later")

    d = sub.add_parser("decide", parents=[common], help="rule red lines and adopt a plan")
    d.add_argument("run")
    d.add_argument("--choice", choices=["A", "B", "manual"])
    d.add_argument("--rule", action="append", default=[], help="red_line=confirmed|dismissed")
    d.add_argument("--file", help="your own final file for --choice manual")
    d.add_argument("--reply", help="reply styles to write: all (default), none, or a comma list of "
                                   "appreciative,empathetic,pragmatic,socratic,critical")
    readers_help = ("share runs: reader weights, e.g. public=25,beginner=30,expert=30,business=15 "
                    "(default: proposed from the topic's stage; asked unless --yes)")
    d.add_argument("--readers", help=readers_help)

    dl = sub.add_parser("deliver", parents=[common],
                        help="write review.md and the replies again for a decided run")
    dl.add_argument("run")
    dl.add_argument("--reply", help="as for decide (default all)")
    dl.add_argument("--readers", help=readers_help)
    dl.add_argument("--fresh-analysis", action="store_true",
                    help="share runs: analyse the article again instead of reusing share-analysis.json")

    c = sub.add_parser("config", parents=[common], help="change saved settings")
    c.add_argument("what", choices=["models", "backend", "lang", "show"])

    ls = sub.add_parser("lessons", parents=[common], help="user lessons")
    ls.add_argument("action", choices=["new", "list", "archive"])
    ls.add_argument("arg", nargs="?", help="title for new, id for archive")
    ls.add_argument("--area", default="")
    ls.add_argument("--cause")
    ls.add_argument("--rule", dest="lrule")
    ls.add_argument("--enforced")
    ls.add_argument("--archived", action="store_true")

    rc = sub.add_parser("recheck", parents=[common],
                        help="check an author's revised version against a run's findings")
    rc.add_argument("--source-status", help="for a run saved without one: public, preprint, "
                    "under_review or embargoed")
    rc.add_argument("--confidential-ok", action="store_true",
                    help="under_review or embargoed: the editor or the author allowed an outside AI service")
    rc.add_argument("run")
    rc.add_argument("--target", required=True, help="the revised version: URL, path or text")
    rc.add_argument("--response", help="file with the author's reply (read only after gate 1)")
    rs = sub.add_parser("runs", parents=[common], help="list runs and their status")
    rs.add_argument("--summary", action="store_true", help="one row per run: score, grade, red lines")
    rs.add_argument("--format", choices=["md", "csv"], default="md")
    rs.add_argument("--out", help="write the summary to this file instead of the screen")
    return p


def find_run(store: Store, ref: str) -> Run:
    runs = list_runs(store.runs_dir)
    if ref == "latest" and runs:
        return runs[-1]
    exact = [r for r in runs if r.id == ref]
    if exact:
        return exact[0]
    pref = [r for r in runs if r.id.startswith(ref)]
    if len(pref) == 1:
        return pref[0]
    raise SystemExit(f"run not found or ambiguous: {ref}")


def slug_for(target: str) -> str:
    """A short readable name for the run folder from its first target."""
    from pathlib import Path
    from urllib.parse import urlsplit
    s = target.strip()
    if re.match(r"https?://", s, re.I):
        u = urlsplit(s)
        last = [p for p in u.path.split("/") if p][-1:] or [""]
        return f"{u.hostname or 'url'} {Path(last[0]).stem}".strip()
    first = s.splitlines()[0] if s else "run"
    looks_like_path = "\n" not in s and " " not in s and ("/" in s or "\\" in s)
    from .intake import existing_path
    if len(s) < 4096 and (looks_like_path or existing_path(s)):
        return Path(s).stem or Path(s).name
    return first.lstrip("#").strip()[:40] or "run"


def make_feed_crawler(store: Store):
    from .pipeline import make_crawler
    return make_crawler(store)


MAX_RUNS_WITHOUT_ASKING = 3
FEED_PAGE_SIZE = 10


def split_feeds(io: IO, t: T, intake: dict, store: Store, *, interactive: bool,
                limit: int | None, reviewers: int = 2, peeks: dict | None = None) -> list[dict]:
    """Turn each RSS/Atom URL into chosen articles; every article becomes its own intake.
    Non-feed targets stay together in one intake, as before. Pages fetched on the way
    are kept in peeks (url -> body) for the content analysis."""
    from .sources.crawler import FetchError
    from .sources.feeds import FEED_TYPES, parse_feed
    crawler = make_feed_crawler(store)
    seen = reviewed_articles(store.runs_dir)
    plain, articles = [], []
    for tgt in intake["targets"]:
        if tgt["kind"] != "url":
            plain.append(tgt)
            continue
        try:
            res = crawler.fetch(tgt["value"])
        except FetchError:
            plain.append(tgt)  # the sources phase reports the failure
            continue
        if res.content_type not in FEED_TYPES:
            if peeks is not None:
                peeks[tgt["value"]] = res.body
            plain.append(tgt)
            continue
        try:
            items = parse_feed(res.body)
        except ValueError:
            plain.append(tgt)
            continue
        if interactive:
            items = oldest_first(items)
            opts = []
            for i, it in enumerate(items):
                label = it["title"] + (f"  ({it['date']})" if it["date"] else "")
                if past := seen.get(article_key(it["link"])):
                    p = past[-1]
                    label += "  " + t("feed.reviewed", date=p["date"], total=p["total"] or "—",
                                      grade=t("report.grade." + p["grade"]) if p["grade"] else "—")
                opts.append((str(i), label))
            n_seen = sum(1 for it in items if article_key(it["link"]) in seen)
            picked = [items[int(i)] for i in checkbox(
                io, t, t("feed.pick", n=len(items)), opts, [], min_selected=1,
                page_size=FEED_PAGE_SIZE, status=t("feed.status", n=len(items), done=n_seen))]
            if len(picked) > MAX_RUNS_WITHOUT_ASKING:
                io.say(info(t("feed.scale", n=len(picked), m=reviewers,
                              calls=2 * reviewers + 3)))
                if not confirm(io, t, t("feed.scale_confirm"), default=False):
                    picked = []
        else:
            picked = items[:max(1, limit or 1)]
            io.say(info(t("feed.picked", n=len(picked), total=len(items))))
        for it in picked:
            art = {"kind": "feed_item", "value": it["link"], "title": it["title"],
                   "html": it["html"], "feed": tgt["value"]}
            if past := seen.get(article_key(it["link"])):
                art["previous_runs"] = [p["run"] for p in past]
            articles.append(art)
    out = [dict(intake, targets=plain)] if plain else []
    out += [dict(intake, targets=[a]) for a in articles]
    return out


def parse_weights(s: str | None) -> dict | None:
    if not s:
        return None
    out = {}
    for part in s.split(","):
        k, _, v = part.partition("=")
        out[k.strip()] = int(v)
    if sum(out.values()) != 100:
        raise SystemExit("--weights must sum to 100")
    return out


def load_cfg(args, io: IO, store: Store) -> Config:
    if getattr(args, "yes", False):
        cfg = store.load_config()
        if not cfg.configured:
            store.save_config(cfg)
    else:
        cfg = first_use(io, store, get_backend)
    if args.lang:
        cfg.lang = args.lang
    return cfg


def make_ctx(args, io: IO, store: Store, cfg: Config, *, models=None, backend=None,
             lang=None) -> Ctx:
    backend_name = backend or args.backend or cfg.backend
    options = {"weights": parse_weights(getattr(args, "weights", None))}
    if getattr(args, "archive_on_block", False):
        options["archive_on_block"] = True  # D-0001: consent given up front
    if getattr(args, "no_render", False):
        options["renderer"] = None  # D-0001: the user turned the browser off
    return Ctx(io=io, store=store, cfg=cfg, backend=get_backend(backend_name),
               models=models or effective_models(cfg, args.models), lang=lang or cfg.lang,
               interactive=not args.yes, options=options)


def run_ctx(args, io: IO, store: Store, cfg: Config, run: Run, phase: str = "") -> Ctx:
    """A resumed run uses the models/backend/lang recorded at creation (N-run-workspace-001).
    Its calls are metered into the run's costs.jsonl (S-run-workspace-007)."""
    from .backends.meter import Meter
    models, backend, lang = run.settings()
    ctx = make_ctx(args, io, store, cfg, models=models, backend=backend,
                   lang=args.lang or lang)
    ctx.backend = Meter(ctx.backend, run, phase)
    return ctx


def finish(status: str) -> int:
    return {"done": EXIT_OK, "paused": EXIT_PAUSED, "unreviewable": EXIT_PAUSED,
            "interrupted": EXIT_INTERRUPTED}[status]


def _delete_menu(io: IO, t: T, pending: list[Run]) -> None:
    """Tick unfinished runs (or all of them), then delete the ticked ones after one y/N."""
    def label(r: Run) -> str:
        live = any(r.status(p) == RUNNING for p in PHASES)
        return f"{r.id} ({r.first_incomplete()}{' · ' + t('run.running') if live else ''})"
    ids = checkbox(io, t, t("run.delete_which"), [(r.id, label(r)) for r in pending], [],
                   select_all=True, page_size=10)
    picked = [r for r in pending if r.id in ids]
    if not picked:
        return
    n = sum(1 for r in picked for p in r.root.rglob("*") if p.is_file())
    q = t("run.delete_confirm", run=picked[0].id, n=n) if len(picked) == 1 else \
        t("run.delete_many_confirm", k=len(picked), n=n, runs=", ".join(r.id for r in picked))
    if not confirm(io, t, q, default=False):
        return
    for r in picked:
        if r.path("state.json").is_file() and r.is_finished():   # finished elsewhere meanwhile
            io.say(t("run.delete_skipped_finished", run=r.id))
            continue
        try:
            shutil.rmtree(r.root)
        except OSError as e:          # one run that cannot go does not keep the rest
            io.say(t("run.delete_failed", run=r.id, error=e, path=r.root))
        else:
            io.say(t("run.deleted", run=r.id))


def cmd_new(args, io: IO, store: Store, cfg: Config) -> int:
    t = T(cfg.lang)
    if not args.yes and not args.target:
        while pending := unfinished_runs(store.runs_dir):
            io.say(section(t("run.resume_found")))
            opts = []
            for r in pending[-5:]:
                opts.append((f"c:{r.id}", t("run.resume.continue", run=r.id,
                                            phase=r.first_incomplete())))
            opts.append(("delete", t("run.resume.delete")))
            opts.append(("new", t("run.resume.new")))
            choice = radio(io, t, t("run.resume_choice"), opts, default="new")
            if choice == "delete":
                _delete_menu(io, t, pending)
                continue
            if choice.startswith("c:"):
                run = find_run(store, choice[2:])
                ctx = run_ctx(args, io, store, cfg, run)
                io.say(banner(ctx.t, ctx.models))
                return finish(run_pipeline(run, ctx))
            break
    ctx = make_ctx(args, io, store, cfg)
    io.say(banner(ctx.t, ctx.models))
    if args.target or args.yes:
        status = args.source_status
        if status is None and not args.yes and (args.purpose or "audit") in STATUS_PURPOSES:
            status = ask_source_status(io, ctx.t, args.purpose or "audit")   # S-intake-016
            if status is None:
                return EXIT_USAGE
        try:
            share = parse_share(args.platform, args.stance, args.take, args.share_style,
                                store.home, args.angle, not args.no_credit) \
                if args.purpose == "share" else None
            from .outlang import parse as parse_langs
            intake = build_intake_from_args(args.purpose or "audit", args.target, args.audience,
                                            lang=ctx.lang, academic=args.academic, share=share,
                                            output_langs=parse_langs(args.output_lang, ctx.lang),
                                            source_status=status,
                                            confidential_ok=args.confidential_ok
                                            or (status != args.source_status))
        except ValueError as e:
            io.say(f"error: {e}")
            return EXIT_USAGE
        if args.brand:
            intake["brand"] = args.brand
        apply_run_flags(intake, args)
    else:
        # Ask everything first: leaving midway must not leave an empty run behind.
        return start_runs(io, store, ctx, [apply_run_flags(it, args)
                                           for it in interactive_intakes(io, store, ctx)])
    intakes = split_feeds(io, ctx.t, intake, store, interactive=not args.yes,
                          limit=args.feed_limit, reviewers=len(ctx.models))
    return start_runs(io, store, ctx, intakes)


def apply_run_flags(intake: dict, args) -> dict:
    """--context (S-review-panel-030) and --no-revision (S-cli-021)."""
    from .intake import existing_path
    note = (getattr(args, "context", None) or "").strip()
    if note:
        p = existing_path(note)
        intake["context"] = (p.read_text(encoding="utf-8") if p and p.is_file() else note).strip()
    if getattr(args, "no_revision", False):
        intake["no_revision"] = True
    return intake


def interactive_intakes(io: IO, store: Store, ctx: Ctx) -> list[dict]:
    """Purpose, targets, feed articles, the content checklist, then the audience, fact
    sources and brand, preselected from the checklist."""
    t = ctx.t
    base = {"purpose": ask_purpose(io, t), "targets": collect_targets(io, t), "lang": ctx.lang}
    if base["purpose"] in STATUS_PURPOSES:      # S-intake-016: before the feed and the analysis
        status = ask_source_status(io, t, base["purpose"])
        if status is None:
            return []
        base.update(status_fields(status))
    peeks: dict = {}
    groups = split_feeds(io, t, base, store, interactive=True, limit=None,
                         reviewers=len(ctx.models), peeks=peeks)
    if not groups:
        return []
    flat = [tgt for g in groups for tgt in g["targets"]]
    res = content_analysis(io, ctx, flat, peeks)
    found = [x.get("language") for x in res.get("targets", []) if x.get("language")]
    output_langs = ask_output_langs(io, t, ctx.lang, found[0] if found else None)
    sug = res.get("audience") or {}
    share, brand = None, ""
    if base["purpose"] == "share":
        # The posts are for the user's followers: no audience card or brand to ask; the
        # article's suggested audience still guides the review.
        audience = sug

        def make_voice(platform, posts, allow, deny):
            from .voice import build_voice, save_voice
            v = build_voice(ctx.backend, ctx.models[0], platform, posts, ctx.lang,
                            allow=allow, deny=deny)
            save_voice(store.home, v)
            return v

        share = ask_share(io, t, store.home, make_voice=make_voice)
    else:
        audience = ask_audience(io, t, initial=sug if any(sug.values()) else None)
    fact_sources = ask_fact_sources(io, t, res.get("fact_sources", []))
    if share is None:
        default = res.get("brand", "")
        brand = ask_text(io, t("intake.brand_default", brand=default) if default
                         else t("intake.brand")).strip() or default
    out, i = [], 0
    for g in groups:
        it = dict(g, audience=audience, fact_sources=fact_sources, output_langs=output_langs)
        if share is not None:
            it["share"] = share
        if brand:
            it["brand"] = brand
        if res.get("targets"):
            n = len(g["targets"])
            it["analysis"] = {k: res[k] for k in ("model", "genre", "topic", "notes") if k in res}
            it["analysis"].update(targets=res["targets"][i:i + n],
                                  sampling=res["sampling"][i])
            i += n
        out.append(it)
    return out


def content_analysis(io: IO, ctx: Ctx, targets: list[dict], peeks: dict) -> dict:
    from .analysis import analyse, checklist
    from .backends.base import BackendError
    io.say(section(ctx.t("analysis.title")))
    try:
        res = analyse(targets, peeks, ctx.backend, ctx.models, ctx.lang,
                      seed=datetime.now().strftime("%Y%m%d%H%M"))
    except BackendError as e:
        res = getattr(e, "partial", {})
        io.say("  " + ctx.t("analysis.skipped", reason=str(e)[:200]))
    if res.get("targets"):
        for line in checklist(ctx.t, res):
            io.say(line)
    if res.get("model"):
        io.say(dim("  " + ctx.t("analysis.preselected")))
    return res


def start_runs(io: IO, store: Store, ctx: Ctx, intakes: list[dict]) -> int:
    if not intakes:
        io.say(ctx.t("feed.nothing"))
        return EXIT_OK
    runs = []
    for it in intakes:
        first = it["targets"][0]
        slug = first.get("title") or slug_for(first["value"])
        run = create_run(store.runs_dir, slug, models=ctx.models, backend=ctx.backend.name,
                         lang=ctx.lang)
        io.say(ctx.t("run.created", path=str(run.root)))
        write_json(run.path("00-intake.json"), it)
        run.mark("intake", "done")  # answered before the folder existed
        runs.append(run)
    worst = "done"
    for run in runs:
        status = run_pipeline(run, ctx)
        if status == "interrupted":
            return finish(status)
        if status == "paused":
            worst = "paused"
    return finish(worst)


def cmd_more(args, io: IO, store: Store, cfg: Config) -> int:
    """Pick more articles from an earlier run's feed, with that run's intake answers."""
    t = T(cfg.lang)
    base = find_run(store, args.run) if args.run else latest_feed_run(store.runs_dir)
    if base is None or not feed_of(base):
        io.say(t("more.no_feed", run=base.id if base else "—"))
        return EXIT_USAGE
    ctx = make_ctx(args, io, store, cfg)
    io.say(banner(ctx.t, ctx.models))
    intake = dict(read_json(base.path("00-intake.json")),
                  targets=[{"kind": "url", "value": feed_of(base)}])
    intakes = split_feeds(io, ctx.t, intake, store, interactive=not args.yes,
                          limit=args.feed_limit, reviewers=len(ctx.models))
    return start_runs(io, store, ctx, intakes)


def cmd_resume(args, io, store, cfg) -> int:
    run = find_run(store, args.run)
    ctx = run_ctx(args, io, store, cfg, run)
    io.say(banner(ctx.t, ctx.models))
    return finish(run_pipeline(run, ctx))


def cmd_rerun(args, io, store, cfg) -> int:
    run = find_run(store, args.run)
    run.rerun_from(args.phase)
    if args.phase in ("review",):
        for p in run.path("03-reviews").glob("*.json"):
            p.unlink()
    if args.phase in ("review", "debate"):
        for p in run.path("04-debate").glob("*.json") if run.path("04-debate").exists() else []:
            p.unlink()
    return cmd_resume(args, io, store, cfg)


def cmd_factcheck(args, io, store, cfg) -> int:
    run = find_run(store, args.run)
    ctx = run_ctx(args, io, store, cfg, run, "factcheck")
    if args.yes:
        from .factcheck import pick_checker, run_checks
        from .refresh import finalize_factcheck
        from .review import load_records
        reviews = load_records(run, "03-reviews")
        active = [m for m in ctx.models if reviews.get(m, {}).get("status") == "ok"]
        s = run_checks(run, ctx.backend, pick_checker(ctx.models, active), ctx.lang, say=io.say)
        io.say(ctx.t("fc.summary", done=s["done"], total=s["total"], left=s["left"],
                     reasons=", ".join(f"{k} {v}" for k, v in s["reasons"].items())))
        if s["left"] and not args.finalize:
            io.say(ctx.t("fc.resume_hint", run=run.id))
            return EXIT_PAUSED
        status, meta = finalize_factcheck(run, ctx.models, cfg.grade_thresholds, ctx.lang)
        io.say(ctx.t(f"fc.{status}", v=(meta or {}).get("version", 0), run=run.id))
        return EXIT_OK
    status = factcheck_continue(run, ctx.backend, ctx.models, cfg.grade_thresholds,
                                ctx.lang, io)
    return EXIT_PAUSED if status == "later" else EXIT_OK


def cmd_decide(args, io, store, cfg) -> int:
    run = find_run(store, args.run)
    ctx = run_ctx(args, io, store, cfg, run, "decision")
    rulings = {}
    for r in args.rule:
        k, _, v = r.partition("=")
        if v not in ("confirmed", "dismissed"):
            io.say("error: --rule needs red_line=confirmed|dismissed")
            return EXIT_USAGE
        rulings[k] = v
    try:
        styles = parse_styles(args.reply)
        run_decision(None if args.yes else io, run, store, models=ctx.models, lang=ctx.lang,
                     thresholds=cfg.grade_thresholds, min_repeats=cfg.style_guide_min_repeats,
                     choice=args.choice, rulings=rulings, manual_path=args.file,
                     backend=ctx.backend, reply_styles=styles, readers_spec=args.readers)
    except ValueError as e:
        io.say(f"error: {e}")
        return EXIT_USAGE
    except Postponed:
        io.say(ctx.t("decide.postponed", run=run.id))
        return EXIT_OK
    run.mark("decision", "done")
    io.say(ctx.t("run.done", path=str(run.root)))
    if feed_of(run):
        io.say(ctx.t("run.more_hint", run=run.id))
    return EXIT_OK


def parse_styles(value: str | None) -> list[str] | None:
    """None = ask or all; 'all'; 'none'; or a comma list. ValueError on an unknown style."""
    from .deliver import STYLES
    if value is None:
        return None
    if value.strip() in ("all", ""):
        return list(STYLES)
    if value.strip() == "none":
        return []
    picked = [s.strip() for s in value.split(",") if s.strip()]
    bad = [s for s in picked if s not in STYLES]
    if bad:
        raise ValueError(f"unknown reply style(s): {', '.join(bad)}; choose from {STYLES}")
    return [s for s in STYLES if s in picked]


def cmd_deliver(args, io, store, cfg) -> int:
    from .deliver import STYLES, deliver
    run = find_run(store, args.run)
    ctx = run_ctx(args, io, store, cfg, run, "decision")
    if not run.path("08-decision.json").exists():
        io.say(ctx.t("deliver.undecided", run=run.id))
        return EXIT_USAGE
    try:
        styles = parse_styles(args.reply)
        if args.readers:
            from .readers import ensure_mix
            ensure_mix(run, ctx.backend, ctx.models, ctx.lang, spec=args.readers)
    except ValueError as e:
        io.say(f"error: {e}")
        return EXIT_USAGE
    deliver(run, ctx.backend, ctx.models, ctx.lang, cfg.grade_thresholds,
            list(STYLES) if styles is None else styles, say=io.say, home=store.home,
            fresh_analysis=args.fresh_analysis)
    return EXIT_OK


def cmd_voice(args, io, store, cfg) -> int:
    """Paste past posts (--- between them, /done to end); one call describes the voice."""
    from .platforms import load_platforms
    from .voice import PLATFORMS, build_voice, collect_posts, load_voice, save_voice
    t = T(cfg.lang)
    plats = load_platforms(store.home)
    if args.platform == "list":
        for p in PLATFORMS:
            v = load_voice(store.home, p)
            io.say(f"  {plats[p]['name']:<10} " + (t("voice.row", n=v["posts"],
                   date=v.get("updated_at", "")[:10]) if v else "—"))
        return EXIT_OK
    if args.platform not in PLATFORMS:
        io.say(f"error: platform must be one of {', '.join(PLATFORMS)} or list")
        return EXIT_USAGE
    posts, allow, deny = collect_posts(io, t, plats[args.platform]["name"])
    if not posts:
        io.say(t("voice.none"))
        return EXIT_USAGE
    ctx = make_ctx(args, io, store, cfg)
    v = build_voice(ctx.backend, ctx.models[0], args.platform, posts, ctx.lang,
                    allow=allow, deny=deny)
    path = save_voice(store.home, v)
    io.say(t("voice.saved", platform=plats[args.platform]["name"], n=len(posts), path=str(path)))
    io.say("  " + v["description"])
    return EXIT_OK


def cmd_config(args, io, store, cfg) -> int:
    if args.what == "show":
        io.say(store.config_path.read_text() if store.config_path.exists() else "(no config)")
        return EXIT_OK
    if args.what == "models":
        choose_models(io, cfg, get_backend(args.backend or cfg.backend))
    elif args.what == "backend":
        choose_backend(io, cfg)
    else:
        choose_lang(io, cfg)
    store.save_config(cfg)
    io.say(T(cfg.lang)("setup.saved", path=str(store.config_path)))
    io.say(banner(T(cfg.lang), cfg.models))
    return EXIT_OK


def cmd_lessons(args, io, store, cfg) -> int:
    t = T(cfg.lang)
    if args.action == "list":
        for ls in (lessons_for(store, args.area) if args.area else all_lessons(store)):
            io.say(f"{ls['id']}  [{ls['area']}]  {ls['title']}  — {ls['rule']}")
        return EXIT_OK
    if args.action == "archive":
        archive_lesson(store, args.arg)
        return EXIT_OK
    if not args.arg:
        io.say('error: lessons new "<title>"')
        return EXIT_USAGE
    area = args.area or ("" if args.yes else io.ask(t("lessons.area") + " ").strip())
    cause = args.cause or ("" if args.yes else io.ask(t("lessons.cause") + " ").strip())
    rule = args.lrule or ("" if args.yes else io.ask(t("lessons.rule") + " ").strip())
    enforced = args.enforced or ("judgment" if args.yes else
                                 io.ask(t("lessons.enforced") + " ").strip() or "judgment")
    lid = add_lesson(store, args.arg, area=area, cause=cause, rule=rule, enforced=enforced,
                     archived=args.archived)
    io.say(t("lessons.added", id=lid))
    if not args.yes:
        promote_if_repeated(io, t, store, lid, area)
    return EXIT_OK


def summary_rows(store: Store) -> list[dict]:
    return [summary_row(r) for r in list_runs(store.runs_dir)]


def summary_row(r) -> dict:
    from .report import latest_version
    intake = read_json(r.path("00-intake.json"), default={})
    first = (intake.get("targets") or [{}])[0]
    title = first.get("title") or (first.get("value", "").strip().splitlines() or [""])[0]
    title = title.lstrip("# ").strip()[:60]
    v = latest_version(r)
    meta = read_json(r.path(f"06-report.v{v}.json"), default={}) if v else {}
    cons = read_json(r.path("05-consensus.json"), default={})
    red = [k for k, s in meta.get("red_lines", {}).items() if s == "confirmed"]
    nxt = r.first_incomplete()
    costs = [x.get("cost_usd") for x in read_jsonl(r.path("costs.jsonl"))] \
        if r.path("costs.jsonl").exists() else []
    spend = {"cost_usd": round(sum(c for c in costs if c), 4),          # S-run-workspace-007
             "minutes": round(sum(p.get("seconds", 0) for p in r.state()["phases"].values()) / 60, 1)}
    if r.state()["phases"]["review"]["status"] == "unreviewable":   # S-review-panel-027
        return {"run": r.id, "title": title, "report": "", "total": "", "grade": "unreviewable",
                "red_lines": "", "findings": "", "next": "review", **spend}
    return {"run": r.id, "title": title, "report": f"v{v}" if v else "",
            "total": meta.get("total", ""), "grade": meta.get("grade", ""),
            "red_lines": " ".join(red), "findings": len(cons.get("findings", []))
            if cons else "", "next": nxt or "done", **spend}


def cmd_recheck(args, io, store, cfg) -> int:
    from pathlib import Path
    from .intake import classify_target
    parent = find_run(store, args.run)
    if not parent.path("05-consensus.json").exists():
        io.say(T(cfg.lang)("recheck.no_findings", run=parent.id))
        return EXIT_USAGE
    models, backend, lang = parent.settings()
    ctx = make_ctx(args, io, store, cfg, models=models, backend=backend, lang=args.lang or lang)
    io.say(banner(ctx.t, ctx.models))
    intake = dict(read_json(parent.path("00-intake.json")))
    if intake.get("purpose") in STATUS_PURPOSES and ("source_status" not in intake
                                                       or args.source_status is not None):  # S-intake-016
        if args.source_status is not None or args.yes:
            try:
                check_source_status(intake["purpose"], args.source_status or "", args.confidential_ok)
            except ValueError as e:
                io.say(f"error: {e}")
                return EXIT_USAGE
            status = args.source_status
        else:
            status = ask_source_status(io, ctx.t, intake["purpose"])
            if status is None:
                return EXIT_USAGE
        intake.update(status_fields(status))
    intake["targets"] = [classify_target(args.target)]
    intake["parent"] = parent.id
    run = create_run(store.runs_dir, f"recheck {parent.id[14:]}", models=ctx.models,
                     backend=ctx.backend.name, lang=ctx.lang)
    io.say(ctx.t("run.created", path=str(run.root)))
    write_json(run.path("00-intake.json"), intake)
    write_json(run.path("02-rubric.json"), read_json(parent.path("02-rubric.json")))
    if args.response:
        from .jsonio import write_text_atomic
        write_text_atomic(run.path("00-response.md"),
                          Path(args.response).expanduser().read_text(encoding="utf-8"))
    run.mark("intake", "done")
    return finish(run_pipeline(run, ctx))


def cmd_runs(args, io, store, cfg) -> int:
    if args.summary:
        import csv
        import io as _io
        rows = summary_rows(store)
        cols = ["run", "title", "report", "total", "grade", "red_lines", "findings", "next",
                "cost_usd", "minutes"]
        if args.format == "csv":
            buf = _io.StringIO()
            w = csv.DictWriter(buf, fieldnames=cols)
            w.writeheader()
            w.writerows(rows)
            text = buf.getvalue()
        else:
            from .report import cell
            lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
            lines += ["| " + " | ".join(cell(row[c]) if c == "title" else str(row[c])
                                        for c in cols) + " |" for row in rows]
            text = "\n".join(lines) + "\n"
        if args.out:
            from pathlib import Path
            from .jsonio import write_text_atomic
            write_text_atomic(Path(args.out), text)
            io.say(T(cfg.lang)("setup.saved", path=args.out))
        else:
            io.say(text.rstrip("\n"))
        return EXIT_OK
    for r in list_runs(store.runs_dir):
        nxt = r.first_incomplete()
        intake = read_json(r.path("00-intake.json"), default={})
        io.say(f"{r.id}  {intake.get('purpose', '?'):8}  "
               + (f"next: {nxt}" if nxt else "done"))
    return EXIT_OK


COMMANDS = {"new": cmd_new, "more": cmd_more, "resume": cmd_resume, "rerun": cmd_rerun,
            "factcheck": cmd_factcheck, "decide": cmd_decide, "deliver": cmd_deliver, "voice": cmd_voice, "config": cmd_config,
            "lessons": cmd_lessons, "runs": cmd_runs, "recheck": cmd_recheck}


def main(argv: list[str] | None = None, *, io: IO | None = None,
         store: Store | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0].startswith("-") and argv[0] not in ("-h", "--help", "--version"):
        argv = ["new"] + argv
    args = build_parser().parse_args(argv)
    io = io or ConsoleIO()
    store = store or Store()
    try:
        cfg = load_cfg(args, io, store)
        return COMMANDS[args.cmd](args, io, store, cfg)
    except (KeyboardInterrupt, EOFError):
        io.say("\n(interrupted)")
        return EXIT_INTERRUPTED


if __name__ == "__main__":
    raise SystemExit(main())
