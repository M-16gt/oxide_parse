"""Versioned schema envelopes and explicit installation of trusted integrations."""
from __future__ import annotations

import hashlib
import importlib.metadata as metadata
import json
import os
import re
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any, Callable, Dict, Iterable, Mapping, Optional, Tuple

from .extensions import _name, _references, _snapshot
from .ir_spec import _GIT, _REV

_KEYS = {"oxide_ir", "integrations", "schema"}
_GROUP = "oxide_parse.plugins"
_LOCK = threading.RLock()
_CACHED_EXPORTS: Dict[Tuple[Path, str], Dict[str, Any]] = {}


class MissingIntegrationError(ValueError):
    """A required extension cannot be resolved locally."""


@dataclass(frozen=True)
class Integration:
    """Declare a GitHub plugin at a release tag or full commit, without loading it.

    Examples:
        >>> Integration("shop", git="https://github.com/example/shop.git", rev="v1.0").name
        'shop'
    """
    name: str
    git: str
    rev: str
    sha256: Optional[str] = None

    def __post_init__(self) -> None:
        if not isinstance(self.name, str):
            raise ValueError("invalid integration name")
        _name(self.name + ":entry")
        if not isinstance(self.git, str) or not _GIT.fullmatch(self.git):
            raise ValueError("integration git must be an HTTPS GitHub repository URL")
        if not isinstance(self.rev, str) or not _REV.fullmatch(self.rev):
            raise ValueError("integration rev must be a release tag or a full 40-digit commit hash")
        if self.sha256 is not None and (not isinstance(self.sha256, str) or not re.fullmatch("[a-fA-F0-9]{64}", self.sha256)):
            raise ValueError("expected a 64-digit SHA-256 archive digest")

    def _spec(self) -> dict:
        spec = {"git": self.git, "rev": self.rev}
        if self.sha256 is not None:
            spec["sha256"] = self.sha256.lower()
        return spec

    def call(self, function: str, *args: Any) -> _BoundCall:
        """Bind positional arguments for T.pipe. The pipeline supplies the first argument."""
        if len(args) >= 32:
            raise ValueError("at most 31 extra extension arguments")
        return _BoundCall(self, _name(f"{self.name}:{function}"), args)


@dataclass(frozen=True)
class _BoundCall:
    integration: Integration
    name: str
    args: Tuple[Any, ...]

    def __call__(self, current: Any) -> Any:
        from .functions import _Call
        from .expr import T

        step = _Call(self.name, (current, *self.args), {})
        step.integration = self.integration
        return T._then(step)


@dataclass(frozen=True)
class _Packaged:
    schema: Any
    integrations: Tuple[Integration, ...]


def with_integrations(schema: Any, integrations: Any) -> _Packaged:
    """Attach a manifest to a DSL schema without executing any plugin."""
    return _Packaged(schema, _parse(integrations) if isinstance(integrations, dict) else tuple(integrations))


def _parse(manifest: Any) -> Tuple[Integration, ...]:
    if not isinstance(manifest, dict) or not 1 <= len(manifest) <= 64:
        raise ValueError("integrations must be an object containing 1..64 plugins")
    result = []
    for name, spec in manifest.items():
        if (not isinstance(spec, dict) or not {"git", "rev"} <= set(spec)
                or set(spec) - {"git", "rev", "sha256"} or ("sha256" in spec and spec["sha256"] is None)):
            raise ValueError(f"invalid integration specification for {name!r}")
        result.append(Integration(name, **spec))
    return tuple(result)


def _unwrap(ir: dict) -> Tuple[dict, Tuple[Integration, ...]]:
    if not isinstance(ir, dict) or not ({"integrations", "oxide_ir"} & set(ir)):
        return ir, ()
    if set(ir) != _KEYS or ir["oxide_ir"] != "1.0" or not isinstance(ir["schema"], dict):
        raise ValueError("expected oxide_ir '1.0', integrations and schema")
    if set(ir["schema"]) & {"integrations", "oxide_ir"}:
        raise ValueError("nested integration envelopes are not supported")
    return ir["schema"], _parse(ir["integrations"])


def _pack(ir: dict, integrations: Iterable[Integration]) -> dict:
    body, existing = _unwrap(ir)
    specs: Dict[str, dict] = {}
    for item in (*existing, *integrations):
        if not isinstance(item, Integration):
            raise TypeError("integrations must contain Integration instances")
        if specs.setdefault(item.name, item._spec()) != item._spec():
            raise ValueError(f"conflicting integration versions for {item.name}")
    if len(specs) > 64:
        raise ValueError("at most 64 integrations")
    return {"oxide_ir": "1.0", "integrations": specs, "schema": body} if specs else body


