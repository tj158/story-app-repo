"""Stand-in story text used when Gemini is off or has hit its cap.

This is plain Python, not an agent framework. Templates are filled with the
story's own title, premise, brief and last passage, and the template is
picked from the story id and turn number so the same wording does not repeat.
"""

from __future__ import annotations

import hashlib
import re

WRITER_ROLES = ("plot", "character", "dialogue")
ALL_ROLES = ("plot", "character", "dialogue", "critic")

_FALLBACK_TAG = re.compile(
    r"\s*\[(?:daily cap|rpm cap|llm error);\s*mock fallback\]",
    re.IGNORECASE,
)

_STOP = {
    "A", "An", "The", "And", "Or", "But", "If", "In", "On", "At", "To", "For",
    "Of", "By", "From", "With", "As", "After", "Before", "When", "While",
    "Then", "This", "That", "These", "Those", "There", "Here", "His", "Her",
    "Their", "Our", "Your", "Its", "One", "Two", "Three", "Four", "Five",
    "Six", "Seven", "Eight", "Nine", "Ten", "Monday", "Tuesday", "Wednesday",
    "Thursday", "Friday", "Saturday", "Sunday", "January", "February", "March",
    "April", "May", "June", "July", "August", "September", "October",
    "November", "December", "AM", "PM",
}


def strip_fallback_tags(text: str) -> str:
    """Remove fallback markers so they never appear in story content."""
    if not text:
        return ""
    return _FALLBACK_TAG.sub("", text).strip()


def _pick(story_id: str, seq: int, role: str, items: list[str]) -> str:
    # Offset by story so two stories are not on the same pattern, then step
    # with the turn number so a role does not repeat a template too soon.
    seed = hashlib.sha256(f"{story_id}:{role}".encode()).hexdigest()
    offset = int(seed[:8], 16)
    return items[(offset + max(seq, 0)) % len(items)]


def _first_sentence(text: str, limit: int = 180) -> str:
    text = " ".join((text or "").split())
    if not text:
        return ""
    for sep in (". ", "! ", "? "):
        if sep in text:
            text = text.split(sep, 1)[0].rstrip(".")
            break
    if len(text) > limit:
        text = text[: limit - 1].rsplit(" ", 1)[0] + "…"
    return text


def _names(premise: str, title: str = "") -> list[str]:
    """Pick character names from the premise, not from the title or tech terms."""
    text = premise or ""
    skip = set(_STOP)
    skip.update(re.findall(r"[A-Za-z]+", title or ""))
    skip.update({
        "Kubernetes", "Docker", "Linux", "Python", "Google", "Amazon", "Azure",
        "Microsoft", "Cloud", "Cluster", "Node", "Exam", "University", "Campus",
        "Finals", "Load", "Balancer", "Project", "Chaos", "Group", "Story",
        "Credit", "Budget", "Region", "Studio", "Gemini", "Vertex",
    })
    names: list[str] = []

    def add(name: str) -> None:
        name = " ".join(name.split())
        if not name or name in names:
            return
        first = name.split()[0]
        if first in skip or name in skip:
            return
        # Drop "Hale" if we already have "Mr Hale", and the other way around.
        for existing in list(names):
            if name in existing.split() or existing in name.split() or name.endswith(" " + existing) or existing.endswith(" " + name):
                if len(name) > len(existing):
                    names.remove(existing)
                else:
                    return
        names.append(name)

    for match in re.finditer(
        r"\b((?:Dr|Mr|Mrs|Ms|Miss|Prof|Professor|Dean)\s+[A-Z][a-z]+)\b",
        text,
    ):
        add(match.group(1))
    for match in re.finditer(r"\b(?:called|named)\s+([A-Z][a-z]+)\b", text):
        add(match.group(1))
    for match in re.finditer(r"\b([A-Z][a-z]+),\s+(?:a|an|the|who)\b", text):
        add(match.group(1))
    # "Priya, Leo and Mr Hale" mid-list first names
    for match in re.finditer(r"(?:^|[,;]|\band\b)\s*([A-Z][a-z]+)\b", text):
        token = match.group(1)
        # skip sentence-initial common nouns already in skip; also skip if the
        # match sits at the very start of the premise (often not a name).
        if match.start(1) == 0:
            continue
        add(token)
    return names[:4]


