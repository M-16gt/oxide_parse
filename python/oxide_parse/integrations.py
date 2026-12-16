"""Versioned schema envelopes and explicit installation of trusted integrations."""
from __future__ import annotations

import hashlib
import importlib.metadata as metadata
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import sysconfig
import tempfile
import threading
import zipfile
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from types import MappingProxyType, ModuleType
from typing import Any, Callable, Dict, Iterable, Mapping, Optional, Tuple

from .extensions import _name, _references, _snapshot
from .ir_spec import _GIT, _REV

_KEYS = {"oxide_ir", "integrations", "schema"}
_GROUP = "oxide_parse.plugins"
_LOCK = threading.RLock()
_CACHED_EXPORTS: Dict[Tuple[Path, str], Dict[str, Any]] = {}


class MissingIntegrationError(ValueError):
    """A required extension cannot be resolved locally."""


@dataclass(frozen=True, init=False)
class Integration:
    """Declare a GitHub source or an exact Python package without loading it.

    Examples:
        >>> Integration("shop", git="https://github.com/example/shop.git", rev="v1.0").name
        'shop'
    """
    name: str
    git: str
    rev: str
    sha256: Optional[str] = None
    pypi: Optional[str] = None
    wheels: Optional[Mapping[str, str]] = field(default=None, hash=False)

    def __init__(self, name: str, git: Optional[str] = None, rev: Optional[str] = None,
                 sha256: Optional[str] = None, *, wheels: Optional[Mapping[str, str]] = None,
                 pypi: Optional[str] = None) -> None:
        # Keep the wire format canonical even for shorthand declarations.
        short_index = isinstance(name, str) and name.startswith("pypi:")
        if short_index or pypi is not None:
            from ._plugin_index import check_pins, normalize

            if (short_index and pypi is not None) or any(v is not None for v in (git, rev, sha256)):
                raise ValueError("specify exactly one integration source")
            pin = normalize(name[5:] if short_index else pypi or "")
            if short_index:
                name = re.sub(r"^(?:oxide-|plugin-)", "", pin.split("==")[0]).replace("-", "_")
            if not isinstance(name, str):
                raise ValueError("invalid integration name")
            _name(name + ":entry")
            object.__setattr__(self, "name", name)
            object.__setattr__(self, "pypi", pin)
            object.__setattr__(self, "git", "")
            object.__setattr__(self, "rev", "")
            if wheels is not None:
                object.__setattr__(self, "wheels", MappingProxyType(check_pins(pin, wheels)))
            return
        shorthand = isinstance(name, str) and name.startswith("github:")
        if shorthand:
            if git is not None:
                raise ValueError("do not specify git twice")
            git, name = name, ""
        if isinstance(git, str) and git.startswith("github:"):
            if rev is not None:
                raise ValueError("do not specify rev twice")
            repo, _, rev = git[len("github:"):].partition("@")
            git = "https://github.com/" + repo
            match = _GIT.fullmatch(git)
            if not match:
                raise ValueError("expected github:owner/repo@tag")
            owner, project = match.groups()
            git = f"https://github.com/{owner}/{project}.git"
            if shorthand:
                name = re.sub(r"^(?:oxide-|plugin-)", "", project).replace("-", "_")
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "git", git)
        object.__setattr__(self, "rev", rev)
        object.__setattr__(self, "sha256", sha256)
        self._validate()
        if wheels is not None:
            from ._plugin_wheels import checked_wheels

            if not sha256 or re.fullmatch("[a-fA-F0-9]{40}", self.rev):
                raise ValueError("wheels require a release tag and pinned source ZIP")
            wheels = MappingProxyType(checked_wheels(wheels))
        object.__setattr__(self, "wheels", wheels)

    def __reduce__(self) -> tuple:
        # Recreate the read-only mapping through the validating constructor.
        wheels = dict(self.wheels) if self.wheels is not None else None
        if self.pypi:
            return partial(type(self), pypi=self.pypi, wheels=wheels), (self.name,)
        return partial(type(self), wheels=wheels), (self.name, self.git, self.rev, self.sha256)

    def _validate(self) -> None:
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
        spec: dict = {"pypi": self.pypi} if self.pypi else {"git": self.git, "rev": self.rev}
        if self.sha256 is not None:
            spec["sha256"] = self.sha256.lower()
        if self.wheels:
            spec["wheels"] = dict(self.wheels)
        return spec

    def __getattr__(self, function: str) -> _BoundCall:
        if not re.fullmatch("[A-Za-z][A-Za-z0-9_]*", function):
            raise AttributeError(function)
        return self.call(function)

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

    def __call__(self, current: Any, *args: Any) -> Any:
        from .functions import _Call
        from .expr import T

        if len(self.args) + len(args) >= 32:
            raise ValueError("at most 31 extra extension arguments")
        step = _Call(self.name, (current, *self.args, *args), {})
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
        if isinstance(spec, dict) and "pypi" in spec:
            if (set(spec) - {"pypi", "wheels"} or not isinstance(spec["pypi"], str)
                    or ("wheels" in spec and not isinstance(spec["wheels"], dict))):
                raise ValueError(f"invalid index integration specification for {name!r}")
            result.append(Integration(name, **spec))
            continue
        if (not isinstance(spec, dict) or not {"git", "rev"} <= set(spec)
                or not isinstance(spec["git"], str) or not _GIT.fullmatch(spec["git"])
                or set(spec) - {"git", "rev", "sha256", "wheels"}
                or ("wheels" in spec and not isinstance(spec["wheels"], dict))
                or ("sha256" in spec and spec["sha256"] is None)):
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
    if item.pypi:
        from ._plugin_index import trusted_index

        identity.append(trusted_index(item.pypi))
    key = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    return root.expanduser().resolve() / f"{item.name}-{key}"


