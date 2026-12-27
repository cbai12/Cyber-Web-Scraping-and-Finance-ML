"""Text extraction for SEC cyber-incident filings.

Works on the visible text of 8-K (Items 1.05 / 8.01 / 7.01 and Exhibit 99
press releases), 10-Q and 10-K documents. Everything here is a heuristic:
results are evidence candidates for review, never confirmed values. Nothing is
inferred when the filing does not say it; missing stays ``None``.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import Decimal
from html.parser import HTMLParser

# --------------------------------------------------------------------------- #
# HTML -> text
# --------------------------------------------------------------------------- #

_BLOCK_TAGS = {
    "p", "div", "br", "tr", "li", "table", "h1", "h2", "h3", "h4", "h5", "h6",
    "td", "th", "section", "article", "title",
}
_SKIP_TAGS = {"script", "style", "head", "ix:header"}


class VisibleText(HTMLParser):
    """Visible text with a newline at each block boundary.

    Skips scripts, styles, the document head and the hidden inline-XBRL header.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in _SKIP_TAGS:
            self._skip_depth += 1
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in _SKIP_TAGS and self._skip_depth:
            self._skip_depth -= 1
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip_depth and data.strip():
            # Line breaks inside a paragraph are just source wrapping.
            self.parts.append(re.sub(r"\s+", " ", data))

    def text(self) -> str:
        joined = " ".join(self.parts).replace("\xa0", " ")
        lines = (re.sub(r"[ \t\r\f\v]+", " ", line).strip() for line in joined.split("\n"))
        return "\n".join(line for line in lines if line)


def html_to_text(html: str) -> str:
    if "<" not in html[:2000]:
        # Plain-text filing (older EDGAR documents): paragraphs are separated by
        # blank lines and wrapped at a fixed width.
        paragraphs = re.split(r"\n\s*\n", html)
        return "\n".join(
            re.sub(r"\s+", " ", paragraph).strip() for paragraph in paragraphs if paragraph.strip()
        )
    parser = VisibleText()
    parser.feed(html)
    parser.close()
    return parser.text()


_ABBREVIATION_END = re.compile(
    r"(?:\b(?:Inc|Corp|Co|Ltd|LLC|L\.L\.C|L\.P|N\.A|No|Nos|U\.S|Mr|Ms|Dr|St|Jr|vs|approx|et\s+al))\.$"
)


def split_sentences(text: str) -> list[str]:
    sentences: list[str] = []
    for line in text.split("\n"):
        pieces = re.split(r"(?<=[.!?;])\s+(?=[A-Z(\"\u201c])", line)
        buffer = ""
        for piece in pieces:
            buffer = f"{buffer} {piece}".strip() if buffer else piece.strip()
            if not _ABBREVIATION_END.search(buffer):
                sentences.append(buffer)
                buffer = ""
        if buffer:
            sentences.append(buffer)
    return [sentence for sentence in sentences if sentence]


# --------------------------------------------------------------------------- #
# 8-K item sections
# --------------------------------------------------------------------------- #

_ITEM_HEAD = re.compile(r"(?im)^\s*Item\s*(\d{1,2}\.\d{2})\b")
_SECTION_END = re.compile(
    r"(?im)^\s*(?:SIGNATURES?\b|Cautionary\s+(?:Note|Statement)|"
    r"(?:Special\s+Note\s+Regarding\s+)?Forward[- ]Looking\s+Statements\b)"
)


def item_sections(text: str) -> dict[str, str]:
    """Return ``{"1.05": "...", "8.01": "...", ...}`` for each 8-K item heading."""
    heads = list(_ITEM_HEAD.finditer(text))
    sections: dict[str, str] = {}
    for index, head in enumerate(heads):
        end = heads[index + 1].start() if index + 1 < len(heads) else len(text)
        body = text[head.start():end]
        stop = _SECTION_END.search(body, 1)
        if stop:
            body = body[: stop.start()]
        sections.setdefault(head.group(1), "")
        sections[head.group(1)] += body.strip() + "\n"
    return sections


def without_forward_looking(text: str) -> str:
    stop = _SECTION_END.search(text)
    return text[: stop.start()] if stop else text


def incident_text(text: str, items: tuple[str, ...] = ("1.05", "8.01", "7.01")) -> str:
    """The part of an 8-K / press release that describes the incident."""
    sections = item_sections(text)
    chosen = [sections[item] for item in items if item in sections]
    if chosen and any(CYBER_EVENT.search(part) for part in chosen):
        return "\n".join(chosen)
    return without_forward_looking(text)