def _who(names: list[str], kind: str) -> str:
    if not names:
        return {
            "one": "someone in the group",
            "two": "two of them",
            "group": "the group",
        }[kind]
    if kind == "one":
        return names[0]
    if kind == "two":
        if len(names) >= 2:
            return f"{names[0]} and {names[1]}"
        return f"{names[0]} and a classmate"
    if len(names) == 1:
        return f"{names[0]} and the others"
    if len(names) == 2:
        return f"{names[0]} and {names[1]}"
    return f"{names[0]}, {names[1]} and the others"



def _group_was(group: str) -> str:
    if group == "the group":
        return "The group was"
    return f"{_cap(group)} were"

def _cap(text: str) -> str:
    if not text:
        return text
    return text[0].upper() + text[1:]


def context_from_snapshot(snapshot: dict | None) -> dict:
    meta = (snapshot or {}).get("meta") or {}
    constraints = meta.get("constraints") or {}
    entries = (snapshot or {}).get("entries") or []
    last = entries[-1]["content"] if entries else ""
    title = (meta.get("title") or "the story").strip()
    premise = " ".join((meta.get("premise") or "").split())
    return {
        "story_id": str(meta.get("id") or "story"),
        "seq": int(meta.get("turn_count") or 0) + 1,
        "title": title,
        "premise": premise or "The group has a job to finish.",
        "goals": " ".join((constraints.get("goals") or "").split()),
        "style": " ".join((constraints.get("style") or "").split()),
        "tone": " ".join((constraints.get("tone") or "").split()),
        "banned": " ".join((constraints.get("banned") or "").split()),
        "notes": " ".join((constraints.get("notes") or "").split()),
        "critic_feedback": " ".join((meta.get("critic_feedback") or "").split()),
        "previous": _first_sentence(last),
        "names": _names(premise, title),
    }


def _goal_clause(ctx: dict) -> str:
    goals = ctx.get("goals") or ""
    if not goals:
        return "keep the story moving"
    return goals.rstrip(".")


def _brief_sentence(ctx: dict) -> str:
    goals = _goal_clause(ctx)
    return f"The brief was still this: {goals}."


def _soften(text: str) -> str:
    text = (text or "").strip()
    if not text:
        return text
    if text[0].isupper() and not text[:2] in {"I ", "I'"}:
        return text[0].lower() + text[1:]
    return text


def _tone_clause(ctx: dict) -> str:
    bits = [_soften(b) for b in (ctx.get("tone"), ctx.get("style")) if b]
    if not bits:
        return ""
    return "The writing stayed " + " and ".join(bits).rstrip(".") + "."


def _prev_clause(ctx: dict) -> str:
    prev = ctx.get("previous") or ""
    if not prev:
        return "Nothing had been written down yet"
    return prev[0].upper() + prev[1:] if prev else prev


