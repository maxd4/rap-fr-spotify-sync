import ast
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "spotify_automation"


def _imported_modules(path):
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    modules = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            modules.append("." * node.level + (node.module or ""))
    return modules


def test_domain_has_no_outward_dependencies():
    forbidden = ("services", "infrastructure", "sources")
    for path in (SRC / "domain").rglob("*.py"):
        imports = _imported_modules(path)
        assert not any(
            any(part in module.split(".") for part in forbidden)
            for module in imports
        ), f"forbidden domain dependency in {path}: {imports}"


def test_canonical_layers_do_not_depend_on_cli():
    for layer in ("domain", "services", "infrastructure", "sources"):
        for path in (SRC / layer).rglob("*.py"):
            imports = _imported_modules(path)
            assert not any("cli" in module.split(".") for module in imports), (
                f"inverse CLI dependency in {path}: {imports}"
            )


def test_spotify_services_use_the_canonical_subpackage():
    services = SRC / "services"
    spotify_package = services / "spotify"
    expected = {
        "__init__.py",
        "client.py",
        "catalog.py",
        "history.py",
        "library.py",
        "playlist.py",
    }

    assert {path.name for path in spotify_package.iterdir() if path.is_file()} == expected
    assert not any(
        (services / f"spotify_{name}.py").exists()
        for name in ("catalog", "history", "library", "playlist")
    )


def test_root_entrypoints_are_thin_import_wrappers():
    entrypoints = (
        "main.py",
        "get_refresh_token.py",
        "history_liked_songs.py",
        "history_playlist_snapshot.py",
        "history_scheduler.py",
        "history_catchup.py",
        "manage_rejected_tracks.py",
    )
    for name in entrypoints:
        path = ROOT / name
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        definitions = [
            node
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        ]
        assert not definitions, f"root wrapper {name} contains local definitions"
