"""The presenter rule: the more human the AI actor looks, the more its words count as a
real person's endorsement. An AI presenter has never used the product, so no built-in
line may claim experience, invent popularity or scarcity, call the video unedited, or
hide that it's an ad. These tests sweep every category's offline pack so a new
template can't reintroduce one."""

import pytest

from tt_engine.creative import build_pack, build_slideshows
from tt_engine.creative import hooks as hooks_mod
from tt_engine.creative import scripts as scripts_mod
from tt_engine.creative.category_styles import all_styles
from tt_engine.creative.compliance import (
    EXPERIENCE,
    HIDDEN_AD,
    POPULARITY,
    PRESENTER_RULE,
    UNEDITED,
    review_text,
)
from tt_engine.db import models
from tt_engine.psychology import analyze


def _product(category: str) -> models.Product:
    return models.Product(id=f"P-{category or 'x'}", name="Doorway Pull-Up Bar",
                          category=category)


@pytest.mark.parametrize("category", [s.key for s in all_styles()] + [""])
def test_every_categorys_offline_pack_is_clean(category):
    product = _product(category)
    psych = analyze(product.name, ["sturdy, no screws needed"], category)
    pack = build_pack(product, psych)
    assert not pack.flagged, [f"{c.summary} → {c.text}" for c in pack.flagged]


def test_slideshow_overlays_are_clean():
    product = _product("home")
    psych = analyze(product.name, ["sturdy, no screws needed"], "home")
    plan = build_slideshows(product, psych, n=6)
    overlays = [sl.overlay for post in plan.posts for sl in post.slides if sl.overlay]
    assert overlays
    bad = [(o, review_text(o).issues) for o in overlays if not review_text(o).ok]
    assert not bad, bad


@pytest.mark.parametrize("line,label", [
    ("I tested the pull-up bar so you don't have to", EXPERIENCE),
    ("One week with the pull-up bar. Look", EXPERIENCE),
    ("Day 1 vs day 7 with the pull-up bar", EXPERIENCE),
    ("It gave me my evenings back", EXPERIENCE),
    ("Rating my pull-up bar after 30 days", EXPERIENCE),
    ("Tap the cart before it sells out", POPULARITY),
    ("Why is everyone obsessed with this?", POPULARITY),
    ("The viral pull-up bar", POPULARITY),
    ("No edits. Just the bar.", UNEDITED),
    ("This is real, not AI", UNEDITED),
    ("Genuinely just sharing, not sponsored", HIDDEN_AD),
])
def test_each_rule_catches_its_lines(line, label):
    assert label in review_text(line).issues


@pytest.mark.parametrize("line", [
    "Before vs after using the pull-up bar",        # demo claim — the demo is real footage
    "Is the pull-up bar worth it? Watch first",
    "I was NOT ready for the pull-up bar",           # a reaction, not a usage claim
    "Watch the pull-up bar take my full weight",
    "Things to know before buying the pull-up bar",
    "Tap the orange cart to see today's price.",
])
def test_honest_lines_are_not_flagged(line):
    assert review_text(line).ok, review_text(line).issues


def test_expert_endorsement_is_flagged():
    assert not review_text("Vet suggested trying this").ok


def test_llm_writers_get_the_presenter_rule():
    # Generated copy must start honest, not just get caught afterwards.
    assert PRESENTER_RULE in hooks_mod._SYSTEM
    assert PRESENTER_RULE in scripts_mod._SYSTEM
