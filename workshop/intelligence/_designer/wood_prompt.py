"""Wood layout choices shared by the offline and model-assisted designers."""

from __future__ import annotations

import re
from collections import Counter

from ...parts.catalog import require
from .layout import resolved_dimensions
from .measurements import read_cut_schedule
from .wood_evidence import board_lengths_mm
from .spec import _FRAMED_FAMILIES

# One contract for both the text and image routes. The model supplies data to
# the local wood engine, never executable Python, JavaScript or shell commands.
WOOD_PROGRAM_RULES = (
    "- For wood beyond a standard furniture template (slatted or open frames, screens, "
    "planters, trellises, crates, custom assemblies, stock length restrictions or a board cut list), use domain wood. "
    "Return title, material and wood_program IN PLACE OF template fields. Never approximate "
    "a different object with shelves, a tote grid or a solid box. Omit overall sizes unless explicit.\n"
    '- wood_program example: {"units":"mm","params":{"width":600},"parts":['
    '{"id":"post","role":"leg","at":[0,0,0],"size":[40,40,300],"count":2,"end":["=width-40",0,0]},'
    '{"id":"cap","role":"top","at":[0,0,300],"size":["=width",40,20]}]}.\n'
    "- Program units in or mm apply to ALL vectors and formulas. XYZ right, back, up from front-left floor. "
    "Each part is a rectangular board (optional kind=panel). at is its minimum corner, size its XYZ spans. "
    "Use lowercase slug IDs, roles and materials. Use role slat, rail, post etc. "
    "Repeat with count and step (XYZ offset per copy) OR end (last minimum corner, evenly spaced). "
    "Optional params provide numeric variables for =arithmetic. Prefer linked width, depth, height. "
    "Reference already placed faces in vectors. Repeated IDs end -01, -02, etc. "
    'E.g. at X {"face":"post-01.x+"}, size X {"between":["post-01.x+","post-02.x-"]}. '
    "Use x-, x+, y-, y+, z-, z+ on the corresponding axis and optional signed offset. "
    "No executable code. "
    "Use 1..100 pieces total. Start each axis at zero, fit ends BETWEEN long sides, "
    "put crossing boards on separate touching faces. Connect all pieces by face contact without overlap. "
    "Keep openings empty. Check each minimum + size. Preserve setbacks, reveals, edge gaps and overhangs. "
    'For an inferred position use {"along":["post-01.z-","post-01.z+"],"fraction":0.35,"offset":-10} '
    "in a vector. For stated clearances ALSO give independent checks in wood_program.gaps, e.g. "
    '[{"between":["lower.z+","upper.z-"],"size":25}]. For distinctive gaps in a photo, estimate a '
    'same-plane, same-axis ratio and check it, e.g. {"between":["bar.z+","cap.z-"],"relative_to":"post-01","fraction":0.1}. '
    "Compare projected proportions against the main view. Fixed dimensions and cuts take priority over perspective.\n"
    "- Record the requested tier count and minimum usable clearance with wood_program.levels, "
    'e.g. [{"role":"slat","count":3,"per_level":4,"min_clearance":180}] in mm. '
    "Check the attachment at each bearing end independently. "
    "For different finishes use appearance.materials keyed by material and appearance.parts keyed by expanded ID. "
    'Each entry takes color, finish and sheen, e.g. {"color":"#282a2a","finish":"stained","sheen":"matte"}. '
    "Use wood_program.edge_profiles for specified roundovers, chamfers and rabbets.\n"
    "- Record every stated fastener and joining method. Use wood_program.joints for direct face connections, "
    'e.g. [{"id":"fix-top","piece":"cap","mate":"post","kind":"wood-screw","length":50,"count":2,"expect":4}]. '
    "piece is the member entered from outside, mate receives the tip. A group id matches its copies at actual "
    'face contacts only. count is PER contact (default 1), expect is total stations. Use count:"unknown" for '
    "a stated screw or nail joint without a quantity. Include connections mentioned in close-up captions, "
    "even when only the joining method is known. Never carry one step's screw size to a different joint. "
    "Omit face to auto-detect. "
    "Check length is longer than the first thickness and shorter than both combined. For exact positions use "
    "points:[[u,v],...] instead of count, from shared face minima in increasing XYZ axis order. "
    "Kinds screw, wood-screw, deck-screw, nail, glue (no count or sizes), dowel (diameter and length required, "
    "equal depths). Only add pilot (diameter) AND pilot_depth (total) for explicitly dimensioned bores. "
    "Keep unspecified lengths absent. For visible or necessary but unconfirmed connections use basis=proposed. "
    "Use basis=specified only for instructions or plan evidence. State any missing or unsupported joinery. "
    "Do not invent drilled holes, hardware sizes or hidden joints.\n"
    "- For custom furniture such as a nightstand on legs with a drawer and shelf, also use wood_program. "
    "Model the fixed legs, side supports, rails, top and shelf as actual stock. "
    "Optional wood_program.drawers adds moving front-facing drawers with boxes, slides and pulls. "
    'Example in mm: "drawers":[{"id":"upper","at":[40,0,400],"size":[320,360,130],"count":1,"slide_length":300}]. '
    "at and size describe the CLEAR opening between the inside side faces. Within the fixed envelope, "
    "put a continuous side board along both X edges of the opening to support slides, with no rails "
    "across the drawer path. Allow at least front thickness + 2 mm beyond slide length. "
    "Do not duplicate the six automatic panels per drawer in parts. Optional handles=false omits the pull. "
    "Optional front_thickness, box_thickness, reveal, front_material and box_material.\n"
    "- Only when pocket holes are requested, wood_program.pockets can connect fixed boards. "
    'For example {"id":"left-end","piece":"rail","mate":"post-01","face":"y+","edge":"x-","count":1}. '
    "face is the drilling side, edge the perpendicular end that directly meets mate, both in XYZ. "
    "Use a count or offsets from the minimum along the remaining axis. Check backing at each offset. "
    "Use actual expanded IDs. Screw and jig selection still need review.\n"
    "- Use actual stock sizes. Prefer stated dimensions. State assumptions for nominal lumber. "
    "Read purchase lengths separately from cut lengths. Include ALL and ONLY permitted board_lengths "
    "inside wood_program in program units (8 ft becomes [96] in inches). For section-specific limits use "
    'board_rules:[{"section":[1.5,3.5],"lengths":[96]}] with actual section sizes. Never substitute a longer board. '
    "Use actual specified species or sheet type in material, including per-part overrides for mixed stock. "
    "Use wood for unknown lumber. Stain, paint and visual tone belong in appearance beside wood_program "
    "(frame_color, panel_color, accent_color as #rrggbb). A finish does not establish species. "
    "When a complete cut sheet is supplied, ALSO transcribe its rows into wood_program.cuts as "
    '[{"qty":2,"size":[300,40,40]},...] in actual dimensions (any order, independent numbers, no parameters). '
    "Include material in each cut row if given. Reconcile every count and length with the layout. "
    "Never substitute a part length for an overall size. If revising return the whole program, preserving "
    "source cuts, purchase rules, gaps and connections, or just the changed appearance.\n"
)
_COMPONENT_OBJECT = re.compile(
    r"\b(?:trellis(?:es)?|planters?|raised (?:garden |flower |vegetable )?beds?|"
    r"pocket[ -](?:hole|screw)s?|wood code[ -]?mode|"
    r"(?:maple|oak|pine|cedar|ash|walnut|birch|poplar|wooden|wood) (?:frames?|stands?)|"
    r"(?:display|plant|pot|flower) stands?|"
    r"(?:privacy|slatted|wooden|wood) screens?|slatted|slats|pickets?|potting boxes|"
    r"(?:wooden|wood|slatted|pine|cedar|poplar|ash|maple|oak) (?:storage )?crates?|"
    r"wood(?:en)? (?:frame|gate|fence|ladder|pallet)s?)\b",
    re.I,
)
_CUT_SHEET = re.compile(r"\b(?:cut[ -]?(?:lists?|sheets?|schedule)|bill of (?:pieces|lumber))\b", re.I)
_POCKET = r"\bpocket[ -](?:hole|screw)s?\b"
_NEGATIVE = r"\b(?:no|without|remove|omit|drop|don['’]t add)\s+(?:(?:any|the|a)\s+)?"


