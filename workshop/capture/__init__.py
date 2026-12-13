"""Calibrated, offline capture into new workshop projects, never into a user's master."""

import json
import shutil
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import core, machine
from ..parts.catalog import number, require
from ..review import records
from . import dimensions, evidence

RASTER = ("photo", "sketch", "plan")


def register(sub):
    capture = sub.add_parser(
        "capture", help="reconstruct a new editable project from a local reference"
    )
    modes = capture.add_subparsers(dest="mode", required=True)
    for mode in (*RASTER, "stl", "cloud"):
        p = modes.add_parser(mode)
        p.add_argument("name")
        p.add_argument("input", type=Path)
        p.add_argument("--json", action="store_true")
        if mode in RASTER:
            p.add_argument("--page", type=int, default=1)
            group = p.add_mutually_exclusive_group()
            group.add_argument(
                "--width-mm",
                type=float,
                help="measured outside span of the traced object",
            )
            group.add_argument("--mm-per-px", type=float)
            p.add_argument("--threshold", type=int)
            p.add_argument(
                "--invert", action="store_true", help="light object on dark background"
            )
            if mode == "plan":
                p.add_argument("--wall-mm", type=float)
            else:
                p.add_argument("--simplify-px", type=float, default=1.5)
        else:
            p.add_argument("--units", choices=("mm", "m", "in"), required=True)
            p.add_argument("--axis", choices=("x", "y", "z"), default="z")
            p.add_argument("--slice-mm", type=float)
            p.add_argument("--tolerance-mm", type=float, default=0.25)
        if mode != "plan":
            p.add_argument("--thickness-mm", type=float)
            p.add_argument(
                "--scale",
                type=float,
                default=1,
                help="uniform model factor, e.g. 0.02 for 1:50",
            )
            p.add_argument("--profile")
        p.add_argument(
            "--measurements",
            type=Path,
            help="TOML measurements or four-corner image calibration",
        )
    p = sub.add_parser(
        "capture-check", help="verify the captured reference, initial design and build"
    )
    p.add_argument("name")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser(
        "dimensions", help="extract drawing callouts from PDF, DXF or images"
    )
    p.add_argument("input", type=Path)
    p.add_argument("--page", type=int, default=1)
    p.add_argument(
        "--units",
        choices=("mm", "in", "m", "cm"),
        help="assumed units for unmarked callouts",
    )
    p.add_argument("--ocr", choices=("auto", "always", "never"), default="auto")
    p.add_argument("--json", action="store_true")


