import argparse
import importlib.util
import os
import tempfile
from pathlib import Path

import componentize_py
import yaml


def read_metadata(path: Path, default_name: str) -> dict:
    """Validate metadata at build time so get-metadata performs no I/O."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("metadata.yml must contain a mapping")
    allowed = {"name", "version", "author", "authors", "description", "dependencies", "permissions"}
    unknown = set(data) - allowed
    if unknown:
        raise ValueError(f"unknown metadata fields: {', '.join(sorted(map(str, unknown)))}")
    if "author" in data and "authors" in data:
        raise ValueError("use either author or authors")
    authors = data.get("authors", [data["author"]] if "author" in data else [])
    result = {
        "name": data.get("name", default_name),
        "version": data.get("version", "0.1.0"),
        "authors": authors,
        "description": data.get("description", ""),
        "dependencies": data.get("dependencies", []),
        "permissions": data.get("permissions", []),
    }
    for key in ("name", "version", "description"):
        if not isinstance(result[key], str) or (key != "description" and not result[key].strip()):
            raise ValueError(f"metadata {key} must be a string")
    for key in ("authors", "dependencies", "permissions"):
        if not isinstance(result[key], list) or not all(
            isinstance(item, str) for item in result[key]
        ):
            raise ValueError(f"metadata {key} must be a list of strings")
    return result


def _build_entrypoint_wrapper(app_module: str, wrapper_dir: str, metadata=None) -> str:
    if not all(part.isidentifier() for part in app_module.split(".")):
        raise ValueError("app_module must be a Python module name")
    wrapper_name = "_pumpkin_componentize_entry"
    wrapper_path = os.path.join(wrapper_dir, f"{wrapper_name}.py")

    with open(wrapper_path, "w", encoding="utf-8") as wrapper_file:
        wrapper_file.write(
            "from pumpkin_api.impl import MetadataImpl, WitWorldImpl\n\n"
            "WitWorld = WitWorldImpl\n"
            "Metadata = MetadataImpl\n\n"
            f"import {app_module} as _app\n"
        )
        if metadata is not None:
            wrapper_file.write(
                "from pumpkin_api.simple import register_script\n"
                f"register_script(_app, {metadata!r})\n"
            )
        else:
            wrapper_file.write(
                "from pumpkin_api import impl as _impl\n"
                "if _impl._PLUGIN_INSTANCE is None:\n"
                "    raise RuntimeError('no metadata.yml was found and the module did not call register_plugin')\n"
            )
    return wrapper_name


def main():
    parser = argparse.ArgumentParser(description="Build a Pumpkin Python plugin")
    parser.add_argument(
        "app_module", help="The Python module containing the plugin (e.g. 'main')"
    )
    parser.add_argument(
        "-o", "--output", default="plugin.wasm", help="Output wasm file name"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--metadata", type=Path, help="Path to script metadata (defaults to metadata.yml next to the module)"
    )
    mode.add_argument(
        "--legacy", action="store_true", help="Ignore metadata.yml and use register_plugin"
    )
    args = parser.parse_args()

    if not all(part.isidentifier() for part in args.app_module.split(".")):
        parser.error("app_module must be a Python module name")
    default_name = args.app_module.split(".")[-1]
    module_path = Path(*args.app_module.split("."))
    folder = module_path if module_path.is_dir() else module_path.parent
    metadata_path = args.metadata or (folder / "metadata.yml")
    metadata = None
    if not args.legacy and (args.metadata is not None or metadata_path.is_file()):
        try:
            metadata = read_metadata(metadata_path, default_name)
        except (OSError, ValueError, yaml.YAMLError) as exc:
            parser.error(str(exc))

    pkg_dir = os.path.dirname(importlib.util.find_spec("pumpkin_api").origin)
    # In source checkout, they are in wit_files/repo/...
    # In installed package, they are directly in wit_files/
    wit_dir = os.path.join(pkg_dir, "..", "..", "wit", "v0.2")
    if not os.path.exists(wit_dir):
        wit_dir = os.path.join(pkg_dir, "wit")

    # Pass the parent directory of pumpkin_api to componentize-py so it can resolve `pumpkin_api` module
    # in case it's not installed in a standard site-packages (e.g. editable install or no venv)
    pkg_parent_dir = os.path.dirname(pkg_dir)

    with tempfile.TemporaryDirectory(prefix="pumpkin-api-build-") as wrapper_dir:
        wrapper_module = _build_entrypoint_wrapper(args.app_module, wrapper_dir, metadata)

        componentize_py.componentize(
            wit_path=[wit_dir],
            worlds=[],
            features=[],
            all_features=False,
            bindings_module="wit",
            python_path=[".", pkg_parent_dir, wrapper_dir],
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
