"""Bounded HTTPS downloads. Credentials belong only to the initial request."""
from __future__ import annotations

import hashlib
import os
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

_ASSETS = {"release-assets.githubusercontent.com", "objects.githubusercontent.com",
           "github-releases.githubusercontent.com"}


class Redirect(urllib.request.HTTPRedirectHandler):
    def __init__(self, hosts: set[str] | None = None):
        self.hosts = _ASSETS if hosts is None else hosts

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        target = urllib.parse.urlsplit(newurl)
        if target.scheme != "https" or target.netloc not in self.hosts:
            raise ValueError("untrusted plugin download redirect")
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is not None:
            redirected.remove_header("Authorization")
        return redirected


def github_request(url: str, accept: str = "application/vnd.github+json") -> Any:
    token = os.environ.get("OXIDE_PARSE_GITHUB_TOKEN")
    if not token:
        return url
    if not url.startswith("https://api.github.com/repos/"):
        raise ValueError("GitHub credentials require the GitHub API")
    request = urllib.request.Request(url, headers={"Accept": accept})
    request.add_unredirected_header("Authorization", "Bearer " + token)
    return request


def fetch_file(request: Any, dest: Path, redirects: Redirect) -> str:
    digest = hashlib.sha256()
    with urllib.request.build_opener(redirects).open(request, timeout=45) as src, dest.open("xb") as out:
        while chunk := src.read(1024 * 1024):
            if out.tell() + len(chunk) > 64 * 1024 * 1024:
                raise ValueError("plugin download exceeds 64 MiB")
            digest.update(chunk)
            out.write(chunk)
    return "sha256:" + digest.hexdigest()
