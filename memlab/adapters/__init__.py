"""Registry of systems by name. An adapter module calls register(SystemSubclass)."""
import importlib
import pkgutil

_REGISTRY = {}


def register(cls):
    _REGISTRY[cls.name] = cls
    return cls


def load():
    for module in pkgutil.iter_modules(__path__):
        importlib.import_module(f"{__name__}.{module.name}")


def get(name):
    load()
    if name not in _REGISTRY:
        raise KeyError(f"unknown system {name!r}; known: {', '.join(sorted(_REGISTRY)) or 'none yet'}")
    return _REGISTRY[name]
