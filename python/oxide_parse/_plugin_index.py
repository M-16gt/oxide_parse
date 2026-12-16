"""Exact wheel pins from the host-selected Python Simple Repository API."""
from __future__ import annotations

import base64
import html.parser
import json
import os
import re
import sys
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, FrozenSet, Mapping, Optional

from packaging.specifiers import SpecifierSet
from packaging.tags import Tag, sys_tags
from packaging.utils import canonicalize_name, parse_wheel_filename
from packaging.version import Version

from ._plugin_http import Redirect, fetch_file
from .ir_spec import _INDEX_PIN, _INDEX_WHEEL

_DEFAULT = "https://pypi.org/simple"
_ACCEPT = "application/vnd.pypi.simple.v1+json, text/html;q=0.5"


def normalize(pin: str) -> str:
    if not isinstance(pin, str) or not _INDEX_PIN.fullmatch(pin):
        raise ValueError("expected pypi:package==exact.version")
    name, version = pin.split("==")
    return f"{canonicalize_name(name)}=={Version(version)}"


def trusted_index(pin: str) -> str:
    allowed = os.environ.get("OXIDE_PARSE_TRUSTED_PACKAGES", "").split(",")
    name = pin.split("==")[0]
    if name not in {canonicalize_name(s.strip()) for s in allowed}:
        raise PermissionError(f"untrusted package {name!r}, configure OXIDE_PARSE_TRUSTED_PACKAGES after review")
    index = os.environ.get("OXIDE_PARSE_INDEX_URL", _DEFAULT).rstrip("/")
    parts = urllib.parse.urlsplit(index)
    if (parts.scheme != "https" or not parts.hostname or parts.username is not None
            or parts.query or parts.fragment or "\\" in index):
        raise ValueError("OXIDE_PARSE_INDEX_URL must be an HTTPS Simple API URL without credentials")
    return index


def _tags(pin: str, filename: str) -> FrozenSet[Tag]:
    if not isinstance(filename, str) or len(filename) > 240 or not _INDEX_WHEEL.fullmatch(filename):
        raise ValueError("invalid index wheel filename")
    name, version, _, tags = parse_wheel_filename(filename)
    if f"{name}=={version}" != pin or not tags or any(t.platform.startswith("linux_") for t in tags):
        raise ValueError(f"expected a portable wheel for {pin}")
    return tags


def check_pins(pin: str, files: Mapping[str, str]) -> dict[str, str]:
    if not isinstance(files, Mapping) or not 1 <= len(files) <= 64:
        raise ValueError("expected 1..64 index wheels")
    for filename, digest in files.items():
        _tags(pin, filename)
        if not isinstance(digest, str) or not re.fullmatch(r"sha256:[0-9a-fA-F]{64}", digest):
            raise ValueError("invalid index wheel SHA-256")
    return {k: v.lower() for k, v in files.items()}


class _Links(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.files: list[dict[str, Any]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        fields = dict(attrs)
        link = fields.get("href")
        if tag == "a" and link and "data-yanked" not in fields:
            url = urllib.parse.urlsplit(link)
            self.files.append({
                "filename": urllib.parse.unquote(url.path.split("/")[-1]), "url": link,
                "requires-python": fields.get("data-requires-python"),
                "hashes": dict(urllib.parse.parse_qsl(url.fragment)),
            })


def _request(index: str, url: str, accept: str) -> urllib.request.Request:
    target = urllib.parse.urlsplit(url)
    origin = urllib.parse.urlsplit(index).netloc
    if target.scheme != "https" or target.netloc not in _hosts(index) or "\\" in url:
        raise ValueError("untrusted index file host")
    request = urllib.request.Request(url, headers={"Accept": accept})
    token = os.environ.get("OXIDE_PARSE_INDEX_TOKEN")
    if token and target.netloc == origin:
        username = os.environ.get("OXIDE_PARSE_INDEX_USERNAME")
        if username:
            auth = "Basic " + base64.b64encode(f"{username}:{token}".encode()).decode("ascii")
        else:
            auth = "Bearer " + token
        request.add_unredirected_header("Authorization", auth)
    return request


def _hosts(index: str) -> set[str]:
    origin = urllib.parse.urlsplit(index).netloc
    return {origin, "files.pythonhosted.org"} if origin == "pypi.org" else {origin}


def _files(pin: str, index: str) -> dict[str, dict[str, Any]]:
    url = f"{index}/{pin.split('==')[0]}/"
    opener = urllib.request.build_opener(Redirect(_hosts(index)))
    with opener.open(_request(index, url, _ACCEPT), timeout=30) as response:
        body = response.read(8 * 1024 * 1024 + 1)
        if len(body) > 8 * 1024 * 1024:
            raise ValueError("index metadata exceeds 8 MiB")
        if "json" in response.headers.get("Content-Type", ""):
            files = json.loads(body)["files"]
        else:
            parser = _Links()
            parser.feed(body.decode("utf8"))
            files = parser.files
    found: dict[str, dict[str, Any]] = {}
    for file in files:
        name = file["filename"]
        if not name.endswith(".whl") or file.get("yanked", False) is not False:
            continue
        try:
            _tags(pin, name)
        except ValueError:
            continue
        if len(found) >= 64 or name in found:
            raise ValueError(f"too many or duplicate wheels for {pin}")
        link = urllib.parse.urljoin(url, file["url"])
        file["url"] = urllib.parse.urldefrag(link).url
        found[name] = file
    if not found:
        raise ValueError(f"no portable wheels found for {pin}")
    return found


def lock(pin: str) -> dict[str, str]:
    index = trusted_index(pin)
    files = _files(pin, index)
    hashes = {}
    for name, record in files.items():
        request = _request(index, record["url"], "application/octet-stream")
        digest = record.get("hashes", {}).get("sha256")
        if digest is None:
            with tempfile.TemporaryDirectory() as directory:
                hashes[name] = fetch_file(request, Path(directory) / name, Redirect(_hosts(index)))
        else:
            hashes[name] = "sha256:" + digest
    return check_pins(pin, hashes)


def download(pin: str, files: Mapping[str, str], tmp: Path) -> Path:
    index = trusted_index(pin)
    ranks = {tag: i for i, tag in enumerate(sys_tags())}
    choices = sorted((ranks[t], name) for name in files for t in _tags(pin, name) if t in ranks)
    if not choices:
        raise ValueError(f"no compatible pinned wheel for {pin}")
    available = _files(pin, index)
    for _, name in choices:
        if name not in available:
            continue
        record = available[name]
        requires = record.get("requires-python")
        if requires and not SpecifierSet(requires).contains(".".join(map(str, sys.version_info[:3]))):
            continue
        expected = files[name]
        advertised = record.get("hashes", {}).get("sha256")
        if advertised and "sha256:" + advertised.lower() != expected:
            raise ValueError(f"index SHA-256 mismatch for {name}")
        dest = tmp / name
        request = _request(index, record["url"], "application/octet-stream")
        if fetch_file(request, dest, Redirect(_hosts(index))) != expected:
            raise ValueError(f"wheel SHA-256 mismatch for {name}")
        return dest
    raise ValueError(f"no compatible pinned wheel available for {pin}")