def fingerprint(path):
    import hashlib

    with records.regular(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def check(folder):
    area = records.regular(
        records.regular(folder / "references", True) / "capture", True
    )
    manifest = json.loads(records.regular(area / "evidence.json").read_bytes())
    require(
        isinstance(manifest, dict)
        and manifest.get("project") == folder.name
        and manifest.get("schema") == 1,
        "Wrong capture record",
    )
    hashes = manifest.get("files")
    require(
        isinstance(hashes, dict) and {"index.html", "baseline.toml"} <= hashes.keys(),
        "Missing capture files",
    )
    originals = [k for k in hashes if k.startswith("input.")]
    require(
        len(originals) == 1
        and hashes[originals[0]] == manifest.get("source_sha256")
        and hashes["baseline.toml"] == manifest.get("design_sha256"),
        "Invalid input or baseline",
    )
    for k, digest in hashes.items():
        require(
            k.isascii()
            and len(k.split(".")) == 2
            and all(v.isalnum() for v in k.split("."))
            and k.split(".")[0]
            in (
                "index",
                "baseline",
                "input",
                "measurements",
                "page",
                "rectified",
                "view",
                "overlay",
            ),
            "Invalid capture filename",
        )
        require(fingerprint(area / k) == digest, f"Changed capture evidence {k}")
    revision = records.read(folder, manifest["revision"])
    require(
        revision.digest == manifest["record_sha256"]
        and revision.identity()["source_sha256"] == manifest["design_sha256"],
        "Original revision changed",
    )
    return dict(
        project=folder.name,
        revision=revision.directory.name,
        evidence_ok=True,
        matches_original=fingerprint(folder / "design.toml")
        == manifest["design_sha256"],
        review=str(area / "index.html"),
    )


def generate(
    folder,
    mode,
    raw,
    refs,
    *,
    measurements=None,
    scale=1,
    profile=None,
    thickness_mm=None,
    **options,
):
    from .. import profile as profiles

    name = folder.name
    settings = {}
    if measurements is not None:
        shutil.copyfile(records.regular(measurements), refs / "measurements.toml")
        settings = core.read_toml(refs / "measurements.toml")
        require(
            settings.keys() <= {"measured", "rectify"},
            "Use [measured] or [rectify] tables",
        )
    measured = settings.get("measured", {})
    require(isinstance(measured, dict), "Expected a measured table")
    scale = number(scale, "scale", 1e-6, 1e4)
    mode_args = dict(options)
    page = options.pop("page", 1)
    if raw.suffix == ".pdf":
        require(mode in RASTER, "Choose photo, sketch or plan for a PDF")
        dimensions.pdf_page(raw, page, refs / "page.png")
        raw = refs / "page.png"
    else:
        require(page == 1, "Only PDF inputs have pages")
    if "rectify" in settings:
        require(
            mode in RASTER
            and not any(options.get(k) is not None for k in ("width_mm", "mm_per_px")),
            "A reference frame replaces --width-mm or --mm-per-px",
        )
        options["mm_per_px"] = evidence.rectify(
            raw, refs / "rectified.png", settings["rectify"]
        )
        raw = refs / "rectified.png"
    if mode in RASTER and "width_mm" in measured and options.get("mm_per_px") is None:
        require(options.get("width_mm") is None, "Measure width only once")
        options["width_mm"] = measured["width_mm"]
    if mode == "plan":
        from . import floorplan

        require(
            measured.keys() <= {"width_mm"} and scale == 1,
            "Supply only the measured outside width or a frame for a plan",
        )
        require(
            not measured or options.get("mm_per_px") is None,
            "Use a single calibration for plans",
        )
        source, meta = floorplan.trace(raw, name=name, **options)
        proof = []
        for key, v in zip(("width_mm", "depth_mm"), meta["size_mm"]):
            basis = (
                "measured"
                if key == "width_mm" and options.get(key) is not None
                else "inferred"
            )
            proof.append(
                dict(field=key, basis=basis, observed_mm=v, adopted_mm=v, model_mm=v)
            )
        if options.get("wall_mm") is not None:
            t = options["wall_mm"]
            proof.append(
                dict(
                    field="wall_mm",
                    basis="measured",
                    observed_mm=None,
                    adopted_mm=t,
                    model_mm=t,
                )
            )
    else:
        if mode in RASTER:
            from . import image

            meta = image.trace(raw, sketch=mode == "sketch", **options)
            if options.get("width_mm") is not None:
                measured = {**measured, "width_mm": options["width_mm"]}
        else:
            from . import spatial

            meta = spatial.trace(raw, mode=mode, **options)
        outline, holes, thick, proof = evidence.resolve(
            meta, measured, thickness_mm, scale
        )
        source = profiles.source(
            name, outline, holes, thick, profile or machine.load()["printer"]
        )
    meta.setdefault("notes", []).append(
        "Unmeasured vertices and holes are inferred. Check dimensions, the datum and hidden features before fabrication."
    )
    design = tomllib.loads(source)
    report = dict(
        schema=1,
        project=name,
        mode=mode,
        kind=design["kind"],
        scale=scale,
        options=mode_args,
        trace=meta,
        evidence=proof,
    )
    graphic = ""
    if mode in RASTER:
        from PIL import Image

        with Image.open(raw) as im:
            im.thumbnail((2000, 2000))
            im.convert("RGBA").save(refs / "view.png")
        evidence.overlay(refs / "overlay.svg", meta, design, scale)
        graphic = (
            '<input type="checkbox" id="scan" checked><label for="scan">Show reference</label>'
            + (refs / "overlay.svg").read_text(encoding="utf8")
        )
    data = source.encode("utf8")
    (folder / "design.toml").write_bytes(data)
    (refs / "baseline.toml").write_bytes(data)
    shutil.copyfile(
        core.ROOT / "templates" / (design["kind"] + ".md"), folder / "brief.md"
    )
    with (folder / "brief.md").open("a", encoding="utf8") as f:
        f.write(
            f"\n## Original {mode} capture\n\nSee references/capture/index.html for measurement sources. Review the snapshot against the physical object before using the design.\n"
        )
    workflow = core.workflow(design["kind"])
    path, _ = workflow.build(folder)
    workflow.validate(folder)
    record = records.read(folder)
    report.update(
        revision=path.name, record_sha256=record.digest, design_sha256=records.sha(data)
    )
    (refs / "index.html").write_text(
        evidence.page({**report, "_overlay": graphic}, path.name), encoding="utf8"
    )
    return report


def capture(name, input, mode, *, base=None, **options):
    core.valid_name(name)
    require(mode in (*RASTER, "stl", "cloud"), "Invalid capture mode")
    base = base or core.data_root() / "projects"
    base.mkdir(exist_ok=True)
    records.regular(base, True)
    dest = base / name
    require(not dest.exists() and not dest.is_symlink(), "Choose a new project name")
    path = records.regular(Path(input))
    suffix = path.suffix.lower()
    require(
        suffix[1:].isascii() and suffix[1:].isalnum() and len(suffix) <= 10,
        "Supply an input with a normal file extension",
    )
    require(path.stat().st_size <= 512 * 1024 * 1024, "Input exceeds 512 MiB")
    with TemporaryDirectory(dir=base, prefix=".capture-") as tmp:
        folder = Path(tmp) / name
        refs = folder / "references" / "capture"
        refs.mkdir(parents=True)
        (folder / "src").mkdir()
        raw = refs / ("input" + suffix)
        shutil.copyfile(path, raw)
        report = generate(folder, mode, raw, refs, **options)
        report["source_sha256"] = fingerprint(raw)
        report["files"] = {p.name: fingerprint(p) for p in sorted(refs.iterdir())}
        (refs / "evidence.json").write_text(
            json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf8"
        )
        check(folder)
        require(not dest.exists() and not dest.is_symlink(), "Project already exists")
        folder.rename(dest)
    return dest, report


def run(args):
    options = vars(args).copy()
    options.pop("command")
    options.pop("json")
    if args.command == "dimensions":
        path = options.pop("input")
        dest, report = dimensions.write(path, **options)
        result = dict(directory=str(dest), review=str(dest / "index.html"), **report)
    elif args.command == "capture-check":
        result = check(records.project(args.name))
    else:
        dest, report = capture(**options)
        result = dict(
            directory=str(dest),
            review=str(dest / "references" / "capture" / "index.html"),
            **report,
        )
    if args.json:
        print(json.dumps(result, indent=2, allow_nan=False))
    else:
        if args.command == "capture-check":
            print(
                "Original evidence checked."
                if result["matches_original"]
                else "Editable design differs from the original capture."
            )
        elif args.command == "capture":
            print(
                "Built",
                result["revision"],
                "· Check measured and inferred dimensions before use.",
            )
        else:
            print(
                len(report["candidates"]),
                "drawing candidates. Confirm callouts and units.",
            )
        print(result["review"])
    return int(not result.get("matches_original", True))


def example():
    from . import image, floorplan, spatial
    from reportlab.pdfgen.canvas import Canvas

    out = core.ROOT / "out"
    out.mkdir(exist_ok=True)
    dest = out / datetime.now(UTC).strftime("capture-%Y%m%d-%H%M%S-%fZ")
    with TemporaryDirectory(dir=out) as tmp:
        root = Path(tmp) / "samples"
        root.mkdir()
        cards = []
        for mode, suffix in [
            ("photo", "png"),
            ("sketch", "png"),
            ("plan", "png"),
            ("stl", "stl"),
            ("cloud", "xyz"),
        ]:
            p = Path(tmp) / (mode + "." + suffix)
            opts = {}
            if mode == "plan":
                floorplan.sample(p)
                opts.update(width_mm=7200)
            elif mode in RASTER:
                image.sample(p, sketch=mode == "sketch")
                opts.update(width_mm=80, thickness_mm=5)
                if mode == "photo":
                    settings = Path(tmp) / "measurements.toml"
                    settings.write_text(
                        "[measured]\ndepth_mm = 50.0\nhole_1_diameter_mm = 6.5\nhole_2_diameter_mm = 6.5\n",
                        encoding="utf8",
                    )
                    opts.update(measurements=settings)
            else:
                spatial.example(p, mode)
                opts.update(units="mm" if mode == "stl" else "m")
            if mode != "plan":
                opts["profile"] = "generic-pla"
            _, r = capture(mode, p, mode, base=root, **opts)
            cards.append(
                f'<a href="{mode}/references/capture/index.html">{mode.title()}<img src="{mode}/out/{r["revision"]}/review.svg" alt="{mode} example"></a>'
            )
        pdf = root / "drawing.pdf"
        canvas = Canvas(str(pdf))
        canvas.setFont("Helvetica", 18)
        canvas.drawString(70, 740, "REFERENCE   /   PLATE   /   DIMENSIONS IN MM")
        canvas.rect(70, 470, 320, 200)
        canvas.circle(118, 518, 12.8)
        canvas.circle(342, 518, 12.8)
        canvas.drawString(190, 680, "80 mm")
        canvas.drawString(400, 560, "50 mm")
        canvas.drawString(70, 425, "2 x DIA 6.4 mm")
        canvas.save()
        extracted, _ = dimensions.write(pdf, out=root)
        cards.append(
            f'<a href="{extracted.name}/index.html">Drawing callouts<p>Review PDF dimensions</p></a>'
        )
        (root / "index.html").write_text(
            f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Capture lab</title><style>{(Path(__file__).parents[1] / "desk.css").read_text(encoding="utf8")}article{{padding:16px;font-size:20px}}</style><header><div class="wrap">CAD WORKSHOP / CAPTURE LAB</div></header><main class="wrap"><h1>From reference to model</h1><p>Open a synthetic example to compare the original, measurements and reconstructed design. <a href="drawing.pdf">Source PDF</a></p><div class="grid">{"".join("<article>" + c + "</article>" for c in cards)}</div></main></html>""",
            encoding="utf8",
        )
        root.rename(dest)
    return dest / "index.html"