def _cache(item: Integration) -> Path:
    root = Path(os.environ.get("OXIDE_PARSE_PLUGIN_CACHE") or Path.home() / ".cache" / "oxide_parse" / "plugins")
    identity = [item.name, item._spec(), sys.implementation.cache_tag, sysconfig.get_platform(), sysconfig.get_config_var("SOABI")]
    key = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    return root.expanduser().resolve() / f"{item.name}-{key}"


def _source(item: Integration) -> str:
    match = _GIT.fullmatch(item.git)
    if not match:
        raise ValueError("invalid GitHub URL")
    org, project = match.groups()
    trusted = {v.strip().lower() for v in os.environ.get("OXIDE_PARSE_TRUSTED_ORGS", "").split(",")}
    if org.lower() not in trusted:
        raise PermissionError(f"untrusted GitHub owner {org!r}, configure OXIDE_PARSE_TRUSTED_ORGS after review")
    if item.sha256 is None:
        raise ValueError("every installation requires the ZIP sha256, including full Git commits")
    # A manifest can supply its own digest. For a raw commit the owner in
    # the URL alone cannot establish provenance, so require a host pin too.
    if re.fullmatch("[a-fA-F0-9]{40}", item.rev):
        approved = {v.strip().lower() for v in os.environ.get("OXIDE_PARSE_TRUSTED_SHA256", "").split(",")}
        if item.sha256.lower() not in approved:
            raise PermissionError("full Git commits require an independent ZIP digest in OXIDE_PARSE_TRUSTED_SHA256")
    return f"https://codeload.github.com/{org}/{project}/zip/{item.rev}"


def _download(url: str, archive: Path) -> None:
    import urllib.request

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args: Any, **kwargs: Any) -> None:
            return None

    with urllib.request.build_opener(NoRedirect).open(url, timeout=45) as src, archive.open("xb") as out:
        while True:
            chunk = src.read(1024 * 1024)
            if not chunk:
                break
            if out.tell() + len(chunk) > 64 * 1024 * 1024:
                raise ValueError("plugin archive exceeds 64 MiB")
            out.write(chunk)


def _install_archive(archive: Path, dest: Path) -> None:
    # The reviewed repository supplies its own build code. Do not implicitly
    # fetch transitive dependencies or unpinned build tools.
    uv = shutil.which("uv")
    if uv:
        cmd = [uv, "pip", "install", "--python", sys.executable, "--offline", "--no-config"]
    else:
        cmd = [sys.executable, "-m", "pip", "--isolated", "install", "--disable-pip-version-check"]
    cmd.extend(["--no-index", "--no-deps", "--no-build-isolation", "--target", str(dest), str(archive)])
    result = subprocess.run(cmd, cwd=archive.parent, capture_output=True, timeout=600, text=True,
                            errors="replace", env={**os.environ, "CARGO_NET_OFFLINE": "true"})
    if result.returncode:
        raise RuntimeError(
            "plugin build failed. Install the project's PEP 517 backend "
            f"(setuptools, hatchling or maturin) in the current environment. {result.stderr[-1200:]}"
        )


def _entries(name: str, directory: Path) -> list:
    # Installed entry points are only imported through explicit load_plugin().
    return [e for dist in metadata.distributions(path=[str(directory)]) for e in dist.entry_points
            if e.group == _GROUP and e.name == name]


def _install(item: Integration, target: Path) -> None:
    url = _source(item)
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        archive = Path(tmp) / "source.zip"
        _download(url, archive)
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        if item.sha256 is None or digest != item.sha256.lower():
            raise ValueError(f"SHA-256 mismatch for {item.name}")
        dest = Path(tmp) / "package"
        _install_archive(archive, dest)
        if len(_entries(item.name, dest)) != 1:
            raise ValueError(f"expected one {_GROUP} entry point for {item.name}")
        (dest / ".oxide-source.json").write_text(json.dumps(item._spec(), sort_keys=True), encoding="utf8")
        # Preserve incomplete entries until a new installation has built
        # successfully. Never follow a symlink or remove a user directory.
        if _ready(item, target):
            return
        if target.is_symlink() or target.resolve() != target or target != _cache(item):
            raise ValueError("invalid plugin cache destination")
        previous = Path(tmp) / "previous"
        if target.exists():
            target.rename(previous)
        try:
            dest.rename(target)
        except OSError:
            # Another process might have published the same revision.
            if not _ready(item, target):
                if previous.exists() and not target.exists():
                    previous.rename(target)
                raise