def mock_proposal(role: str, ctx: dict) -> tuple[str, str]:
    """Return (analysis, passage) for a writing role."""
    title = ctx["title"]
    premise = ctx["premise"].rstrip(".")
    brief = _brief_sentence(ctx)
    goals = _goal_clause(ctx)
    tone = _tone_clause(ctx)
    prev = _prev_clause(ctx)
    names = ctx["names"]
    one = _who(names, "one")
    two = _who(names, "two")
    group = _who(names, "group")
    first = one.split()[0]
    critic = ctx.get("critic_feedback") or ""
    seq = int(ctx["seq"])
    story_id = ctx["story_id"]

    plot = [
        (
            f"{_group_was(group)} still stuck with the same problem. {premise}. "
            f"After that last beat, the plan had to change. {prev}. "
            f"{brief} {tone}"
        ).strip(),
        (
            f"Work on {title} did not pause. {premise}. "
            f"{prev}, and that left little cover for another delay. "
            f"{_cap(one)} pushed the others on. {brief} {tone}"
        ).strip(),
        (
            f"A practical snag landed in the middle of {title}. {premise}. "
            f"{_cap(group)} tried to hold the original plan, then had to admit it was slipping. "
            f"{prev}. {brief} {tone}"
        ).strip(),
        (
            f"Morning brought a harder choice than anyone on {title} wanted. {premise}. "
            f"{_cap(two)} argued for a safer path. {brief} "
            f"{prev}. They went forward anyway. {tone}"
        ).strip(),
        (
            f"The plot of {title} turned on a missed step. {premise}. "
            f"{prev}. {_cap(group)} had to recover without losing sight of the aim. {brief} {tone}"
        ).strip(),
    ]
    character = [
        (
            f"{_cap(one)} went quiet after the latest setback on {title}. {premise}. "
            f"{prev}. Under the surface was a simple worry about whether they could still follow the brief. {brief} {tone}"
        ).strip(),
        (
            f"It was {one} who felt the weight of {title} most clearly. {premise}. "
            f"{prev}. A small habit, checking the notes again, gave away how much this mattered. {brief} {tone}"
        ).strip(),
        (
            f"{_cap(two)} looked at each other and dropped the bravado. {premise}. "
            f"The work on {title} had become personal. {prev}. {brief} {tone}"
        ).strip(),
        (
            f"{_cap(one)} almost walked away from {title}. {premise}. "
            f"{prev}. Pride and loyalty pulled in different directions, until the brief won out. {brief} {tone}"
        ).strip(),
        (
            f"Doubt sat with {one} for a long minute. {premise}. "
            f"{prev}. Then {first} gathered the others and went back to the job. {brief} {tone}"
        ).strip(),
    ]
    dialogue = [
        (
            f"\"We can't keep guessing,\" {one} said, looking at the notes for {title}. "
            f"\"Remember the job: {premise}.\" "
            f"\"I know,\" came the reply. \"Last time we saw it clearly. {prev}.\" "
            f"\"Then we stick to the brief. {goals}.\" {tone}"
        ).strip(),
        (
            f"\"Tell me we still have time,\" {one} said. "
            f"\"For {title}? Barely. {premise}.\" "
            f"\"So what changed?\" "
            f"\"{prev}. That's what changed. We follow the brief, or we fail in public. {goals}.\" {tone}"
        ).strip(),
        (
            f"{_cap(two)} stood over the same screen. "
            f"\"This is the bit I hate,\" one of them muttered. "
            f"\"{premise}.\" "
            f"\"And after that?\" "
            f"\"{prev}. The brief is still the brief: {goals}.\" {tone}"
        ).strip(),
        (
            f"\"If we follow the brief, this is what it says: {goals},\" {one} said. "
            f"\"That's been the job since the start. {premise}.\" "
            f"\"People will see this.\" "
            f"\"Let them. {prev}. We fix it in the open.\" {tone}"
        ).strip(),
        (
            f"\"Stop. Look at what we actually have,\" {one} said. "
            f"\"{title}. {premise}.\" "
            f"\"I have been looking. {prev}.\" "
            f"\"Good. Then we stay with the brief and we do it together. {goals}.\" {tone}"
        ).strip(),
    ]

    templates = {"plot": plot, "character": character, "dialogue": dialogue}
    body = _pick(story_id, seq, role, templates.get(role, plot))

    analyses = {
        "plot": [
            f"The plot needed a clear next step that still fitted the brief: {goals}.",
            f"I moved the story on from the last passage and kept this in view: {goals}.",
            f"A setback felt honest here, as long as the group still followed the brief: {goals}.",
        ],
        "character": [
            f"I stayed with {one} and how they felt about the brief: {goals}.",
            f"The last passage left room to show doubt, without dropping the brief: {goals}.",
            f"A quieter moment for {one} felt right after what just happened.",
        ],
        "dialogue": [
            f"A short conversation was the clearest way to show the brief: {goals}.",
            f"I let {two} argue it out, then point the group back to the work.",
            f"Spoken lines felt like the right way to carry the {_soften(ctx.get('tone') or 'current')} tone.",
        ],
    }
    analysis = _pick(story_id, seq, f"{role}-why", analyses.get(role, analyses["plot"]))
    if critic:
        analysis = analysis.rstrip(".") + ", taking the last critic note into account."
    return analysis, strip_fallback_tags(body)


def mock_evaluation(evaluator_role: str, proposal: dict, ctx: dict) -> str:
    role = proposal.get("role") or "plot"
    goals = _goal_clause(ctx)
    score = 7.4
    if role == evaluator_role:
        score = 8.1
    elif evaluator_role == "critic":
        score = 8.0 if role in WRITER_ROLES else 6.5
    reasons = {
        "plot": f"It moves the story on and still follows the brief: {goals}.",
        "character": f"It shows how someone in the group feels about the brief: {goals}.",
        "dialogue": "The spoken lines stay on the brief and keep the scene moving.",
        "critic": "As a review this is useful, but it should not be printed as story text.",
    }
    reason = reasons.get(role, reasons["plot"])
    if evaluator_role == "critic":
        reason = f"Fits the brief reasonably well: {goals}. " + reason
    return f"SCORE: {score}\nVETO: no\nRATIONALE: {reason}"
