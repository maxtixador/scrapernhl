"""Guard against new imports from deprecated NHL compatibility modules."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = ROOT / "scrapernhl"
ALLOWLIST = ROOT / "deprecated_paths.txt"
FORBIDDEN_MODULES = {
    "scrapernhl.nhl.compat",
    "scrapernhl.nhl.scraper_legacy",
}


def _load_allowlist() -> set[Path]:
    allowed: set[Path] = set()
    for raw_line in ALLOWLIST.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        allowed.add((ROOT / line).resolve())
    return allowed


def _module_name(path: Path) -> str:
    relative = path.relative_to(ROOT).with_suffix("")
    return ".".join(relative.parts)


def _resolve_from_module(current_module: str, level: int, module: str | None) -> str:
    if level == 0:
        return module or ""
    parts = current_module.split(".")
    package_parts = parts[:-1]
    if level > len(package_parts) + 1:
        return module or ""
    base = package_parts[: len(package_parts) - level + 1]
    if module:
        base.extend(module.split("."))
    return ".".join(base)


def _matches_forbidden(module: str) -> bool:
    return any(module == forbidden or module.startswith(f"{forbidden}.") for forbidden in FORBIDDEN_MODULES)


def _deprecated_imports(path: Path) -> list[tuple[int, str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    current_module = _module_name(path)
    matches: list[tuple[int, str]] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if _matches_forbidden(alias.name):
                    matches.append((node.lineno, alias.name))
        elif isinstance(node, ast.ImportFrom):
            module = _resolve_from_module(current_module, node.level, node.module)
            if _matches_forbidden(module):
                matches.append((node.lineno, module))

    return matches


def main() -> int:
    allowed = _load_allowlist()
    violations: list[str] = []

    for path in sorted(SOURCE_ROOT.rglob("*.py")):
        matches = _deprecated_imports(path)
        if matches and path.resolve() not in allowed:
            for line_no, module in matches:
                rel = path.relative_to(ROOT)
                violations.append(f"{rel}:{line_no}: imports deprecated {module}")

    if violations:
        print("Deprecated NHL compatibility imports found outside deprecated_paths.txt:")
        for violation in violations:
            print(f"  {violation}")
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
