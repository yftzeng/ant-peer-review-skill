"""P7 report: Markdown health report, versioned, with a linter."""
from __future__ import annotations

import re
from datetime import datetime

from .factcheck import read_ledger, snapshot
from .i18n import T
from .intake import LAYER_KEYS, audience_label, normalize_audience
from .jsonio import read_json, write_json, write_text_atomic
from .tidy import tidy
from .workspace import Run

FIVE = ("anchor", "observation", "standard", "why_it_matters", "action")
UNVERIFIED_CLAIMS = re.compile(r"\b(?:I|we) (?:have )?(?:verified|ran|executed|tested|confirmed "
                               r"by running)\b|我(?:已|們已)?(?:驗證|执行|執行|驗算)過?", re.I)
# Tone rules after K-Dense lint_review: criticise the text, never the author.
TONE_RULES = {
    "abusive wording": re.compile(
        r"\b(?:idiot(?:ic)?|incompetent|ridiculous|nonsense|garbage|lazy|sloppy|clueless|"
        r"amateurish|embarrassing|worthless)\b|愚蠢|白癡|白痴|垃圾|草率|偷懶|外行|丟臉|丢脸|胡扯", re.I),
    "personal attack": re.compile(
        r"\b(?:the\s+)?(?:author|writer)s?\s+(?:do(?:es)?\s+not\s+understand|failed\s+to\s+"
        r"understand|(?:is|are)\s+(?:unaware|careless|dishonest|clueless))\b|"
        r"作者(?:根本|完全)?(?:不懂|不了解|不瞭解|很粗心|不誠實|不诚实)", re.I),
    "impersonation": re.compile(
        r"\b(?:i\s+am\s+(?:the\s+)?(?:editor|publisher)|on\s+behalf\s+of\s+the\s+"
        r"(?:editor|publication))\b|我是(?:總編|总编|編輯|编辑)", re.I),
    "editorial decision": re.compile(
        r"\b(?:i|we)\s+(?:recommend|would\s+recommend|have\s+decided)\s+"
        r"(?:to\s+)?(?:accept|reject)(?:ion|ance)?\b|建議(?:退稿|拒絕刊登)|建议(?:退稿|拒绝刊登)", re.I),
}
PLACEHOLDER = re.compile(r"TODO|TBD|\{\{|\}\}|<placeholder>|\[insert", re.I)


_MD_SPECIAL = re.compile(r"([\\`*_\[\]()!#|~])")



def status_line(t, status: str | None) -> str:
    """S-intake-016: the source's status; a confidential one says it stays unshared."""
    if not status:
        return ""
    line = f"- {t('report.source_status')}: {cell(t('intake.source_status.' + status))}"
    from .intake import CONFIDENTIAL
    return line + (f" — {t('report.source_status.confidential')}" if status in CONFIDENTIAL else "")

def cell(text) -> str:
    """Untrusted text as inert Markdown: HTML escaped, link/image/emphasis syntax escaped."""
    s = "" if text is None else str(text)
    s = s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    s = _MD_SPECIAL.sub(r"\\\1", s)
    return " ".join(s.split())


def source_urls(sources: list[dict]) -> str:
    from .factcheck import norm_url
    out = []
    for s in sources:
        if not norm_url(s.get("url") or ""):
            continue
        u = s["url"].strip().replace("|", "%7C").replace("<", "%3C").replace(">", "%3E") \
            .replace(" ", "%20")
        date = str(s.get("accessed_at", ""))[:10]
        grade = f"[{s['grade']}] " if s.get("grade") in ("A", "B", "C") else ""
        out.append(grade + (f"{u} ({date})" if date else u))
    return " ".join(out)


def ledger_status(t: T, c: dict) -> str:
    """The ledger's status cell: the reason when it could not be verified, else the
    strength of its sources (S-factcheck-ledger-016)."""
    if c["status"] == "cannot_verify":
        return f"{c['status']} ({c['reason']})"
    return c["status"] + (f" · {t('strength.' + c['strength'])}" if c.get("strength") else "")


