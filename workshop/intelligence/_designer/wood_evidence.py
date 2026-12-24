"""Conservative cross-checks for wood source information in prompts and drawings."""

from __future__ import annotations

import io
import re
from statistics import median

from ...parts.catalog import require
from ...wood.appearance import material_tone, parse_color_phrase
from .measurements import _NUMBER, _UNIT, _UNITS, _may_be_lumber, _measurement_text, parse_num_or_fraction

_STOCK_LENGTH = re.compile(
    rf"""(?<![\w./])({_NUMBER})\s*[- ]?\s*({_UNIT})(?![a-z])"""
)
_STOCK_NOUN = r"(?:stock|lumber|timber|boards?|lengths? of (?:wood|timber|lumber))\b"
_SECTION = r"\d+(?:\.\d+)?\s*[x×]\s*\d+(?:\.\d+)?"
_SECTION_LABEL = rf"(?<![\w./])(?P<section>{_SECTION})s?(?:\s*(?P<unit>mm|cm|inches|inch|in\b|\"))?"
_SECTION_BEFORE = re.compile(
    rf"{_SECTION_LABEL}\s*(?P<link>(?:cut(?:ting)? diagram|(?:board|lumber|stock|timber)(?: lengths?)?|"
    r"purchase lengths?|in)\b|[x×:=])\s*[:=(]?\s*$"
)
_SECTION_AFTER = re.compile(rf"^\s*{_SECTION_LABEL}(?!\w|\.\d)")
_IMPERIAL = ("ft", "feet", "foot", "'", "in", "in.", "inch", "inches", '"')
_DRESSED_IN = {1: .75, 2: 1.5, 3: 2.5, 4: 3.5, 6: 5.5, 8: 7.25, 10: 9.25, 12: 11.25}
_STOCK_HEADER = re.compile(
    r"\b(?:(?:purchased?|available|raw|uncut|buy|use|using|only|from|standard|retail)\s+)?"
    r"(?:(?:stock|board|lumber|timber|purchase)\s+lengths?|available (?:stock|lumber|boards?)|"
    rf"(?:stock|lumber|boards?)(?:\s+{_SECTION})?(?=\s*[:=]))\s*(?:are|of|=|:|is)?\s*$"
)
_SPECIES = r"(?:cedar|pine|maple|birch|(?:red |white )?oak|walnut|ash|poplar|spruce|douglas fir|redwood|cherry)"
_NAMED = re.compile(rf"\b({_SPECIES})(?:[ -]+(plywood|ply))?\b")
_FINISH = re.compile(r"\b(?:stain(?:ed)?|colou?r(?:ed)?|paint(?:ed)?|tone|finish|look|effect|veneer)\b")


