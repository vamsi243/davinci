"""Keeps the AI from typing figures. It writes a reference, and the value is filled in from the report.

`{value revenue_by_region: NSW}` becomes "revenue of $1.45 million for NSW": measure, value and group
always come from the same place, so one group's figure can't be put against another's name.

The AI's own words are then searched for figures and for claims such as "sells the most". That part
is a word list, so it catches the usual phrasings and can't be a proof.
"""

from __future__ import annotations

import re
from typing import Iterable, Optional

from app.report.analyses import NOT_GIVEN, Headline, Result, show
from app.report.report import Block, Report

REFERENCE = re.compile(r"\{([^{}]*)\}")
FILLED = "\u0000"  # stands in for a reference while the AI's own words are checked

_NUMBER = re.compile(
    r"[$€£]\s?\d[\d,]*(?:\.\d+)?(?:\s?(?:million|billion|thousand|[mbk](?![a-z])))?|\d[\d,]*(?:\.\d+)?(?:\s?(?:million|billion|thousand|[mbk](?![a-z])|%|per ?cent))?",
    re.IGNORECASE,
)
_SPELLED = r"(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|\w+teen|\w+ty|hundred|half a|a) (?:hundred|thousand|million|billion|per ?cent)"
_CLAIM = re.compile(
    r"\b(?:highest|lowest|largest|smallest|biggest|best|worst|strongest|weakest|higher|lower|larger|smaller|bigger|greater|stronger|weaker"
    r"|most(?! recent)|(?<!at )least|majority|(?:more|less|fewer|better|worse) than|ahead of|behind|leads?|leading|leader|top[- ]selling|number one"
    r"|outs(?:old|ells?)|outperform\w*|tops|dominat\w+|grew|grow(?:s|ing|th)?|rose|ris(?:e|es|ing)|fell|fall(?:s|ing)?|declin\w+|drop(?:s|ped|ping)?"
    r"|increas\w+|decreas\w+|doubled?|tripled?|twice|halved?|half|" + _SPELLED + r")\b",
    re.IGNORECASE,
)
_HARMLESS = re.compile(r"\b(?:largest|biggest|highest|smallest|lowest) (?:first|to (?:largest|biggest|highest|smallest|lowest))\b", re.IGNORECASE)


_SILENT = re.compile(r"\breport (?:doesn['’]t|does not|can['’]t|cannot) (?:say|show|explain|include|cover|tell|have)\b", re.IGNORECASE)


class BadReference(ValueError):
    pass


def _key(label: str) -> str:
    return " ".join(label.translate({0x2013: "-", ord("{"): "(", ord("}"): ")"}).casefold().split())


def _lower(text: str) -> str:
    return text[:1].lower() + text[1:]


def _for(result: Result, label: str) -> str:
    if result.shape == "time":
        parts = label.split()
        return ("on " if len(parts) == 3 and not any("labelled with its Monday" in n for n in result.notes) else "in the week of " if len(parts) == 3 else "in ") + label
    if result.shape == "ordered":
        return {"No discount": "with no discount", NOT_GIVEN: "where the discount isn't given"}.get(label, f"with a discount of {_lower(label)}")
    return "where it isn't given" if label == NOT_GIVEN else f"for {label}"


def _figure(result: Result, value: Optional[float], symbol: str) -> str:
    return show(value, result.unit, symbol)


def _is_rest(label: str) -> bool:
    return re.fullmatch(r"All others \([\d,]+\)", label) is not None


def _extreme(block: Block, symbol: str, highest: bool) -> str:
    result = block.result
    named = [(k, v) for k, v in zip(result.labels, result.values) if v is not None and k != NOT_GIVEN and not _is_rest(k)]
    if not named:
        raise BadReference(f"{block.look.id} has no {'highest' if highest else 'lowest'} value.")
    best = (max if highest else min)(v for _, v in named)
    names = [k for k, v in named if v == best]
    word, measure = "highest" if highest else "lowest", result.metric.lower()
    figure = _figure(result, best, symbol)
    if len(names) > 3:
        return f"{len(names)} groups share the {word} {measure}, {figure} each"
    who = " and ".join(_for(result, n) for n in names)
    text = f"{measure} was {word} {who}, at {figure}"
    if any(_is_rest(k) for k in result.labels):
        text += ", among the groups shown"
    if result.shape == "time" and set(names) & {result.labels[0], result.labels[-1]} and any("incomplete" in n for n in result.notes):
        text += " (that period may be incomplete)"
    return text


def _headline(h: Headline, symbol: str) -> str:
    value = show(h.value, h.unit, symbol)
    return f"{value} orders in total" if h.label == "Orders" else f"overall {h.label.lower()} of {value}"


