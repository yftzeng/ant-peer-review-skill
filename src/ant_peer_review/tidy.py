"""The rule fix-up for evaluation reports the tool writes (S-writing-gate-022).

Full-width parentheses become half-width ones with one space outside them; dashes, the
commonest mark of generated text, go; block characters left by a cursor or a layout go.
Quotes, inline code, fenced code and URLs are never changed: a quote of the article
keeps its own punctuation. Only evaluation reports go through it, never the user's
article, its revisions, the posts or the replies: those keep the punctuation style the
writing gate gives them (S-writing-gate-015, 016)."""
from __future__ import annotations

import re

CJK = re.compile(r"[　-〿㐀-䶿一-鿿豈-﫿！-｠]")
BLOCKS = re.compile(r"[▀-▟■▮]")          # ▋ █ ■ ▮
DASH = re.compile(r"[ \t]*[—–―]+[ \t]*")
SHIELD = re.compile(r"```.*?```|`[^`\n]*`|https?://[^\s<>\"'，。、（）」』”》|]+"
                    r"|「[^」]*」|『[^』]*』|“[^”]*”|\"[^\"\n]*\"|《[^》]*》", re.S)
FW_PAREN = re.compile(r"（[ \t]*([^（）\n]*?)[ \t]*）")
OPENERS = "([<「『“《（"
CLOSERS = ")]>」』”》）"
FULL_MARKS = "，。、；：！？"
EMPHASIS = "*_~"
NO_SPACE_BEFORE = set(" \t\n/" + OPENERS + CLOSERS + FULL_MARKS + EMPHASIS)
NO_SPACE_AFTER = set(" \t\n/|,.;:!?" + CLOSERS + OPENERS + FULL_MARKS + EMPHASIS)


def tidy(text: str) -> str:
    kept: list[str] = []

    def shield(m: re.Match) -> str:
        kept.append(m.group(0))
        return f"\x00{len(kept) - 1}\x00"

    def edge(s: str, i: int, last: bool) -> str:
        """The character at s[i] as a reader sees it: inside a shielded span, its edge."""
        ch = s[i:i + 1]
        if ch != "\x00":
            return ch
        rx = r"\x00(\d+)\x00$" if last else r"^\x00(\d+)\x00"
        m = re.search(rx, s[:i + 1] if last else s[i:])
        body = kept[int(m.group(1))] if m else ""
        return body[-1:] if last else body[:1]

    def dash(m: re.Match) -> str:
        before = edge(out, m.start() - 1, True) if m.start() else ""
        after = edge(out, m.end(), False)
        edge_b, edge_a = before in ("", "\n", "|"), after in ("", "\n", "|")
        if (before.isdigit() and after.isdigit()) or (edge_b and edge_a):
            return " - " if before == "|" and after == "|" else "-"
        if edge_b or edge_a:          # a dash that opens or closes a line says nothing
            return " " if "|" in (before, after) else ""
        return "，" if CJK.match(before) or CJK.match(after) else ", "

    out = SHIELD.sub(shield, text)
    out = BLOCKS.sub("", out)
    out = DASH.sub(dash, out)

    def paren(m: re.Match) -> str:
        before, after = edge(out, m.start() - 1, True) if m.start() else "", edge(out, m.end(), False)
        lead = "" if not before or before in NO_SPACE_BEFORE else " "
        trail = "" if not after or after in NO_SPACE_AFTER else " "
        return f"{lead}({m.group(1)}){trail}"

    out = FW_PAREN.sub(paren, out).replace("（", "(").replace("）", ")")
    return re.sub(r"\x00(\d+)\x00", lambda m: kept[int(m.group(1))], out)