def unreviewed_lines(t: T, cons: dict) -> list[str]:
    """S-review-panel-032: every article a reviewer refused, so the grade is provisional."""
    if not cons.get("skipped_docs"):
        return []
    return ["", f"**{t('report.unreviewed', n=len(cons['skipped_docs']))}**", ""] + [
        f"- {x['doc']} {cell(x.get('title') or '')} {x.get('url') or ''}".rstrip()
        for x in cons["skipped_docs"]]


def latest_version(run: Run) -> int:
    vs = [int(m.group(1)) for p in run.root.glob("06-report.v*.json")
          if (m := re.match(r"06-report\.v(\d+)\.json$", p.name))]
    return max(vs, default=0)


def lint_report(cons: dict, md: str, flagged_excerpts: list[str]) -> list[str]:
    problems = []
    for f in cons["findings"] + cons["unverified_findings"]:
        for k in FIVE:
            if not str(f.get(k, "")).strip():
                problems.append(f"{f.get('id', '?')}: empty field '{k}'")
        for k in FIVE:
            val = str(f.get(k, ""))
            if UNVERIFIED_CLAIMS.search(val):
                problems.append(f"{f.get('id', '?')}: unsupported verification claim in '{k}'")
            for name, rx in TONE_RULES.items():
                if rx.search(val):
                    problems.append(f"{f.get('id', '?')}: {name} in '{k}'")
        anchor = str(f.get("anchor", ""))
        low = anchor.lower()  # "absence:" / "checked:" are the pre-rename spelling
        if low.startswith(("missing:", "absence:")) and not ("searched:" in low or "checked:" in low):
            problems.append(f"{f.get('id', '?')}: missing item without searched surfaces")
    if PLACEHOLDER.search(md):
        problems.append("placeholder text left in report")
    headings = [ln for ln in md.splitlines() if ln.startswith("#")]
    for ex in flagged_excerpts:
        snippet = ex[:40]
        if snippet and any(snippet in h for h in headings):
            problems.append("flagged untrusted text used in a heading")
    return problems


def sources_rows(t: T, manifest: dict) -> list[str]:
    """The sources table: each document, where it came from and how it was read (D-0001)."""
    out = [f"| {t('report.doc')} | {t('report.origin')} | {t('report.chars')} | {t('report.quality')} |",
           "|---|---|---:|---|"]
    for it in manifest["items"]:
        if it.get("status") != "ok":
            out.append(f"| — | {cell(it.get('value', ''))[:120]} | — | ✗ {it.get('reason', '')} |")
            continue
        for d in it.get("docs", []):
            via = it.get("via", "direct")
            if it.get("warning") == "feed_content_maybe_lossy":
                q = t("report.q.feed_copy")
            elif via != "direct":
                q = t("via." + via) + (f" {it['archived_at']}" if it.get("archived_at") else "")
                if it.get("fell_back_from"):
                    q += f" ← {cell(it['fell_back_from'])}"
            elif it["kind"] in ("url", "feed_item"):
                q = t("report.q.page") + (f" ⚠ {it['warning']}" if it.get("warning") else "")
            else:
                q = t(f"report.q.{it['kind']}")
            out.append(f"| {d['doc']} | {cell(d.get('origin') or d.get('title') or '')[:120]} | "
                       f"{d.get('chars', '')} | {q} |")
    return out