# --------------------------------------------------------------------------- #
# Incident narrative, date, attack type, records, data types
# --------------------------------------------------------------------------- #

CYBER_EVENT = re.compile(
    r"\b(?:cyber[- ]?(?:security\s+)?(?:incident|attack|event|intrusion|breach)s?|"
    r"ransomware|unauthori[sz]ed\s+(?:access|third[- ]part(?:y|ies)|actor|party|user)|"
    r"threat\s+actors?|malicious\s+(?:actor|activity|software|code|cyber)|"
    r"data\s+(?:security\s+)?(?:incident|breach)|security\s+(?:incident|breach)|"
    r"network\s+intrusion|business\s+email\s+compromise|phishing|malware)\b",
    re.IGNORECASE,
)
_NARRATIVE = re.compile(
    r"\b(?:detected|identified|discovered|became\s+aware|learned|experienced|suffered|"
    r"was\s+(?:the\s+)?(?:target|victim|subject)|were\s+(?:the\s+)?(?:target|victim|subject)|"
    r"determined\s+that|impacted\s+by|affected\s+by|is\s+investigating|"
    r"(?:activated|initiated)\s+(?:its|our)\s+(?:cybersecurity\s+)?incident\s+response|"
    r"gained\s+(?:unauthori[sz]ed\s+)?access|encrypted|exfiltrated)\b",
    re.IGNORECASE,
)
_HYPOTHETICAL = re.compile(
    # "may" but not the month ("On May 2, 2024").
    r"\b(?:if|could|might|would|any\s+such|in\s+the\s+event)\b|\bmay\b(?!\s+\d)", re.IGNORECASE
)
_NEGATION = re.compile(
    r"\b(?:no\s+evidence|not\s+believe|does\s+not|did\s+not|do\s+not|not\s+(?:been\s+)?"
    r"(?:involved|impacted|affected|accessed|compromised)|no\s+indication|without\s+any)\b",
    re.IGNORECASE,
)

_MONTH = (
    r"(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|"
    r"Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
)
_DATE = re.compile(_MONTH + r"\.?\s+(\d{1,2}),?\s+(\d{4})\b")
_MONTHS = {
    name: number
    for number, names in enumerate(
        [("jan",), ("feb",), ("mar",), ("apr",), ("may",), ("jun",), ("jul",),
         ("aug",), ("sep",), ("oct",), ("nov",), ("dec",)],
        start=1,
    )
    for name in names
}


# "has not experienced", "none of the Company ... has experienced", "have not identified".
_NEGATED_NARRATIVE = re.compile(r"\b(?:not|no|none|neither|never|nor|without)\b", re.IGNORECASE)


def describes_incident(text: str) -> bool:
    """True when the text narrates an actual cyber incident (not a risk factor)."""
    for sentence in split_sentences(text):
        if not CYBER_EVENT.search(sentence):
            continue
        for verb in _NARRATIVE.finditer(sentence):
            before = sentence[max(0, verb.start() - 60): verb.start()]
            if not _HYPOTHETICAL.search(before) and not _NEGATED_NARRATIVE.search(before):
                return True
    return False


def parse_dates(sentence: str) -> list[date]:
    found = []
    for match in _DATE.finditer(sentence):
        month = _MONTHS[match.group(1)[:3].lower()]
        try:
            found.append(date(int(match.group(3)), month, int(match.group(2))))
        except ValueError:
            continue
    return found


def incident_date(text: str, filed: str) -> str | None:
    """Earliest date mentioned in a sentence that narrates the incident.

    Restricted to the three years before the filing date, so that unrelated
    dates (fiscal year ends, agreement dates) are less likely to be picked.
    """
    try:
        filed_date = date.fromisoformat(filed)
    except (TypeError, ValueError):
        return None
    earliest = filed_date - timedelta(days=3 * 366)
    candidates = []
    for sentence in split_sentences(text):
        if CYBER_EVENT.search(sentence) and _NARRATIVE.search(sentence):
            candidates.extend(
                day for day in parse_dates(sentence) if earliest <= day <= filed_date
            )
    return min(candidates).isoformat() if candidates else None


