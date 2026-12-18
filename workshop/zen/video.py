"""Caption evidence only. No URL fetching, commands, or automatic measurement approval."""

import re
from fractions import Fraction
from urllib.parse import parse_qs, urlsplit

from ..parts.catalog import require

STAMP = re.compile(
    r"^\s*\[?((?:\d{1,2}:)?\d{1,2}:\d{2})(?:[.,]\d+)?\]?\s*(?:-->\s*\S+\s*)?(.*)$"
)
VALUE = r"\d{1,5}(?:[ -](?:and )?\d{1,3}/\d{1,3}|\.\d{1,5}|/\d{1,3})?"
NUMBER = re.compile(
    rf"(?<![\w./])(?P<n>{VALUE})"
    r'(?:\s+of\s+an?)?\s*[- ]?\s*(?P<u>millimeters?|mm|cm|inches|inch|in\.?|feet|foot|ft|["″′\'])(?!\w)',
    re.I,
)
SPOKEN = re.compile(
    r"\b(?:an |one )?inch and (?:a (quarter|half)|(\d{1,2}/\d{1,2}))(?: inch(?:es)?\b|\s+in\b)?",
    re.I,
)
PAIR = re.compile(
    rf"(?<![\w./]){VALUE}\s*(?:inches|inch|in\.?|mm|cm|[″\"])?(?:\s+(?:wide|long|deep))?\s+(?:by|x|×)\s+(?P<n>{VALUE})(?!\w)",
    re.I,
)
ACTIONS = re.compile(
    r"\b(cut|rip|drill|counterbore|assemble|attach|install|fasten|bolt|glue|align|mount|clamp|fold|swing|lock|test|measure)\w*\b",
    re.I,
)
LINKS = {
    "hinge": r"\b(?:hinge|pivot|rotate|swing|fold)\w*\b",
    "slider": r"\b(?:slide|sliding|telescop\w*|linear travel)\b",
    "parallel": r"\b(?:level|parallel|linkage|four.bar|stays? horizontal)\b",
    "fixed": r"\b(?:stationary|fixed|never moves?|does not move)\b",
    "restraint": r"\b(?:lock(?:ing)? pin|latch|chain|strut|travel stop)\b",
}


def youtube_url(value):
    if not value:
        return ""
    require(isinstance(value, str) and len(value) <= 512, "Provide a YouTube link.")
    u = urlsplit(value)
    require(
        u.scheme == "https"
        and u.netloc in ("youtu.be", "youtube.com", "www.youtube.com", "m.youtube.com"),
        "Use a public HTTPS YouTube link.",
    )
    if u.netloc == "youtu.be" or u.path.startswith(("/shorts/", "/embed/")):
        key = u.path.split("/")[-1]
    else:
        key = parse_qs(u.query).get("v", [""])[0]
    require(
        bool(re.fullmatch(r"[a-zA-Z0-9_-]{11}", key)), "Check the YouTube video ID."
    )
    return "https://www.youtube.com/watch?v=" + key


def captions(text):
    rows = []
    for line in text.splitlines():
        match = STAMP.match(line)
        if match:
            seconds = 0
            for value in match[1].split(":"):
                seconds = seconds * 60 + int(value)
            rows.append([seconds, match[2].strip()])
        elif rows and line.strip() and not line.strip().isdigit():
            rows[-1][1] += " " + line.strip()
    return rows or [[0, text.strip()]]


