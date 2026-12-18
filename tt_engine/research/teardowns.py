"""Competitor ad intelligence: study what other sellers run, find the patterns, and make
something better. Never copy.

You enter what you saw: one ad at a time with `teardown`, or a CSV of your own notes
with `import-teardowns`. The engine never scrapes TikTok or downloads anyone's video.
TikTok's terms prohibit it.

From your teardowns it works out, per product:
  • who is advertising it and which formats they use
  • which hooks keep coming back (similar wording is grouped)
  • which customer problems they address
  • what makes the product visually interesting on camera
  • what buyers object to in the comments
  • what competitors do poorly, which is your opening
  • a plan for a better ad, built on the patterns with your own footage and words

The copy guard checks every hook the concept lab writes against competitors' hooks.
Anything 80% or more similar is skipped, or flagged when it comes from your own facts.
"""

from __future__ import annotations

import csv
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date as _date
from difflib import SequenceMatcher
from pathlib import Path
from typing import Optional, Sequence

from ..db import Database, models
from ..performance.learning import HOOK_TYPES
from ..performance.learning import STYLES as AD_STYLES

COPY_THRESHOLD = 0.80     # this similar to a competitor's line = too close to use
GROUP_THRESHOLD = 0.60    # this similar = the same hook / problem said another way
LONG_RUN_DAYS = 14        # an ad live this long is probably paying for itself (a hint)

_STYLE_ALIASES = {
    "ugc": "ugc_demo", "ugc_style_demo": "ugc_demo", "problem_solution": "problem_solution",
    "problem_to_solution": "problem_solution", "ps": "problem_solution",
    "product_demo": "demo", "demonstration": "demo", "story": "storytelling",
    "education": "educational", "edu": "educational", "explainer": "educational",
    "before_and_after": "before_after", "ba": "before_after", "unbox": "unboxing",
    "compare": "comparison", "vs": "comparison", "trend_inspired": "trend",
    "trending": "trend",
}
_HOOK_ALIASES = {"demofirst": "demo_first", "demo": "demo_first", "q": "question",
                 "results": "result", "contrarian_take": "contrarian"}


def _key(raw: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", raw.lower()).strip("_")


def normalize_style(raw: str) -> str:
    """'UGC demo', 'problem/solution', 'Before & after' → the engine's style keys."""
    if not raw or not raw.strip():
        return ""
    k = _key(raw)
    k = _STYLE_ALIASES.get(k, k)
    if k not in AD_STYLES:
        raise ValueError(f"format '{raw}' — one of {', '.join(AD_STYLES)}")
    return k


def normalize_hook_type(raw: str) -> str:
    if not raw or not raw.strip():
        return ""
    k = _key(raw)
    k = _HOOK_ALIASES.get(k, k)
    if k not in HOOK_TYPES:
        raise ValueError(f"hook type '{raw}' — one of {', '.join(HOOK_TYPES)}")
    return k


def _split(raw) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, (list, tuple)):
        items = [str(x) for x in raw]
    else:
        items = re.split(r"[;|]", str(raw))
    return [" ".join(i.split()) for i in items if i and i.strip()]


def _plain(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9$% ]+", " ", text.lower()).split())


def similarity(a: str, b: str) -> float:
    pa, pb = _plain(a), _plain(b)
    if not pa or not pb:
        return 0.0
    return SequenceMatcher(None, pa, pb).ratio()


def too_close(text: str, competitor_lines: Sequence[tuple[str, str]],
              threshold: float = COPY_THRESHOLD) -> Optional[tuple[str, str, float]]:
    """(competitor, their line, similarity) for the closest line at or over the
    threshold, else None. Bracketed fill-ins are ignored."""
    clean = re.sub(r"\[[^\]]*\]", " ", text)
    if len(_plain(clean).split()) < 3:
        return None
    best: Optional[tuple[str, str, float]] = None
    for who, line in competitor_lines:
        r = similarity(clean, line)
        if r >= threshold and (best is None or r > best[2]):
            best = (who, line, r)
    return best


