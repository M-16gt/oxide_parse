"""Hermetic private GitHub, authenticated Simple API and installed entry point cases."""
import copy
import hashlib
import io
import json
import pickle
import sys
from types import SimpleNamespace
import urllib.error
import urllib.request
import zipfile

import pytest

from oxide_parse import Integration, Plan, T, compile, to_ir, unregister, validate_ir
from oxide_parse import _plugin_index as index_api, _plugin_wheels as wheels, integrations
from oxide_parse.__main__ import main

TOKEN = "test-only-secret"
GIT = "https://github.com/org/oxide-utils.git"
PIN = "pypi:oxide-utils==0.1.0"
WHEEL = "oxide_utils-0.1.0-py3-none-any.whl"
NATIVE = "oxide_utils-0.1.0-cp39-abi3-win_amd64.whl"


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("OXIDE_PARSE_PLUGIN_CACHE", str(tmp_path / "plugins"))
    monkeypatch.setenv("OXIDE_PARSE_TRUSTED_ORGS", "org")
    monkeypatch.setenv("OXIDE_PARSE_TRUSTED_PACKAGES", "oxide_utils")
    for name in ["GITHUB_TOKEN", "INDEX_TOKEN", "INDEX_URL", "INDEX_USERNAME"]:
        monkeypatch.delenv("OXIDE_PARSE_" + name, raising=False)
    monkeypatch.setattr(urllib.request, "build_opener", lambda *_: pytest.fail("unexpected network"))


def make_wheel():
    data = io.BytesIO()
    info = "oxide_utils-0.1.0.dist-info/"
    files = {
        "test_local_utils.py": "def scale(x, factor): return x * factor\nexports = {'scale': scale}\n",
        info + "WHEEL": "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        info + "METADATA": "Metadata-Version: 2.1\nName: oxide-utils\nVersion: 0.1.0\n",
        info + "entry_points.txt": "[oxide_parse.plugins]\nutils = test_local_utils:exports\n",
    }
    files[info + "RECORD"] = "".join(f"{name},,\n" for name in [*files, info + "RECORD"])
    with zipfile.ZipFile(data, "w") as out:
        for name, text in files.items():
            out.writestr(name, text)
    return data.getvalue()


def fake_index(monkeypatch, *, corporate, wheel):
    urls = []
    digest = hashlib.sha256(wheel).hexdigest()
    index = "https://packages.example/simple" if corporate else "https://pypi.org/simple"
    base = "https://packages.example" if corporate else "https://files.pythonhosted.org"
    if corporate:
        monkeypatch.setenv("OXIDE_PARSE_INDEX_URL", index)
        monkeypatch.setenv("OXIDE_PARSE_INDEX_TOKEN", TOKEN)

    def fetch(request, timeout):
        urls.append(request.full_url)
        assert request.get_header("Authorization") == ("Bearer " + TOKEN if corporate else None)
        if request.full_url == index + "/oxide-utils/":
            if corporate:
                data = f'<a href="/w/{WHEEL}#sha256={digest}">wheel</a>'.encode()
            else:
                data = json.dumps({"files": [
                    {"filename": WHEEL, "url": base + "/w/" + WHEEL, "hashes": {"sha256": digest}},
                    {"filename": WHEEL.replace("0.1", "0.2"), "url": "https://unused.example/test"},
                ]}).encode()
            response = io.BytesIO(data)
            response.headers = {"Content-Type": "text/html" if corporate else "application/vnd.pypi.simple.v1+json"}
            return response
        assert request.full_url == base + "/w/" + WHEEL
        return io.BytesIO(wheel)

    monkeypatch.setattr(urllib.request, "build_opener", lambda *_: SimpleNamespace(open=fetch))
    return urls


