"""Read physical sizes separately from counts in a Designer request."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from ...packet_params import parse_num_or_fraction
from ...parts.catalog import require
from .._providers import UNIT_FACTORS

_OUTER = ("width_mm", "depth_mm", "height_mm")
_UNITS = {**UNIT_FACTORS, "meter": 1000, "meters": 1000, "metre": 1000, "metres": 1000}
_NUMBER = r"(?:\d+(?:[ \t-]+\d+)?[ \t]*/[ \t]*\d+|\d+(?:\.\d+)?|\.\d+)"
_INCH = r'(?:inches|inch|in\.?|")'
_UNIT = rf"(?:millimet(?:er|re)s?|met(?:er|re)s?|mm|cm|m|ft|feet|foot|'|{_INCH})"
_AXIS = r"(?:width|wide|length|long|depth|deep|height|tall|high|thickness|thick|[wdhl])"
# A unit can run into an axis letter or the next separator (24inW x 12inD, 20mmx30mm).
_END = r"(?=$|[^a-z]|x\s*\d)"
_MEASURE = re.compile(
    rf"(?P<num>{_NUMBER})"
    rf"(?:(?:\s*-\s*|\s*)(?P<unit>{_UNIT})(?={_AXIS}{_END}|{_END}))?"
    rf"(?:\s*[- ]?\s*(?P<axis>{_AXIS}){_END})?"
)
_JOIN = re.compile(r"\s*(?:x|×|by)\s*")
_ORDER = r"([wdhl])\s*[x×]\s*([wdhl])\s*[x×]\s*([wdhl])\b"
_PLINTH = r"(?:plinth|toe[ -]?kick)"
_PREFIX = re.compile(
    r"\b(width|widen|length|depth|deepen|height|thickness|diameter|od|across flats|"
    r"pitch [xy]|corner radius|bolt circle|center bore|back(?: panel)?|drawer stock|walls?|floor|"
    r"(?:entry )?door(?: width)?|window width|plinth|toe[ -]?kick)(?: thickness)?"
    r"(?:\s+(?:is|of|to|it to))?\s*[:=]?\s*$"
)
_LABELS = {
    "width_mm": ("wide", "width", "widen", "w", "long", "length", "l"),
    "depth_mm": ("depth", "deep", "deepen", "d"),
    "height_mm": ("height", "high", "tall", "h"),
    "thickness_mm": ("thick", "thickness"),
    "diameter_mm": ("diameter", "od"),
    "across_flats_mm": ("across flats",),
    "corner_mm": ("corner radius",),
    "bolt_circle_mm": ("bolt circle",),
    "center_bore_mm": ("center bore",),
    "pitch_x_mm": ("pitch x", "pitch"),
    "pitch_y_mm": ("pitch y",),
    "wall_mm": ("wall", "walls"),
    "floor_mm": ("floor",),
    "back_mm": ("back", "back panel"),
    "drawer_mm": ("drawer stock",),
    "_door_width_mm": ("door", "entry door", "door width", "entry door width"),
    "_window_width_mm": ("window width",),
}
_AXIS_BY_LABEL = {label: key for key, labels in _LABELS.items() for label in labels}
_FRACTIONS = {"½": "1/2", "¼": "1/4", "¾": "3/4", "⅛": "1/8", "⅜": "3/8", "⅝": "5/8", "⅞": "7/8"}

# A supplied table is independent evidence. Recognize only explicit quantity
# plus three actual dimensions, never turn a nominal 2x4 into a measurement.
_CUT_HEADER = re.compile(
    rf"\bcut[ -]?(?:list|sheet|schedule)\s*(?:in\s+)?(?:actual\s+)?(?:\(?({_UNIT})\)?)?[ \t]*(?::|\n)"
)
_CUT_DIM = rf"({_NUMBER})\s*({_UNIT})?"
_CUT_ROW = re.compile(
    rf"(?m)(?:^|[,;\n])[ \t]*(?:[-*][ \t]+)?(\d{{1,3}})(?:[ \t]+|[ \t]*[@×][ \t]*)"
    rf"(?:[a-z][a-z_-]*[ \t:]+){{0,5}}(?:@[ \t]*)?{_CUT_DIM}\s*[x×]\s*{_CUT_DIM}\s*[x×]\s*{_CUT_DIM}"
    r"(?=$|[,;\n \t]|\.(?!\d))"
)


def _measurement_text(message):
    text = message.lower().translate(str.maketrans("″“”′’‐‑–", '"""' + "''---"))
    return re.sub(r"[½¼¾⅛⅜⅝⅞]", lambda m: " " + _FRACTIONS[m[0]], text)


