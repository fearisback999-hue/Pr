"""Concept lab: 10–20 ad concepts per product, three labeled hook versions each, with the
mix set by what has made money on your own results.

A concept is one short ad, beat by beat:

  0–3s    hook       three versions, ≤10 words each, each a different hook type
  3–6s    problem    the situation the buyer is in, shown for real
  6–20s   demo       your sample doing the job, on real footage
  20–25s  benefits   two or three, each one the demo shows
  25–28s  buy now    an honest reason to act today: your real price, an offer you're
                     actually running, or what the problem costs them. Never fake
                     scarcity, countdowns or "selling fast"
  28–30s  CTA        one natural line

Nothing about the product is invented. What you've told the engine (the problem, the
benefits, who it's for, your offer, your price) is used as written. Anything you haven't
told it stays a [bracket] for you to fill from the sample in your hand.

Your results set the mix. Styles and hook types that made contribution profit get more
concepts. Untested ones get one slot each so the engine keeps learning. Ones that lost
money go last. Views never rank anything.

Each hook version has an id like P-X-C03-H2. Put it in the ad or video name when you
upload; `import-ads` then links the results back to this brief and its tags.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Optional

from ..db import Database, models
from ..economics.contribution import YOURS
from ..economics.product import listing_price
from ..performance.learning import HOOK_TYPES, PRESENTERS
from ..performance.learning import STYLES as AD_STYLES
from ..performance.learning import Learnings, learn, normalize_tags
from ..validation.framework import MEANINGFUL_SPEND
from .category_styles import CategoryStyle, style_for
from .compliance import DISCLOSURE, ComplianceReport, review_text

Rivals = list[tuple[str, str]]      # (competitor, a line from their ad)

DEFAULT_N = 12
MAX_N = 20
HOOKS_PER_CONCEPT = 3
MAX_HOOK_WORDS = 10

# Categories where an outcome claim is off-limits: no before/after, no "result" hooks.
_NO_OUTCOME = frozenset({"beauty", "wellness"})

STYLE_LABEL = {
    "ugc_demo": "UGC demo", "problem_solution": "Problem → solution", "demo": "Demo",
    "storytelling": "Storytelling", "educational": "Educational",
    "before_after": "Before/after", "unboxing": "Unboxing", "comparison": "Comparison",
    "trend": "Trend-inspired",
}
PRESENTER_LABEL = {
    "ai_avatar": "AI presenter (labeled) + your real demo footage",
    "real_person": "you on camera",
    "hands_only": "hands and product",
    "voiceover": "voiceover over your footage",
    "text_only": "on-screen text over your footage",
}
_PRESENTER_NOTE = {
    "ai_avatar": "AI presenter: a labeled AI persona you hold rights to. It shows, "
                 "describes and talks to the viewer. It never says it used the product.",
    "real_person": "You, or a creator with a written agreement. First-person lines "
                   "(\"I use it every morning\") only if they're true.",
    "voiceover": "Your own voice, or a stock AI voice the tool licenses for commercial "
                 "use. Never clone a real person's voice without their written consent.",
    "hands_only": "Your hands, your sample. No face needed.",
    "text_only": "On-screen text only. Keep each line up long enough to read.",
}
DISCLOSURE_NOTE = ("Disclosure: every engine brief is marked for TikTok's AI-generated "
                   "content label. Keep it on when you upload.")


@dataclass(frozen=True)
class _Spec:
    presenter: str
    hook_types: tuple[str, ...]
    length: str
    problem_shot: str
    demo_rule: str


_SPECS: dict[str, _Spec] = {
    "ugc_demo": _Spec(
        "ai_avatar", ("problem", "curiosity", "pov", "question", "demo_first"), "20–30s",
        "The presenter names the problem to camera, then cut to how it really looks "
        "(your footage).",
        "Phone-shot and handheld, like someone filming their own use. The AI presenter "
        "does the hook and the CTA; the demo is your real footage."),
    "problem_solution": _Spec(
        "voiceover", ("problem", "question", "contrarian", "pov"), "15–25s",
        "Open on the problem as it really looks. Film it; don't stage a fake disaster.",
        "Then the product solving it, in one continuous take on the moment that matters."),
    "demo": _Spec(
        "hands_only", ("demo_first", "curiosity", "result", "price"), "10–20s",
        "One on-screen line. The footage is the point.",
        "Hands and product only. One continuous take on the moment that matters, with no "
        "speed-up that changes what it does."),
    "storytelling": _Spec(
        "real_person", ("story", "pov", "question"), "30–45s",
        "The moment itself, as it happened.",
        "You on camera, telling a moment that really happened with your sample. If it "
        "didn't happen, pick another style. Never script a story as if it did."),
    "educational": _Spec(
        "ai_avatar", ("curiosity", "question", "contrarian"), "25–40s",
        "One line on who it's for and the problem it solves.",
        "Three points, each over real footage: what it does, how to use it, and what "
        "it's NOT for. Saying the limits up front cuts refunds."),
    "before_after": _Spec(
        "hands_only", ("result", "curiosity", "problem"), "10–20s",
        "The real BEFORE, filmed on the day.",
        "Film BEFORE and AFTER for real: same spot, same light, same camera and "
        "settings. Only for a change the product actually makes, and no filter or edit "
        "on one side only."),
    "unboxing": _Spec(
        "hands_only", ("curiosity", "demo_first", "question"), "15–30s",
        "One on-screen line over the sealed box: what it's for.",
        "Start on the sealed package, show every piece that's really in the box, end on "
        "first use."),
    "comparison": _Spec(
        "voiceover", ("contrarian", "curiosity", "question"), "15–25s",
        "The usual way, filmed for real.",
        "Same task, both sides filmed for real. The 'usual way' is a generic method or "
        "an unbranded item: never show or name another brand, and never make the other "
        "side look worse than it is."),
    "trend": _Spec(
        "text_only", ("pov", "curiosity", "demo_first"), "8–15s",
        "The format's setup beat.",
        "Borrow the format, not someone's video: shoot it yourself with your product. "
        "Sounds only from TikTok's Commercial Music Library, since business accounts "
        "can't use most popular songs."),
}

# Where the first round starts when there are no results to go on. A starting guess,
# not data: the first round exists to replace it with yours.
_BASE_ORDER = ("ugc_demo", "demo", "problem_solution", "comparison", "educational",
               "unboxing", "before_after", "storytelling", "trend")
_CATEGORY_FIRST = {
    "apparel": ("ugc_demo", "comparison", "unboxing"),
    "electronics": ("demo", "unboxing", "educational"),
    "beauty": ("educational", "demo", "ugc_demo"),
    "pet": ("unboxing", "demo", "ugc_demo"),
    "home": ("problem_solution", "before_after", "demo"),
    "hobby": ("demo", "educational", "unboxing"),
    "accessories": ("ugc_demo", "unboxing", "demo"),
    "toys": ("demo", "unboxing", "ugc_demo"),
    "wellness": ("educational", "ugc_demo", "demo"),
}
_PRIOR_FAVORITES = ("demo", "ugc_demo", "problem_solution")

# Hook templates. Slots: {name} {problem} {benefit} {audience} {price}, plus grammar
# slots for plural product names ({is} {does} {s} {it} {its} {this}). Each template only
# uses facts you've given; a missing fact becomes a [bracket]. None of them claims
# experience, popularity or scarcity, so they're safe for an AI presenter too.
_HOOKS: dict[str, tuple[str, ...]] = {
    "problem": (
        "{problem}? Watch this.",
        "Still dealing with {problem}?",
        "If {problem} drives you nuts, watch this",
        "{problem}? There's an easier way.",
        "For anyone tired of {problem}",
        "Done with {problem}? Look.",
        "Here's the fix for {problem}",
        "{problem}, handled.",
        "{problem} again? Watch this one.",
        "Watch this if {problem} sounds familiar",
        "The easy way around {problem}",
    ),
    "question": (
        "Do you deal with {problem} too?",
        "Is {problem} part of your day?",
        "How are you handling {problem} right now?",
        "Who else deals with {problem}?",
        "Is this you with {problem}?",
        "Ever dealt with {problem}?",
        "Does {problem} happen to you too?",
    ),
    "curiosity": (
        "What the {name} {does} in ten seconds",
        "The {name} detail photos don't show",
        "Here's how the {name} actually work{s}",
        "Watch what happens at the end",
        "What's actually inside the {name}?",
        "Look closer at the {name}",
        "The {name}, explained in one take",
        "Here's what the {name} {is} for",
    ),
    "result": (
        "Here's the result. Here's how it got there.",
        "The finished result first. Now watch how.",
        "Look at this, then watch how.",
        "Result first, then the how.",
    ),
    "demo_first": (
        "{benefit}. Watch.",
        "Watch the {name} do {its} job",
        "The {name}, start to finish",
        "No intro. Just the {name} working.",
        "Straight to it: the {name}",
        "The {name}, in one take",
    ),
    "contrarian": (
        "You don't need [the usual fix] for {problem}",
        "Skip [the usual fix]. Do this instead.",
        "[The usual fix] isn't your only option",
        "Most people use [the usual fix]. There's another way.",
        "[The usual fix] is harder than it needs to be",
    ),
    "pov": (
        "POV: you're done with {problem}",
        "POV: you finally sorted out {problem}",
        "POV: a gift for {audience}",
        "POV: you found the {name}",
        "POV: you just opened the {name}",
        "POV: you stopped putting up with {problem}",
        "POV: the {name} shows up",
    ),
    "price": (
        "{price} for {this}? Watch what {it} {does}",
        "What {price} gets you",
        "The {name} for {price}. Here's what {it} {does}.",
        "{price}. Here's everything {it} {does}.",
    ),
    "story": (
        "[One real moment, one line]. Then this.",
        "Okay, so [what actually happened].",
        "This is why [the real reason you got it].",
        "[The real moment that started this].",
    ),
}
_STYLE_HOOKS: dict[str, dict[str, tuple[str, ...]]] = {
    "comparison": {
        "contrarian": ("The usual way vs the {name}. Same job.",
                       "Left: the usual way. Right: the {name}."),
        "curiosity": ("Same task, two ways. Watch the difference.",
                      "The generic one vs the {name}, side by side"),
        "question": ("Which would you pick? Watch both.",),
    },
    "unboxing": {
        "curiosity": ("Everything that comes in the {name} box",
                      "Opening the {name}. Every piece."),
        "demo_first": ("Sealed box to first use: the {name}",),
        "question": ("Want to see what's in the box?",),
    },
    "educational": {
        "curiosity": ("3 things to know before buying the {name}",
                      "How to use the {name} the right way"),
        "contrarian": ("What the {name} won't do. Read this first.",),
        "question": ("{is} the {name} right for you? Three checks.",),
    },
    "before_after": {
        "result": ("Before and after. Same spot, same light.",
                   "After first. Now the before."),
        "curiosity": ("Same spot, before and after the {name}",),
        "problem": ("This was {problem}. Watch the after.",),
    },
    "trend": {
        "curiosity": ("[The format's on-screen line, rewritten for the {name}]",),
        "demo_first": ("Wait for it: the {name}",),
    },
}
# Category flavor for curiosity hooks: descriptive only, no claims about the product.
_CATEGORY_HOOKS: dict[str, tuple[str, ...]] = {
    "apparel": ("Fit check: the {name}", "The {name} in real daylight"),
    "electronics": ("Every button on the {name}, explained",
                    "The {name}, set up in real time"),
    "beauty": ("The {name} texture, up close", "Applying the {name}, up close"),
    "pet": ("Fitting the {name}, step by step", "The {name} sizing, explained"),
    "home": ("The {name} at home, in real light", "The {name}, every detail up close"),
    "hobby": ("The {name}, up close", "One pass with the {name}"),
    "accessories": ("The {name}, every detail up close", "The {name} in real daylight"),
    "toys": ("Setting up the {name} in real time", "The {name} in motion"),
    "wellness": ("Where the {name} fit{s} in a day", "What's in the {name}, read aloud"),
}
FIRST_FRAME = {
    "problem": "the problem itself, as it really looks",
    "question": "the product in frame while the question lands",
    "curiosity": "a close-up that doesn't explain itself yet",
    "result": "the finished result, filmed for real on your sample",
    "demo_first": "mid-action: the product already working",
    "contrarian": "the usual way, then a hard cut to the product",
    "pov": "your real space, from the viewer's eye line",
    "price": "the product, with the price in big on-screen text",
    "story": "you, mid-moment",
}
# Where a style's opening shot differs from the hook type's usual first frame.
_STYLE_FIRST_FRAME = {
    ("unboxing", "demo_first"): "hands already opening the sealed package",
    ("unboxing", "curiosity"): "the sealed box, close",
    ("unboxing", "question"): "the sealed box in hand",
    ("before_after", "result"): "the real AFTER, then cut to the BEFORE",
    ("before_after", "curiosity"): "the same spot, BEFORE",
    ("before_after", "problem"): "the real BEFORE",
    ("comparison", "contrarian"): "both sides at once, split screen",
    ("comparison", "curiosity"): "both sides at once, split screen",
    ("trend", "pov"): "the format's opening shot",
    ("trend", "curiosity"): "the format's opening shot",
}
_HOOK_NOTES = {
    "contrarian": "Contrarian hook: only if it's true for your product.",
    "result": "Result hook: the first frame must be a real result on your sample.",
    "story": "Story hook: a real moment only.",
}
_PROBLEM_LINES = (
    "You know this one: {problem}.",
    "{problem}. Again.",
    "If {problem} sounds familiar, this is for you.",
    "Here's what {problem} usually looks like.",
)
_SPOKEN_CTAS = (
    "It's in the orange cart below.",
    "Tap the cart to see it.",
    "Tap the orange cart for the price.",
    "The link's in the cart if you want one.",
)
_TEXT_CTAS = ("Tap the orange cart", "In the cart below", "Orange cart, two taps")
# Hook types any style can borrow once its own are used up.
_SPARE_TYPES = ("curiosity", "demo_first", "question", "problem", "pov", "price", "result")
_ANGLE_HOOK = {"pain": "problem", "benefit": "demo_first", "audience": "pov",
               "value": "price"}

_BRACKET = re.compile(r"\[[^\]]*\]")
_CONCEPT_ID = re.compile(r"-C(\d+)-H\d+$")


# ── product facts ─────────────────────────────────────────────────────────────────
@dataclass
class ProductFacts:
    """What's true about the product, in your words. Only these reach ad copy."""
    name: str = ""                 # what you call it in ads, e.g. "neck fan"
    problem: str = ""              # the problem, in the buyer's words
    benefits: list[str] = field(default_factory=list)
    audience: str = ""             # who it's for
    offer: str = ""                # an offer you're really running, e.g. "free shipping"
    ships_in_days: Optional[int] = None
    before_after: bool = False     # a genuine before/after exists and you'll film both

    def to_json(self) -> str:
        return json.dumps({
            "name": self.name, "problem": self.problem, "benefits": self.benefits,
            "audience": self.audience, "offer": self.offer,
            "ships_in_days": self.ships_in_days, "before_after": self.before_after,
        })

    @classmethod
    def from_json(cls, raw: str) -> "ProductFacts":
        try:
            data = json.loads(raw) if raw else {}
        except ValueError:
            data = {}
        days = data.get("ships_in_days")
        return cls(
            name=str(data.get("name") or ""), problem=str(data.get("problem") or ""),
            benefits=[str(b) for b in data.get("benefits") or [] if str(b).strip()],
            audience=str(data.get("audience") or ""), offer=str(data.get("offer") or ""),
            ships_in_days=int(days) if isinstance(days, (int, float)) and days > 0 else None,
            before_after=bool(data.get("before_after")),
        )

    def issues(self) -> list[str]:
        """Compliance flags on the facts themselves (they go straight into ads)."""
        out = []
        for label, text in (("problem", self.problem), ("audience", self.audience),
                            ("offer", self.offer), *[("benefit", b) for b in self.benefits]):
            if text:
                report = review_text(text)
                if not report.ok:
                    out.append(f"{label} \"{text}\": {'; '.join(report.issues)}")
        return out