def render(run: Run, cons: dict, *, lang: str, version: int, changelog: list[str]) -> str:
    t = T(lang)
    intake = read_json(run.path("00-intake.json"))
    rubric = read_json(run.path("02-rubric.json"))
    ledger = read_ledger(run)
    scan = read_json(run.path("01-sources/injection-scan.json"), default={"flags": []})
    manifest = read_json(run.path("01-sources/manifest.json"), default={"items": []})
    titles = [d.get("title") or d.get("origin") for it in manifest["items"]
              for d in it.get("docs", [])]
    drafts = sorted(run.path("01-sources").glob("draft.v*.md"))
    if drafts:
        titles = [drafts[-1].read_text(encoding="utf-8").splitlines()[0].lstrip("# ")]
    L = []
    L.append(f"# {t('report.title')} — {cell(titles[0] if titles else run.id)} (v{version})")
    L.append("")
    L.append(f"- {t('report.run')}: `{run.id}`  ·  {datetime.now():%Y-%m-%d %H:%M}")
    L.append(f"- {t('report.purpose')}: {t('intake.purpose.' + intake['purpose'])}")
    if line := status_line(t, intake.get("source_status")):
        L.append(line)
    previous = [r for tgt in intake["targets"] for r in tgt.get("previous_runs", [])]
    if previous:
        L.append(f"- {t('report.rereview', runs=', '.join(f'`{r}`' for r in previous))}")
    audience = normalize_audience(intake.get("audience"))
    aud = "; ".join(f"{t('aud.' + k).rstrip(':：')}: {cell(audience_label(t, k, audience[k]))}"
                    for k in LAYER_KEYS if audience[k])
    L.append(f"- {t('report.audience')}: {aud or t('intake.skipped')}")
    L.append("")
    L.append(f"## {t('report.provenance')}")
    L.append("")
    L.append(f"| {t('report.model')} | {t('report.seat')} | ID | {t('report.status')} | backend |")
    L.append("|---|---|---|---|---|")
    for p in cons["provenance"]:
        seat = t("seat." + p["seat"]) if p.get("seat") else "—"
        L.append(f"| {p['model']} | {seat} | {cell(p['model_id'])} | {p['status']}"
                 f"{(' (' + p['reason'] + ')') if p['reason'] else ''} | {p['backend']} |")
    for w in cons["warnings"]:
        L.append(f"\n> ⚠ {t('report.warn.' + w)}")
    L.append("")
    if intake.get("purpose") != "share":   # S-share-009: a share run is not scored
        L.append(f"## {t('report.dashboard')}")
        L.append("")
        models = cons["active"]
        L.append(f"| {t('report.dimension')} | {t('report.weight')} | {t('report.score')} | "
                 f"{t('report.spread')} | " + " | ".join(models) + " |")
        L.append("|---|---:|---:|---:|" + "---:|" * len(models))
        from .rubric import display_name
        names = {d["key"]: display_name(t, d) for d in rubric["dimensions"]}
        for k, v in cons["scores"].items():
            L.append(f"| {cell(names.get(k, k))} | {v['weight']} | {v['mean']} | {v['spread']} | "
                     + " | ".join(str(v["by_model"].get(m, "—")) for m in models) + " |")
        grade = t("report.grade." + cons["grade"])
        if cons["provisional"]:
            grade += f" ({t('report.provisional')})"
        L.append("")
        L.append(f"**{t('report.total')}: {cons['total']}  ·  {t('report.grade')}: {grade}**")
        L += unreviewed_lines(t, cons)
        if cons.get("impact_s_curve"):
            s = cons["impact_s_curve"]
            L.append("")
            L.append(f"- S-curve: {s['stage']} ({s['stage_status']}), fit {s['fit']}, "
                     + (t("report.scurve_scored") if s["scored"] else t("report.scurve_not_scored")))
        if cons["split_scores"]:
            L.append(f"- {t('report.split_scores')}: {', '.join(cons['split_scores'])}")
        L.append("")
    L.append(f"## {t('report.sources_title')}")
    L.append("")
    L += sources_rows(t, manifest)
    rc = read_json(run.path("05b-recheck.json"), default=None)
    if rc:
        L.append("")
        L.append(f"## {t('recheck.title', parent=rc['parent'], v=rc['parent_report'])}")
        L.append("")
        L.append(f"| ID | {t('recheck.earlier')} | {t('recheck.verdict')} | "
                 f"{t('recheck.agreement')} | {t('recheck.by_model')} | {t('recheck.evidence')} | "
                 f"{t('recheck.claim')} | {t('recheck.claim_ok')} |")
        L.append("|---|---|---|---|---|---|---|---|")
        for r in rc["verdicts"]:
            by = ", ".join(f"{m}: {v}" for m, v in r["by_model"].items())
            ok_ = {True: "✓", False: "✗", None: "—"}[r["claim_supported"]]
            L.append(f"| {r['finding']} | {cell(r['observation'])} | **{r['final']}** | "
                     f"{r['agreement']} | {by} | {cell('; '.join(r['evidence']))} | "
                     f"{cell(r['author_claim'])} | {ok_} |")
    L.append("")
    L.append(f"## {t('report.red_lines')}")
    L.append("")
    L.append(f"| {t('report.red_line')} | {t('report.status')} | {t('report.severity')} | "
             f"{t('report.supporters')} | {t('report.dissent')} | {t('report.comment')} |")
    L.append("|---|---|---|---|---|---|")
    for k, v in cons["red_lines"].items():
        comment = "; ".join(f"{c['model']}: {c['comment']} {' '.join(c['anchors'])}"
                            for c in v["comments"])
        if v["evidence"]:
            comment += " " + "; ".join(f"{e['claim']}: {e['text']}" for e in v["evidence"])
        if v.get("warnings"):
            comment += " ⚠ " + "; ".join(f"{e['claim']}: {e['text']}" for e in v["warnings"])
        dissent = "; ".join(f"{d['model']}: {d['evidence']}" for d in v["dissent"])
        status = t("report.rl." + v["status"]) + (" ✋" if v.get("human_ruling") else "") + \
            (f" ({t('report.rl.factcheck_only')})" if v.get("factcheck_only") else "")
        L.append(f"| {t('redline.' + k)} | {status} | {v['severity']} | "
                 f"{', '.join(v['supporters'])} | {cell(dissent)} | {cell(comment)} |")
    L.append("")
    L.append(f"## {t('report.findings')}")
    L.append("")
    L.append(f"| ID | {t('report.label')} | {t('report.location')} | {t('report.observation')} | "
             f"{t('report.standard')} | {t('report.why')} | {t('report.action')} | "
             f"{t('report.severity')} | {t('report.supporters')} |")
    L.append("|---|---|---|---|---|---|---|---|---|")
    for f in cons["findings"]:
        L.append(f"| {f['id']} | {f['label']} | {cell(f['anchor'])} | {cell(f['observation'])} | "
                 f"{cell(f['standard'])} | {cell(f['why_it_matters'])} | {cell(f['action'])} | "
                 f"{f['severity']}/{f['level']} | {', '.join(f['supporters'])} |")
    splits = [f for f in cons["findings"] if f["dissent"]]
    if splits:
        L.append("")
        L.append(f"## {t('report.disagreements')}")
        L.append("")
        for f in splits:
            L.append(f"- **{f['id']}** ({', '.join(f['supporters'])}) — "
                     + "; ".join(f"{d['model']}: {cell(d['evidence'])}" for d in f["dissent"]))
    L += process_section(run, cons, t)
    L += tells_section(run, t)
    if cons["unverified_findings"]:
        L.append("")
        L.append(f"## {t('report.unverified')}")
        L.append("")
        for f in cons["unverified_findings"]:
            why = t("report.withheld_anchor") if f.get("withheld") else \
                ", ".join(f.get("unverified_claims", []))
            L.append(f"- **{f['id']}** {cell(f['anchor'])}: {cell(f['observation'])} ({why})")
    L.append("")
    L.append(f"## {t('report.ledger')}")
    L.append("")
    L.append(f"| ID | {t('report.location')} | {t('report.claim')} | {t('report.status')} | "
             f"{t('report.sources')} |")
    L.append("|---|---|---|---|---|")
    for c in ledger:
        st = ledger_status(t, c)
        src = source_urls(c.get("sources", []))
        L.append(f"| {c['id']} | {cell(c['anchor'])} | {cell(c['text'])} | {st} | {src} |")
    if scan.get("flags"):
        L.append("")
        L.append(f"## {t('report.injection')}")
        L.append("")
        L.append(t("report.injection_note"))
        L.append("")
        L.append("```text")
        for fl in scan["flags"]:
            L.append(f"{fl['id']} {fl['location']} [{fl['confidence']}] "
                     f"{','.join(fl['categories'])}: {fl['excerpt'][:200]}".replace("```", "'''"))
        L.append("```")
    if changelog:
        L.append("")
        L.append(f"## {t('report.changelog')}")
        L.append("")
        L.extend(f"- {c}" for c in changelog)
    L.append("")
    L.append(f"<sub>ledger@{snapshot(ledger)}</sub>")
    return "\n".join(L) + "\n"