def _cut_rows(text):
    header = _CUT_HEADER.search(text)
    if header:
        for row in _CUT_ROW.finditer(text[header.end():]):
            yield row, header.end(), header[1]


def read_cut_schedule(message):
    """Read unambiguous actual sizes in mm. Only a fully read table can rule out extra cuts."""
    text = _measurement_text(message)
    header = _CUT_HEADER.search(text)
    if not header:
        return [], False
    complete = bool(re.search(r"\b(?:complete|full|entire)\s+$", text[:header.start()]))
    pending = list(text[header.end():])
    rows = []
    for row, _, default in _cut_rows(text):
        units = {row[i] for i in (3, 5, 7) if row[i]}
        shared = default or (next(iter(units)) if len(units) == 1 else None)
        if not shared and any(not row[i] for i in (3, 5, 7)):
            continue
        size = [parse_num_or_fraction(row[i]) * _UNITS[row[i+1] or shared] for i in (2, 4, 6)]
        rows.append((int(row[1]), tuple(sorted((round(x, 4) for x in size), reverse=True))))
        pending[row.start():row.end()] = " " * len(row[0])
    # Preserve recognized measurements even if another line uses a format
    # we cannot read. In that case do not infer that the rest is empty.
    return rows, complete and bool(rows) and not "".join(pending).strip(" ,.;\r\n\t")


@dataclass
class Dimensions:
    remaining: str
    values: dict[str, float] = field(default_factory=dict)
    units: str | None = None
    warnings: list[str] = field(default_factory=list)
    assumed: set[str] = field(default_factory=set)

    def set(self, key, value):
        require(value > 0 and math.isfinite(value), "Use positive, finite measurements.")
        label = key.removesuffix("_mm").strip("_").replace("_", " ")
        if key in self.values and not math.isclose(self.values[key], value, abs_tol=0.0005):
            raise ValueError(f"I found two different values for {label}. Give one {label} with units.")
        self.values[key] = round(value, 6)


@dataclass
class _Size:
    value: float
    unit: str
    axis: str
    end: int


def _size(m, text):
    num = parse_num_or_fraction(m["num"], allow_zero=True)
    unit, axis, end = m["unit"] or "", m["axis"] or "", m.end()
    if unit in ("ft", "foot", "feet", "'") and not axis:
        tail = re.match(rf"\s*-?\s*({_NUMBER})\s*{_INCH}(?:\s*({_AXIS}){_END})?", text[end:])
        if tail:
            inches = parse_num_or_fraction(tail[1], allow_zero=True)
            require(inches < 12, "Use fewer than 12 inches after a foot measurement.")
            num, unit, axis, end = num * 12 + inches, "in", tail[2] or "", end + tail.end()
    return _Size(num, unit, axis, end)