@pytest.mark.parametrize("corporate", [True, False])
def test_index_lock_sync_and_cache(tmp_path, monkeypatch, corporate):
    payload = make_wheel()
    urls = fake_index(monkeypatch, corporate=corporate, wheel=payload)
    src = tmp_path / "schema.py"
    src.write_text("from oxide_parse import Integration,T\n"
                   f"plugin = Integration({PIN!r})\nschema = plugin.scale(T['n'], 3)\n")
    path = tmp_path / "schema.json"
    assert main(["validate", str(src)]) == 0
    assert not urls
    assert main(["plugins", "lock", str(src), "-o", str(path)]) == 0
    text = path.read_text()
    assert TOKEN not in text and "https://" not in text and len(urls) == 1
    assert json.loads(text)["integrations"]["utils"] == {
        "pypi": "oxide-utils==0.1.0", "wheels": {WHEEL: "sha256:" + hashlib.sha256(payload).hexdigest()}
    }
    if corporate:
        assert main(["plugins", "sync", str(path)]) == 0
    plan = Plan.load(path, backend="json", auto_install=not corporate)
    assert plan.extract({"n": 4}) == 12
    assert len(urls) == 3
    item, = plan.integrations
    assert item == copy.deepcopy(item) == pickle.loads(pickle.dumps(item))
    for fmt in ("json", "python", "toml"):
        assert Plan.loads(plan.dumps(fmt), fmt, backend="json").ir == plan.ir
    assert Plan.load(path, backend="json").extract({"n": 7}) == 21
    assert len(urls) == 3
    monkeypatch.delenv("OXIDE_PARSE_TRUSTED_PACKAGES")
    with pytest.raises(PermissionError, match="TRUSTED_PACKAGES"):
        Plan.load(path, backend="json")


def test_index_rejects_modified_wheel_and_unpinned(monkeypatch):
    expr = Integration(PIN).scale(T, 3)
    with pytest.raises(ValueError, match="pinned wheels"):
        compile(expr, backend="json", auto_install=True)
    fake_index(monkeypatch, corporate=True, wheel=make_wheel())
    plan = compile(expr, backend="json", lock=True)
    monkeypatch.setattr(integrations, "_install_archive", lambda *_: pytest.fail("unverified install"))
    monkeypatch.setattr("oxide_parse._plugin_index.fetch_file", lambda *_: "sha256:" + "f" * 64)
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        Plan.from_ir(plan.ir, backend="json", auto_install=True)
    monkeypatch.setenv("OXIDE_PARSE_INDEX_URL", "https://user:secret@example.org/simple")
    with pytest.raises(ValueError, match="without credentials"):
        Plan.from_ir(plan.ir, backend="json", auto_install=True)


@pytest.mark.parametrize("value", ["oxide-utils", "oxide-utils>=1", "oxide-utils==*", "oxide-utils==1/../../x",
                                   "https://bad.example/a==1", "a==1;python_version"])
def test_reject_unsafe_sources(value):
    with pytest.raises(ValueError):
        Integration("pypi:" + value)


def test_no_source_override_in_manifest():
    ir = to_ir(Integration(PIN).scale(T, 2))
    for field, value in [("index", "https://other.example"), ("git", GIT), ("token", TOKEN),
                         ("wheels", {WHEEL.replace("0.1", "0.2"): "sha256:" + "b"*64})]:
        broken = copy.deepcopy(ir)
        broken["integrations"]["utils"][field] = value
        assert validate_ir(broken)


def test_hashless_index_and_origin_bound_basic_auth(monkeypatch):
    monkeypatch.setenv("OXIDE_PARSE_INDEX_URL", "https://corp.example/simple/")
    monkeypatch.setenv("OXIDE_PARSE_INDEX_USERNAME", "username")
    monkeypatch.setenv("OXIDE_PARSE_INDEX_TOKEN", TOKEN)
    calls = []

    def fetch(req, timeout):
        assert req.get_header("Authorization").startswith("Basic ")
        calls.append(req.full_url)
        if len(calls) == 1:
            page = io.BytesIO(f'<a href="../../files/{WHEEL}">package</a>'.encode())
            page.headers = {"Content-Type": "text/html"}
            return page
        return io.BytesIO(b"index bytes")

    monkeypatch.setattr(urllib.request, "build_opener", lambda *_: SimpleNamespace(open=fetch))
    assert index_api.lock("oxide-utils==0.1.0") == {WHEEL: "sha256:" + hashlib.sha256(b"index bytes").hexdigest()}
    assert calls == ["https://corp.example/simple/oxide-utils/", "https://corp.example/files/" + WHEEL]
    with pytest.raises(ValueError, match="untrusted"):
        index_api._request("https://corp.example/simple", "https://other.example/file", "*/*")