def load_facts(db: Database, product_id: str) -> ProductFacts:
    return ProductFacts.from_json(db.get_setting(f"facts.{product_id}", ""))


def save_facts(db: Database, product_id: str, facts: ProductFacts) -> None:
    db.set_setting(f"facts.{product_id}", facts.to_json())


def _clean(value: str) -> str:
    text = " ".join(str(value).split()).strip()
    return "" if text.lower() in ("none", "-", "clear") else text


def update_facts(db: Database, product_id: str, *, name: Optional[str] = None,
                 problem: Optional[str] = None, benefits: Optional[list[str]] = None,
                 audience: Optional[str] = None, offer: Optional[str] = None,
                 ships_in_days: Optional[int] = None,
                 before_after: Optional[bool] = None) -> ProductFacts:
    """Change only what's passed. 'none' clears a text fact; ships_in_days=0 clears it."""
    facts = load_facts(db, product_id)
    for attr, value, limit in (("name", name, 40), ("problem", problem, 160),
                               ("audience", audience, 80), ("offer", offer, 80)):
        if value is None:
            continue
        text = _clean(value)
        if len(text) > limit:
            raise ValueError(f"{attr} is {len(text)} characters; keep it under {limit}")
        setattr(facts, attr, text)
    if benefits is not None:
        cleaned = [b for b in (_clean(b) for b in benefits) if b]
        for b in cleaned:
            if len(b) > 80:
                raise ValueError(f"benefit \"{b[:40]}…\" is too long; keep each under "
                                 "80 characters, it goes on screen")
        if len(cleaned) > 5:
            raise ValueError("five benefits at most; the ad has room for two or three")
        facts.benefits = cleaned
    if ships_in_days is not None:
        if ships_in_days < 0 or ships_in_days > 60:
            raise ValueError("ships_in_days must be 1–60 (0 clears it)")
        facts.ships_in_days = ships_in_days or None
    if before_after is not None:
        facts.before_after = before_after
    save_facts(db, product_id, facts)
    return facts