def _resolve(body: str, report: Report) -> str:
    kind, _, rest = body.strip().partition(" ")
    target, _, label = rest.partition(":")
    target, wrong = target.strip(), report.source_check.wrong if report.source_check else []
    if kind == "total":
        for h in report.headlines:
            if _key(h.label) == _key(rest):
                if h.label in wrong:
                    raise BadReference(f"{h.label} doesn't match the original file, so it can't be quoted.")
                return _headline(h, report.symbol)
        raise BadReference(f"There is no total called {rest!r}. Totals: {', '.join(h.label for h in report.headlines)}.")
    block = next((b for b in report.blocks if b.look.id == target), None)
    if kind not in ("value", "share", "highest", "lowest") or block is None:
        raise BadReference(f"{{{body}}} isn't a reference you can use.")
    if target in wrong or not block.result.check_ok:
        raise BadReference(f"The figures in {target} don't match the original file, so they can't be quoted.")
    result = block.result
    if kind in ("highest", "lowest"):
        return _extreme(block, report.symbol, kind == "highest")
    found = [(k, v) for k, v in zip(result.labels, result.values) if _key(k) == _key(label)]
    if len(found) != 1:
        raise BadReference(f"{target} has no single group called {label.strip()!r}. Groups: {', '.join(result.labels[:40])}.")
    name, value = found[0]
    if kind == "value":
        return f"{result.metric.lower()} of {_figure(result, value, report.symbol)} {_for(result, name)}"
    known = [v for v in result.values if v is not None]
    if result.metric not in ("Revenue", "Units sold") or value is None or min(known) < 0 or sum(known) <= 0:
        raise BadReference(f"{target} can't be split into shares.")
    whole = "the total on this chart" if result.shape == "time" else result.metric.lower()
    return f"a {value / sum(known):.1%} share of {whole} {_for(result, name)}"


def _words(text: str) -> str:
    return " ".join(re.findall(r"[\w$€£%.,'-]+", text.casefold())).replace(". ", " ").rstrip(".,")


def _quoted(piece: str, sources: list[str]) -> bool:
    words = _words(piece)
    return bool(words) and any(re.search(rf"(?<!\w){re.escape(words)}(?!\w)", s) for s in sources)


def _labels(report: Report) -> list[str]:
    return sorted({k for b in report.blocks if b.result.shape == "category" for k in b.result.labels if k != NOT_GIVEN}, key=len, reverse=True)


def _named(text: str, labels: list[str]) -> list[re.Match[str]]:
    # Short codes such as SA and WA must match in capitals, or ordinary words would count.
    return [m for k in labels if (m := re.search(rf"(?<!\w){re.escape(k)}(?!\w)", text, 0 if len(k) <= 3 else re.IGNORECASE))]


def fill(text: str, report: Report, user_texts: Iterable[str]) -> str:
    """`text` with its references filled in. Raises BadReference if the AI wrote a figure or a claim itself."""
    values: list[str] = []

    def swap(m: re.Match[str]) -> str:
        values.append(_resolve(m[1], report))
        return FILLED

    own = REFERENCE.sub(swap, text)
    if "{" in own or "}" in own:
        raise BadReference("A reference has a missing bracket.")

    # What a person wrote may be repeated, but only as they wrote it.
    written = [report.title, report.intro, *(b.look.title for b in report.blocks), *(b.look.comment for b in report.blocks)]
    sources = [_words(s) for s in [*user_texts, *written] if s]
    labels = _labels(report)
    periods = {k for b in report.blocks if b.result.shape != "category" for k in b.result.labels}
    years = set(re.findall(r"\b(?:19|20)\d\d\b", " ".join([*periods, report.source_note])))
    plain = own
    for name in sorted({*(t for t in written if t), *periods, *labels}, key=len, reverse=True):
        if re.search(r"\d", name) or _CLAIM.search(name):  # names may hold digits or words like "Best"
            plain = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", lambda m: "_" * len(m[0]), plain, flags=re.IGNORECASE)
    plain = _HARMLESS.sub(lambda m: "_" * len(m[0]), plain)

    for part in re.finditer(r"(?:[^.!?;\n]|(?<=\d)\.(?=\d))+", plain):
        sentence, start = part[0], part.start()
        here = _named(own[start : part.end()], labels)
        for m in _NUMBER.finditer(sentence):
            figure = m[0].strip().rstrip(",")
            small = re.fullmatch(r"\d|10", figure) is not None
            if figure in years or (small and not here):
                continue
            spans = [(min(m.start(), n.start()), max(m.end(), n.end())) for n in here]
            piece = own[start:][slice(*min(spans, key=lambda s: s[1] - s[0]))] if spans else figure
            if not _quoted(piece, sources):
                raise BadReference(f"You typed the figure {figure}. Use a reference for it, or leave it out.")
        if _SILENT.search(sentence):  # "the report doesn't say why sales fell" repeats the question, it doesn't answer it
            continue
        for m in _CLAIM.finditer(sentence):
            before = " ".join(own[start : start + m.start()].split(FILLED)[-1].split()[-3:])
            if not _quoted(f"{before} {m[0]}", sources):
                raise BadReference(f'You wrote "{m[0]}". Use a highest, lowest or share reference to compare groups, or leave the claim out.')
    filled = iter(values)
    out = re.sub(FILLED, lambda _: next(filled), own)
    # A phrase that starts a sentence needs a capital.
    return re.sub(r"(^|[.!?]\s+|\n)([a-z])", lambda m: m[1] + m[2].upper(), out) if values else out


def answer_needs_reference(reply: str, report: Report, last_user_text: str) -> bool:
    """True for an answer like "VIC does." or "Yes.": a claim about the data with nothing to back it."""
    if REFERENCE.search(reply):
        return False
    asked = _CLAIM.search(last_user_text) is not None
    named = _named(reply, _labels(report))
    said = _words(last_user_text)
    refusing = re.search(r"\b(?:can't|cannot|can’t|doesn't|doesn’t|does not|isn't|isn’t|not able|unable|which|what)\b", reply, re.IGNORECASE)
    if asked and not refusing and (named or re.match(r"\s*(?:yes|no|correct|right|that's right|it is|it does)\b", reply, re.IGNORECASE)):
        return True
    return any(_words(m[0]) not in said for m in named) and not refusing