def _field(size, before, after, domain, part, plate_height, length_and_width):
    """Only bind a label immediately next to this value, never one on a nearby number."""
    prefix = _PREFIX.search(before)
    label = size.axis or (prefix[1] if prefix else "")
    if not label and (outer := re.match(r"\s*(?:overall|outside|finished|total)[ -]+(width|depth|height|length)\b", after)):
        label = outer[1]
    if prefix and size.axis and re.match(r"\s*[:=]?\s*\d", after):
        # In "width 24 in depth 12 in", depth is the next value's prefix.
        label = prefix[1]
    if domain == "wood":
        if re.fullmatch(_PLINTH, label) or re.match(rf"[\s-]*{_PLINTH}\b", after):
            return "plinth_mm"
        if re.match(r"[\s-]*(?:(?:plywood|ply|hardboard)\s+)?back(?:ing)?\b", after):
            return "back_mm"
        if label in ("back", "back panel"):
            return "back_mm"
        if re.match(r"[\s-]*(?:plywood\s+)?drawer (?:stock|sides?|boxes)\b", after):
            return "drawer_mm"
        if not label and size.unit and size.value * _UNITS[size.unit] >= 200 and re.match(
            r"[\s-]*(?:(?:wall|base|upper|garage|storage|shop|kitchen|dining)[ -]+)*"
            r"(?:cabinet|cupboard|work[ -]?bench|desk|bench|table|bookcase|dresser|night[ -]?stand)\b", after
        ):
            return "width_mm"
        if not label and re.match(r"[\s-]*(?:(?:birch|oak|maple|baltic birch)\s+)?(?:plywood|ply|stock|sheet|mdf|top|tabletop)\b", after):
            if size.value * _UNITS.get(size.unit, 25.4) <= 40:
                return "thickness_mm"
    elif domain == "plan":
        if re.match(r"[\s-]*(?:(?:entry|exterior|front|interior)\s+)?doors?\b", after):
            return "_door_width_mm"
        if re.match(r"[\s-]*windows?\b", after):
            return "_window_width_mm"
    if domain in ("custom", "plan"):
        tail = re.match(r"[\s-]*(walls?|floor)\b(?!\s*plan)", after)
        if tail:
            label = tail[1]
        elif size.axis in ("thick", "thickness") and prefix:
            label = prefix[1]
    if domain in ("part", "custom"):
        tail = re.match(r"[\s-]*(?:outside\s+)?(diameter|od|across flats|pitch(?: [xy])?|"
                        r"corner radius|center bore|bolt circle)\b", after)
        if tail:
            label = tail[1]
    key = _AXIS_BY_LABEL.get(label)
    if length_and_width and label in ("width", "wide", "w"):
        return "depth_mm"
    if label in ("length", "long", "l") and part in ("spacer", "standoff"):
        return "height_mm"
    if key == "thickness_mm" and domain in ("part", "custom"):
        return "height_mm"
    if key == "height_mm" and domain == "profile":
        return "thickness_mm"
    if key == "height_mm" and plate_height:
        return "depth_mm"
    if key == "diameter_mm" and part in ("flange", "spacer"):
        return "outside_mm"
    if key == "wall_mm" and domain == "plan":
        return "wall_thickness_mm"
    if key == "width_mm" and domain == "plan" and label in ("length", "long"):
        return "depth_mm"
    if domain == "wood" and key not in (*_OUTER, "back_mm", "thickness_mm", "drawer_mm"):
        return None
    return key


_MEMBER = re.compile(r"\b(?:slats?|posts?|rails?|pickets?|boards?|planks?|cleats?|caps?|"
                     r"screws?|nails?|dowels?|pilots?|bores?|bolts?|gaps?|clearances?|fasteners?|"
                     r"legs?|braces?|crosspieces?|ties|stretchers?|battens?|stiles?|lumber|stock|"
                     r"aprons?|tabletops?|tops?|shel(?:f|ves)|drawer (?:box|front|side)s?|supports?)\b")
_ASSEMBLY = re.compile(r"\b(?:overall|outside|total|finished|assembly|screen|planter|bed|trellis|frame|"
                       r"envelope|footprint|gate|fence|crate|stand|table|bench|nightstand)\b")
_UNIT_SCOPE = re.compile(
    rf"\b(?:in|using|use|units?\s*(?:are|is|[:=])?|measurements? in|dimensions? in)\s+"
    rf"({_UNIT})\b|(?:^|[.;]\s*)({_UNIT})\s+(?:only|units?)\b"
)


def _may_be_lumber(section, length, unit):
    """Plausible unlabeled section in compact purchase notation, e.g. 2x4x8 ft."""
    if unit in ("ft", "foot", "feet", "'", "in", "in.", "inch", "inches", '"'):
        return max(section) <= 12 and length * _UNITS[unit] > max(section) * 25.4
    return unit == "mm" and max(section) <= 300 and length > max(section) * 4


