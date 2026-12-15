"""Trusted, explicitly registered callbacks. Schema loading never imports plugins."""
from __future__ import annotations

from contextvars import ContextVar
import functools
import inspect
import re
from threading import RLock
from typing import Any, Callable, Dict, Optional, Tuple

from .expr import Expr, T, _fragment

_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]*:[A-Za-z][A-Za-z0-9_]*")
_python: Dict[str, Callable[..., Any]] = {}
_native: Dict[str, Any] = {}
_lock = RLock()
_capture: ContextVar[Optional[Dict[str, Any]]] = ContextVar("oxide_capture", default=None)


def _name(name: str) -> str:
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise ValueError("expected extension name 'namespace:function'")
    return name


def call(name: str, current: Any, *args: Any) -> Expr:
    """Build a portable reference to a registered extension, without executing it.

    Examples:
        >>> from oxide_parse import T, call
        >>> call("shop:discount", T, 2)
        call('shop:discount', T, 2)
    """
    if len(args) >= 32:
        raise ValueError("at most 31 extra extension arguments")
    return T._then({"call": {"fn": _name(name), "args": [_fragment(v) for v in (current, *args)]}})


def udf(name: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Register a synchronous Python fallback. Direct scalar calls stay in Python.

    Examples:
        >>> from oxide_parse import T, udf, unregister
        >>> @udf("demo:plus")
        ... def plus(x, y):
        ...     return x + y
        >>> plus(2, 3)
        5
        >>> unregister("demo:plus")
    """
    _name(name)

    def decorate(function: Callable[..., Any]) -> Callable[..., Any]:
        if (not callable(function) or inspect.iscoroutinefunction(function)
                or inspect.isasyncgenfunction(function) or inspect.isgeneratorfunction(function)):
            raise TypeError("@udf expects a synchronous function returning a JSON-compatible value")

        @functools.wraps(function)
        def wrapped(*args: Any, **kwargs: Any) -> Any:
            if not any(isinstance(v, Expr) for v in (*args, *kwargs.values())):
                return function(*args, **kwargs)
            if not args or kwargs:
                raise TypeError("extension expressions require positional arguments")
            return call(name, args[0], *args[1:])

        setattr(wrapped, "_oxide_name", name)
        captured = _capture.get()
        if captured is not None:
            captured[name] = function
            return wrapped
        with _lock:
            if name in _python:
                raise ValueError(f"Python extension already registered: {name}")
            _python[name] = function
        return wrapped
    return decorate


def register_plugin(capsule: Any) -> Tuple[str, ...]:
    """Register a trusted oxide_parse.plugin.v1 PyCapsule. Native code takes precedence.

    Examples:
        >>> from oxide_parse import register_plugin
        >>> callable(register_plugin)
        True
    """
    from . import _core

    names = tuple(sorted(_name(n) for n in _core.plugin_names(capsule)))
    with _lock:
        for name in names:
            if name in _native and _native[name] is not capsule:
                raise ValueError(f"native extension already registered: {name}")
        _native.update(dict.fromkeys(names, capsule))
    return names


def load_plugin(name: str) -> Tuple[str, ...]:
    """Explicitly import one trusted installed oxide_parse.plugins entry point.

    Examples:
        >>> from oxide_parse import load_plugin
        >>> callable(load_plugin)
        True
    """
    from importlib import metadata

    found = metadata.entry_points()
    group = "oxide_parse.plugins"
    entries = found.select(group=group) if hasattr(found, "select") else getattr(found, "get")(group, ())
    choices = [entry for entry in entries if entry.name == name]
    if len(choices) != 1:
        raise ValueError(f"expected one installed {group} entry point named {name!r}")
    from .integrations import _exports

    exports = _exports(name, choices[0].load)
    with _lock:
        for key, handler in exports.items():
            registry = _python if callable(handler) else _native
            if key in registry and registry[key] is not handler:
                raise ValueError(f"extension already registered: {key}")
        for key, handler in exports.items():
            if callable(handler):
                _python[key] = handler
            else:
                _native[key] = handler
    return tuple(sorted(exports))


def unregister(name: str, *, native_only: bool = False) -> None:
    """Remove an extension for future plans. Compiled plans retain their callbacks.

    Examples:
        >>> from oxide_parse import unregister
        >>> unregister("demo:unused")
    """
    with _lock:
        _native.pop(_name(name), None)
        if not native_only:
            _python.pop(name, None)


def _references(ir: dict) -> set[str]:
    """Walk expression nodes. User literals and numeric definitions are opaque."""
    names = set()
    pending = [ir]
    while pending:
        node = pending.pop()
        if isinstance(node, list):
            pending.extend(node)
        elif isinstance(node, dict):
            if len(node) == 1 and "lit" in node:
                continue
            if set(node) == {"object"} and isinstance(node["object"], dict):
                # Field names such as "lit" and "call" are not IR operators here.
                pending.extend(node["object"].values())
                continue
            if set(node) == {"defs", "schema"}:
                pending.append(node["schema"])
                continue
            spec = node.get("call")
            if isinstance(spec, dict):
                name = spec.get("fn")
                if isinstance(name, str) and ":" in name:
                    names.add(_name(name))
            pending.extend(node.values())
    return names


def _snapshot(ir: dict) -> Optional[Dict[str, Any]]:
    with _lock:
        if not (_native or _python):
            return None
        available = {**_python, **_native}
    return {key: available[key] for key in _references(ir) if key in available} or None
