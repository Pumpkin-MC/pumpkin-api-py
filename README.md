# Pumpkin Plugin API for Python

Write [Pumpkin](https://github.com/Pumpkin-MC/Pumpkin) server plugins in Python
and compile them to WebAssembly.

```bash
pip install pumpkin-api-py
```

Use plain functions with a `plugin.toml` file, or write a class-based plugin.
See the [Python quick start](https://docs.pumpkinmc.org/plugin-dev/python/quick-start)
to create and build your first plugin.

Contributors: initialize the WIT submodule (`git submodule update --init`) and follow the [CI steps](.github/workflows/main.yml) for running the mocked SDK tests and building the examples.