_ATTACK_TYPES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Ransomware", re.compile(r"\bransomware\b|\bencrypt(?:ed|ion)\s+(?:of\s+)?(?:certain\s+)?(?:files|systems|servers|data)", re.I)),
    ("Business Email Compromise", re.compile(r"business\s+email\s+compromise|\bBEC\b|email\s+(?:account\s+)?compromise|fraudulent\s+(?:wire|payment)\s+(?:transfer|instruction)", re.I)),
    ("Phishing", re.compile(r"\bphishing\b|social\s+engineering", re.I)),
    ("Third-party / vendor breach", re.compile(
        r"(?:incident|breach|attack|compromise)\s+(?:at|of|involving|affecting|experienced\s+by)\s+"
        r"(?:a|an|one\s+of\s+(?:our|its|the\s+company's))\s+(?:third[- ]party\s+)?"
        r"(?:vendors?|service\s+providers?|suppliers?|software\s+providers?)|"
        r"(?:vendor|service\s+provider|supplier)(?:'s|\u2019s)\s+(?:systems?|network|environment|platform)",
        re.I)),
    ("Insider", re.compile(r"\b(?:former|current)\s+employee\b[^.]{0,80}\b(?:accessed|downloaded|took|exfiltrated)|\binsider\b", re.I)),
    ("Denial of Service", re.compile(r"denial[- ]of[- ]service|\bDDoS\b", re.I)),
    ("Malware", re.compile(r"\bmalware\b|malicious\s+(?:software|code)", re.I)),
)


def attack_type(text: str) -> str | None:
    for label, pattern in _ATTACK_TYPES:
        if pattern.search(text):
            return label
    if describes_incident(text):
        return "Unauthorized access (type not stated)"
    return None


_COUNT = re.compile(
    r"(?P<num>\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*(?P<scale>million|thousand)?\s+"
    r"(?:(?:current|former|current\s+and\s+former|unique|individual|affected|impacted)\s+)*"
    r"(?P<unit>individuals|people|persons|customers|patients|consumers|members|employees|"
    r"users|accounts|records|participants|students)\b",
    re.IGNORECASE,
)
_AFFECTED = re.compile(
    r"affected|impacted|involved|compromised|exposed|accessed|acquired|exfiltrated|stolen|"
    r"whose|notif|potentially",
    re.IGNORECASE,
)


def records_exposed(text: str) -> int | None:
    best = None
    for sentence in split_sentences(text):
        if not _AFFECTED.search(sentence) or _NEGATION.search(sentence):
            continue
        if not (CYBER_EVENT.search(sentence) or re.search(r"incident|breach", sentence, re.I)):
            continue
        for match in _COUNT.finditer(sentence):
            value = Decimal(match.group("num").replace(",", ""))
            scale = (match.group("scale") or "").lower()
            value *= {"million": 1_000_000, "thousand": 1_000}.get(scale, 1)
            count = int(value)
            if count >= 10 and (best is None or count > best):
                best = count
    return best


_DATA_TYPES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("PII", re.compile(
        r"personal(?:ly\s+identifiable)?\s+(?:information|data)|social\s+security|"
        r"driver(?:'s|\u2019s)?\s+licen[sc]e|dates?\s+of\s+birth|passport|\bPII\b|"
        r"names?,?\s+(?:and\s+)?(?:mailing\s+)?addresses|bank\s+account\s+(?:numbers|information)",
        re.I)),
    ("PHI", re.compile(
        r"protected\s+health\s+information|\bPHI\b|health\s+(?:insurance\s+)?information|"
        r"medical\s+(?:information|records|record\s+numbers|history)|diagnos[ie]s|"
        r"treatment\s+information|\bHIPAA\b",
        re.I)),
    ("PCI", re.compile(
        r"payment\s+card|credit\s+card|debit\s+card|card(?:holder)?\s+(?:numbers?|data|information)|"
        r"\bPCI\b|\bCVV\b",
        re.I)),
)


def data_types_exposed(text: str) -> list[str]:
    found: list[str] = []
    for sentence in split_sentences(text):
        if _NEGATION.search(sentence):
            continue
        if not (_AFFECTED.search(sentence) or CYBER_EVENT.search(sentence)):
            continue
        for label, pattern in _DATA_TYPES:
            if label not in found and pattern.search(sentence):
                found.append(label)
    return [label for label, _ in _DATA_TYPES if label in found]


# --------------------------------------------------------------------------- #
# Monetary cost extraction
# --------------------------------------------------------------------------- #