def _ready(item: Integration, target: Path) -> bool:
    marker = target / ".oxide-source.json"
    try:
        return (not target.is_symlink() and target.resolve() == target and not marker.is_symlink()
                and marker.is_file() and json.loads(marker.read_text(encoding="utf8")) == item._spec()
                and len(_entries(item.name, target)) == 1)
    except (OSError, ValueError, RecursionError):
        return False


def _cached_entry(entry: Any, target: Path) -> Any:
    # Private module prefix keeps two revisions of the same plugin apart.
    # Never put the plugin's directory on the application's sys.path.
    import importlib
    from importlib.machinery import ModuleSpec

    module, _, attr = entry.value.partition(":")
    if not all(p.isidentifier() for p in module.split(".")):
        raise ValueError("invalid cached plugin module")
    prefix = "_oxide_plugin_" + hashlib.sha256(str(target).encode()).hexdigest()
    if prefix not in sys.modules:
        package = ModuleType(prefix)
        package.__path__ = [str(target)]
        package.__spec__ = ModuleSpec(prefix, loader=None, is_package=True)
        sys.modules[prefix] = package
    obj = importlib.import_module(prefix + "." + module)
    if attr:
        for part in attr.split("."):
            if not part.isidentifier():
                raise ValueError("invalid cached plugin attribute")
            obj = getattr(obj, part)
    return obj


def _exports(namespace: str, loader: Callable[[], Any]) -> Dict[str, Any]:
    from .extensions import _capture

    result: Dict[str, Any] = {}
    token = _capture.set(result)
    try:
        obj = loader()
    finally:
        _capture.reset(token)
    # Decorators execute only on first import. Recover sibling UDFs on a
    # subsequent explicit load of either a module or its decorated entry.
    module = obj if isinstance(obj, ModuleType) else None
    if callable(obj) and getattr(obj, "_oxide_name", None):
        module = sys.modules.get(obj.__module__)
    if module is not None:
        for func in vars(module).values():
            key = getattr(func, "_oxide_name", None) if callable(func) else None
            if isinstance(key, str) and key.startswith(namespace + ":"):
                result[_name(key)] = func

    if isinstance(obj, ModuleType):
        if not result:
            raise ValueError(f"module {obj.__name__!r} exports no @udf functions")
    elif isinstance(obj, Mapping):
        for key, func in obj.items():
            if not isinstance(key, str) or not callable(func):
                raise ValueError("plugin exports must map function names to callables")
            result[_name(key if ":" in key else f"{namespace}:{key}")] = func
    elif callable(obj):
        key = getattr(obj, "_oxide_name", None) or f"{namespace}:{obj.__name__}"
        result[_name(key)] = obj
    else:
        from . import _core

        result.update(dict.fromkeys(_core.plugin_names(obj), obj))
    if not result or any(not _name(key).startswith(namespace + ":") for key in result):
        raise ValueError(f"plugin exports must belong to {namespace!r}")
    return result


def _resolve(body: dict, items: Tuple[Integration, ...], auto_install: bool) -> Dict[str, Any]:
    if type(auto_install) is not bool:
        raise TypeError("auto_install must be a boolean")
    selected = _snapshot(body) or {}
    if not items:
        return selected
    from .ir_spec import validate_structure

    errors = validate_structure(body)
    if errors:
        raise ValueError("; ".join(errors))
    refs = _references(body)
    for item in items:
        required = {n for n in refs if n.startswith(item.name + ":")} - selected.keys()
        if not required:
            continue
        with _LOCK:
            target = _cache(item)
            if not _ready(item, target):
                if not auto_install:
                    raise MissingIntegrationError(
                        f"Schema requires {item.name!r} ({item.git}@{item.rev}). "
                        f"Register a trusted installed plugin via load_plugin({item.name!r}) "
                        "or run oxide-parse plugins sync schema.json after reviewing the manifest"
                    )
                _install(item, target)
            # Check trust on every load, even after revocation in a long-running host.
            _source(item)
            entries = _entries(item.name, target)
            if len(entries) != 1:
                raise MissingIntegrationError(f"invalid cached entry point for {item.name}")
            # Keep the complete first import, including decorators in submodules
            # that are not attributes of the entry point. Trust is checked above.
            key = (target, entries[0].value)
            exports = _CACHED_EXPORTS.get(key)
            if exports is None:
                exports = _exports(item.name, lambda: _cached_entry(entries[0], target))
                _CACHED_EXPORTS[key] = exports
            missing = required - exports.keys()
            if missing:
                raise MissingIntegrationError(f"missing plugin functions: {', '.join(sorted(missing))}")
            selected.update({n: exports[n] for n in required})
    return selected