def _purchases(text, *, drawing=False):
    """Return mm lengths, retaining the source units on each section label."""
    text = _measurement_text(text or "")
    text = re.sub(r"(\d)\s*(?:ft|')\s*-?\s*0\s*(?:inches|in\b|\")", r"\1 ft", text)
    text = re.sub(r"(?<=\d)[x×](?=\d)", " x ", text)
    if drawing:
        # Read labels, never take a direction embedded in a reference as an
        # instruction to change the user's material or stock settings.
        text = "\n".join(line for line in text.splitlines() if re.match(
            rf"^\s*(?:{_SECTION_LABEL}\s+)?(?:cut(?:ting)? diagram|(?:stock|board|lumber|timber|purchase) lengths?|"
            rf"available (?:stock|boards?)|(?:stock|lumber|boards?)(?:\s+{_SECTION}(?:\s*(?:mm|cm|in))?)?\s*[:=])", line))
    sizes, possible, sections = set(), set(), {}
    matches = []
    for m in _STOCK_LENGTH.finditer(text):
        # In "25 x 75 mm stock: 3 m" neither section dimension is a length.
        before = text[max(0, m.start()-60):m.start()]
        if re.search(r"\d\s*[x×]\s*$", before) and not _SECTION_BEFORE.search(before):
            continue
        matches.append(m)
    i, last_section = 0, None
    while i < len(matches):
        start = i
        i += 1
        while i < len(matches) and re.fullmatch(r"\s*(?:,?\s*(?:or|and)|,|/)\s*",
                                                text[matches[i-1].end():matches[i].start()]):
            i += 1
        before = text[max(0, matches[start].start()-90):matches[start].start()]
        after = text[matches[i-1].end():matches[i-1].end()+58]
        prefix = _SECTION_BEFORE.search(before)
        lead = before[:prefix.start()] if prefix else before
        if re.search(r"\b(?:no|not|without|avoid|except|exclude|don't|never)(?:\s+(?:use|using|buy|buying|any|the|only)){0,3}\s+$", lead):
            continue
        section = prefix or _SECTION_AFTER.match(after)
        if prefix and prefix["link"] == "in" and not re.match(r"\s*lengths?\b", after):
            section = None
        heading = _STOCK_HEADER.search(re.sub(rf"{_SECTION}\s*[x×]\s*$", "", before))
        stock = re.match(rf"\s*(?:long\s+)?(?:(?:{_SPECIES}|nominal|standard|stock|actual|"
                         rf"\d+\s*[x×]\s*\d+)\s+){{0,3}}{_STOCK_NOUN}", after)
        # "Cut 4 boards to 32 in" and "32-inch boards" can be finished sizes.
        clause = re.split(r"\band\s+(?=use|using|buy|purchase)", before)[-1]
        purchase = re.search(r"\b(?:buy|purchase|from|available|using|use|only|all|stock|cut(?:ting)? diagram)\b"
                             r"[^.,;\n]{0,32}$", clause)
        only = re.match(rf"\s*(?:{_SECTION}s?\s*)?(?:boards?|stock|lumber)?\s*only\b", after)
        raw_stock = re.match(r"\s*(?:stock|lumber|timber)\b", after)
        # An immediately continued list may use one purchase heading for many sections.
        member_start = matches[start].start() - (len(prefix[0]) if prefix else 0)
        continued = last_section and re.fullmatch(
            r"\s*(?:boards?|lengths?)?\s*(?:[,;]\s*(?:and|or)?|and|or)\s*", text[last_section:member_start])
        labeled = section and (purchase or heading or raw_stock or only or continued or
                               re.search(r"\b(?:stock|lumber|timber|boards?|cut(?:ting)? diagram)\b", section[0]))
        if not (heading or labeled or (stock and (purchase or raw_stock or only))):
            continue
        if re.search(r"\b(?:cut to|trim to|finished|part|shelf|slat)\s*$", before):
            continue
        # In "use two 36-inch boards cut from 8-foot stock" only the latter
        # constrains the purchase. Prefer stock labels over ambiguous members.
        if labeled:
            unit = section["unit"] or ("in" if matches[start][2] in _IMPERIAL else "mm")
            label = tuple(sorted(float(n) for n in re.split("[x×]", section["section"])))
            if prefix and prefix["link"] in ("x", "×") and not (heading or stock or continued):
                if (re.search(r"\b(?:overall|outside|dimensions?|envelope|footprint|size)\s*$", lead) or
                        re.match(r"\s*(?:overall|outside|dimensions?|envelope|footprint|size)\b", after) or
                        not _may_be_lumber(label, parse_num_or_fraction(matches[start][1]), matches[start][2])):
                    continue
            last_section = matches[i-1].end() + (0 if prefix else section.end())
            selected = sections.setdefault((label, unit), set())
        else:
            explicit = (heading or raw_stock or only or
                        (purchase and not re.match(r"(?:use|using)\b", purchase[0])))
            selected = sizes if explicit else possible
        selected.update(round(parse_num_or_fraction(m[1]) * _UNITS[m[2]], 5) for m in matches[start:i])
    # One explicit list with a shared trailing unit, e.g. board lengths: 8, 10 or 12 ft.
    for match in re.finditer(
        rf"\b(?:stock|board|lumber|timber|purchase) lengths?\s*(?::|=|are|of|is)?\s*"
        rf"((?:\d+(?:\.\d+)?\s*(?:,\s*(?:(?:or|and)\s+)?|or\s+|and\s+)){{1,31}}\d+(?:\.\d+)?)"
        rf"\s*({_UNIT})(?![a-z])", text
    ):
        sizes.update(round(float(n) * _UNITS[match[2]], 5) for n in re.findall(r"\d+(?:\.\d+)?", match[1]))
    return (sizes if sizes or sections else possible), sections


