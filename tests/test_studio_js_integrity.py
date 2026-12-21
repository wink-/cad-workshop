"""Static integrity checks for Web Studio JS/CSS/HTML assets and ES modules."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from unittest import TestCase

from setup import privacy
from workshop.app import STATIC

APP_ROOT = Path(__file__).resolve().parents[1] / "workshop" / "app"
_COMMENT_OR_STR = re.compile(
    r"//[^\n]*|/\*[\s\S]*?\*/|'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"|`(?:\\.|[^`\\])*`"
)
_IMPORT_FROM = re.compile(
    r"""(?:^|[\s;])import\s+(?:([\w$]+)\s*,?\s*)?(?:\{([^}]*)\}\s*)?(?:\*\s+as\s+([\w$]+)\s*)?from\s*['"](\.[^'"]+)['"]""",
    re.MULTILINE,
)
_EXPORT_FROM = re.compile(
    r"""(?:^|[\s;}])export\s*(?:(\*)|\{([^}]*)\})\s*from\s*['"](\.[^'"]+)['"]""",
    re.MULTILINE,
)
_EXPORT_DECL = re.compile(
    r"""(?:^|[\s;}])export\s+(?:default\s+)?(?:async\s+)?(?:function\*?|const|let|var|class)\s+([\w$]+)""",
    re.MULTILINE,
)
_EXPORT_LIST = re.compile(r"""(?:^|[\s;}])export\s*\{([^}]*)\}(?!\s*from)""", re.MULTILINE)
_SHARED_IMPORT_MODULES = (
    "js/ui.js",
    "js/engines.js",
    "js/turns.js",
    "js/api.js",
)
_AMBIGUOUS_NAMES = frozenset(
    {
        "api",
        "btn",
        "click",
        "details",
        "facts",
        "fmt",
        "geo",
        "icon",
        "label",
        "note",
        "size",
        "tag",
        "tiny",
        "title",
        "warnings",
    }
)


def _strip_comments(src: str) -> str:
    def _repl(match: re.Match[str]) -> str:
        tok = match.group(0)
        if tok.startswith("//") or tok.startswith("/*"):
            return " " * tok.count("\n")
        return tok

    return _COMMENT_OR_STR.sub(_repl, src)


def _strip_comments_and_strings(src: str) -> str:
    def _repl(match: re.Match[str]) -> str:
        tok = match.group(0)
        if tok.startswith("`"):
            # Preserve ${...} interpolation expressions by scanning them crudely
            inner = " ".join(re.findall(r"\$\{([^}]*)\}", tok))
            return f" {inner} "
        return " "

    return _COMMENT_OR_STR.sub(_repl, src)


def _parse_specifiers(raw: str) -> list[tuple[str, str]]:
    out = []
    for part in raw.split(","):
        item = part.strip()
        if not item:
            continue
        if re.search(r"\bas\b", item):
            src_name, local_name = re.split(r"\s+as\s+", item, maxsplit=1)
            out.append((src_name.strip(), local_name.strip()))
        else:
            out.append((item, item))
    return out


def _collect_exports(path: Path, seen: set[Path] | None = None) -> set[str]:
    if seen is None:
        seen = set()
    path = path.resolve()
    if path in seen or not path.is_file():
        return set()
    seen.add(path)
    text = _strip_comments(path.read_text(encoding="utf-8"))
    names = set(_EXPORT_DECL.findall(text))
    for block in _EXPORT_LIST.findall(text):
        for _, exported in _parse_specifiers(block):
            names.add(exported)
    for star, block, spec in _EXPORT_FROM.findall(text):
        target = (path.parent / spec).resolve()
        if star:
            names.update(_collect_exports(target, seen))
        else:
            for _, exported in _parse_specifiers(block):
                names.add(exported)
    return names


def _collect_local_bindings(code_only: str) -> set[str]:
    bindings = set(
        re.findall(
            r"(?:function\*?|const|let|var|class)\s+([\w$]+)",
            code_only,
        )
    )
    # Capture destructured names and parameter names
    for m in re.finditer(r"(?:const|let|var)\s*[\[{]([^\]};=]+)[\]}]\s*=", code_only):
        for tok in re.findall(r"([\w$]+)", m.group(1)):
            bindings.add(tok)
    for m in re.finditer(r"function\*?\s*[\w$]*\s*\(([^)]*)\)", code_only):
        for tok in re.findall(r"([\w$]+)", m.group(1)):
            bindings.add(tok)
    for m in re.finditer(r"\(([^()]*)\)\s*=>", code_only):
        for tok in re.findall(r"([\w$]+)", m.group(1)):
            bindings.add(tok)
    for m in re.finditer(r"\b([\w$]+)\s*=>", code_only):
        bindings.add(m.group(1))
    return bindings


class StudioJsIntegrityTests(TestCase):
    def test_static_and_privacy_coverage(self):
        static_files = {rel for rel, _mime in STATIC.values()}
        missing_static = []
        blocked = []
        for path in sorted(APP_ROOT.rglob("*")):
            if path.is_file() and path.suffix in {".js", ".css", ".html"}:
                rel = path.relative_to(APP_ROOT).as_posix()
                if rel not in static_files:
                    missing_static.append(rel)
                repo_rel = f"workshop/app/{rel}"
                if not privacy.path_ok(repo_rel):
                    blocked.append(repo_rel)
        self.assertEqual(missing_static, [], f"Missing from STATIC: {missing_static}")
        self.assertEqual(blocked, [], f"Blocked by privacy.path_ok: {blocked}")

        missing_targets = [
            f"{url} -> {rel}"
            for url, (rel, _mime) in sorted(STATIC.items())
            if not (APP_ROOT / rel).is_file()
        ]
        self.assertEqual(missing_targets, [], f"Missing STATIC targets: {missing_targets}")

        html = (APP_ROOT / "index.html").read_text(encoding="utf-8")
        refs = re.findall(r"""(?:href|src)=['"](/[^'"#?]+\.(?:css|js))['"]""", html)
        missing_refs = [ref for ref in refs if ref not in STATIC]
        self.assertEqual(missing_refs, [], f"index.html refs missing from STATIC: {missing_refs}")

    def test_es_module_imports_and_exports_resolve(self):
        errors = []
        js_files = sorted(APP_ROOT.rglob("*.js"))
        export_cache = {p.resolve(): _collect_exports(p) for p in js_files}

        for path in js_files:
            text = _strip_comments(path.read_text(encoding="utf-8"))
            for _default, named, _ns, spec in _IMPORT_FROM.findall(text):
                target = (path.parent / spec).resolve()
                if not target.is_file():
                    errors.append(f"{path.relative_to(APP_ROOT)}: missing import {spec}")
                    continue
                target_exports = export_cache.get(target, set())
                for orig_name, _local in _parse_specifiers(named):
                    if orig_name not in target_exports:
                        errors.append(
                            f"{path.relative_to(APP_ROOT)}: '{orig_name}' not exported by {spec}"
                        )
            for _star, named, spec in _EXPORT_FROM.findall(text):
                target = (path.parent / spec).resolve()
                if not target.is_file():
                    errors.append(f"{path.relative_to(APP_ROOT)}: missing re-export {spec}")
                    continue
                target_exports = export_cache.get(target, set())
                for orig_name, _local in _parse_specifiers(named):
                    if orig_name not in target_exports:
                        errors.append(
                            f"{path.relative_to(APP_ROOT)}: re-export '{orig_name}' not in {spec}"
                        )
        self.assertEqual(errors, [], "\n".join(errors))

    def test_no_missing_shared_helper_imports(self):
        shared_helpers: dict[str, Path] = {}
        for rel in _SHARED_IMPORT_MODULES:
            mod = (APP_ROOT / rel).resolve()
            for name in _collect_exports(mod):
                if name in _AMBIGUOUS_NAMES:
                    continue
                shared_helpers[name] = mod

        missing = []
        vendor_root = (APP_ROOT / "vendor").resolve()
        for path in sorted(APP_ROOT.rglob("*.js")):
            resolved = path.resolve()
            if vendor_root in resolved.parents:
                continue
            raw = path.read_text(encoding="utf-8")
            text = _strip_comments(raw)
            code_only = _strip_comments_and_strings(raw)

            imported: set[str] = set()
            for default_id, named, ns_id, _spec in _IMPORT_FROM.findall(text):
                if default_id:
                    imported.add(default_id)
                if ns_id:
                    imported.add(ns_id)
                for _orig, local_name in _parse_specifiers(named):
                    imported.add(local_name)
            locals_ = _collect_local_bindings(code_only)

            for name, owner in sorted(shared_helpers.items()):
                if resolved == owner:
                    continue
                if re.search(rf"(?<![.\w$]){re.escape(name)}\s*\(", code_only):
                    if name not in imported and name not in locals_:
                        missing.append(
                            f"{path.relative_to(APP_ROOT)}: calls {name}() without importing from {owner.relative_to(APP_ROOT)}"
                        )
        self.assertEqual(missing, [], "\n".join(missing))

    def test_node_syntax_check(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        errors = []
        for path in sorted(APP_ROOT.rglob("*.js")):
            proc = subprocess.run(
                [node, "--check", str(path)],
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode != 0:
                errors.append(f"{path.relative_to(APP_ROOT)}: {proc.stderr.strip()}")
        self.assertEqual(errors, [], "\n".join(errors))
