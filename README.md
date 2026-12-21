# Pumpkin Plugin API for Python

Write [Pumpkin](https://github.com/Pumpkin-MC/Pumpkin) server plugins in Python
and compile them to WebAssembly.

```bash
pip install pumpkin-api-py
```

Use plain functions with a `plugin.toml` file, or write a class-based plugin.
See the [Python quick start](https://docs.pumpkinmc.org/plugin-dev/python/quick-start)
to create and build your first plugin.

Use unique package names for your plugin. If a plugin package shares a name with
an already imported Python module, use relative imports to access the plugin's
own modules. Absolute imports of that package name refer to the imported module.

Contributors: initialize the WIT submodule (`git submodule update --init`) and follow the [CI steps](.github/workflows/main.yml) for running the mocked SDK tests and building the examples.