TELL_LEVELS = ("strong", "weak")


def article_tells(run: Run) -> list[tuple[str, list[dict]]]:
    """(paragraph id, tells) for each paragraph of the article that shows writing tells.
    The author's own experience and tone are not style tells, so those checks are off."""
    from .gate import needs_edit, rule_check
    segs = read_json(run.path("01-sources/segments.json"), default={})
    paras = [s for doc in segs.values() for s in doc if s.get("kind") != "heading"]
    whole = "\n\n".join(s["text"] for s in paras)
    titles = [d.get("title", "") for it in read_json(run.path("01-sources/manifest.json"),
                                                    default={"items": []})["items"]
              for d in it.get("docs", [])]
    out = []
    for s in paras:
        # typography (half-width punctuation) is the author's convention, not a style tell
        tells = [i for i in rule_check(s["text"], take=whole, protect=titles)
                 if i["level"] in TELL_LEVELS]
        if needs_edit(tells):   # a strong tell, or weak ones in company
            out.append((s["id"], tells))
    return out


def tells_section(run: Run, t: T) -> list[str]:
    found = article_tells(run)
    if not found:
        return []
    L = ["", f"## {t('report.tells')}", "", f"> {t('report.tells_note')}", "",
         f"| {t('report.location')} | {t('report.tells_found')} |", "|---|---|"]
    for pid, tells in found:
        L.append(f"| {pid} | " + cell("; ".join(f"{i['code']} {i['detail']}".strip()
                                               for i in tells)) + " |")
    return L