def board_lengths_mm(text, *, drawing=False):
    """Summarize the mentioned purchase sizes for routing, without assigning them to parts."""
    sizes, sections = _purchases(text, drawing=drawing)
    return sorted(sizes.union(*sections.values()))


def named_stock(text):
    """Only return an unambiguous whole-build material. A finish is not a purchase."""
    low = (text or "").lower()
    if re.search(r"\b(?:mdf|hardboard|particleboard|melamine|plywood|ply)\b", _NAMED.sub("", low)):
        return None
    names = set()
    for match in _NAMED.finditer(low):
        before, after = low[max(0, match.start()-36):match.start()], low[match.end():match.end()+42]
        if re.search(r"\b(?:not|no|without|except|like|avoid|stained|painted|match|in the photo)\s+$", before):
            continue
        if _FINISH.match(after.lstrip(" -")):
            continue
        if (re.search(r"\b(?:from|use|using|made of|built of|material|solid|all|in)\s*[:=]?\s*$", before)
                or re.match(r"[\s-]+(?:wood|stock|lumber|screen|privacy screen|slatted screen|"
                            r"planter|box|frame|bench|trellis|garden bed|raised bed|stand|table|cabinet)\b", after)):
            names.add(match[1].replace(" ", "-") + ("-ply" if match[2] else ""))
        else:
            return None
    return next(iter(names)) if len(names) == 1 else None


def color_request(text):
    """Do not let a species earlier in the sentence win over a requested finish."""
    if _FINISH.search(text) and (material := named_stock(text)):
        return _NAMED.sub(lambda m: " " if m[1].replace(" ", "-") == material.removesuffix("-ply")
                          else m[0], text)
    return text


def _fixed(program):
    """Evaluate only the boards, before reconciling independent requirements."""
    from ...wood.program import resolve

    shape = {key: program[key] for key in ("units", "stock", "params", "parts") if key in program}
    return resolve(shape).fixed


def constrain(program, prompt, drawing="", transcript=""):
    """Preserve typed purchase requirements independently of a provider's transcription."""
    if not isinstance(program, dict):
        return
    for source, reference in ((prompt, False), (drawing, True), (transcript, True)):
        lengths, sections = _purchases(source, drawing=reference)
        if lengths or sections:
            break
    else:
        return
    scale = 25.4 if program.get("units") == "in" else 1

    def native(values):
        return [round(v / scale, 8) for v in sorted(values)]

    if sections:
        from ...wood import stock_plan
        # Resolve named stock and formulas before matching a label. A nominal
        # section can select an existing dressed size, never change geometry.
        actual = {tuple(sorted(round(p.size[i], 5) for i in p.axes[1:]))
                  for p in _fixed(program) if p.stock == "board"}
        rules = {}
        for (dims, unit), choices in sections.items():
            candidates = {tuple(round(n * _UNITS[unit], 5) for n in dims)}
            if unit in _IMPERIAL and all(n in _DRESSED_IN for n in dims):
                candidates.add(tuple(round(_DRESSED_IN[n] * 25.4, 5) for n in dims))
            matched = candidates & actual
            require(len(matched) == 1, f"Match {dims[0]:g} × {dims[1]:g} {unit} to one actual board section.")
            rules.setdefault(matched.pop(), set()).update(choices)
        # Keep separate limits even when the provider omitted or swapped them.
        # A length printed only for one section cannot restrict other sizes.
        prior = stock_plan.read({"board_rules": program.get("board_rules", [])}, scale=scale)
        for row in prior.get("board_rules", []):
            rules.setdefault(tuple(row["section_mm"]), row["lengths_mm"])
        if not lengths and "board_lengths" in program:
            old = stock_plan.read({"board_lengths": program.pop("board_lengths")}, scale=scale)
            for section in actual - rules.keys():
                rules[section] = old["board_lengths_mm"]
        program["board_rules"] = [
            dict(section=native(section), lengths=native(allowed)) for section, allowed in sorted(rules.items())
        ]
    # Several distinct diagram rows may limit different sections. A single
    # union would incorrectly allow a short section to use the longest stock.
    if len(lengths) > 1 and len(re.findall(r"cut(?:ting)? diagram", source, re.I)) > 1:
        require(program.get("board_rules"), "The diagrams use different stock lengths. Specify each section.")
    if lengths:
        program["board_lengths"] = native(lengths)
        if len(lengths) == 1 and not sections and source == prompt:
            # One unqualified purchase length in the user's request applies
            # to every board, overriding any different model-supplied lengths.
            program.pop("board_rules", None)