def has_cut_sheet(text):
    """Distinguish a supplied cutting schedule from a request to generate one."""
    return bool(_CUT_SHEET.search(text) and (
        re.search(r"\b(?:attached|supplied|following|provided|from (?:my|the|this))\b"
                  r"[^.;\n]{0,25}\bcut[ -]?(?:list|sheet|schedule)\b", text, re.I) or
        re.search(r"\bcut[ -]?(?:list|sheet|schedule)[^.;\n]{0,35}[:\n]\s*[-*]?\s*\d", text, re.I)
    ))


def needs_program(text):
    """Recognize requests that would lose their defining features in a template."""
    text = re.sub(_NEGATIVE + _POCKET, " ", text, flags=re.I)
    constrained = re.search(r"\b(?:boards?|lumber|wood|timber|stock lengths?|cut(?:ting)? diagram|"
                            r"workbench|bench|wooden|desk|table)\b", text, re.I) and board_lengths_mm(text)
    return bool(_COMPONENT_OBJECT.search(text) or has_cut_sheet(text) or constrained or (
        re.search(r"\b(?:night[ -]?stand|bedside table|end table|side table|console table)\b", text, re.I)
        and re.search(r"\b(?:shaker|legs?|(?:open |lower |bottom )+shelf|plank(?:s|ed)?)\b", text, re.I)
    ))