def test_untrusted_owner_makes_no_authenticated_requests(monkeypatch):
    monkeypatch.setenv("OXIDE_PARSE_GITHUB_TOKEN", TOKEN)
    with pytest.raises(PermissionError):
        compile(Integration("github:another/repo@v1.0").scale(T, 3), lock=True)


def test_cli_installed_entry_takes_priority(tmp_path, monkeypatch, capsys):
    site = tmp_path / "site"
    with zipfile.ZipFile(io.BytesIO(make_wheel())) as z:
        z.extractall(site)
    monkeypatch.syspath_prepend(str(site))
    monkeypatch.delenv("OXIDE_PARSE_TRUSTED_PACKAGES")
    monkeypatch.delenv("OXIDE_PARSE_TRUSTED_ORGS")
    doc = tmp_path / "page.html"
    doc.write_text("<b>6</b>")
    path = tmp_path / "schema.json"
    try:
        for item in (Integration(PIN), Integration("github:org/oxide-utils@v1.0"), None):
            value = T.css("b").text().int()
            expr = item.scale(value, 2) if item else value.call("utils:scale", 2)
            path.write_text(json.dumps(to_ir(expr)))
            assert main(["run", str(path), str(doc), "--plugin", "utils", "--plugin", "utils"]) == 0
            assert json.loads(capsys.readouterr().out) == 12
    finally:
        unregister("utils:scale")
        sys.modules.pop("test_local_utils", None)


def test_private_zip_and_api_asset_redirect(tmp_path, monkeypatch):
    monkeypatch.setenv("OXIDE_PARSE_GITHUB_TOKEN", TOKEN)
    calls = []
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        z.writestr("repo/Cargo.toml", "")
    digest = hashlib.sha256(b"wheel").hexdigest()

    def opener(handler):
        def fetch(request, timeout):
            if isinstance(request, str):
                assert request == "https://codeload.github.com/org/oxide-utils/zip/v1.0"
                raise urllib.error.HTTPError(request, 404, "private", {}, io.BytesIO())
            assert request.get_header("Authorization") == "Bearer " + TOKEN
            root = "https://api.github.com/repos/org/oxide-utils/"
            assert request.full_url.startswith(root)
            route = request.full_url[len(root):]
            calls.append(route)
            if route == "releases/tags/v1.0":
                return io.BytesIO(json.dumps({"assets": [{
                    "name": NATIVE, "id": 123, "digest": "sha256:" + digest,
                    "url": "https://malicious.example/untrusted",
                }]}).encode())
            if route == "zipball/v1.0":
                url = "https://codeload.github.com/org/oxide-utils/legacy.zip/v1.0"
                body = data.getvalue()
            else:
                assert route == "releases/assets/123"
                assert request.get_header("Accept") == "application/octet-stream"
                url = "https://release-assets.githubusercontent.com/asset"
                body = b"wheel"
            target = handler.redirect_request(request, None, 302, "", {}, url)
            assert not target.has_header("Authorization")
            with pytest.raises(ValueError):
                handler.redirect_request(request, None, 302, "", {}, "https://evil.example/")
            return io.BytesIO(body)
        return SimpleNamespace(open=fetch)

    monkeypatch.setattr(urllib.request, "build_opener", opener)
    plan = compile(Integration("github:org/oxide-utils@v1.0").scale(T, 3), lock=True, backend="json")
    assert TOKEN not in plan.dumps()
    assert wheels.download(GIT, "v1.0", tmp_path / NATIVE) == "sha256:" + digest
    assert calls == ["zipball/v1.0", "releases/tags/v1.0", "releases/tags/v1.0", "releases/assets/123"]


def test_build_environment_excludes_credentials(tmp_path, monkeypatch):
    for key in ("OXIDE_PARSE_GITHUB_TOKEN", "OXIDE_PARSE_INDEX_TOKEN", "OXIDE_PARSE_INDEX_USERNAME"):
        monkeypatch.setenv(key, TOKEN)
    def run(cmd, **kwargs):
        assert TOKEN not in kwargs["env"].values()
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(integrations.subprocess, "run", run)
    integrations._install_archive(tmp_path / WHEEL, tmp_path)