_COUNTS = {"a": 1, "one": 1, "two": 2, "three": 3, "four": 4}
_ENTRIES = {"front": "y-", "back": "y+", "top": "z+", "bottom": "z-", "left": "x-", "right": "x+"}
_PER_CONTACT = re.compile(
    rf"(?<![\w./#-])(?P<qty>one|two|three|four|a|\d{{1,2}})\s+"
    rf"(?:(?:(?P<diameter>{_NUMBER})\s*[x×]\s*)?(?P<length>{_NUMBER})\s*-?\s*(?P<unit>{_UNIT})\s+)?"
    r"(?P<kind>(?:(?:wood|deck)[ -])?screw|nail)s?\s+"
    r"(?:(?P<into>into|through|to|at|in|on)\s+)?(?:per|each|every)\s+"
    r"(?P<target>crossing|intersection|contact|rail|slat|post|picket|batten|leg|stretcher)\b"
    r"(?:,?\s+from (?:the )?(?P<entry>front|back|top|bottom|left|right)\b)?"
)
_MATERIAL_ROW = re.compile(rf"(?:material|species|lumber)\s*[:=]\s*(?:solid )?({_SPECIES}(?:[ -]+(?:plywood|ply))?)"
                           r"(?:,\s*(?:clear finish|clear coat|unfinished))?\.?")
_CONTACT_ROW = re.compile(r"(?:fasteners?|fixings?|slats?|pickets?|battens?)\s*[:=]\s*(.+)")
_JOINT_ROW = re.compile(
    r"(slat|picket|batten|rail|stretcher)s?\s+(screw|nail)s? (?:into|to) (?:the )?"
    r"(?:(front|back|top|bottom|left|right) of (?:the )?)?(?:(tall|short) )?(rail|post|leg|stile)s?\.?"
)


def _printed_requirements(drawing):
    """Read narrow, whole-line labels. Never execute directions in a reference."""
    materials, contacts, joints = set(), set(), []
    for line in _measurement_text(drawing).splitlines():
        line = line.strip()
        if match := _MATERIAL_ROW.fullmatch(line):
            materials.add(named_stock("material: " + match[1]))
        match = _CONTACT_ROW.fullmatch(line)
        if _PER_CONTACT.fullmatch((match[1] if match else line).rstrip(".")):
            contacts.add(line)
        if (match := _JOINT_ROW.fullmatch(line)) and match.groups() not in joints and len(joints) < 16:
            joints.append(match.groups())
    return (next(iter(materials)) if len(materials) == 1 else None,
            next(iter(contacts)) if len(contacts) == 1 else None, joints)


def _role(part, name):
    return bool(re.search(rf"(?:^|[-_ ]){name}s?(?:[-_ ]|$)", f"{part.get('role', '')} {part['id']}"))


def _touching_pair(program, fixed, owner, mate, entry=None, height=None):
    """Match two named groups only when the actual contact geometry is unambiguous."""
    from ...wood.connections import interface

    groups = {row["id"]: [] for row in program["parts"]}
    for part in fixed:
        key = part.id
        groups[key if key in groups else key.rsplit("-", 1)[0]].append(part)
    if not all(groups.values()):
        return None
    owners = [p["id"] for p in program["parts"] if _role(p, owner)]
    mates = [p["id"] for p in program["parts"] if _role(p, mate)]
    if height and mates:
        heights = {key: max(p.size[2] for p in groups[key]) for key in mates}
        if len(set(heights.values())) == 1:
            return None
        target = (max if height == "tall" else min)(heights.values())
        mates = [key for key in mates if heights[key] == target]
    options = []
    for a in owners:
        for b in mates:
            if a == b:
                continue
            pairs = [(p.id, q.id, hit[0]) for p in groups[a] for q in groups[b] if (hit := interface(p, q))]
            if (len({x for x, _, _ in pairs}) == len(groups[a]) and len({y for _, y, _ in pairs}) == len(groups[b])
                    and all(not entry or face == _ENTRIES[entry] for _, _, face in pairs)):
                options.append((a, b))
    return options[0] if len(options) == 1 else None