# ── the concept ───────────────────────────────────────────────────────────────────
@dataclass
class HookVersion:
    id: str
    hook_type: str
    text: str
    first_frame: str

    @property
    def words(self) -> int:
        return _words(self.text)


@dataclass
class Concept:
    id: str
    style: str
    presenter: str
    angle: str
    benefit: str                   # lead benefit ('' when it's still a bracket)
    group: int                     # 0 variation of a winner, 1 winner, 2 explore, 3 retry
    why: str
    length: str
    hooks: list[HookVersion]
    problem_line: str
    problem_shot: str
    demo: str
    benefits: list[str]
    buy_now: str
    buy_now_note: str
    cta: str
    notes: list[str] = field(default_factory=list)
    compliance: list[ComplianceReport] = field(default_factory=list)

    @property
    def ad_lines(self) -> list[str]:
        """Every line a viewer hears or reads."""
        return ([h.text for h in self.hooks] + [self.problem_line] + self.benefits
                + [self.buy_now, self.cta])

    @property
    def ok(self) -> bool:
        return all(r.ok for r in self.compliance)

    @property
    def fill_ins(self) -> int:
        return sum(len(_BRACKET.findall(line)) for line in self.ad_lines)

    @property
    def tag_label(self) -> str:
        return ("VARIATION", "WINNER", "EXPLORE", "RETRY")[self.group]

    def tags_for(self, hook: HookVersion) -> dict:
        tags = {"style": self.style, "hook_type": hook.hook_type, "angle": self.angle,
                "presenter": self.presenter}
        if self.benefit:
            tags["benefit"] = self.benefit[:60]
        return normalize_tags(tags)

    def brief(self, hook: HookVersion) -> dict:
        return {
            "hook": hook.text, "first_frame": hook.first_frame,
            "problem": self.problem_line, "problem_shot": self.problem_shot,
            "demo": self.demo, "benefits": list(self.benefits), "buy_now": self.buy_now,
            "cta": self.cta, "length": self.length, "notes": list(self.notes),
        }

    def render(self) -> str:
        head = (f"## {self.id} · {STYLE_LABEL[self.style]} · "
                f"{PRESENTER_LABEL[self.presenter]} · angle: {self.angle}"
                f"{' (' + self.benefit + ')' if self.benefit and self.angle == 'benefit' else ''}"
                f"  [{self.tag_label}]")
        lines = [head, f"Why: {self.why}", f"Length: {self.length}", "",
                 "Hooks, 0–3s (post all three; put the version id in the ad name):"]
        for h in self.hooks:
            lines.append(f"  {h.id}  {h.hook_type:<10}  \"{h.text}\"")
            lines.append(f"  {'':{len(h.id)}}  first frame: {h.first_frame}")
        lines += [
            f"Problem, 3–6s: \"{self.problem_line}\"",
            f"  shot: {self.problem_shot}",
            f"Demo, 6–20s: {self.demo}",
            "Benefits, 20–25s: " + " · ".join(f"\"{b}\"" for b in self.benefits),
            f"Buy now, 25–28s: \"{self.buy_now}\""
            + (f"  ({self.buy_now_note})" if self.buy_now_note else ""),
            f"CTA, 28–30s: \"{self.cta}\"",
        ]
        if self.notes:
            lines.append("Notes:")
            lines += [f"  - {n}" for n in self.notes]
        if self.ok:
            lines.append("Compliance: every ad line is clear.")
        else:
            lines.append("Compliance: REWRITE before filming:")
            lines += [f"  - \"{r.text}\": {'; '.join(r.issues)}"
                      for r in self.compliance if not r.ok]
        return "\n".join(lines)