def _archive_url(item: Integration) -> str:
    match = _GIT.fullmatch(item.git)
    if not match:
        raise ValueError("invalid GitHub URL")
    org, project = match.groups()
    trusted = {v.strip().lower() for v in os.environ.get("OXIDE_PARSE_TRUSTED_ORGS", "").split(",")}
    if org.lower() not in trusted:
        raise PermissionError(f"untrusted GitHub owner {org!r}, configure OXIDE_PARSE_TRUSTED_ORGS after review")
    return f"https://codeload.github.com/{org}/{project}/zip/{item.rev}"


def _source(item: Integration) -> str:
    if item.pypi:
        from ._plugin_index import trusted_index

        if not item.wheels:
            raise ValueError("index installation requires pinned wheels. Run plugins lock first")
        return trusted_index(item.pypi)
    url = _archive_url(item)
    if item.sha256 is None:
        raise ValueError("every installation requires the ZIP sha256, including full Git commits")
    # A manifest can supply its own digest. For a raw commit the owner in
    # the URL alone cannot establish provenance, so require a host pin too.
    if re.fullmatch("[a-fA-F0-9]{40}", item.rev):
        approved = {v.strip().lower() for v in os.environ.get("OXIDE_PARSE_TRUSTED_SHA256", "").split(",")}
        if item.sha256.lower() not in approved:
            raise PermissionError("full Git commits require an independent ZIP digest in OXIDE_PARSE_TRUSTED_SHA256")
    return url


def _download(url: str, archive: Path) -> None:
    import urllib.error
    from ._plugin_http import Redirect, fetch_file, github_request

    # Prefer the canonical public URL so an optional token cannot change a
    # public pin. GitHub API zipballs can have a different archive prefix.
    try:
        fetch_file(url, archive, Redirect(set()))
        return
    except urllib.error.HTTPError as exc:
        if exc.code not in (403, 404) or not os.environ.get("OXIDE_PARSE_GITHUB_TOKEN"):
            raise
        exc.close()
    owner, repo, _, rev = url.removeprefix("https://codeload.github.com/").split("/")
    api = f"https://api.github.com/repos/{owner}/{repo}/zipball/{rev}"
    fetch_file(github_request(api), archive, Redirect({"codeload.github.com"}))


