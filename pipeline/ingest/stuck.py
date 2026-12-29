"""A note number read together with the first word of a usual heading: "2Tangible fixed assets" -> "2" "Tangible" "fixed" "assets"."""
from __future__ import annotations

import re
from dataclasses import replace

from ..model import Document

_STUCK = re.compile(r"([1-9]\d?)([.)]?)([A-Z][A-Za-z]{3,}:?)")
HEADING = re.compile(
    r"accounting policies|(?:tangible |intangible )?(?:fixed )?assets?(?: investments?)?|(?:called up )?share capital|debtors?|stocks?|"
    r"creditors?\W+amounts falling due .*|related party (?:transactions|disclosures)|(?:ultimate )?controlling party|"
    r"transactions with directors|loans to directors|taxation|reserves|investments?(?: \(fixed assets\))?|going concern", re.I)


def split_stuck_numbers(doc: Document) -> Document:
    for page in doc.pages:
        for line in page.lines:
            word = line.words[0]
            found = _STUCK.fullmatch(word.text.strip())
            if not found or int(found[1]) > 40 or line.x0 > page.width * .24:
                continue
            title = " ".join([found[3], *(other.text for other in line.words[1:])]).strip().rstrip(".:")
            if not HEADING.fullmatch(title):
                continue
            cut = word.x0 + (word.x1 - word.x0) * len(found[1] + found[2]) / len(word.text.strip())
            line.words[:1] = [replace(word, text=found[1] + found[2], x1=cut, alt="", doubt=False),
                              replace(word, text=found[3], x0=cut, alt="", doubt=False)]
    return doc