def check_program_request(spec, message, *, observation=False, drawing=""):
    """Catch template substitution and named piece counts before showing a draft."""
    if "wood_program" not in spec:
        require(not needs_program(message),
                "The proposal omitted the individual boards. Give a wood layout with the piece sizes and counts.")
        return
    from ...wood.program import resolve

    layout = resolve(spec["wood_program"], spec["material"])
    pieces = layout.fixed
    for source, from_drawing in ((message, False), (drawing, True)):
        if observation or not has_cut_sheet(source):
            continue
        rows, complete = read_cut_schedule(source)
        if from_drawing and not rows:
            continue
        require(spec["wood_program"].get("cuts"),
                "The proposal omitted the supplied cut list. Include its quantities and actual sizes.")
        stated = Counter()
        for qty, dims in rows:
            stated[dims] += qty
        actual = {tuple(row["size_mm"]): row["qty"] for row in layout.cuts}
        for dims, qty in stated.items():
            dimensions = " × ".join(f"{n:g}" for n in dims)
            require(actual.get(dims) == qty,
                    f"Your cut list specifies {qty} at {dimensions} mm. The layout has {actual.get(dims, 0)}.")
        if complete:
            require(stated == actual, f"Your complete cut list has {sum(stated.values())} pieces. "
                    f"The layout has {len(layout.pieces)}. Check for additional boards.")
    if needs_program(message):
        require(len(pieces) >= 2, "The proposed single blank is missing the individual wood pieces.")
    # A vision description can mention uncertain joinery. It cannot request
    # machining, but its reported stock counts must still agree with the model.
    if not observation and re.search(_POCKET, message, re.I):
        negative = re.search(_NEGATIVE + _POCKET, message, re.I)
        require(bool(layout.pockets) != bool(negative),
                "Check the requested pocket-hole joints against the drilled boards and their receiving pieces.")
    if not observation:
        # Explicit requests for a joining method cannot disappear behind an
        # otherwise valid assembly. Ignore references to fittings and pockets.
        text = re.sub(_POCKET, "", message.lower())
        for term, kinds in (("screw", ("screw", "deck-screw", "wood-screw")),
                            ("dowel", ("dowel",)), ("nail", ("nail",)), ("glue", ("glue",))):
            present = any(c["kind"] in kinds for c in layout.connections)
            if re.search(_NEGATIVE + rf"(?:(?:wood|deck)[ -])?{term}s?\b", text):
                require(not present, f"The layout includes an unwanted {term} connection.")
            elif re.search(rf"\b{term}s?\s+(?:(?:into|at|through|for|on)\s+)?"
                           r"(?:each|every|per)\s+(?:crossing|intersection|contact|rail|slat|post|picket)\b"
                           rf"|\b(?:join|connect|fasten|attach|secure)\b[^.;\n]{{0,65}}\b(?:using|with)\s+"
                           rf"(?:wood |deck )?{term}s?\b", text):
                require(present, f"The {term} connections are missing. Identify the entering and receiving pieces.")
    drawers = quantity(message.lower(), r"(?:(?:upper|lower|top|bottom|working|inset|sliding) )?drawers?(?! (?:slides?|pulls?|handles?|sides?|fronts?))")
    if drawers is not None and not re.search(r"\b(?:each|per|both|either) (?:side|end|bay)s?\b", message, re.I):
        count = sum(st["count"] for st in layout.drawers)
        require(drawers == count, f"Requested {drawers} drawer(s). The layout contains {count} working drawers.")
    for role in ("slat", "post", "rail", "picket", "leg", "stretcher"):
        totals = []
        pattern = _QUANTITY + rf"(?:(?:equally|evenly|spaced|vertical|upright|horizontal|wooden|square|corner)[ -]+)*{role}s?\b"
        for match in re.finditer(pattern, message.lower()):
            if match[1] in ("a", "an") or re.search(r"(?:[\d/×]|\d\s*x)\s*$|\.$", message[:match.start()]):
                continue
            if re.search(r"\b(?:about|around|roughly|approximately|at least|up to|or)\s+$",
                         message[:match.start()], re.I):
                continue
            if re.search(r"\b(?:each|per)\b", message[max(0, match.start()-25):match.end()+18], re.I):
                continue
            totals.append(int(match[1]) if match[1].isdigit() else _NUMBERS[match[1]])
        # Repeated counts can refer to distinct groups, e.g. two rails at
        # the front and two rails at the back. Never treat one as the total.
        if len(totals) != 1:
            continue
        n = totals.pop()
        count = sum(bool(re.search(rf"(?:^|[-_ ]){role}s?(?:[-_ ]|$)", f"{p.role} {p.id}")) for p in pieces)
        require(count == n, f"The design specifies {n} {role}(s), but the layout contains {count}. Check the piece roles and counts.")