def process_section(run: Run, cons: dict, t: T) -> list[str]:
    """How the reviewers proposed, cross-reviewed and converged, from the stored records."""
    from .consensus import _responses
    from .review import load_records
    active = cons["active"]
    reviews = load_records(run, "03-reviews")
    seats = {p["model"]: p.get("seat") for p in cons["provenance"]}
    sep, comma, colon = (t("report.process." + k) for k in ("sep", "comma", "colon"))

    def item(label: str, rest: str) -> str:
        return f"- {label}{'' if label.endswith('：') else ' '}{rest}"

    L = ["", f"## {t('report.process')}", ""]
    L.append(item(t("report.process.proposals"), sep.join(
        t("report.process.proposal", model=m,
          seat=t("seat." + seats[m]) if seats.get(m) else "—",
          issues=t("report.process.issues", n=len(reviews[m]["data"].get("issues", []))))
        for m in active)))
    if len(active) < 2:
        L.append(item(t("report.process.debate"),
                      t("report.process.no_debate", models=comma.join(active) or "—")))
    else:
        resp = _responses(load_records(run, "04-debate"), active)
        L.append(item(t("report.process.debate"), sep.join(
            m + colon + t("report.process.positions",
                         s=sum(1 for w, r in resp if w == m and r["position"] == "support"),
                         o=sum(1 for w, r in resp if w == m and r["position"] == "object"))
            for m in active)))
    tally: dict[str, int] = {}
    for f in cons["findings"]:
        tally[f["label"]] = tally.get(f["label"], 0) + 1
    L.append(item(t("report.process.convergence"),
                  comma.join(f"{k} ×{v}" for k, v in tally.items()) or "—"))
    for f in (f for f in cons["findings"] if f["dissent"]):
        L.append(f"  - {f['id']}{colon}" + sep.join(
            [t("report.process.split", by=comma.join(f["supporters"]))]
            + [t("report.process.objected", by=d["model"], why=cell(d["evidence"]))
               for d in f["dissent"]]))
    votes = []
    for k, v in cons["red_lines"].items():
        if v["status"] == "clear":
            continue
        parts = []
        if v["supporters"]:
            parts.append(t("report.process.flagged", by=comma.join(v["supporters"])))
        parts += [t("report.process.objected", by=d["model"], why=cell(d["evidence"]))
                  for d in v["dissent"]]
        if v["evidence"]:
            parts.append(t("report.process.rl_evidence",
                           ids=comma.join(e["claim"] for e in v["evidence"])))
        low = [c["model"] for c in v["comments"] if c["model"] not in v["supporters"]]
        if low:
            parts.append(t("report.process.rl_low", by=comma.join(low)))
        if v.get("warnings"):
            parts.append(t("report.process.rl_warnings",
                           ids=comma.join(e["claim"] for e in v["warnings"])))
        votes.append(f"  - {t('redline.' + k)}{colon}" + sep.join(parts)
                     + f" → {t('report.rl.' + v['status'])}")
    L.append(item(t("report.process.red_lines"), "" if votes else t("report.process.no_flags")))
    L += votes
    ledger = read_ledger(run)
    counts: dict[str, int] = {}
    for c in ledger:
        counts[c["status"]] = counts.get(c["status"], 0) + 1
    checkers = sorted({c.get("checked_by") for c in ledger if c.get("checked_by")})
    L.append(item(t("report.process.factcheck_label"),
                  t("report.process.factcheck", n=len(ledger), by=comma.join(checkers) or "—")
                  + (colon + comma.join(f"{t('report.claim.' + k)} {v}" for k, v in counts.items())
                     if counts else "")))
    agreed = sum(1 for f in cons["findings"] if f["label"].startswith("CONSENSUS"))
    vetoes = [t("redline." + k) for k, v in cons["red_lines"].items() if v["status"] == "confirmed"]
    share = read_json(run.path("00-intake.json"), default={}).get("purpose") == "share"
    L.append(item(t("report.process.conclusion_label"),
                  t("report.process.conclusion_share" if share else "report.process.conclusion",
                    total=cons["total"],
                    grade=t("report.grade." + cons["grade"]), agreed=agreed,
                    n=len(cons["findings"]), vetoes=comma.join(vetoes) or "—")
                  + (" " + t("report.process.single") if len(active) < 2 else "")))
    return L


def write_report(run: Run, cons: dict, *, lang: str, changelog: list[str] | None = None) -> dict:
    version = latest_version(run) + 1
    md = render(run, cons, lang=lang, version=version, changelog=changelog or [])
    scan = read_json(run.path("01-sources/injection-scan.json"), default={"flags": []})
    problems = lint_report(cons, md, [f["excerpt"] for f in scan.get("flags", [])])
    ledger = read_ledger(run)
    meta = {"version": version, "ledger_snapshot": snapshot(ledger),
            "statuses": {c["id"]: [c["status"], c.get("reason", "")] for c in ledger},
            "total": cons["total"], "grade": cons["grade"],
            "red_lines": {k: v["status"] for k, v in cons["red_lines"].items()},
            "scores": {k: v["mean"] for k, v in cons["scores"].items()},
            "lint": problems}
    write_text_atomic(run.path(f"06-report.v{version}.md"), tidy(md))  # S-writing-gate-022
    write_json(run.path(f"06-report.v{version}.json"), meta)
    return meta