@dataclass
class ConceptSet:
    product: models.Product
    facts: ProductFacts
    concepts: list[Concept]
    learned_from: str
    price_line: str
    skipped: list[str] = field(default_factory=list)
    unfilmed: list[str] = field(default_factory=list)   # earlier briefs not filmed yet

    @property
    def hook_versions(self) -> int:
        return sum(len(c.hooks) for c in self.concepts)

    def render(self) -> str:
        f = self.facts
        lines = [
            f"# Ad concepts: {self.product.name} ({self.product.id})",
            "",
            f"{len(self.concepts)} concepts · {self.hook_versions} hook versions · "
            f"learning from {self.learned_from}",
            "",
            "Facts the engine uses (change with `concepts "
            f"{self.product.id} --problem ... --benefit ...`):",
            f"  problem:   {f.problem or 'not set'}",
            f"  benefits:  {'; '.join(f.benefits) if f.benefits else 'not set'}",
            f"  audience:  {f.audience or 'not set'}",
            f"  offer:     {f.offer or 'none (only set one you are really running)'}",
            f"  ships in:  {f'{f.ships_in_days} days' if f.ships_in_days else 'not set'}",
            f"  price:     {self.price_line}",
            "Anything in [brackets] is yours to fill from the sample in your hand. The "
            "engine doesn't invent claims.",
        ]
        issues = f.issues()
        if issues:
            lines.append("Facts that need a rewrite before they go in an ad:")
            lines += [f"  - {i}" for i in issues]
        if self.skipped:
            lines += [f"Skipped: {s}" for s in self.skipped]
        if self.unfilmed:
            concepts = sorted({u.rsplit("-H", 1)[0].rsplit("-", 1)[-1] for u in self.unfilmed})
            lines.append(f"Already briefed and not filmed yet: {len(self.unfilmed)} hook "
                         f"version(s) ({concepts[0]}–{concepts[-1]}). Film those first; "
                         "--save adds this batch next to them.")
        lines.append("")
        for c in self.concepts:
            lines += [c.render(), ""]
        lines += [
            "## How to test",
            "Post or add all three hook versions of a concept together. The hook is the "
            "only difference, so the results say which hook works. Name each video or ad "
            "with its version id (e.g. "
            f"{self.concepts[0].hooks[0].id if self.concepts else 'P-X-C01-H1'}) so "
            "`import-ads` links the results back here. In GMV Max you add the videos to "
            "the campaign and TikTok spreads delivery itself; the engine evens out "
            "unequal spend when it learns. Spend and budget changes stay your call.",
            "",
        ]
        return "\n".join(lines)