_NUMBERS = dict(no=0, zero=0, one=1, single=1, a=1, an=1, two=2, double=2,
                three=3, four=4, five=5, six=6, seven=7, eight=8, nine=9, ten=10,
                eleven=11, twelve=12)
_QUANTITY = r"\b(\d+|" + "|".join(_NUMBERS) + r")[ -]+"
_CASE = re.compile(r"\b(?:cabinet|cupboard|wall (?:box|unit)|dresser|chest of drawers|night[ -]?stand|bedside (?:unit|table)|drawer stack)\b")
_BOOKCASE = re.compile(r"\b(?:book\s*case|bookshel(?:f|ves)|shelving(?: unit)?|shel(?:f|ves)|(?:garage|storage) rack)\b")
_FRAME = re.compile(r"\b(work[ -]?bench|bench|desk|table(?![ -]saw))\b")
_TOTE = re.compile(r"\b(?:totes?|bins?|crates?|\d+[\s-]*gal(?:lon)?s?)\b")
_SHELF = r"shel(?:f|ves)"
_LOW_SHELF = r"(?:(?:bottom|lower|low)[ -]shelf|shelf (?:near|at|on) (?:the )?bottom|shelf underneath)\b"
_FRAME_CASE = r"(?:cabinet|cupboard)s?"
_OMITTED_ITEMS = re.compile(
    r"\b(?:no|without|remove|omit)\s+(doors?|drawers?|shelves|casters?|wheels?|totes?|bins?)"
    r"\s+(?:or|and)\s+(doors?|drawers?|shelves|casters?|wheels?|totes?|bins?)\b"
)


def quantity(text, item):
    adjectives = (r"(?:(?:adjustable|hinged|left|right|hand|handed|swinging|"
                  r"interior|internal|removable|inset|overlay|full|height|plywood|locking|"
                  r"heavy-duty|open|equal|fixed|small|large|deep|shallow|black|yellow|plastic|"
                  r"corner|mounting|bolt|clearance|entry|exterior|front|wide|tall|standard|hdx|"
                  r"black and yellow|black with yellow lids)[ -]+)*")
    if re.search(_NEGATIVE + adjectives + item + r"\b", text):
        return 0
    article = None
    for match in re.finditer(_QUANTITY + adjectives + item + r"\b", text):
        if match[1] in ("a", "an"):
            article = 1
            continue
        return int(match[1]) if match[1].isdigit() else _NUMBERS[match[1]]
    return article