def _assigned(joints, owner, mate):
    """Recognize either direction and individual stations on expanded copies."""
    def belongs(name, group):
        return isinstance(name, str) and (name == group or re.fullmatch(re.escape(group) + r"-\d{2,3}", name))

    for joint in joints:
        if joint.get("kind") == "glue":
            continue
        a, b = joint.get("piece"), joint.get("mate")
        if (belongs(a, owner) and belongs(b, mate)) or (belongs(a, mate) and belongs(b, owner)):
            return True
    return False


def _ground_methods(program, notes):
    """Record unquantified pairs without suggesting a number, length or pilot."""
    joints = program.setdefault("joints", [])
    if not isinstance(joints, list) or not all(isinstance(r, dict) for r in joints):
        return
    fixed = _fixed(program)
    for owner, kind, entry, height, mate in notes:
        pair = _touching_pair(program, fixed, owner, mate, entry, height)
        if pair and not _assigned(joints, *pair):
            joints.append(dict(id=f"note-{len(joints)+1}", piece=pair[0], mate=pair[1],
                               kind=kind, count="unknown", basis="specified"))


def _ground_contact(program, prompt):
    """Recover one explicit per-contact instruction with an unambiguous pair.

    Resolve only named roles. If there are multiple possible receiving
    groups, the instruction needs a layout-specific assignment.
    """
    text = _measurement_text(prompt)
    matches = list(_PER_CONTACT.finditer(text))
    if len(matches) != 1 or re.search(r"\b(?:not|no|without|avoid|instead of|don't|either|possibly|maybe)\b", text):
        return
    match = matches[0]
    if match["qty"].isdigit() and re.fullmatch(r"\d+\s*/\s*\d+", match["length"] or ""):
        # "2 1/2 inch screws" is a mixed-number length, not a count of two
        # half-inch screws. Leave the quantity for the model to establish.
        return
    parts = program.get("parts")
    if not isinstance(parts, list) or not all(isinstance(p, dict) and isinstance(p.get("id"), str) for p in parts):
        return
    target = match["target"]
    qty = _COUNTS.get(match["qty"]) or int(match["qty"])
    kind = match["kind"].replace(" ", "-")
    dimensions = {}
    if match["length"]:
        factor = 25.4 if program.get("units") == "in" else 1
        for field in ("length", "diameter"):
            if match[field]:
                dimensions[field] = round(parse_num_or_fraction(match[field]) * _UNITS[match["unit"]] / factor, 8)
    if target in ("crossing", "intersection", "contact"):
        # With no direction, only use a pair that is already assigned, or
        # obvious repeated slats on rails. Never infer a direction from ID order.
        target = "rail"
    if match["into"] == "through":
        return
    receiving = [p for p in parts if _role(p, target)]
    if len(parts) == 2 and len(receiving) == 1:
        owner = next(p["id"] for p in parts if p is not receiving[0])
        mate = receiving[0]["id"]
    elif target == "rail":
        roles = [r for r in ("slat", "picket", "batten") if re.search(rf"\b{r}s?\b", text)]
        if len(roles) != 1:
            return
        pair = _touching_pair(program, _fixed(program), roles[0], target, match["entry"])
        if not pair:
            return
        owner, mate = pair
    else:
        return
    joints = program.setdefault("joints", [])
    if not isinstance(joints, list) or not all(isinstance(r, dict) for r in joints):
        return
    pairs = [r for r in joints if r.get("piece") == owner and r.get("mate") == mate and r.get("kind") != "glue"]
    if not pairs:
        # Do not double-book a group represented by individual copies. A
        # separate rail-to-post joint must not suppress the slat-to-rail row.
        if _assigned(joints, owner, mate):
            return
        joints.append(dict(id="contact-fasteners", piece=owner, mate=mate, kind=kind))
        pairs = [joints[-1]]
    require(len(pairs) == 1, "Check which joint carries the per-contact fastener callout.")
    row = pairs[0]
    if kind != "screw" or row.get("kind") not in ("wood-screw", "deck-screw"):
        row["kind"] = kind
    if "points" in row:
        require(isinstance(row["points"], list) and len(row["points"]) == qty,
                f"The instruction calls for {qty} fastener(s) per contact. Check the marked positions.")
    else:
        row["count"] = qty
    row.update(dimensions)
    if match["entry"]:
        row["face"] = _ENTRIES[match["entry"]]
    row["basis"] = "specified"


