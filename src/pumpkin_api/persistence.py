"""Persistent mappings in the plugin's data folder."""

import copy
import json
from collections.abc import MutableMapping
from contextlib import contextmanager
from pathlib import Path
from secrets import token_hex


def _defaults(defaults, values):
    result = copy.deepcopy(defaults)
    for name, value in values.items():
        if isinstance(value, dict) and isinstance(result.get(name), dict):
            result[name] = _defaults(result[name], value)
        else:
            result[name] = value
    return result


def _data_path(folder, filename):
    if not isinstance(filename, str) or filename in ("", ".", "..") or any(
        char in filename for char in ("/", "\\", ":")
    ):
        raise ValueError("data filename must be a single relative filename")
    return Path(folder) / filename


def _atomic_write(path, contents):
    temporary = path.with_name(f".{path.name}.{token_hex(8)}.tmp")
    created = False
    try:
        with temporary.open("x", encoding="utf-8") as stream:
            created = True
            stream.write(contents)
        temporary.replace(path)
    finally:
        if created:
            temporary.unlink(missing_ok=True)


class _PersistentMapping(MutableMapping):
    _merge_defaults = False

    def __init__(self, folder, filename, defaults=None):
        if defaults is not None and not isinstance(defaults, dict):
            raise TypeError("defaults must be a dictionary")
        if defaults is not None and any(not isinstance(key, str) for key in defaults):
            raise TypeError("persistent mapping keys must be strings")
        self.path = _data_path(folder, filename)
        self._defaults = copy.deepcopy(defaults if defaults is not None else {})
        self._data = {}
        self.reload()

    def __getitem__(self, key):
        return self._data[key]

    def __setitem__(self, key, value):
        if not isinstance(key, str):
            raise TypeError("persistent mapping keys must be strings")
        self._data[key] = value

    def __delitem__(self, key):
        del self._data[key]

    def __iter__(self):
        return iter(self._data)

    def __len__(self):
        return len(self._data)

    def reload(self):
        try:
            contents = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            self._data = copy.deepcopy(self._defaults)
            return self

        data = json.loads(contents)
        if not isinstance(data, dict) or any(not isinstance(name, str) for name in data):
            raise ValueError(f"{self.path.name} must contain a mapping with string keys")
        self._data = _defaults(self._defaults, data) if self._merge_defaults else data
        return self

    def save(self):
        contents = json.dumps(self._data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        _atomic_write(self.path, contents)

    @contextmanager
    def edit(self):
        """Save a group of synchronous edits and restore the mapping on failure."""
        previous = copy.deepcopy(self._data)
        try:
            yield self
            self.save()
        except BaseException:
            self._data = previous
            raise


class Config(_PersistentMapping):
    _merge_defaults = True

    def __init__(self, folder, filename="config.json", defaults=None, *, create=True):
        super().__init__(folder, filename, defaults)
        if create and not self.path.exists():
            self.save()


class Storage(_PersistentMapping):
    def __init__(self, folder, filename="data.json", defaults=None):
        super().__init__(folder, filename, defaults)