def analyze(text, url=""):
    require(
        isinstance(text, str) and 0 < len(text.strip()) <= 160000,
        "Paste up to 160,000 characters of captions or transcript.",
    )
    url = youtube_url(url)
    rows = captions(text)
    dims = []
    steps = []
    links = []
    consumed = 0

    def standardize(match):
        fraction = match[2] or ("1/2" if match[1].lower() == "half" else "1/4")
        return "1 " + fraction + " inches"

    # Retain the unmodified lines for review. Normalize spoken fractions for
    # parsing only, including phrases like "an inch and 3/4" in ASR.
    cleaned = [re.sub(r"<[^>]{0,120}>", "", raw)[:2400].strip() for sec, raw in rows]
    parsed = [SPOKEN.sub(standardize, line) for line in cleaned]

    def candidate(n, mult, reading, evidence, inferred=False):
        if len(dims) >= 160:
            return
        try:
            terms = n.lower().replace(" and ", " ").replace("-", " ").split()
            length = sum(float(Fraction(term)) for term in terms) * mult
        except (ZeroDivisionError, ValueError):
            return
        if 0 < length <= 30000:
            dims.append(
                dict(
                    id="d" + str(len(dims) + 1),
                    seconds=sec,
                    reading=reading,
                    mm=round(length, 5),
                    evidence=evidence,
                    status="candidate",
                    unit_inferred=inferred,
                )
            )

    for i, (sec, raw) in enumerate(rows):
        skip, consumed = consumed, 0
        if not raw:
            continue
        line = parsed[i]
        # A unit often starts the next caption. Never emit the next caption's own numbers twice.
        tail = (
            parsed[i + 1][:90]
            if i + 1 < len(rows) and 0 <= rows[i + 1][0] - sec <= 6
            else ""
        )
        context = line + " " + tail
        original = cleaned[i] + (" " + cleaned[i + 1][:90] if tail else "")
        for match in NUMBER.finditer(context):
            if match.start() >= len(line) or len(dims) >= 160:
                break
            if match.start() < skip:
                continue
            consumed = max(0, match.end() - len(line) - 1)
            u = match["u"].lower()
            mult = (
                1
                if u == "mm" or u.startswith("millimeter")
                else 10
                if u == "cm"
                else 304.8
                if u in ("ft", "foot", "feet", "'", "′")
                else 25.4
            )
            candidate(
                match["n"],
                mult,
                match[0].strip(),
                original[max(0, match.start() - 40) : match.end() + 42].strip(),
            )
        # Limit implicit units to the second dimension of a local pair.
        # Never treat isolated unitless values (quantities, timestamps) as sizes.
        prev = (
            cleaned[i - 1][-100:] + " " if i and 0 <= sec - rows[i - 1][0] <= 6 else ""
        )
        phrase = prev + cleaned[i]
        for pair in PAIR.finditer(phrase):
            if pair.start("n") < len(prev) or NUMBER.match(phrase, pair.start("n")):
                continue
            units = list(NUMBER.finditer(phrase[: pair.start("n")]))
            if not units:
                continue
            unit = units[-1]["u"].lower()
            label, scale = (
                ("in", 25.4)
                if unit.startswith("in") or unit in ('"', "″")
                else ("mm", 1)
                if unit == "mm" or unit.startswith("millimeter")
                else ("cm", 10)
                if unit == "cm"
                else ("", 0)
            )
            if scale:
                candidate(
                    pair["n"],
                    scale,
                    pair["n"] + " " + label + " (unit inferred)",
                    phrase[max(0, units[-1].start() - 20) : pair.end() + 24].strip()[
                        :200
                    ],
                    True,
                )
        act = ACTIONS.search(line)
        if act and len(steps) < 100:
            steps.append(
                dict(
                    seconds=sec,
                    action=act[1].lower(),
                    evidence=line[max(0, act.start() - 15) : act.end() + 70],
                )
            )
        for key, pattern in LINKS.items():
            hit = re.search(pattern, line, re.I)
            if hit and len(links) < 60:
                links.append(
                    dict(
                        seconds=sec,
                        joint=key,
                        evidence=line[max(0, hit.start() - 30) : hit.end() + 45],
                    )
                )
    return dict(
        url=url,
        dimensions=dims,
        sequence=steps,
        relationships=links,
        note="Caption candidates only. Check units, datums and motion against the original video before applying.",
    )
