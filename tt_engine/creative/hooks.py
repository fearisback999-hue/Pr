"""20 hooks across four types (Part 7). Each ≤10 words, written to stop a thumb in the
first frame. LLM-generated when available; deterministic templates otherwise."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from ..llm import LLMClient, LLMUnavailable
from ..psychology import PsychProfile
from .compliance import PRESENTER_RULE

HOOK_TYPES = ("curiosity", "problem", "shock", "transformation")

_SYSTEM = (
    "You write scroll-stopping TikTok Shop ad hooks. Each hook is <= 10 words, punchy, and "
    "designed to stop a thumb in the first frame. Lead with the product's single psychological "
    "trigger. Never fabricate testimonials or claim results the product does not deliver. "
    + PRESENTER_RULE
)

_SCHEMA = {
    "type": "object",
    "properties": {
        "hooks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "type": {"type": "string", "enum": list(HOOK_TYPES)},
                },
                "required": ["text", "type"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["hooks"],
    "additionalProperties": False,
}


@dataclass
class Hook:
    text: str
    type: str  # one of HOOK_TYPES


_TEMPLATES = {
    "curiosity": [
        "Is the {name} worth it? Watch first",
        "Most people miss what the {name} does here",
        "The {name} trick worth knowing",
        "Skeptical of the {name}? Watch this",
        "POV: you just found the {name}",
        "What the {name} does at 0:07 is wild",
        "The {name}, tested on camera",
        "The {name} detail you'd miss in photos",
        "Things to know before buying the {name}",
        "The {name}: what it does, what it doesn't",
        "The {name} explained in 20 seconds",
        "So THIS is what the {name} does",
        "Five questions to ask before buying the {name}",
    ],
    "problem": [
        "Still dealing with {pain}? Watch this",
        "{pain}? Here's what the {name} does about it",
        "If {pain} ruins your day, you need this",
        "Tired of {pain}? Watch the {name}",
        "Stop ignoring {pain} — try the {name}",
        "{pain}, every single day? Look at this",
        "Your {pain} isn't normal. Watch",
        "The real reason {pain} keeps happening",
        "{pain}? This is the fix to try",
        "Nobody talks about {pain}. Let's fix it",
        "3 signs {pain} is costing you",
        "The {name} vs {pain}: live test",
        "How to finally stop {pain}",
    ],
    "shock": [
        "Wait… the {name} actually does THAT?",
        "This {name} clip broke my brain",
        "You won't believe what the {name} does",
        "Okay the {name} is kind of insane",
        "I was NOT ready for the {name}",
        "The {name} just did something illegal-feeling",
        "The {name} demo, start to finish",
        "My jaw is on the floor. The {name}",
        "The {name} at full power is unreal",
        "Did the {name} just do that live?",
        "Just the {name}, doing its thing. Watch",
        "The {name} part nobody shows you",
        "Speechless. The {name}. That's the video",
    ],
    "transformation": [
        "From {pain} to relief with one {name}",
        "Watch the {name} change this instantly",
        "Before vs after using the {name}",
        "30 seconds of the {name}. Watch",
        "The {name}, and the time it saves",
        "Before and after the {name}, same spot",
        "The {name} glow-up nobody expected",
        "The {name} on a real mess. Look",
        "What changes with the {name}",
        "A routine, before vs after the {name}",
        "The {name} upgrade you can see",
        "Proof the {name} actually works",
        "Small purchase. Big difference. The {name}",
    ],
}


def _truncate_10(text: str) -> str:
    words = text.split()
    return text if len(words) <= 10 else " ".join(words[:10])


def generate_hooks(
    product_name: str,
    psych: PsychProfile,
    n: int = 20,
    llm: Optional[LLMClient] = None,
    category: str = "",
) -> list[Hook]:
    """`category` pulls in the product-type's native hook angles (a fit check for
    clothing, a settings reveal for gadgets) — a try-on hook on a gadget, or vice
    versa, is exactly the sameness that makes feeds smell generated."""
    llm = llm or LLMClient()
    if llm.available:
        try:
            from .category_styles import style_for
            style = style_for(category)
            cat_note = (f"Product type: {style.label}. Its native angles: "
                        + "; ".join(t for _, t in style.hook_templates[:3])
                        + "\n" if style.hook_templates else "")
            user = (
                f"Product: {product_name}\n"
                f"{cat_note}"
                f"Psychological spine: {psych.spine}\n"
                f"Primary trigger: {psych.emotional_trigger}\n"
                f"Pain point: {psych.pain_point}\n\n"
                f"Write exactly {n} hooks, balanced across the four types "
                f"({', '.join(HOOK_TYPES)}). Each <= 10 words. Make them sound "
                f"native to how this product type is actually filmed."
            )
            data = llm.complete_json(_SYSTEM, user, _SCHEMA, max_tokens=2500)
            hooks = [
                Hook(text=_truncate_10(h["text"]), type=h["type"])
                for h in data.get("hooks", [])
                if h.get("text") and h.get("type") in HOOK_TYPES
            ]
            if hooks:
                return hooks[:n]
        except LLMUnavailable:
            pass
    return _offline_hooks(product_name, psych, n, category)


def _offline_hooks(product_name: str, psych: PsychProfile, n: int,
                   category: str = "") -> list[Hook]:
    # short pain phrase for templates
    pain = psych.pain_point.split(",")[0].split(" they ")[0].strip().lower()
    if len(pain.split()) > 4:
        pain = " ".join(pain.split()[:4])
    short_name = product_name.split("(")[0].strip()

    def _mk(tmpl: str, htype: str) -> Hook:
        return Hook(text=_truncate_10(tmpl.format(name=short_name, pain=pain)),
                    type=htype)

    hooks: list[Hook] = []
    seen: set[str] = set()

    def _add(h: Hook) -> None:
        if h.text not in seen:
            hooks.append(h)
            seen.add(h.text)

    # Category-native angles lead — they're what makes a clothing hook read like
    # clothing and a gadget hook read like a gadget.
    from .category_styles import style_for
    for htype, tmpl in style_for(category).hook_templates:
        if len(hooks) < n:
            _add(_mk(tmpl, htype))

    # Then the generic pool keeps every hook type represented and fills to n.
    per_type = max(1, n // len(HOOK_TYPES))
    for htype in HOOK_TYPES:
        for tmpl in _TEMPLATES[htype][:per_type]:
            if len(hooks) < n:
                _add(_mk(tmpl, htype))
    flat = [(t, tmpl) for t in HOOK_TYPES for tmpl in _TEMPLATES[t]]
    i = 0
    while len(hooks) < n and i < len(flat):
        t, tmpl = flat[i]
        _add(_mk(tmpl, t))
        i += 1
    result = hooks[:n]
    # Category templates leading must never crowd a hook TYPE out entirely —
    # swap tail slots until all four types are represented.
    present = {h.type for h in result}
    slot = len(result) - 1
    for t in HOOK_TYPES:
        if t not in present and slot >= 0:
            h = _mk(_TEMPLATES[t][0], t)
            if h.text not in {x.text for x in result}:
                result[slot] = h
                slot -= 1
                present.add(t)
    return result