_MONEY = re.compile(
    r"(?P<prefix>(?:(?:less\s+than|under|up\s+to|at\s+least|more\s+than|over|"
    r"in\s+excess\s+of|approximately|about|nearly|roughly)\s+))?"
    r"\$\s*(?P<value>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"(?:\s*(?P<scale>trillion|billion|million|thousand|bn|mm|m|k)\b)?",
    re.IGNORECASE,
)
_SCALES = {
    "k": 1_000, "thousand": 1_000, "m": 1_000_000, "mm": 1_000_000,
    "million": 1_000_000, "bn": 1_000_000_000, "billion": 1_000_000_000,
    "trillion": 1_000_000_000_000,
}
_OPERATORS = {
    "less than": "<", "under": "<", "up to": "<=", "at least": ">=",
    "more than": ">", "over": ">", "in excess of": ">",
}

# (cost type, template field, keyword pattern). Order only matters for ties.
COST_TYPES: tuple[tuple[str, str | None, re.Pattern[str]], ...] = (
    ("insurance_recovery", None, re.compile(
        r"insurance\s+(?:proceeds|recover(?:y|ies|ed)|reimbursements?|receivables?|claims?)|"
        r"recover(?:ed|ies|y)?\s+(?:from|under)\s+(?:our|its|the\s+company's)?\s*(?:cyber\s+)?insurance|"
        r"reimburse(?:d|ments?)?\s+(?:from|by|under)\s+(?:our|its)?\s*insur", re.I)),
    ("business_interruption", "business_interruption_cost", re.compile(
        r"business\s+interruption|lost\s+(?:revenues?|sales|profits?|business|income)|"
        r"loss\s+of\s+(?:revenues?|sales|business|income)|(?:revenues?|sales)\s+(?:impact|loss|shortfall)|"
        r"reduc(?:ed|tion\s+in)\s+(?:revenues?|sales)|downtime|operational\s+disruption|"
        r"disruption\s+(?:to|of|in)\s+(?:our|its|the\s+company's)?\s*(?:operations|business)", re.I)),
    ("legal", "legal_costs", re.compile(
        r"\blegal\b|litigation|attorneys?(?:'|\u2019)?\s*fees|outside\s+counsel|class[- ]action|"
        r"lawsuits?|settle(?:ment|d)\b", re.I)),
    ("forensic", "forensic_costs", re.compile(
        r"forensic|incident\s+response|investigat(?:ion|ive|e)|"
        r"third[- ]party\s+(?:experts|advisors|consultants|specialists)|"
        r"cyber(?:security)?\s+(?:experts|firms?|consultants|specialists)", re.I)),
    ("pr_communication", "pr_communication_costs", re.compile(
        r"public\s+relations|crisis\s+communications?|communications?\s+(?:costs?|expenses?|firm|support)|"
        r"call\s+cent(?:er|re)s?|media\s+relations", re.I)),
    ("hardware", "hardware_costs", re.compile(
        r"\bhardware\b|replac(?:e|ed|ement|ing)\s+(?:of\s+)?(?:certain\s+)?(?:servers?|computers?|"
        r"laptops?|devices|equipment|workstations)|equipment\s+(?:replacement|repair)", re.I)),
    ("fines", "fines_penalties", re.compile(
        r"\bfines?\b|penalt(?:y|ies)|civil\s+money|card\s+brand|(?:network|card)\s+assessments?|"
        r"regulatory\s+settlement|consent\s+order", re.I)),
    ("notification", "other_costs", re.compile(
        r"notif(?:y|ying|ication)|credit\s+monitoring|identity\s+(?:theft\s+)?(?:protection|monitoring|restoration)",
        re.I)),
    ("ransom", "other_costs", re.compile(
        r"ransom\s+(?:payment|paid|amount)|paid\s+(?:a|the)\s+ransom|extortion\s+(?:payment|demand)", re.I)),
    ("restoration", "other_costs", re.compile(
        r"restor(?:e|ation|ing)|remediat(?:e|ion|ing)|rebuild(?:ing)?|"
        r"recover(?:y|ing)\s+(?:of|our|its)\s+(?:systems|data|operations)", re.I)),
)
_GENERIC_COST = re.compile(
    r"\b(?:costs?|expenses?|charges?|losses|incurred|spent|impact)\b", re.IGNORECASE
)
_NOT_A_COST_BEFORE = re.compile(
    r"(?:revenues?|net\s+sales|sales|deductible|retention|self[- ]insured|limits?|coverage|"
    r"polic(?:y|ies)|shares|per\s+share|market\s+(?:value|capitali[sz]ation)|cash|price|"
    r"aggregate\s+limit|credit\s+facility|loan)\s+(?:of|was|were|totaled|totaling|is|are)?\s*"
    r"(?:approximately|about)?\s*$",
    re.IGNORECASE,
)
_NOT_A_COST_AFTER = re.compile(
    r"^\s*(?:per\s+(?:diluted\s+)?share|of\s+(?:cyber\s+)?(?:insurance\s+)?coverage|"
    r"(?:cyber\s+)?insurance\s+polic|deductible|retention|in\s+revenue)",
    re.IGNORECASE,
)
_ESTIMATE = re.compile(r"\b(?:expects?|expected|estimates?|estimated|anticipates?|anticipated|projected|could|may)\b", re.I)
_CUMULATIVE = re.compile(r"\b(?:to\s+date|since\s+the\s+(?:incident|attack)|cumulative(?:ly)?|in\s+total\s+since)\b", re.I)
_NET_OF_INSURANCE = re.compile(r"net\s+of\s+(?:expected\s+)?insurance", re.I)
_NET_OF_INSURANCE_PHRASE = re.compile(
    r"net\s+of\s+(?:any\s+|expected\s+|estimated\s+)?insurance\s*(?:recover(?:y|ies)|proceeds|reimbursements?|receivables?)?",
    re.I,
)

