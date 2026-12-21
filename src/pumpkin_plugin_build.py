import argparse
import importlib.util
import keyword
import os
import tempfile
import tomllib
from pathlib import Path

import componentize_py


def read_metadata(path: Path) -> tuple[Path, dict]:
    with path.open("rb") as stream:
        data = tomllib.load(stream)
    allowed = {
        "name", "version", "author", "authors", "description",
        "dependencies", "permissions", "entrypoint",
    }
    unknown = data.keys() - allowed
    if unknown:
        raise ValueError(f"unknown metadata fields: {', '.join(sorted(unknown))}")
    if "author" in data and "authors" in data:
        raise ValueError("use either author or authors")

    entrypoint = data.get("entrypoint", "main.py")
    if not isinstance(entrypoint, str) or not entrypoint:
        raise ValueError("entrypoint must be a relative Python file path")
    relative = Path(entrypoint)
    if relative.anchor:
        raise ValueError("entrypoint must be relative to the metadata file")
    folder = path.resolve().parent
    source = (folder / relative).resolve()
    if not source.is_relative_to(folder):
        raise ValueError("entrypoint must be inside the plugin directory")
    _validate_file_entrypoint(source)

    authors = data.get("authors", [data["author"]] if "author" in data else [])
    result = {
        "name": data.get("name", source.stem),
        "version": data.get("version", "0.1.0"),
        "authors": authors,
        "description": data.get("description", ""),
        "dependencies": data.get("dependencies", []),
        "permissions": data.get("permissions", []),
    }
    for key in ("name", "version", "description"):
        if not isinstance(result[key], str):
            raise ValueError(f"metadata {key} must be a string")
        if key != "description" and not result[key].strip():
            raise ValueError(f"metadata {key} must not be empty")
    for key in ("authors", "dependencies", "permissions"):
        if not isinstance(result[key], list) or not all(
            isinstance(item, str) for item in result[key]
        ):
            raise ValueError(f"metadata {key} must be a list of strings")
    return source, result


def _valid_identifier(name: str) -> bool:
    return name.isidentifier() and not keyword.iskeyword(name)


def _valid_module(name: str) -> bool:
    return all(_valid_identifier(part) for part in name.split("."))


def _validate_file_entrypoint(path: Path) -> None:
    module = path.stem
    if path.suffix != ".py" or not _valid_identifier(module):
        raise ValueError("entrypoint must be a Python file with a valid module name")
    if not path.is_file():
        raise ValueError(f"Python entrypoint does not exist: {path}")


def _file_module(source: Path, project_root: Path) -> tuple[str, Path]:
    root = source.parent
    if source.is_relative_to(project_root) and all(
        _valid_identifier(part)
        for part in source.relative_to(project_root).parts[:-1]
    ):
        # A manifest or relative file path defines the package root, including
        # namespace packages with no __init__.py.
        root = project_root
    else:
        # An absolute file outside the working folder can still belong to a
        # regular package. Walk up to its import root.
        while (
            root != project_root
            and _valid_identifier(root.name)
            and (root / "__init__.py").is_file()
        ):
            root = root.parent

    parts = source.relative_to(root).with_suffix("").parts
    if parts[-1] == "__init__" and len(parts) > 1:
        parts = parts[:-1]
    return ".".join(parts), root