def _lock_ir(ir: dict) -> dict:
    """Pin missing digests without importing plugins or running build tools."""
    from .ir_spec import validate_structure

    body, items = _unwrap(ir)
    errors = validate_structure(ir)
    if errors:
        raise ValueError("; ".join(errors))
    if not items:
        return ir
    urls = [_archive_url(item) if not item.pypi else "" for item in items]
    digests: Dict[str, str] = {}
    wheels: Dict[str, Optional[dict[str, str]]] = {}
    pinned = []
    for item, url in zip(items, urls):
        if item.pypi:
            from ._plugin_index import lock, trusted_index

            trusted_index(item.pypi)
            pinned.append(item if item.wheels else Integration(item.name, pypi=item.pypi, wheels=lock(item.pypi)))
            continue
        if item.sha256 is not None:
            _source(item)
            pinned.append(item)
            continue
        if url not in digests:
            directory = _cache(item).parent / "archives"
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=directory) as tmp:
                archive = Path(tmp) / "source.zip"
                _download(url, archive)
                if not zipfile.is_zipfile(archive):
                    raise ValueError(f"invalid ZIP for {item.name}")
                digest = hashlib.sha256(archive.read_bytes()).hexdigest()
                _source(replace(item, sha256=digest))
                # A single-file plugin does not need release API access.
                with zipfile.ZipFile(archive) as zipped:
                    packaged = any(p.count("/") <= 1 and p.split("/")[-1] in {"Cargo.toml", "pyproject.toml"}
                                   for p in zipped.namelist())
                if packaged:
                    from ._plugin_wheels import release_wheels

                    wheels[url] = release_wheels(item.git, item.rev)
                archive.replace(directory / (digest + ".zip"))
                digests[url] = digest
        pinned.append(replace(item, sha256=digests[url], wheels=wheels.get(url)))
    return _pack(body, pinned)


def _single_file(archive: Path, dest: Path, name: str) -> bool:
    """Copy just one regular file to a fixed path, never extract member paths."""
    with zipfile.ZipFile(archive) as source:
        files = [f for f in source.infolist() if not f.is_dir()]
        roots = {f.filename.partition("/")[0] for f in files}
        prefix = ""
        if len(roots) == 1 and "/" in files[0].filename:
            root = next(iter(roots))
            if root in ("", ".", "..") or "\\" in root:
                raise ValueError("invalid plugin archive root")
            prefix = root + "/"
        names = {f.filename for f in files}
        if any(prefix + path in names for path in ("Cargo.toml", "pyproject.toml", "setup.py", "setup.cfg")):
            return False
        for filename in ("oxide_plugin.py", name + ".py"):
            matches = [f for f in files if f.filename == prefix + filename]
            if not matches:
                continue
            member = matches[0]
            kind = stat.S_IFMT(member.external_attr >> 16)
            limit = 4 * 1024 * 1024
            if len(matches) != 1 or member.file_size > limit or kind not in (0, stat.S_IFREG):
                raise ValueError(f"invalid single-file plugin {filename}")
            with source.open(member) as handle:
                data = handle.read(limit + 1)
            if len(data) > limit or len(data) != member.file_size:
                raise ValueError(f"invalid single-file plugin {filename}")
            dest.mkdir()
            (dest / "oxide_plugin.py").write_bytes(data)
            # Reuse the same entry-point loader and namespace isolation as wheels.
            info = dest / f"{name}-0.dist-info"
            info.mkdir()
            (info / "METADATA").write_text(f"Name: {name}\nVersion: 0\n", encoding="utf8")
            (info / "entry_points.txt").write_text(f"[{_GROUP}]\n{name} = oxide_plugin\n", encoding="utf8")
            return True
    return False