COST_TYPE_LABELS = {
    "insurance_recovery": "Insurance recovery (not a cost)",
    "business_interruption": "Business interruption",
    "legal": "Legal",
    "forensic": "Forensic / incident response",
    "pr_communication": "PR & communication",
    "hardware": "Hardware replacement & repair",
    "fines": "Fines & penalties",
    "notification": "Notification / credit monitoring",
    "ransom": "Ransom / extortion",
    "restoration": "Data restoration / remediation",
    "combined": "Combined cost types",
    "unallocated": "Incident costs (type not stated)",
}


def _amount(match: re.Match[str]) -> Decimal:
    value = Decimal(match.group("value").replace(",", ""))
    scale = (match.group("scale") or "").lower()
    return value * _SCALES.get(scale, 1)


def _keyword_distance(window: str, amount_offset: int, amount_end: int, pattern) -> tuple[float, str] | None:
    best = None
    for match in pattern.finditer(window):
        if match.end() <= amount_offset:
            distance = float(amount_offset - match.end())
        elif match.start() >= amount_end:
            distance = (match.start() - amount_end) * 1.5  # keyword after the amount
        else:
            distance = 0.0
        if best is None or distance < best[0]:
            best = (distance, match.group(0))
    return best


def extract_costs(
    text: str,
    *,
    require_incident_context: bool = True,
    min_amount: Decimal = Decimal("1000"),
    max_distance: int = 140,
) -> list[dict[str, object]]:
    """Find dollar amounts tied to the cyber incident and guess their cost type.

    Each result has ``cost_type`` (key of ``COST_TYPE_LABELS``), ``template_field``
    (template column key, or None for insurance recoveries), ``amount``,
    ``operator``, ``amount_type``, ``cumulative``, ``phrase`` and ``evidence_text``.
    """
    sentences = split_sentences(text)
    results: list[dict[str, object]] = []
    seen: set[tuple[str, str, str]] = set()
    for index, sentence in enumerate(sentences):
        if "$" not in sentence:
            continue
        context = sentence if index == 0 else sentences[index - 1] + " " + sentence
        if require_incident_context and not CYBER_EVENT.search(context):
            continue
        for money in _MONEY.finditer(sentence):
            amount = _amount(money)
            if amount < min_amount:
                continue
            before = sentence[max(0, money.start() - 60): money.start()]
            after = sentence[money.end(): money.end() + 40]
            lost_revenue = COST_TYPES[1][2].search(before)  # e.g. "lost revenue of"
            if (_NOT_A_COST_BEFORE.search(before) and not lost_revenue) or _NOT_A_COST_AFTER.search(after):
                continue

            window_start = max(0, money.start() - max_distance)
            window = sentence[window_start: money.end() + 90]
            # "net of insurance recoveries" describes a cost, not a recovery.
            window = _NET_OF_INSURANCE_PHRASE.sub(lambda m: " " * len(m.group(0)), window)
            offset = money.start() - window_start
            end_offset = money.end() - window_start
            scored = []
            for cost_type, field, pattern in COST_TYPES:
                hit = _keyword_distance(window, offset, end_offset, pattern)
                if hit and hit[0] <= max_distance:
                    scored.append((hit[0], cost_type, field, hit[1]))
            if scored:
                scored.sort()
                best_distance = scored[0][0]
                chosen = [item for item in scored if item[0] <= best_distance + 30]
                if chosen[0][1] == "insurance_recovery":
                    chosen = chosen[:1]
                else:
                    chosen = [item for item in chosen if item[1] != "insurance_recovery"]
            else:
                generic = _keyword_distance(window, offset, end_offset, _GENERIC_COST)
                if not generic or generic[0] > max_distance:
                    continue
                chosen = [(generic[0], "unallocated", "other_costs", generic[1])]

            if len(chosen) > 1:
                cost_type = "combined"
                field = "other_costs"
                phrase = ", ".join(sorted({COST_TYPE_LABELS[item[1]] for item in chosen}))
            else:
                _, cost_type, field, phrase = chosen[0]

            prefix = re.sub(r"\s+", " ", (money.group("prefix") or "").strip().lower())
            key = (str(amount), cost_type, sentence[:80])
            if key in seen:
                continue
            seen.add(key)
            results.append(
                {
                    "cost_type": cost_type,
                    "cost_label": COST_TYPE_LABELS[cost_type],
                    "template_field": field,
                    "amount": str(amount.normalize() if amount == amount.to_integral() else amount),
                    "operator": _OPERATORS.get(prefix, "="),
                    "amount_type": "Estimated" if _ESTIMATE.search(sentence) else "Actual / incurred",
                    "cumulative": bool(_CUMULATIVE.search(sentence)),
                    "net_of_insurance": bool(_NET_OF_INSURANCE.search(sentence)),
                    "phrase": phrase,
                    "evidence_text": sentence[:700],
                }
            )
    for item in results:
        # Decimal.normalize() can produce exponent form (e.g. 1E+7); write plain digits.
        item["amount"] = format(Decimal(item["amount"]), "f")
    return results


