"""Select immutable GitHub release assets using the interpreter's ordered wheel tags."""
from __future__ import annotations

import os
import json
import re
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, FrozenSet, Mapping, Optional

from packaging.tags import Tag, sys_tags
from packaging.utils import parse_wheel_filename

from .ir_spec import _GIT, _RAW_LINUX, _WHEEL_NAME
from ._plugin_http import Redirect as _Redirect, fetch_file, github_request

_DIGEST = re.compile(r"sha256:[A-Fa-f0-9]{64}")


def _repo(git: str) -> str:
    match = _GIT.fullmatch(git)
    if not match:
        raise ValueError("invalid GitHub repository")
    return "/".join(match.groups())


def _tags(filename: str) -> FrozenSet[Tag]:
    if len(filename) > 240 or not _WHEEL_NAME.fullmatch(filename):
        raise ValueError("invalid wheel filename")
    tags = parse_wheel_filename(filename)[3]
    if not tags or any(tag.abi != "abi3" or tag.platform.startswith("linux_") for tag in tags):
        raise ValueError("expected a portable abi3 wheel (use auditwheel on Linux)")
    return tags


def checked_wheels(files: Mapping[str, str]) -> dict[str, str]:
    if not isinstance(files, Mapping) or not 1 <= len(files) <= 64:
        raise ValueError("wheels must contain 1..64 pinned filenames")
    pins = {}
    for name, digest in files.items():
        if not isinstance(name, str) or not isinstance(digest, str) or not _DIGEST.fullmatch(digest):
            raise ValueError("invalid wheel SHA-256")
        _tags(name)
        pins[name] = digest.lower()
    return pins


def compatible(files: Mapping[str, str]) -> Optional[str]:
    rank = {tag: i for i, tag in enumerate(sys_tags())}
    choices = [(rank[t], file) for file in files for t in _tags(file) if t in rank]
    return min(choices)[1] if choices else None


def download(
    git: str,
    rev: str,
    dest: Path,
    *,
    _release_assets: Optional[list[dict[str, Any]]] = None,
) -> str:
    _tags(dest.name)
    if os.environ.get("OXIDE_PARSE_GITHUB_TOKEN"):
        assets = _assets(git, rev) if _release_assets is None else _release_assets
        ids = [asset.get("id") for asset in assets if asset.get("name") == dest.name]
        if len(ids) != 1 or type(ids[0]) is not int or ids[0] <= 0:
            raise ValueError(f"expected a unique GitHub asset for {dest.name}")
        url = f"https://api.github.com/repos/{_repo(git)}/releases/assets/{ids[0]}"
        return fetch_file(github_request(url, "application/octet-stream"), dest, _Redirect())
    url = f"https://github.com/{_repo(git)}/releases/download/{rev}/{dest.name}"
    return fetch_file(url, dest, _Redirect())


def _assets(git: str, rev: str) -> list[dict[str, Any]]:
    url = f"https://api.github.com/repos/{_repo(git)}/releases/tags/{rev}"
    try:
        with urllib.request.build_opener(_Redirect).open(github_request(url), timeout=30) as response:
            data = response.read(2 * 1024 * 1024 + 1)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return []
        raise
    if len(data) > 2 * 1024 * 1024:
        raise ValueError("release metadata exceeds 2 MiB")
    return json.loads(data)["assets"]


def release_wheels(git: str, rev: str) -> Optional[dict[str, str]]:
    if re.fullmatch("[A-Fa-f0-9]{40}", rev):
        return None
    files: dict[str, str] = {}
    assets = _assets(git, rev)
    for asset in assets:
        name = asset["name"]
        if not name.endswith(".whl") or "-abi3-" not in name or re.search(_RAW_LINUX, name):
            continue
        _tags(name)
        if len(files) >= 64 or name in files:
            raise ValueError("too many or duplicate release wheels")
        digest = asset.get("digest")
        if digest is None:
            with tempfile.TemporaryDirectory() as tmp:
                digest = download(git, rev, Path(tmp) / name, _release_assets=assets)
        files[name] = digest
    return checked_wheels(files) if files else None