# ── entering teardowns ───────────────────────────────────────────────────────────
def make_teardown(product_id: str, *, competitor: str = "", url: str = "",
                  format: str = "", hook: str = "", hook_type: str = "", problem: str = "",
                  visual: str = "", objections=None, weaknesses=None, cta: str = "",
                  running_days: Optional[int] = None, evidence: str = "", notes: str = "",
                  on_date: Optional[str] = None) -> models.Teardown:
    """Validate and normalize one teardown. Raises ValueError on a bad field."""
    if running_days is not None and (running_days < 0 or running_days > 3650):
        raise ValueError("running_days must be between 0 and 3650")
    t = models.Teardown(
        product_id=product_id, date=on_date or _date.today().isoformat(),
        competitor=" ".join(competitor.split()), url=url.strip(),
        format=normalize_style(format), hook_text=" ".join(hook.split()),
        hook_type=normalize_hook_type(hook_type), problem=" ".join(problem.split()),
        visual=" ".join(visual.split()), objections=_split(objections),
        weaknesses=_split(weaknesses), cta=" ".join(cta.split()),
        running_days=running_days, evidence=" ".join(evidence.split()),
        notes=" ".join(notes.split()),
    )
    if not any((t.hook_text, t.problem, t.format, t.objections, t.weaknesses, t.visual)):
        raise ValueError("a teardown needs at least one of: hook, problem, format, "
                         "visual, objections, weaknesses")
    if len(t.hook_text) > 300:
        raise ValueError("hook is over 300 characters; note the opening line only")
    return t


def add_teardown(db: Database, product_id: str, **fields) -> models.Teardown:
    if db.get_product(product_id) is None:
        raise ValueError(f"no product '{product_id}'")
    t = make_teardown(product_id, **fields)
    t.id = db.add_teardown(t)
    return t


_COLUMNS = {
    "product": ("product", "product id", "product_id", "pid"),
    "date": ("date", "seen", "date seen"),
    "competitor": ("competitor", "seller", "creator", "account", "shop", "handle"),
    "url": ("url", "link", "video url", "video link"),
    "format": ("format", "style", "video format"),
    "hook": ("hook", "hook text", "hook_text", "opening line", "first line"),
    "hook_type": ("hook type", "hook_type"),
    "problem": ("problem", "pain", "pain point", "customer problem"),
    "visual": ("visual", "visual interest", "visually interesting", "what's visual"),
    "objections": ("objections", "objection", "comment objections"),
    "weaknesses": ("weaknesses", "weakness", "does poorly", "what they do poorly"),
    "cta": ("cta", "call to action"),
    "running_days": ("running days", "days running", "days live", "running_days"),
    "evidence": ("evidence", "signal", "why it works", "success signal"),
    "notes": ("notes", "note"),
}


@dataclass
class TeardownImport:
    filename: str
    dry_run: bool = False
    rows_read: int = 0
    added: int = 0
    duplicates: int = 0
    problems: list[str] = field(default_factory=list)

    def render(self) -> str:
        verb = "Would add" if self.dry_run else "Added"
        lines = [f"{self.filename}: {self.rows_read} row(s) read. {verb} {self.added} "
                 f"teardown(s); {self.duplicates} already on file."]
        lines += [f"  skipped {p}" for p in self.problems]
        return "\n".join(lines) + "\n"