def _member_size(before, after, sizes=()):
    """Keep lumber sizes out of the envelope. The full brief still reaches the model."""
    clause = re.split(r"[;\n!?]|\.(?!\d)", before)[-1]
    last_part = list(_MEMBER.finditer(clause))
    last_overall = list(_ASSEMBLY.finditer(clause))
    if re.match(r"\s*(?:overall|outside)\b", after):
        return False
    # "Use 2x4x8 ft and 2x6x10 ft" lists two purchase sizes. In a chain of
    # overall dimensions the length unit would apply to all three numbers.
    if (len(sizes) == 3 and not any(s.unit or s.axis for s in sizes[:2])
            and not sizes[-1].axis and _may_be_lumber([s.value for s in sizes[:2]], sizes[-1].value, sizes[-1].unit)
            and re.search(r"\b(?:use|using|buy|purchase|from)\b", clause)
            and not re.search(r"\b(?:overall|outside|dimensions?|envelope|footprint|size)\b", clause)
            and not re.match(r"\s*(?:overall|outside|dimensions?|envelope|footprint|size)\b", after)
            and (not last_overall or re.search(r"\b(?:buy|purchase|using|from)\b", clause[last_overall[-1].end():]))):
        return True
    if re.match(r"[\s-]*(?:(?:vertical|horizontal|square|pine|cedar|wood|wooden)[ -]+)*" + _MEMBER.pattern, after):
        return True
    return bool(last_part and (not last_overall or last_part[-1].start() > last_overall[-1].start()))


