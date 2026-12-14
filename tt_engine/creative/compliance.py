"""The compliance guardrail (Part 7) — this keeps the shop alive.

AI-generated UGC-style content is standard and fine. What is NOT fine: fabricated
testimonials and false claims (deceptive advertising under FTC rules and against TikTok
policy). Follow TikTok's AI-content disclosure. Use Soul ID personas you have rights to.
Never generate a result the product does not deliver.

This module scans generated copy for risky patterns and surfaces the required disclosure.
It is a guardrail, not legal advice — when a hook trips a flag, rewrite it.

The presenter rule. The more human the AI actor looks, the more its words read as a
real person's endorsement — so realism raises the stakes on every line it speaks. An
AI presenter has never used the product. It can SHOW (the demo is real footage of the
real sample), DESCRIBE, and talk to the viewer. It cannot claim experience ("I've been
using this", "one week with", "changed my life"): that is a testimonial from someone
who doesn't exist, which the FTC's 2024 rule on fake reviews and testimonials (16 CFR
Part 465) names outright. The same line spoken by YOU, about a sample you actually
used, is fine — the flag says so.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

DISCLOSURE = (
    "AI-generated / AI-assisted content. Disclose per TikTok's AI-content policy and FTC "
    "guidance. Use a Soul ID persona you hold rights to — do not depict a real, identifiable "
    "person without permission."
)

# Absolute / medical / fabricated-claim patterns that read as deceptive advertising.
_CLAIM_PATTERNS = [
    (r"\bcure[sd]?\b", "medical 'cure' claim"),
    (r"\b(fda|clinically|doctor)\s+(approved|proven|recommend(ed)?)\b", "unsubstantiated authority claim"),
    (r"\bguarantee(d|s)?\b", "absolute 'guarantee' claim"),
    (r"\b100%\b", "absolute '100%' claim"),
    (r"\bmiracle\b", "'miracle' claim"),
    (r"\bcures?\s+(anxiety|depression|cancer|disease)\b", "medical condition claim"),
    (r"\blose\s+\d+\s*(lbs|pounds|kg)\b", "specific weight-loss claim"),
    (r"\bpermanent(ly)?\b", "'permanent' result claim"),
    (r"\b(vets?|doctors?|dermatologists?|dentists?|experts?)\s+"
     r"(suggested|recommended|recommend|approved|swear)\b",
     "unsubstantiated expert endorsement"),
]

# Patterns that imply a fabricated testimonial (a claimed real person's specific result).
_TESTIMONIAL_PATTERNS = [
    (r"\breal customer\b", "implies a real testimonial — must be genuine"),
    (r"\b\d+,?\d*\s+(people|customers|women|men)\s+(can't be wrong|agree|love)\b",
     "fabricated social-proof count"),
    (r"\bverified buyer\b", "implies a verified review — must be genuine"),
]

EXPERIENCE = ("first-person experience claim — only true if the real person on camera "
              "used it; an AI presenter never has")
POPULARITY = "popularity or scarcity you can't verify — say it only if it's literally true"
UNEDITED = "claims the video is unedited or not AI — false on any AI-made or AI-assisted video"
HIDDEN_AD = "hides that this is an ad — you're the seller, so it always is"

# Lines that only a real person with real experience of the product can say.
_EXPERIENCE_PATTERNS = [
    (r"\bi(?:'ve| have)? (?:finally )?(?:tested|tried|been using|used|bought|ordered)\b",
     EXPERIENCE),
    (r"\b(?:after|since|until) i (?:got|tried|bought|started|used)\b", EXPERIENCE),
    (r"\bhow i (?:finally )?(?:stopped|fixed|beat|got rid)\b", EXPERIENCE),
    (r"\b(?:a|one|two|three|six|\d+) (?:day|week|month)s? with\b", EXPERIENCE),
    (r"\bday\s*\d+\s*(?:vs\.?|versus)\s*day\s*\d+\b", EXPERIENCE),
    (r"\bafter \d+ (?:days|weeks|months)\b", EXPERIENCE),
    (r"\b(?:gave me|changed my|saved my)\b", EXPERIENCE),
    (r"\bme before\b|\bmy (?:routine|skin|hair|shelf|kitchen|dog|cat|setup) before\b",
     EXPERIENCE),
    (r"\b(?:no regrets|buy again|still obsessed|rating my|my followers)\b", EXPERIENCE),
    (r"\b(?:wish i knew|didn'?t expect|didn'?t believe|nobody warned me)\b", EXPERIENCE),
    (r"\bfirst try\b.*\bvs\.? now\b", EXPERIENCE),
]

_POPULARITY_PATTERNS = [
    (r"\bsold out\b|\bsells out\b|\bbefore it'?s gone\b|\blimited stock\b"
     r"|\bstock is moving\b|\bstill in stock\b|\bselling fast\b", POPULARITY),
    (r"\beveryone(?:'s)? (?:is |keeps )?(?:obsessed|talking|asks|asking|buying|loves|kitchen)\b",
     POPULARITY),
    (r"\bnobody (?:shut|shuts) up about\b", POPULARITY),
    (r"\b(?:trend|trending|viral|tiktok is hiding)\b|\bgatekeep", POPULARITY),
]

_UNEDITED_PATTERNS = [
    (r"\bno (?:edits|cuts|filter|script)\b|\bzero cuts\b|\bunedited\b"
     r"|\bnot ai\b|\bno ai\b", UNEDITED),
]

_HIDDEN_AD_PATTERNS = [
    (r"\bjust sharing\b|\bnot sponsored\b|\bnot an ad\b|\bnobody paid me\b", HIDDEN_AD),
]

# Every rule set the sweep runs. Order is the order flags are reported in.
_ALL_PATTERNS = (_CLAIM_PATTERNS + _TESTIMONIAL_PATTERNS + _EXPERIENCE_PATTERNS
                 + _POPULARITY_PATTERNS + _UNEDITED_PATTERNS + _HIDDEN_AD_PATTERNS)

# Handed to every LLM that writes copy for an AI presenter, so generated lines start
# honest instead of being caught afterwards.
PRESENTER_RULE = (
    "The on-camera presenter is an AI persona who has never used the product. It may "
    "show, describe, and speak to the viewer. It must never claim personal experience "
    "(no 'I tried', 'I've been using', 'one week with', 'changed my life', 'my routine "
    "before'), never claim popularity or scarcity (no 'sold out', 'everyone's obsessed', "
    "'trending', 'viral'), never claim the video is unedited or not AI, and never hide "
    "that this is an ad."
)


@dataclass
class ComplianceReport:
    text: str
    issues: list[str] = field(default_factory=list)
    requires_disclosure: bool = True

    @property
    def ok(self) -> bool:
        return not self.issues

    @property
    def summary(self) -> str:
        if self.ok:
            return "compliant (still add AI-content disclosure)"
        return "REWRITE: " + "; ".join(self.issues)


def review_text(text: str) -> ComplianceReport:
    issues: list[str] = []
    low = text.lower()
    for pattern, label in _ALL_PATTERNS:
        if re.search(pattern, low) and label not in issues:
            issues.append(label)
    return ComplianceReport(text=text, issues=issues, requires_disclosure=True)


def review_batch(texts: list[str]) -> list[ComplianceReport]:
    return [review_text(t) for t in texts]
