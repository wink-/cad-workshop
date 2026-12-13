"""CAD exchange helpers shared by the workshop and the reference shed."""

from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile


def write_3mf(mesher, path):
    """Package lib3mf output for readers such as FreeCAD 1.0 that reject ZIP64."""
    with TemporaryDirectory(dir=path.parent) as tmp:
        raw = Path(tmp) / "export.3mf"
        mesher.write(raw)
        with (
            ZipFile(raw) as source,
            ZipFile(path, "w", ZIP_DEFLATED, allowZip64=False) as target,
        ):
            for entry in source.infolist():
                target.writestr(entry.filename, source.read(entry))