# ── helpers ───────────────────────────────────────────────────────────────────────
def _words(text: str) -> int:
    return len(_BRACKET.sub("x x x", text).split())


def _cap(text: str) -> str:
    """Capitalize a sentence that starts with a letter; leave '$24.99 …' or '[…' alone."""
    stripped = text.lstrip()
    if stripped and stripped[0].isalpha():
        i = len(text) - len(stripped)
        return text[:i] + stripped[0].upper() + stripped[1:]
    return text


def _phrase(text: str) -> str:
    """A fact ready to sit mid-sentence: trailing punctuation off, first letter lower
    unless it's an acronym or a name-like word."""
    text = text.strip().rstrip(".!?;:")
    if len(text) > 1 and text[0].isupper() and not text[1].isupper():
        text = text[0].lower() + text[1:]
    return text


def short_name(product: models.Product, facts: Optional[ProductFacts] = None) -> str:
    if facts and facts.name:
        return facts.name
    name = re.split(r"\s[-–—|]\s|[(,|]", product.name)[0].strip() or product.name
    words = name.split()
    return " ".join(words[:3]) if len(words) > 4 else name


def _plural(name: str) -> bool:
    """'Pimple Patches' and 'Earbuds' take 'are'; 'Dress' and 'Strap' take 'is'."""
    last = name.split()[-1].lower() if name.split() else ""
    return len(last) > 3 and last.endswith("s") and not last.endswith(("ss", "us", "is"))


def _slots(product: models.Product, facts: ProductFacts, price: Optional[float],
           price_yours: bool) -> dict[str, str]:
    problem = _phrase(facts.problem) if facts.problem else ""
    name = short_name(product, facts)
    many = _plural(name)
    return {
        "name": name,
        "is": "are" if many else "is", "does": "do" if many else "does",
        "s": "" if many else "s", "it": "they" if many else "it",
        "its": "their" if many else "its", "this": "these" if many else "this",
        "problem": problem if problem and _words(problem) <= 6 else "[the problem, 3–5 words]",
        "problem_full": problem or "[the problem, in your buyer's words]",
        "benefit": _phrase(facts.benefits[0]) if facts.benefits else "[the main benefit]",
        "audience": _phrase(facts.audience) if facts.audience else "[who it's for]",
        "price": f"${price:.2f}" if price_yours and price else "[your price]",
    }


def _fill(template: str, slots: dict[str, str]) -> str:
    return _cap(template.format_map(slots))


def _next_number(db: Database, product_id: str) -> int:
    top = 0
    for c in db.creatives_for(product_id):
        if c.id.startswith(f"{product_id}-C"):
            m = _CONCEPT_ID.search(c.id)
            if m:
                top = max(top, int(m.group(1)))
    return top + 1


@dataclass
class _Verdict:
    kind: str                     # winner, loser, thin, untested
    score: Optional[float] = None
    text: str = ""


def _verdict(learnings: Optional[Learnings], key: str, value: str) -> _Verdict:
    if learnings is None:
        return _Verdict("untested")
    stat = next((s for s in learnings.stats.get(key, []) if s.value == value), None)
    if stat is None:
        return _Verdict("untested")
    spend = f"${stat.funnel.spend:,.0f} spend"
    if stat.evidence == "thin":
        return _Verdict("thin", learnings.score(key, value),
                        f"early data only ({spend}), another round before judging")
    if stat.profit_per_100 is not None:
        p = stat.profit_per_100
        kind = "winner" if p > 0 else "loser"
        verb = "made" if p > 0 else "lost"
        return _Verdict(kind, p, f"{verb} ${abs(p):,.0f} per $100 of ad spend after "
                                 f"product, fees, commission and refunds ({spend}, "
                                 f"{stat.evidence} evidence)")
    overall = learnings.overall
    if stat.orders_per_100 is not None and overall and overall.spend and overall.orders:
        base = 100 * overall.orders / overall.spend
        kind = "winner" if stat.orders_per_100 > base else "loser"
        return _Verdict(kind, stat.orders_per_100,
                        f"{stat.orders_per_100:.1f} orders per $100 vs your average "
                        f"{base:.1f} ({spend}; profit unknown until the product has a "
                        "supplier cost)")
    return _Verdict("thin", None, f"no orders data yet ({spend})")


def _rank(values: list[str], verdicts: dict[str, _Verdict]) -> list[str]:
    """Winners by score, then untested/thin in the given order, then losers."""
    win = sorted((v for v in values if verdicts[v].kind == "winner"),
                 key=lambda v: verdicts[v].score or 0, reverse=True)
    mid = [v for v in values if verdicts[v].kind in ("untested", "thin")]
    lose = sorted((v for v in values if verdicts[v].kind == "loser"),
                  key=lambda v: verdicts[v].score or 0, reverse=True)
    return win + mid + lose


def _winning_videos(results, product_id: str) -> list:
    result = next((r for r in results if r.product.id == product_id), None)
    if result is None:
        return []
    out = []
    for v in result.videos:
        style = v.tags.get("style")
        if style not in AD_STYLES:
            continue
        earned = v.contribution is not None and v.contribution > 0 \
            and v.funnel.spend >= MEANINGFUL_SPEND
        if earned or v.decision.decision == "scale":
            out.append(v)
    return out