def _hinge_side(text):
    """Resolve an explicit hinge location, never a pull location or door swing."""
    if not re.search(r"\bhinge[ds]?\b", text):
        match = re.search(r"\b(left|right)[ -]hand(?:ed)?[ -]door\b", text)
        return match[1] if match else None
    if re.search(r"\b(?:left|right)\s+(?:or|and)\s+(?:left|right)\b", text):
        raise ValueError("Choose one hinge side for a single door.")
    # Prefer the destination in e.g. "move the hinge from left to right".
    match = re.search(
        r"\bhinge[ds]?\b(?:\s+(?:the\s+)?(?:door|side))?"
        r"(?:\s+from\s+(?:the\s+)?(?:left|right)(?:\s+side)?)?"
        r"(?:\s+(?:to|on|at|onto|toward|towards))?\s+(?:the\s+)?(left|right)\b",
        text,
    )
    if match:
        return match[1]
    match = re.search(r"\b(left|right)(?:[ -](?:hand|handed|side))?[ -]hinge[ds]?\b", text)
    return match[1] if match else None


def _mirrored_storage(text, word):
    if re.search(r"\b(?:each|both|either) (?:side|end)s?\b", text):
        return True
    # Separate mentions of the same style must not collapse to the first one.
    sides = {}
    for clause in re.split(r"[,;]|\band\b", text):
        side = re.search(r"\b(left|right)\b", clause)
        if not side:
            continue
        if re.search(rf"\b(?:{word})\b", clause):
            sides[side[1]] = quantity(clause, rf"(?:{word})")
        elif sides and (short := re.fullmatch(
            rf"\s*{_QUANTITY}(?:on )?(?:the )?(?:left|right)(?: side)?[. ]*", clause
        )):
            sides[side[1]] = int(short[1]) if short[1].isdigit() else _NUMBERS[short[1]]
    if len(sides) < 2:
        return False
    require(len(set(sides.values())) == 1, "Specify matching storage counts for the left and right bays.")
    return True


def _bays(text, doors, drawers, shelves, count, family, case_count=None):
    """Derive a simple left-to-right layout. Each case shares the same fitting settings."""
    items = []
    if drawers:
        items.append(("drawers", r"drawers?"))
    if doors:
        items.append(("doors", r"doors?"))
    if re.search(_LOW_SHELF, text):
        items.append(("lower-shelf", _LOW_SHELF))
    elif (shelves and not doors) or re.search(r"\bopen shel", text):
        items.append(("shelves", r"shel(?:f|ves|ving)"))
    if re.search(r"\b(?:open(?:[- ](?:bay|space|center|middle|bottom|under|for|knee|base))?|"
                 r"knee[ -]?(?:space|room)|leg[ -]?room|chair (?:space|opening))\b"
                 r"(?![ -](?:shel|lower|bottom|low|back|front|frame|work[ -]?bench|table|desk))", text):
        items.append(("open", r"open|knee|leg|chair"))
    if not items:
        return ["open"] * (count or 1)
    def order(item):
        _, word = item
        match = re.search(rf"\b(?:{word})\b", text)
        if match:
            before = text[:match.start()]
            after = text[match.end():]
            place = re.search(r"\b(left|right|middle|center|centre)(?:[- ](?:bay|side|hand))?"
                              r"(?:(?:\s+with|:)?\s+(?:\d+|one|two|three|four|a|double))?[ -]*$", before)
            place = place or re.match(r"\s+(?:(?:pedestal|stack|bank|opening|cabinet|unit|bay|space|room)\s+)?"
                                      r"(?:(?:on|in|at|to|under)\s+)?(?:the\s+)?(left|right|middle|center|centre)\b", after)
            if place:
                return {"left": -1, "right": len(text) + 1}.get(place[1], len(text) / 2)
            return match.start()
        return len(text)

    mirrored = _mirrored_storage(text, items[0][1])
    if case_count and case_count > 1:
        if not mirrored and len(items) == 1 and not (family == "desk" and case_count == 2 and count != 2):
            require(count in (None, case_count) and case_count <= 8, "Match the cabinet count and bay count, up to eight bays.")
            return [items[0][0]] * case_count
        require(case_count == 2, "Use two cabinets for a layout with storage at both ends.")
        mirrored = True
    if items[0][0] in ("drawers", "doors", "shelves") and mirrored:
        require(len(items) == 1 or (len(items) == 2 and items[1][0] == "open"),
                "Specify the same storage on each side of a single open center.")
        require(count in (None, 3), "Use three bays for two ends and an open center.")
        return [items[0][0], "open", items[0][0]]
    if len(items) == 1:
        style = items[0][0]
        position = order(items[0])
        if style in ("drawers", "doors", "shelves") and count != 1 and (
            family == "desk" or position in (-1, len(text) + 1)
        ):
            bays = [style] + ["open"] * ((count or 2) - 1)
            return bays[::-1] if position > len(text) else bays
        return [style] * (count or 1)
    require(count is None or count == len(items),
            "List the contents of each frame bay from left to right, including any open bays.")
    return [style for style, _ in sorted(items, key=order)]