def read_dimensions(message: str, spec: dict, *, components=False) -> Dimensions:
    """Extract named lengths and W × D [× H] chains. Leave unitless grids for layout."""
    domain = spec["kind"]
    part = spec.get("part")
    text = _measurement_text(message)
    # A unit declaration applies to bare dimensions. A cut sheet may use its
    # own units, so its header must not change the requested overall size.
    header = _CUT_HEADER.search(text) if components else None
    declarations = {m[1] or m[2] for m in _UNIT_SCOPE.finditer(text[:header.start()] if header else text)}
    declared = next(iter(declarations)) if len(declarations) == 1 else None
    if components:
        # A row may contain just a quantity and XYZ. Remove it from the
        # envelope parser even when there is no part name or explicit unit.
        chars = list(text)
        for row, offset, _ in _cut_rows(text):
            chars[offset + row.start():offset + row.end()] = " " * len(row[0])
        text = "".join(chars)
    if domain == "wood":
        # Remove lumber callouts before recognizing grids. Keep real 2x4 tote grids.
        text = re.sub(r"\b2\s*[x×]\s*4s?\b(?=\s*(?:workbench|frame|base|legs?|stretchers?|rails?|lumber|studs?|boards?|wood)\b)", " ", text)
        if not components:
            text = re.sub(r"\b(?:overall|finished|total|working)\s+(?=height\b)", "", text)
        text = re.sub(r"\b4\s*(?:ft|')?\s*[x×]\s*8\s*(?:ft|')?\s*(?=(?:plywood )?sheets?\b)", " ", text)
    result = Dimensions(text)
    remaining = list(text)
    plate_height = part == "plate" and bool(re.search(r"\bthick(?:ness)?\b", text))
    length_and_width = (
        (domain == "wood" or part == "plate")
        and any(not components or not _member_size(text[:m.start()], text[m.end():])
                for m in re.finditer(r"\b(?:long|length)\b", text))
        and not re.search(r"\b(?:deep|depth)\b", text)
    )
    cursor = 0
    while m := _MEASURE.search(text, cursor):
        start = m.start()
        cursor = m.end()
        before = text[:start]
        if start and (text[start - 1].isalnum() or text[start - 1] in "./#"):
            continue
        first = _size(m, text)
        sizes = [first]
        cursor = first.end
        while len(sizes) < 3 and (join := _JOIN.match(text, cursor)):
            following = _MEASURE.match(text, join.end())
            if not following:
                break
            sizes.append(_size(following, text))
            cursor = sizes[-1].end
        after = text[cursor:]
        if components and _member_size(before, after, sizes):
            continue
        units = [size.unit for size in sizes if size.unit]
        if not units and declared and (len(sizes) == 3 or first.axis or _PREFIX.search(before)
                                       or (len(sizes) == 2 and max(s.value for s in sizes) > 8)):
            units = [declared]
        if len(sizes) == 3:
            order = re.match(rf"\s*[\[(]?\s*{_ORDER}", after) or re.search(rf"\b{_ORDER}[\])\s:=]*$", before)
            if order:
                for size, axis in zip(sizes, order.groups()):
                    require(not size.axis or _AXIS_BY_LABEL[size.axis] == _AXIS_BY_LABEL[axis],
                            "The axis labels disagree with the specified order.")
                    size.axis = axis
                length_and_width = "l" in order.groups() and "w" in order.groups()
        if len(sizes) == 1:
            if not units and first.axis in ("w", "d", "h", "l") and first.value <= 8:
                continue  # "3D", "2D", "4L" and similar descriptors
            key = _field(first, before, after, domain, part, plate_height, length_and_width)
            if components and key not in _OUTER:
                continue
            if not key:
                if units:
                    result.warnings.append(f'No dimension label for “{text[start:cursor]}”. Check its purpose.')
                continue
            if not units:
                if not first.axis and not _PREFIX.search(before) and "/" not in m["num"]:
                    continue
                if domain == "wood" and first.axis in ("wide", "high", "tall") and first.value <= 8:
                    continue
            keys = [key]
        else:
            # "3 x 2 totes", "2x4 lumber" and "4 wide by 2 tall" aren't lengths.
            if domain == "wood" and len(sizes) == 2 and not units:
                if re.match(r"\s*(?:lumber|studs?|boards?|framing|plywood|sheet|stock|pine|spf)\b", after):
                    remaining[start:cursor] = " " * (cursor - start)
                    continue
                if max(s.value for s in sizes) <= 8 or re.match(r"\s*(?:grid|bays?|totes?|bins?)\b", after):
                    continue
            require(domain != "plan" or len(sizes) == 2, "Use width × depth for a floor plan.")
            if part == "plate" and len(sizes) == 2 and (
                re.search(r"\b(?:pitch|spacing|holes?|centers?)\s*(?:of|at|spaced)?\s*$", before)
                or re.match(r"\s*(?:(?:hole|bolt)\s+)?(?:pitch|spacing|(?:on\s+)?centers?)\b", after)
            ):
                keys = ["pitch_x_mm", "pitch_y_mm"]
            elif part in ("spacer", "flange") or spec.get("shape_kind") == "cylinder":
                require(len(sizes) == 2, "For round parts use outside diameter × height.")
                keys = ["outside_mm" if part else "diameter_mm", "height_mm"]
            else:
                default_keys = list(_OUTER)
                if domain == "profile":
                    default_keys[2] = "thickness_mm"
                keys = [_field(s, "", "", domain, part, plate_height, length_and_width) for s in sizes]
                # Respect explicit axis order, including e.g. 30"H × 24"W × 12"D.
                free = iter(k for k in default_keys if k not in keys)
                keys = [k or next(free) for k in keys]
                require(len(set(keys)) == len(keys), "Use a different axis for each dimension.")
        if not units:
            # Imperial sheet fractions are commonly written without a quote.
            trailing = re.search(r"\b(mm|cm|inches|inch|ft)\b[. ]*$", text)
            default = trailing[1] if trailing else spec["units"]
            units = ["in" if "/" in m["num"] and domain == "wood" else default]
            result.assumed.update(keys)
            result.warnings.append(f'Assumed {units[0]} for “{text[start:cursor]}”. Confirm the units.')
        require(not re.search(r"(?:^|\s)[-−]\s*$", before), "Use positive dimensions.")
        require(not re.search(r"\b(?:increase|decrease|reduce|extend|widen|shorten|taller|wider|deeper)\b[^,]*\bby\s*$", before)
                and not re.match(r"\s*(?:wider|taller|shorter|deeper)\b", after),
                "Give the final dimension with units, for example “width 30 inches”.")
        for key, size in zip(keys, sizes):
            unit = size.unit or units[-1]
            result.set(key, size.value * _UNITS[unit])
            if result.units is None and key in (*_OUTER, "diameter_mm", "outside_mm", "across_flats_mm"):
                result.units = "in" if _UNITS[unit] in (25.4, 304.8) else "mm"
        remaining[start:cursor] = " " * (cursor - start)
    result.remaining = "".join(remaining)
    return result