def import_teardowns_csv(db: Database, path: str, product_id: Optional[str] = None,
                         dry_run: bool = False) -> TeardownImport:
    """Your own notes as a CSV. One row per competitor ad; objections and weaknesses
    can hold several items separated by ';'."""
    from ..performance.ads_import import _match_product
    p = Path(path)
    out = TeardownImport(filename=p.name, dry_run=dry_run)
    if product_id and db.get_product(product_id) is None:
        raise ValueError(f"no product '{product_id}'")
    products = db.all_products()
    with p.open(newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        headers = {(h or "").strip().lower(): h for h in reader.fieldnames or []}
        cmap = {field_: headers[name] for field_, names in _COLUMNS.items()
                for name in names if name in headers}
        if not product_id and "product" not in cmap:
            raise ValueError("no product column; pass --product to put every row on one "
                             "product")
        known: dict[str, set] = {}
        for n, row in enumerate(reader, start=2):
            def get(k: str) -> str:
                return (row.get(cmap[k]) or "").strip() if k in cmap else ""
            if not any((v or "").strip() for v in row.values() if isinstance(v, str)):
                continue
            out.rows_read += 1
            pid = product_id or _match_product(get("product"), products)
            if not pid:
                out.problems.append(f"row {n}: unknown product '{get('product')}'")
                continue
            days_raw = get("running_days")
            try:
                days = int(float(days_raw)) if days_raw else None
                t = make_teardown(
                    pid, competitor=get("competitor"), url=get("url"),
                    format=get("format"), hook=get("hook"), hook_type=get("hook_type"),
                    problem=get("problem"), visual=get("visual"),
                    objections=get("objections"), weaknesses=get("weaknesses"),
                    cta=get("cta"), running_days=days, evidence=get("evidence"),
                    notes=get("notes"), on_date=get("date") or None)
            except ValueError as e:
                out.problems.append(f"row {n}: {e}")
                continue
            if pid not in known:
                known[pid] = {_dedupe_key(x) for x in db.teardowns_for(pid)}
            k = _dedupe_key(t)
            if k in known[pid]:
                out.duplicates += 1
                continue
            known[pid].add(k)
            out.added += 1
            if not dry_run:
                db.add_teardown(t)
    return out


def _dedupe_key(t: models.Teardown) -> tuple:
    return (t.competitor.lower(), _plain(t.hook_text), t.url.lower(), _plain(t.problem))


# ── analysis ─────────────────────────────────────────────────────────────────────
def _group(items: Sequence[str], threshold: float = GROUP_THRESHOLD) -> list[tuple[str, int]]:
    """Group near-identical phrasings; the first phrasing seen names the group."""
    groups: list[list] = []
    for item in items:
        if not item:
            continue
        for g in groups:
            if similarity(item, g[0]) >= threshold:
                g[1] += 1
                break
        else:
            groups.append([item, 1])
    groups.sort(key=lambda g: g[1], reverse=True)
    return [(g[0], g[1]) for g in groups]


@dataclass
class Intel:
    product: models.Product
    teardowns: list[models.Teardown]
    formats: list[tuple[str, int]] = field(default_factory=list)
    long_run_formats: list[tuple[str, int]] = field(default_factory=list)
    hook_types: list[tuple[str, int]] = field(default_factory=list)
    recurring_hooks: list[tuple[str, int]] = field(default_factory=list)
    problems: list[tuple[str, int]] = field(default_factory=list)
    visuals: list[tuple[str, int]] = field(default_factory=list)
    objections: list[tuple[str, int]] = field(default_factory=list)
    weaknesses: list[tuple[str, int]] = field(default_factory=list)
    competitors: list[tuple[str, int]] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)
    plan: list[str] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not self.teardowns

    def competitor_lines(self) -> list[tuple[str, str]]:
        """Every line a competitor's ad says, for the copy guard."""
        out = []
        for t in self.teardowns:
            who = t.competitor or "a competitor"
            for line in (t.hook_text, t.cta):
                if line:
                    out.append((who, line))
        return out

    def render(self) -> str:
        pid = self.product.id
        if self.empty:
            return (f"No competitor teardowns for {pid} yet. Watch 5–10 competitor ads for "
                    "this product (TikTok search, the Creative Center's Top Ads, or the "
                    f"product page's videos) and note each one:\n  teardown {pid} "
                    "--competitor @shop --format demo --hook \"their opening line\" "
                    "--problem \"...\" --objection \"...\" --weakness \"...\"\n"
                    "or fill a CSV of your notes and run `import-teardowns notes.csv "
                    f"--product {pid}`. The engine never scrapes or downloads videos.\n")
        n = len(self.teardowns)

        def share(rows, fmt=lambda x: x):
            return ", ".join(f"{fmt(k)} ({c} of {n})" for k, c in rows)

        lines = [f"# Competitor ads: {self.product.name} ({pid})", "",
                 f"{n} teardown(s) from {len(self.competitors)} competitor(s). Your notes, "
                 "not scraped data. Patterns to learn from, never ads to copy.", ""]
        if self.competitors:
            lines.append("Who's advertising: " + ", ".join(
                f"{k} ({c})" for k, c in self.competitors))
        if self.formats:
            lines.append("Formats: " + share(self.formats))
        if self.long_run_formats:
            lines.append(f"Formats in ads running {LONG_RUN_DAYS}+ days: "
                         + ", ".join(f"{k} ({c})" for k, c in self.long_run_formats))
        if self.hook_types:
            lines.append("Hook types: " + share(self.hook_types))
        repeat = [(h, c) for h, c in self.recurring_hooks if c > 1]
        if repeat:
            lines.append("Hooks that keep coming back: "
                         + "; ".join(f"\"{h}\" ({c}×)" for h, c in repeat))
        if self.problems:
            lines.append("Problems they address: " + share(self.problems, lambda x: f"\"{x}\""))
        if self.visuals:
            lines.append("What makes it visual: " + "; ".join(v for v, _ in self.visuals))
        if self.objections:
            lines.append("Buyer objections in the comments: "
                         + "; ".join(f"{o} ({c})" for o, c in self.objections))
        if self.weaknesses:
            lines.append("What they do poorly: "
                         + "; ".join(f"{w} ({c})" for w, c in self.weaknesses))
        if self.gaps:
            lines.append("Formats nobody is using: " + ", ".join(self.gaps))
        lines += ["", "## A better ad", ""]
        lines += [f"- {p}" for p in self.plan]
        lines += ["", "## Teardowns", ""]
        for t in self.teardowns:
            bits = [t.date, t.competitor or "?", t.format or "format ?"]
            if t.running_days is not None:
                bits.append(f"running {t.running_days}d")
            lines.append(f"[{t.id}] " + " · ".join(bits))
            if t.hook_text:
                lines.append(f"    hook: \"{t.hook_text}\""
                             + (f" ({t.hook_type})" if t.hook_type else ""))
            for label, value in (("problem", t.problem), ("visual", t.visual),
                                 ("objections", "; ".join(t.objections)),
                                 ("weaknesses", "; ".join(t.weaknesses)),
                                 ("cta", t.cta), ("evidence", t.evidence),
                                 ("notes", t.notes)):
                if value:
                    lines.append(f"    {label}: {value}")
        return "\n".join(lines) + "\n"