def _tote_grid(text, cols, rows, spec):
    grid = re.search(r"\b(\d+)\s*(?:x|×|by)\s*(\d+)\b", text)
    if grid:
        require(cols in (None, int(grid[1])) and rows in (None, int(grid[2])),
                "The grid and the named column or row counts differ. Give one layout, columns × rows.")
        cols, rows = int(grid[1]), int(grid[2])
        text = text[:grid.start()] + " " + text[grid.end():]
    text = re.sub(r"\b\d+[ -]*gal(?:lon)?s?[ -]+", "", text)
    count = quantity(text, r"(?:totes?|bins?|crates?)(?![ -](?:rack|shel|storage|organizer))")
    if count and cols is None and rows is None:
        # Prefer a compact layout, but rotate/repack it before rejecting a size.
        layouts = [(c, r) for r in range(1, 7) for c in range(1, 9) if c * r == count <= 32]
        require(layouts, "Give a rectangular grid with up to 8 columns, 6 rows and 32 totes.")
        for c, r in sorted(layouts, key=lambda cr: abs(cr[0] - cr[1])):
            trial = resolved_dimensions(dict(spec, cols=c, rows=r))
            if not trial["warnings"]:
                return c, r
        raise ValueError("No rectangular layout holds that many totes at the requested size. "
                         "Change the outside dimensions, tote size or count.")
    elif count:
        if cols and rows is None:
            rows = count // cols
        elif rows and cols is None:
            cols = count // rows
        require(cols and rows and count == cols * rows, "The tote count and grid do not match.")
    return cols, rows