# ── generation ────────────────────────────────────────────────────────────────────
def concept_lab(db: Database, product_id: str, n: int = DEFAULT_N,
                results=None) -> ConceptSet:
    """`results` is an optional precomputed `portfolio(db)`, to save recomputing it
    when building concepts for many products at once."""
    product = db.get_product(product_id)
    if product is None:
        raise ValueError(f"no product '{product_id}'")
    if not 1 <= n <= MAX_N:
        raise ValueError(f"n must be 1–{MAX_N} (10–20 is the useful range)")
    facts = load_facts(db, product_id)
    cat = style_for(product.category)
    price, price_source = listing_price(db, product_id)
    price_yours = price_source == YOURS and bool(price)
    slots = _slots(product, facts, price, price_yours)

    # What to learn from: this product first, else your other products (styles and
    # hooks carry over; angles and benefits are product-specific, so they don't).
    if results is None:
        from ..performance.ledger import portfolio
        results = portfolio(db)
    learnings = learn(db, product_id, results=results)
    scope = "this product"
    if not any(learnings.stats.values()):
        others = learn(db, results=results)
        if any(others.stats.values()):
            learnings, scope = others, "your other products"
        else:
            learnings, scope = None, ""
    if learnings is None:
        learned_from = "no results yet, so the first round tries every style once"
    else:
        spend = learnings.overall.spend if learnings.overall else 0.0
        whose = "this product's" if scope == "this product" else "your other products'"
        learned_from = (f"{whose} results ({learnings.videos_tagged} tagged video(s), "
                        f"${spend:,.0f} spend)")
        if scope == "your other products":
            learned_from += "; styles and hooks only"

    # Which styles are allowed.
    skipped: list[str] = []
    eligible = list(_BASE_ORDER)
    if cat.key in _NO_OUTCOME:
        eligible.remove("before_after")
        skipped.append(f"before/after: never for {cat.label.lower()}, where outcome "
                       "claims stay off the ad entirely.")
    elif not facts.before_after:
        eligible.remove("before_after")
        skipped.append("before/after: only when the change is real and you'll film both "
                       f"sides. Mark it with `concepts {product_id} --before-after`.")
    # Competitor teardowns: their lines feed the copy guard, formats from their
    # long-running ads go first among untested styles, objections become notes.
    from ..research.teardowns import analyze as _analyze_rivals
    intel = _analyze_rivals(db, product_id, facts)
    rivals: Rivals = intel.competitor_lines()
    proven = [f for f, _ in intel.long_run_formats if f in eligible]
    first = proven + [s for s in _CATEGORY_FIRST.get(cat.key, ())
                      if s in eligible and s not in proven]
    order = first + [s for s in eligible if s not in first]

    style_v = {s: _verdict(learnings, "style", s) for s in order}
    hook_v = {h: _verdict(learnings, "hook_type", h) for h in HOOK_TYPES}
    angle_scope = learnings if scope == "this product" else None

    # Plan the slots: variations of winning videos, then each style once (winners,
    # then untested, then losers), then extra slots for winners.
    plan: list[tuple[int, str, Optional[object]]] = []
    videos = _winning_videos(results, product_id) if scope == "this product" else []
    for v in videos[:max(1, n // 6)]:
        if v.tags["style"] in order:
            plan.append((0, v.tags["style"], v))
    ranked = _rank(order, style_v)
    for s in ranked:
        kind = style_v[s].kind
        plan.append((1 if kind == "winner" else 3 if kind == "loser" else 2, s, None))
    winners = [s for s in ranked if style_v[s].kind == "winner"]
    favorites = [s for s in _PRIOR_FAVORITES if s in order]
    pool = winners or proven + [s for s in favorites if s not in proven] + [
        s for s in order if s not in favorites and s not in proven
        and style_v[s].kind != "loser"]
    i = 0
    while len(plan) < n and pool:
        plan.append((1 if winners else 2, pool[i % len(pool)], "extra"))
        i += 1
    plan.sort(key=lambda t: t[0])
    plan = plan[:n]

    # Angles: the problem, each benefit, the audience, the price, best-earning first.
    angles: list[tuple[str, str]] = [("pain", "")]
    angles += [("benefit", b) for b in facts.benefits[:3]] or [("benefit", "")]
    if facts.audience:
        angles.append(("audience", facts.audience))
    if price_yours:
        angles.append(("value", ""))
    kinds = list(dict.fromkeys(a for a, _ in angles))
    angle_v = {a: _verdict(angle_scope, "angle", a) for a in kinds}
    kind_order = _rank(kinds, angle_v)
    angles.sort(key=lambda a: kind_order.index(a[0]))

    buy_now = _buy_now_options(facts, price, price_yours, slots)
    used: set[str] = set()
    style_rounds: dict[str, int] = {}
    number = _next_number(db, product_id)
    concepts: list[Concept] = []
    for idx, (group, style, source) in enumerate(plan):
        spec = _SPECS[style]
        rnd = style_rounds.get(style, 0)
        style_rounds[style] = rnd + 1
        video = source if group == 0 else None
        if video is not None:
            tags = video.tags
            presenter = tags.get("presenter") if tags.get("presenter") in PRESENTERS \
                else spec.presenter
            angle = (tags.get("angle") or "pain", tags.get("benefit") or "")
        else:
            presenter = spec.presenter
            angle = angles[idx % len(angles)]
        concept_id = f"{product_id}-C{number + idx:02d}"
        lead_benefit = angle[1] if angle[0] == "benefit" else ""
        local = dict(slots)
        if lead_benefit:
            local["benefit"] = _phrase(lead_benefit)
        if angle[0] == "audience" and angle[1]:
            local["audience"] = _phrase(angle[1])

        types = _hook_types(style, cat, angle[0], hook_v, rnd,
                            video.tags.get("hook_type") if video is not None else None)
        picked: list[tuple[str, str]] = []
        for ht in types:                        # unused wording first, best type first
            text = _pick_hook(style, cat, ht, local, used, rivals)
            if text is not None:
                picked.append((ht, text))
                used.add(text.lower())
            if len(picked) == HOOKS_PER_CONCEPT:
                break
        spare = [t for t in _SPARE_TYPES if t not in types
                 and not (t == "result" and cat.key in _NO_OUTCOME)]
        for ht in spare:                        # the style's types are used up
            if len(picked) == HOOKS_PER_CONCEPT:
                break
            text = _pick_hook(style, cat, ht, local, used, rivals)
            if text is not None:
                picked.append((ht, text))
                used.add(text.lower())
        for ht in types:                        # every pool exhausted: allow a repeat
            if len(picked) == HOOKS_PER_CONCEPT:
                break
            if all(ht != t for t, _ in picked):
                text = _pick_hook(style, cat, ht, local, set(), rivals)
                if text is not None:
                    picked.append((ht, text))
        hooks = [HookVersion(f"{concept_id}-H{k}", ht, text,
                             _STYLE_FIRST_FRAME.get((style, ht), FIRST_FRAME[ht]))
                 for k, (ht, text) in enumerate(picked, start=1)]

        problem_line = _cap(_PROBLEM_LINES[idx % len(_PROBLEM_LINES)].format(
            problem=local["problem_full"]))
        if angle[0] == "audience" and angle[1]:
            problem_line = f"Made for {local['audience']}. {problem_line}"
        benefit_lines = _benefits(facts, lead_benefit)
        priced = [o for o in buy_now if o[0].startswith("It's $")]
        bn_line, bn_note = (priced[0] if angle[0] == "value" and priced
                            else buy_now[idx % len(buy_now)])
        ctas = _TEXT_CTAS if presenter in ("hands_only", "text_only") else _SPOKEN_CTAS
        cta = ctas[idx % len(ctas)]

        concept = Concept(
            id=concept_id, style=style, presenter=presenter, angle=angle[0],
            benefit=lead_benefit, group=group,
            why=_why(group, style, video, style_v[style], scope, source == "extra",
                     style in proven),
            length=spec.length, hooks=hooks, problem_line=problem_line,
            problem_shot=spec.problem_shot, demo=_demo(style, cat, presenter),
            benefits=benefit_lines, buy_now=bn_line, buy_now_note=bn_note, cta=cta,
            notes=_notes(style, cat, presenter, types),
        )
        if intel.objections:
            concept.notes.insert(1, "Buyers object to this on competitors' ads: "
                                 + "; ".join(o for o, _ in intel.objections[:3])
                                 + ". Answer one on camera before the CTA.")
        concept.compliance = [_review(line, rivals) for line in concept.ad_lines]
        concepts.append(concept)

    price_line = (f"${price:.2f} (yours)" if price_yours
                  else f"not set; market ~${price:.2f} (set yours: `pnl {product_id} "
                       "--set-price X`)" if price
                  else f"not set (`pnl {product_id} --set-price X`)")
    unfilmed = sorted(c.id for c in db.creatives_for(product_id)
                      if c.meta.get("origin") == "concept-lab" and c.status == "briefed")
    return ConceptSet(product, facts, concepts, learned_from, price_line, skipped, unfilmed)


def _hook_types(style: str, cat: CategoryStyle, angle: str, verdicts: dict[str, _Verdict],
                rnd: int, keep: Optional[str]) -> list[str]:
    allowed = [t for t in _SPECS[style].hook_types
               if not (t == "result" and cat.key in _NO_OUTCOME)]
    ranked = _rank(allowed, verdicts)
    lead: list[str] = []
    if keep in allowed:
        lead.append(keep)                       # a winner's variation keeps its hook type
    elif ranked and verdicts[ranked[0]].kind == "winner":
        lead.append(ranked[0])
    preferred = _ANGLE_HOOK.get(angle)
    if preferred in allowed and preferred not in lead:
        lead.append(preferred)
    rest = [t for t in ranked if t not in lead]
    if rest:
        r = rnd % len(rest)
        rest = rest[r:] + rest[:r]
    return lead + rest


def _review(line: str, rivals: Rivals) -> ComplianceReport:
    """The compliance sweep, plus the copy guard against competitors' lines."""
    from ..research.teardowns import too_close
    report = review_text(line)
    hit = too_close(line, rivals) if rivals else None
    if hit:
        who, theirs, ratio = hit
        report.issues.append(f"{ratio:.0%} like {who}'s line \"{theirs}\": write your own")
    return report


def _pick_hook(style: str, cat: CategoryStyle, hook_type: str, slots: dict[str, str],
               used: set[str], rivals: Optional[Rivals] = None) -> Optional[str]:
    """The first template of this type that fits in 10 words, passes the compliance
    sweep and the copy guard, and isn't already in the set. None when they're all used."""
    candidates = list(_STYLE_HOOKS.get(style, {}).get(hook_type, ()))
    if hook_type == "curiosity":
        candidates += list(_CATEGORY_HOOKS.get(cat.key, ()))
    candidates += list(_HOOKS[hook_type])
    for template in candidates:
        text = _fill(template, slots)
        if _words(text) > MAX_HOOK_WORDS or not _review(text, rivals or []).ok:
            continue
        if text.lower() not in used:
            return text
    return None


def _benefits(facts: ProductFacts, lead: str) -> list[str]:
    if not facts.benefits:
        return ["[benefit 1, one the demo shows]", "[benefit 2, one the demo shows]"]
    ordered = ([lead] if lead else []) + [b for b in facts.benefits if b != lead]
    return [_cap(b.strip().rstrip(".")) for b in ordered[:3]]


def _buy_now_options(facts: ProductFacts, price: Optional[float], price_yours: bool,
                     slots: dict[str, str]) -> list[tuple[str, str]]:
    """Honest reasons to act now. Each one is true or it isn't offered."""
    options: list[tuple[str, str]] = []
    if facts.offer:
        options.append((f"{_cap(_phrase(facts.offer))} right now.",
                        "say it only while the offer is live in Seller Center"))
    options.append((f"Every week you wait is another week of {slots['problem']}.",
                    "the cost of the problem: no fake deadline needed"))
    if price_yours and price:
        options.append((f"It's ${price:.2f}.", "your listing price; update it with "
                                               "`pnl --set-price` if it changes"))
    if facts.ships_in_days:
        options.append((f"It ships in {facts.ships_in_days} days.",
                        "only if your supplier really hits that; for gifts, name a date "
                        "only if shipping makes it"))
    return options


def _demo(style: str, cat: CategoryStyle, presenter: str) -> str:
    parts = [f"Real footage of your sample: {cat.demo_grammar}."]
    if cat.camera_demo:
        parts.append(f"Camera: {cat.camera_demo}.")
    parts.append(_SPECS[style].demo_rule)
    return " ".join(parts)


def _notes(style: str, cat: CategoryStyle, presenter: str, types: list[str]) -> list[str]:
    notes = [_PRESENTER_NOTE[presenter]]
    notes += [_HOOK_NOTES[t] for t in types if t in _HOOK_NOTES]
    if cat.proof:
        notes.append(f"{cat.label}: {cat.proof}")
    notes.append(DISCLOSURE_NOTE)
    return notes


def _why(group: int, style: str, video, verdict: _Verdict, scope: str,
         extra: bool, proven: bool = False) -> str:
    label = STYLE_LABEL[style]
    rival = (" Competitors' ads that ran 14+ days use this format: make your own "
             "version, not a copy." if proven else "")
    if group == 0 and video is not None:
        c = video.contribution
        made = f"contribution ${c:+,.0f}" if c is not None else "a SCALE verdict"
        return (f"Variation of your best video {video.creative.id} ({made} on "
                f"${video.funnel.spend:,.0f} spend). Same style and angle, three new "
                "hooks: fresh hooks keep a winner selling.")
    if verdict.kind == "winner":
        lead = f"Extra {label} slot. " if extra else ""
        return f"{lead}{label} {verdict.text} on {scope}."
    if verdict.kind == "loser":
        return (f"{label} {verdict.text} on {scope}. Last in line: one retry with new "
                "hooks, then drop it if it loses again.")
    if verdict.kind == "thin":
        return f"{label}: {verdict.text} on {scope}."
    if extra and proven:
        return f"Extra {label} slot.{rival}"
    if extra:
        return (f"Extra {label} slot: product demos and problem → solution are the usual "
                "starting point on TikTok Shop. A starting guess, not your data.")
    if not scope:
        return f"No results yet. {label} is in the first round so the engine can learn.{rival}"
    return f"{label} isn't tested on {scope} yet. One slot so the engine can learn.{rival}"


# ── saving ────────────────────────────────────────────────────────────────────────
@dataclass
class SaveResult:
    saved: list[str] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)   # ids already used by a real video

    def render(self) -> str:
        lines = [f"Saved {len(self.saved)} hook version(s) as tagged briefs (status "
                 "'briefed'). Name each video with its id when you upload."]
        if self.kept:
            lines.append(f"Left {len(self.kept)} id(s) alone that already belong to a "
                         f"video past the brief stage: {', '.join(self.kept)}")
        return "\n".join(lines) + "\n"


def save_concepts(db: Database, cset: ConceptSet) -> SaveResult:
    """Register every hook version as a briefed, tagged creative. Free: nothing is
    generated, posted or spent."""
    out = SaveResult()
    for c in cset.concepts:
        for h in c.hooks:
            existing = db.get_creative(h.id)
            if existing is not None and existing.status != "briefed":
                out.kept.append(h.id)
                continue
            db.upsert_creative(models.Creative(
                id=h.id, product_id=cset.product.id, format=STYLE_LABEL[c.style],
                hook=h.text, hook_type=h.hook_type, status="briefed",
                meta={"tags": c.tags_for(h), "concept": c.id, "origin": "concept-lab",
                      "brief": c.brief(h), "aigc_disclosure": DISCLOSURE},
            ))
            out.saved.append(h.id)
    return out


def saved_briefs(db: Database, product_id: str) -> list[models.Creative]:
    return sorted((c for c in db.creatives_for(product_id)
                   if c.meta.get("origin") == "concept-lab"), key=lambda c: c.id)


def render_saved(db: Database, product_id: str) -> str:
    """The briefs you saved, grouped by concept, with where each version stands."""
    rows = saved_briefs(db, product_id)
    if not rows:
        return (f"No saved concepts for {product_id} yet. Run `concepts {product_id} "
                "--save`.\n")
    by_concept: dict[str, list[models.Creative]] = {}
    for c in rows:
        by_concept.setdefault(str(c.meta.get("concept") or c.id), []).append(c)
    unfilmed = sum(1 for c in rows if c.status == "briefed")
    lines = [f"# Saved concepts: {product_id}", "",
             f"{len(by_concept)} concept(s), {len(rows)} hook version(s), {unfilmed} not "
             "filmed yet. Name each video with its version id when you upload.", ""]
    for concept_id, versions in by_concept.items():
        tags = versions[0].meta.get("tags", {})
        brief = versions[0].meta.get("brief", {})
        lines.append(f"## {concept_id} · {STYLE_LABEL.get(tags.get('style'), versions[0].format)}"
                     f" · {PRESENTER_LABEL.get(tags.get('presenter'), 'presenter not set')}")
        for v in versions:
            lines.append(f"  {v.id}  [{v.status}]  {v.hook_type or '':<10}  \"{v.hook}\"")
        if brief:
            lines += [
                f"Problem: \"{brief.get('problem', '')}\"",
                f"Demo: {brief.get('demo', '')}",
                "Benefits: " + " · ".join(f"\"{b}\"" for b in brief.get("benefits", [])),
                f"Buy now: \"{brief.get('buy_now', '')}\"",
                f"CTA: \"{brief.get('cta', '')}\"",
            ]
        lines.append("")
    return "\n".join(lines)