def _install_archive(archive: Path, dest: Path) -> None:
    # The reviewed repository supplies its own build code. Do not implicitly
    # fetch transitive dependencies or unpinned build tools.
    uv = shutil.which("uv")
    if uv:
        cmd = [uv, "pip", "install", "--python", sys.executable, "--offline", "--no-config"]
    else:
        cmd = [sys.executable, "-m", "pip", "--isolated", "install", "--disable-pip-version-check"]
    cmd.extend(["--no-index", "--no-deps", "--no-build-isolation", "--target", str(dest), str(archive)])
    env = dict(os.environ, CARGO_NET_OFFLINE="true")
    for key in ("OXIDE_PARSE_GITHUB_TOKEN", "OXIDE_PARSE_INDEX_TOKEN", "OXIDE_PARSE_INDEX_USERNAME"):
        env.pop(key, None)
    result = subprocess.run(cmd, cwd=archive.parent, capture_output=True, timeout=600, text=True,
                            errors="replace", env=env)
    if result.returncode:
        raise RuntimeError(
            "plugin build failed. Install the project's PEP 517 backend "
            f"(setuptools, hatchling or maturin) in the current environment. {result.stderr[-1200:]}"
        )


def _entries(name: str, directory: Path) -> list:
    # Installed entry points are only imported through explicit load_plugin().
    # A replacement can have the exact mtime of its predecessor. Read the
    # isolated directory directly to bypass importlib's path/mtime cache.
    distributions = (metadata.Distribution.at(path) for path in directory.iterdir()
                     if path.name.lower().endswith((".dist-info", ".egg-info")))
    return [e for dist in distributions for e in dist.entry_points
            if e.group == _GROUP and e.name == name]


def _prepare(item: Integration, target: Path, tmp: Path, dest: Path) -> None:
    url = _source(item)
    if item.pypi:
        from ._plugin_index import download as index_download

        assert item.wheels is not None
        _install_archive(index_download(item.pypi, item.wheels, tmp), dest)
        return
    assert item.sha256 is not None  # checked by _source
    if item.wheels:
        from ._plugin_wheels import compatible, download

        filename = compatible(item.wheels)
        if filename is not None:
            wheel = tmp / filename
            if download(item.git, item.rev, wheel) != item.wheels[filename]:
                raise ValueError(f"wheel SHA-256 mismatch for {item.name}")
            # A verified wheel is installed directly. Never fall through to a
            # source build after a failed download, digest or installation.
            _install_archive(wheel, dest)
            return
    archive = tmp / "source.zip"
    cached = target.parent / "archives" / (item.sha256.lower() + ".zip")
    repair = cached.is_file() and not cached.is_symlink()
    if repair and cached.stat().st_size <= 64 * 1024 * 1024:
        shutil.copyfile(cached, archive)
    if not archive.exists() or hashlib.sha256(archive.read_bytes()).hexdigest() != item.sha256.lower():
        # Retry once from the trusted origin. Never change the manifest pin
        # and never publish a replacement before verifying its bytes.
        archive.unlink(missing_ok=True)
        _download(url, archive)
        if hashlib.sha256(archive.read_bytes()).hexdigest() != item.sha256.lower():
            raise ValueError(f"SHA-256 mismatch for {item.name}")
        if repair:
            replacement = tmp / "verified.zip"
            shutil.copyfile(archive, replacement)
            replacement.replace(cached)
    if not zipfile.is_zipfile(archive) or not _single_file(archive, dest, item.name):
        _install_archive(archive, dest)


def _install(item: Integration, target: Path) -> None:
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        dest = Path(tmp) / "package"
        _prepare(item, target, Path(tmp), dest)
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
                        f"Schema requires {item.name!r} ({item.pypi or item.git + '@' + item.rev}). "
                        f"Register a trusted installed plugin via load_plugin({item.name!r}) "
                        f"or use --plugin {item.name} with oxide-parse run. "
                        "For a pinned manifest, review it and run oxide-parse plugins sync schema.json"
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