def wood_choices(text, spec, *, fresh, sizes, warnings):
    """Extract explicit wood details after physical dimensions have been removed."""
    text = _OMITTED_ITEMS.sub(r"no \1 or no \2", text)
    patch = {}
    frame = _FRAME.search(text) if "bedside table" not in text else None
    if frame:
        patch["family"] = re.sub(r"[ -]", "", frame[1])
    elif named := re.search(r"\b(garage|workshop|kitchen|shelves) family\b", text):
        patch["family"] = named[1]
    elif re.search(r"\b(?:book\s*case|bookshel(?:f|ves)|shelving|tote shelf|to shelves|rack)\b", text):
        patch["family"] = "shelves"
    elif _CASE.search(text):
        patch["family"] = "kitchen"
    family = patch.get("family", spec["family"])
    framed = family in _FRAMED_FAMILIES
    cabinet = _CASE.search(text) or ("case_doors" in spec and not spec.get("frame_bays"))
    bookcase = _BOOKCASE.search(text)
    if fresh and not framed and re.search(r"\bcabinets\b", text):
        raise ValueError("Specify one cabinet at a time or use a workbench with separate bays.")
    if re.search(_NEGATIVE + r"(?:casters?|wheels?)\b", text):
        patch["casters"] = False
    elif re.search(r"\b(?:casters?|wheels?|rolling|mobile)\b", text):
        patch["casters"] = True
        casters = quantity(text, r"(?:casters?|wheels?)")
        if casters == 0:
            patch["casters"] = False
        elif casters is not None:
            patch["caster_count"] = casters
    if re.search(_NEGATIVE + r"(?:plinth|toe[ -]?kick)\b", text):
        patch["plinth_mm"] = 0.0
    elif re.search(r"\b(?:plinth|toe[ -]?kick)\b", text):
        require(not framed, "Use a cabinet for a toe kick or specify an open frame without a plinth.")
        patch["plinth_mm"] = spec["plinth_mm"] or 76.2

    empty = re.search(_NEGATIVE + r"(?:totes?|bins?|crates?|props?)\b|\bempty shel(?:f|ves)\b", text)
    tote = _TOTE.search(text) and not empty
    if tote:
        if fresh and any(re.search(rf"\b{item}\b", text) and quantity(text, item) != 0
                         for item in ("drawers?", "doors?")):
            raise ValueError("Tote grids use open bays. Choose a tote rack or a cabinet with fronts.")
        gallon = re.search(r"\b(\d+)[ -]*gal(?:lon)?s?\b", text)
        if gallon:
            require(gallon[1] in ("12", "17", "27"), "Choose a supported tote size of 12, 17 or 27 gallons.")
        patch["prop"] = f"tote-{gallon[1]}gal" if gallon else spec["prop"] or "tote-27gal"
        text = re.sub(r"\b(?:totes?|bins?|crates?)\s+(?=wide|across|high|tall)", "", text)
    cols = quantity(text, r"(?:bays?|cols?|columns?|wide|across)")
    rows = quantity(text, r"(?:tiers?|rows?|levels?|high|tall)")
    grid = re.search(r"\b(\d+)\s*(?:x|×|by)\s*(\d+)\b", text)
    if grid or tote or cols is not None or rows is not None:
        trial = {**spec, **patch}
        if tote and patch["prop"] != spec["prop"]:
            for key in ("frame_bays", "case_doors", "case_drawers", "wall_case", "hinge_side",
                        "width_mm", "depth_mm", "height_mm"):
                trial.pop(key, None)
        cols, rows = _tote_grid(text, cols, rows, {**trial, **sizes})
        if cols is not None:
            require(1 <= cols <= 8, "Use 1–8 columns or include units for the overall width.")
            patch["cols"] = cols
        if rows is not None:
            require(1 <= rows <= 6, "Use 1–6 tiers or include units for the overall height.")
            patch["rows"] = rows
        require(patch.get("cols", spec["cols"]) * patch.get("rows", spec["rows"]) <= 32,
                "A grid can have up to 32 openings. Choose fewer columns or tiers.")
    if tote:
        return patch

    if fresh and re.search(r"\b(?:drawers?|doors?)\b", text) and not framed:
        cabinet = True
    if re.search(r"\bfixed[ -]shel(?:f|ves)\b", text) and not (cols and cols > 1):
        raise ValueError("A single case uses adjustable pin shelves. Specify adjustable shelves or use a custom design for fixed shelves.")
    if empty or frame or cabinet or (fresh and bookcase) or re.search(r"\b(?:bookcase|bookshel(?:f|ves))\b", text):
        patch["prop"] = None
    if patch.get("prop", spec["prop"]):
        return patch
    if not framed and not cabinet and (grid or (cols and cols > 1)):
        require(not re.search(r"\badjustable shel", text),
                "A multi-column grid uses fixed shelves. Use a single bookcase or framed bays for adjustable shelves.")
        if not grid and (shelves := quantity(text, _SHELF)) is not None:
            require(not rows or rows == shelves + 1, "The tier count and number of shelves do not match.")
            patch["rows"] = shelves + 1
            require(patch["rows"] <= 6 and cols * patch["rows"] <= 32,
                    "Choose up to five shelves per bay and at most 32 openings.")
        patch.update(family="shelves", prop=None)
        return patch

    doors = quantity(text, r"doors?")
    drawers = quantity(text, r"drawers?")
    shelves = quantity(text, _SHELF)
    if fresh and re.search(r"\b(?:sliding|folding|bifold|roll[ -]?up|tambour)[ -]doors?\b", text):
        raise ValueError("Designer supports hinged doors. Choose hinged doors or an open case.")
    if framed and re.search(_LOW_SHELF, text):
        require(not re.search(r"\b(?:adjustable|fixed) shelves\b", text),
                "Choose a single lower shelf or specify a separate case for adjustable shelves.")
        shelves = None
    elif shelves is None and re.search(r"\b(?:shelf|shelves)\b", text) and (
        framed or re.search(r"\bdrawers?\b", text)
    ):
        shelves = 1
    hand = _hinge_side(text)
    if re.search(r"\bopen[ -](?:front|cabinet|case)\b", text):
        doors = 0
    if doors is None and not spec.get("case_doors") and re.search(r"\bdoors?\b", text):
        doors = 1 if re.search(r"\bdoor\b", text) else 2
    if drawers is None and re.search(r"\b(?:dresser|drawer stack)\b", text):
        drawers = 3
    if drawers is None and re.search(r"\bdrawers?\b", text):
        drawers = 1 if re.search(r"\bdrawer\b", text) else 2
    case_count = None
    if framed and fresh:
        if re.search(r"\b(?:tool chest|(?:filing|file) cabinet)\b", text):
            raise ValueError("Specify the storage unit dimensions as a keep-out in a custom frame, or request built-in drawers.")
        if re.search(rf"\b{_FRAME_CASE}\b", text):
            case_count = quantity(text, rf"(?:(?:storage|closed|enclosed|base|lower|matching|identical)\s+)*{_FRAME_CASE}")
            drawer_case = drawers and re.search(
                rf"\bdrawer[ -]{_FRAME_CASE}\b|\b{_FRAME_CASE} (?:with|of|containing) [^,;]*?\bdrawers?\b", text
            )
            if not doors and not drawer_case and case_count != 0:
                # Cabinet count and door count are separate. An unqualified
                # cabinet in a frame uses the frame template's paired fronts.
                if doors == 0:
                    shelves = 1 if shelves is None else shelves
                    require(shelves, "For an empty opening, request an open bay without a cabinet.")
                    text = re.sub(rf"\b{_FRAME_CASE}\b", "shelves", text)
                else:
                    doors = 2
                    text = re.sub(rf"\b{_FRAME_CASE}\b", "doors", text)
                    warnings.append("Assumed two hinged doors per cabinet. Specify one door or an open front to change it.")
    if hand and doors is None and not spec.get("case_doors"):
        doors = 1
    if hand:
        require((doors if doors is not None else spec.get("case_doors")) == 1,
                "Choose a single door before setting its hinge side.")
        patch["hinge_side"] = hand
    if doors is not None:
        patch["case_doors"] = doors
    if drawers is not None:
        patch["case_drawers"] = drawers
    if shelves is not None:
        # Existing framed "N bays and M shelves" uses M tiers. Adjustable shelves
        # are individual boards, with one more opening than boards.
        tiers = shelves if framed and cols and "adjustable" not in text and shelves else shelves + 1
        require(tiers <= 6, "Designer supports up to five adjustable shelves per case.")
        patch["rows"] = tiers
    if framed:
        if fresh or (frame and family != spec["family"]) or not spec.get("frame_bays"):
            bays = _bays(text, doors, drawers, shelves, cols, family, case_count)
            patch.update(frame_bays=bays, cols=len(bays), prop=None)
            patch.setdefault("rows", 1)
            patch.setdefault("case_doors", 0)
            patch.setdefault("case_drawers", 0)
        return patch
    if cabinet or bookcase or doors is not None or drawers is not None:
        require(cols in (None, 1), "Use one cabinet or specify a workbench with separate frame bays.")
        patch.update(cols=1, prop=None)
        if fresh or "case_doors" not in spec:
            patch.setdefault("rows", 1 if drawers else 2)
            patch.setdefault("case_doors", 0)
            patch.setdefault("family", "kitchen" if cabinet or drawers or doors else "shelves")
        if drawers and not shelves:
            patch["rows"] = 1
        if re.search(r"\b(?:wall[ -]?(?:hung|mount(?:ed)?|cabinet|cupboard|unit|box)|upper|hanging|"
                     r"(?:mount(?:ed)? (?:it )?)?(?:on|to) (?:the )?wall)\b", text):
            require(not patch.get("casters") and not patch.get("plinth_mm"),
                    "Choose a wall cabinet or a floor unit with casters or a plinth.")
            patch.update(wall_case=True, casters=False, plinth_mm=0)
        elif re.search(r"\b(?:freestanding|floor[ -]standing|base cabinet)\b", text):
            patch["wall_case"] = False
    return patch