def analyze(db: Database, product_id: str, facts=None) -> Intel:
    product = db.get_product(product_id)
    if product is None:
        raise ValueError(f"no product '{product_id}'")
    rows = db.teardowns_for(product_id)
    intel = Intel(product=product, teardowns=rows)
    if not rows:
        return intel
    intel.competitors = Counter(t.competitor for t in rows if t.competitor).most_common()
    intel.formats = Counter(t.format for t in rows if t.format).most_common()
    intel.long_run_formats = Counter(
        t.format for t in rows
        if t.format and t.running_days is not None and t.running_days >= LONG_RUN_DAYS
    ).most_common()
    intel.hook_types = Counter(t.hook_type for t in rows if t.hook_type).most_common()
    intel.recurring_hooks = _group([t.hook_text for t in rows])
    intel.problems = _group([t.problem for t in rows])
    intel.visuals = _group([t.visual for t in rows])
    intel.objections = _group([o for t in rows for o in t.objections])
    intel.weaknesses = _group([w for t in rows for w in t.weaknesses])
    used = {f for f, _ in intel.formats}
    intel.gaps = [s for s in AD_STYLES if s not in used] if used else []
    intel.plan = _plan(intel, facts)
    return intel


def _plan(intel: Intel, facts) -> list[str]:
    pid = intel.product.id
    n = len(intel.teardowns)
    plan: list[str] = []
    if intel.problems:
        top, c = intel.problems[0]
        line = f"Lead with the problem buyers already respond to: \"{top}\" ({c} of {n} ads)."
        if facts is not None and facts.problem:
            line += f" Your problem fact is \"{facts.problem}\"."
        else:
            line += (f" If it's true for your product, set it: `concepts {pid} --problem "
                     f"\"{top}\"`.")
        plan.append(line)
    if intel.objections:
        top = [o for o, _ in intel.objections[:3]]
        plan.append("Answer these objections on camera, before the CTA: "
                    + "; ".join(top) + ". A buyer who saw the answer is less likely to "
                    "be surprised, and less likely to refund.")
    if intel.weaknesses:
        plan.append("Do better where they're weak: "
                    + "; ".join(w for w, _ in intel.weaknesses[:3]) + ".")
    if intel.visuals:
        plan.append("Show what makes it visual, filmed on your own sample: "
                    + "; ".join(v for v, _ in intel.visuals[:3]) + ".")
    if intel.long_run_formats:
        plan.append(f"Formats in ads that ran {LONG_RUN_DAYS}+ days: "
                    + ", ".join(f for f, _ in intel.long_run_formats)
                    + ". A long run suggests the ad pays for itself; it's a hint, not "
                    "proof. Make your own version with your footage and your words.")
    if intel.gaps:
        plan.append("Formats no competitor uses: " + ", ".join(intel.gaps)
                    + (" (before/after only if the change is real)"
                       if "before_after" in intel.gaps else "")
                    + ". A way to stand out. Untested, so each gets one slot in the "
                    "concept lab.")
    if intel.hook_types:
        common, count = intel.hook_types[0]
        unused = [h for h in HOOK_TYPES if h not in {k for k, _ in intel.hook_types}]
        line = (f"Their most common hook type is {common} ({count} of {n})." if count > 1
                else "Hook types they use: " + ", ".join(k for k, _ in intel.hook_types) + ".")
        if unused:
            line += f" Also test one they don't use: {', '.join(unused[:3])}."
        plan.append(line)
    plan.append(f"Don't copy. The concept lab skips any hook {COPY_THRESHOLD:.0%}+ similar "
                "to one of theirs and flags your own facts if they echo a competitor's line.")
    return plan