_REGULATIONS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("HIPAA (HHS OCR)", re.compile(r"\bHIPAA\b|Office\s+for\s+Civil\s+Rights|\bHHS\b", re.I)),
    ("NYDFS 23 NYCRR 500", re.compile(r"\bNYDFS\b|New\s+York\s+(?:State\s+)?Department\s+of\s+Financial\s+Services|23\s+NYCRR", re.I)),
    ("GDPR", re.compile(r"\bGDPR\b|General\s+Data\s+Protection\s+Regulation", re.I)),
    ("CCPA / CPRA", re.compile(r"\bCCPA\b|\bCPRA\b|California\s+Consumer\s+Privacy", re.I)),
    ("FTC Act", re.compile(r"\bFTC\b|Federal\s+Trade\s+Commission", re.I)),
    ("SEC", re.compile(r"Securities\s+and\s+Exchange\s+Commission(?:'s)?\s+(?:enforcement|settlement|order)|\bSEC\s+(?:enforcement|settlement|order)", re.I)),
    ("PCI DSS (card brands)", re.compile(r"\bPCI\b|card\s+brands?|payment\s+card\s+networks?", re.I)),
    ("State attorneys general", re.compile(r"attorneys?\s+general", re.I)),
    ("OCC", re.compile(r"\bOCC\b|Comptroller\s+of\s+the\s+Currency", re.I)),
    ("FCC", re.compile(r"\bFCC\b|Federal\s+Communications\s+Commission", re.I)),
)


def regulations_mentioned(text: str) -> list[str]:
    return [label for label, pattern in _REGULATIONS if pattern.search(text)]


# --------------------------------------------------------------------------- #
# 10-K helpers
# --------------------------------------------------------------------------- #

_EMPLOYEES = re.compile(
    r"\b(?:had|employed|employ|have|has|with)\s+(?:a\s+total\s+of\s+)?"
    r"(?:approximately|about|over|more\s+than|nearly|roughly)?\s*"
    r"(?P<num>\d{1,3}(?:,\d{3})+|\d{1,6})\s+"
    r"(?:full[- ]time(?:\s+equivalent)?\s+|total\s+|permanent\s+)?"
    r"(?:employees|associates|team\s+members|staff)\b",
    re.IGNORECASE,
)
_ITEM_1C = re.compile(r"(?im)^\s*Item\s*1C\.?\s*[-\u2013\u2014:]?\s*Cybersecurity\b")


def employee_count(text: str) -> int | None:
    match = _EMPLOYEES.search(text)
    if not match:
        return None
    return int(match.group("num").replace(",", ""))


def has_item_1c(text: str) -> bool:
    return bool(_ITEM_1C.search(text))