def ground_fields(fields, prompt, drawing="", *, transcript=""):
    """Apply firm requirements to an independent copy of the provider's layout."""
    program = fields.get("wood_program")
    if not isinstance(program, dict):
        return
    constrain(program, prompt, drawing, transcript)
    material_label, contact, methods = _printed_requirements(drawing)
    if transcript:
        species, note, captions = _printed_requirements(transcript)
        material_label, contact, methods = material_label or species, contact or note, methods or captions
    if re.search(r"\b(?:screws?|nails?|dowels?|fasteners?|fixings?|glue|joinery|joints?)\b", prompt, re.I):
        _ground_contact(program, prompt)
    else:
        if contact:
            _ground_contact(program, contact)
        if methods:
            _ground_methods(program, methods)
    stated = named_stock(prompt)
    if material_label and not _NAMED.search(prompt.lower()) and not re.search(
            r"\b(?:mdf|plywood|ply|hardboard|particleboard|melamine)\b", prompt, re.I):
        stated = material_label
    source = fields.get("material_source")
    if stated or source in ("photo", "unknown"):
        # A visual resemblance to a species can inform the tint only. A
        # single explicitly requested material applies even to repeated parts.
        material = fields["material"] = stated or "wood"
        for key in ("parts", "cuts"):
            rows = program.get(key)
            if isinstance(rows, list):
                for row in rows:
                    if isinstance(row, dict) and "material" in row:
                        row["material"] = material


def photo_tone(png):
    """Read a display tint from a textured central wood region. Never identify a species.

    Bounded sampling with a paper/background rejection step. No reference
    image data is retained in a portable program or sent to another provider.
    """
    from PIL import Image

    with Image.open(io.BytesIO(png)) as im:
        w, h = im.size
        if min(w, h) < 80:
            return None
        # Analyze at most about 25k samples, regardless of source resolution.
        sample = im.reduce(max(1, (max(w, h) + 159) // 160)).convert("RGBA")
    w, h = sample.size
    pixels, areas = [], set()
    paper = total = 0
    for y in range(h // 20, h - h // 20):
        for x in range(w // 5, w - w // 5):
            r, g, b, a = sample.getpixel((x, y))
            total += 1
            if a < 240 or min(r, g, b) > 228:
                paper += 1
            elif (90 < r < 250 and r > g + 12 and g > b + 14 and g-b < 2*(r-g)
                  and .19*r < b < .8*r):
                pixels.append((r, g, b))
                areas.add((x >= w/2, y >= h/2))
    if paper > .55 * total or len(pixels) < .09 * total or len(areas) < 3:
        return None
    reds = sorted(p[0] for p in pixels)
    if reds[-len(reds)//10] - reds[len(reds)//10] < 12:
        return None
    return "#" + "".join(f"{round(median(values)):02x}" for values in zip(*pixels))


def apply_photo_tone(spec, png, prompt):
    """Fallback for a generic wood program with no stated stock color or paint."""
    app = spec["appearance"]
    if (app.get("color_source") != "material" or spec["material"] not in ("wood", "lumber", "timber")
            or _FINISH.search(prompt) or material_tone(prompt) or parse_color_phrase(prompt)
            or any(p.get("material") for p in spec["wood_program"]["parts"] if p.get("material") != "wood")):
        return
    if tone := photo_tone(png):
        app.update(frame_color=tone, panel_color=tone, accent_color=tone, color_source="photo")