def _build_entrypoint_wrapper(
    app_module: str, wrapper_dir: str, metadata=None, relative_source: Path | None = None,
) -> str:
    wrapper_name = "_pumpkin_componentize_entry"
    if app_module.split(".")[0] == wrapper_name:
        wrapper_name += "_"
    wrapper_path = os.path.join(wrapper_dir, f"{wrapper_name}.py")

    with open(wrapper_path, "w", encoding="utf-8") as wrapper_file:
        wrapper_file.write(
            "from pumpkin_api.impl import MetadataImpl, WitWorldImpl\n\n"
            "WitWorld = WitWorldImpl\n"
            "Metadata = MetadataImpl\n\n"
        )
        if relative_source is None:
            wrapper_file.write(f"import {app_module}\n")
        else:
            # componentize-py exposes the supplied python_path directories in
            # order, with virtual paths rather than their host filesystem paths.
            # The module root directly follows this wrapper's folder.
            wrapper_file.write(
                "import sys\n"
                "from pathlib import Path\n"
                "from pumpkin_api.impl import _load_entrypoint\n\n"
                "source_dir = sys.path[sys.path.index(str(Path(__file__).parent)) + 1]\n"
                f"plugin = _load_entrypoint({app_module!r}, Path(source_dir) / {relative_source.as_posix()!r})\n"
            )
            if metadata is not None:
                wrapper_file.write(
                    "from pumpkin_api.simple import register_script\n\n"
                    f"register_script(plugin, {metadata!r})\n"
                )
    return wrapper_name


def main():
    parser = argparse.ArgumentParser(description="Build a Pumpkin Python plugin")
    parser.add_argument(
        "entrypoint",
        nargs="?",
        help="Plugin TOML file, Python file, or legacy module name (defaults to plugin.toml)",
    )
    parser.add_argument(
        "-o", "--output", default="plugin.wasm", help="Output wasm file name"
    )
    args = parser.parse_args()

    metadata = None
    path = Path(args.entrypoint) if args.entrypoint is not None else Path("plugin.toml")
    if args.entrypoint is None and not path.is_file():
        parser.error("plugin.toml was not found; specify a TOML file or Python entrypoint")

    source = None
    is_module = args.entrypoint is not None and _valid_module(args.entrypoint)
    try:
        if path.suffix == ".toml" and (path.is_file() or not is_module):
            source, metadata = read_metadata(path)
            project_root = path.resolve().parent
        elif path.suffix == ".py" and (path.is_file() or not is_module):
            source = path.resolve()
            _validate_file_entrypoint(source)
            project_root = Path.cwd().resolve()
        elif is_module:
            app_module = args.entrypoint
            source_paths = ["."]
        else:
            raise ValueError("specify a TOML file, Python file, or valid Python module name")

        if source is not None:
            app_module, module_root = _file_module(source, project_root)
            source_paths = [str(module_root), str(source.parent), str(project_root)]
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    pkg_dir = os.path.dirname(importlib.util.find_spec("pumpkin_api").origin)
    # In a source checkout, the WIT files come from the wit/v0.2 submodule.
    # In the installed package, they are bundled under pumpkin_api/wit.
    wit_dir = os.path.join(pkg_dir, "..", "..", "wit", "v0.2")
    if not os.path.exists(wit_dir):
        wit_dir = os.path.join(pkg_dir, "wit")

    # Pass the parent directory of pumpkin_api to componentize-py so it can resolve `pumpkin_api` module
    # in case it's not installed in a standard site-packages (e.g. editable install or no venv)
    pkg_parent_dir = os.path.dirname(pkg_dir)

    python_paths = list(dict.fromkeys([*source_paths, pkg_parent_dir]))
    with tempfile.TemporaryDirectory(prefix="pumpkin-api-build-") as wrapper_dir:
        wrapper_dir = str(Path(wrapper_dir).resolve())
        relative_source = source.relative_to(module_root) if source is not None else None
        wrapper_module = _build_entrypoint_wrapper(
            app_module, wrapper_dir, metadata, relative_source
        )

        componentize_py.componentize(
            wit_path=[wit_dir],
            worlds=[],
            features=[],
            all_features=False,
            bindings_module="wit",
            python_path=[wrapper_dir, *python_paths],
            module_worlds=[],
            app_name=wrapper_module,
            output_path=args.output,
            stub_wasi=False,
            import_interface_names=[],
            export_interface_names=[],
            full_names=False,
            intersect_world=None,
        )


if __name__ == "__main__":
    main()
