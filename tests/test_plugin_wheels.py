"""No network: emulate GitHub's metadata and platform-specific wheel selection."""
import copy
import hashlib
import io
import json
import pickle
import re
from types import SimpleNamespace
import zipfile

import pytest
from packaging.tags import Tag

from oxide_parse import Integration, Plan, T, compile, integrations, ir_schema, to_ir, validate_ir
from oxide_parse import _plugin_wheels as wheels
from oxide_parse.__main__ import main

GIT = "https://github.com/example/oxide-colors.git"
WHEEL = "oxide_colors-0.1.0-cp39-abi3-win_amd64.whl"
LINUX = WHEEL.replace("win_amd64", "manylinux_2_28_x86_64")
HASH = "sha256:" + "a" * 64
_real_assets = wheels._assets
_real_download = wheels.download


@pytest.fixture(autouse=True)
def trusted(tmp_path, monkeypatch):
    monkeypatch.delenv("OXIDE_PARSE_GITHUB_TOKEN", raising=False)
    monkeypatch.setenv("OXIDE_PARSE_PLUGIN_CACHE", str(tmp_path / "plugins"))
    monkeypatch.setenv("OXIDE_PARSE_TRUSTED_ORGS", "example")
    monkeypatch.setattr(wheels, "sys_tags", lambda: iter([Tag("cp39", "abi3", "win_amd64")]))
    monkeypatch.setattr(wheels, "_assets", lambda *_: [{"name": WHEEL, "digest": HASH},
                                                       {"name": LINUX, "digest": HASH}])
    monkeypatch.setattr(wheels, "download", lambda *_, **_kwargs: pytest.fail("unexpected wheel request"))

    def source(url, path):
        with zipfile.ZipFile(path, "w") as out:
            out.writestr("demo/Cargo.toml", "")
    monkeypatch.setattr(integrations, "_download", source)


def test_lock_and_choice(tmp_path, monkeypatch):
    item = Integration("github:example/oxide-colors@v0.1.0")
    plan = compile(item.scale(T, 2), backend="json", lock=True)
    pins = plan.ir["integrations"]["colors"]
    assert pins["wheels"] == {WHEEL: HASH, LINUX: HASH}
    assert validate_ir(plan.ir, backend="json") == []
    assert wheels.compatible(pins["wheels"]) == WHEEL
    assert wheels.compatible({LINUX: HASH}) is None
    assert json.loads(plan.dumps(lock=True)) == plan.ir
    assert plan.integrations[0]._spec() == pins
    assert len(set(plan.integrations)) == 1
    monkeypatch.setattr(wheels, "download", lambda *_: "sha256:" + "b" * 64)
    monkeypatch.setattr(integrations, "_install_archive", lambda *_: pytest.fail("build on mismatch"))
    with pytest.raises(ValueError, match="wheel SHA-256 mismatch"):
        Plan.from_ir(plan.ir, backend="json", auto_install=True)
    monkeypatch.delenv("OXIDE_PARSE_TRUSTED_ORGS")
    with pytest.raises(PermissionError):
        Plan.from_ir(plan.ir, backend="json", auto_install=True)


def test_only_incompatible_assets_fall_back_to_source(monkeypatch, tmp_path):
    item = Integration("github:example/oxide-colors@v0.1.0")
    plan = compile(item.scale(T, 2), backend="json", lock=True)
    monkeypatch.setattr(wheels, "sys_tags", lambda: iter([Tag("cp39", "abi3", "macosx_11_0_arm64")]))
    used = []
    monkeypatch.setattr(integrations, "_install_archive", lambda path, _: used.append(path.name))
    integrations._prepare(plan.integrations[0], integrations._cache(item), tmp_path, tmp_path / "out")
    assert used == ["source.zip"]


@pytest.mark.parametrize("name,digest", [
    ("../" + WHEEL, HASH), ("C:" + WHEEL, HASH), (WHEEL.replace("abi3", "cp313"), HASH),
    (WHEEL, "invalid"), ("https://example.com/a.whl", HASH), (WHEEL, HASH + "0"),
])
def test_bad_pin(name, digest):
    with pytest.raises(ValueError):
        Integration("colors", GIT, "v1.0", "a" * 64, wheels={name: digest})


def test_wheels_cannot_bypass_full_commit_trust():
    with pytest.raises(ValueError, match="release tag"):
        Integration("colors", GIT, "a" * 40, "a" * 64, wheels={WHEEL: HASH})
    with pytest.raises(ValueError, match="pinned source"):
        Integration("colors", GIT, "v1.0", wheels={WHEEL: HASH})


def test_missing_digest_and_redirect_policy(monkeypatch):
    monkeypatch.setattr(wheels, "_assets", lambda *_: [{"name": WHEEL}])
    monkeypatch.setattr(wheels, "download", lambda *_, **_kwargs: HASH)
    assert wheels.release_wheels(GIT, "v1.0") == {WHEEL: HASH}
    for url in ["https://example.com/asset", "http://release-assets.githubusercontent.com/asset"]:
        with pytest.raises(ValueError, match="redirect"):
            wheels._Redirect().redirect_request(None, None, 302, "", {}, url)


@pytest.mark.parametrize("platform", [
    "linux_x86_64", "linux_aarch64", "manylinux_2_28_x86_64.linux_x86_64", "LINUX_x86_64",
])
def test_reject_raw_linux_even_if_ranked_first(monkeypatch, platform):
    raw = WHEEL.replace("win_amd64", platform)
    rules = ir_schema()["$defs"]["integration"]["properties"]["wheels"]["propertyNames"]
    assert re.search(rules["not"]["pattern"], raw)
    with pytest.raises(ValueError, match="auditwheel"):
        Integration("colors", GIT, "v1.0", "a" * 64, wheels={raw: HASH})
    monkeypatch.setattr(wheels, "_assets", lambda *_: [{"name": raw, "digest": HASH},
                                                       {"name": LINUX, "digest": HASH}])
    assert wheels.release_wheels(GIT, "v1.0") == {LINUX: HASH}
    monkeypatch.setattr(wheels, "_assets", lambda *_: [{"name": raw, "digest": HASH}])
    assert wheels.release_wheels(GIT, "v1.0") is None


def test_copy_and_pickle_preserve_read_only_pins():
    item = Integration("colors", GIT, "v1.0", "A" * 64, wheels={WHEEL: HASH})
    for clone in (copy.deepcopy(item), pickle.loads(pickle.dumps(item))):
        assert clone == item
        with pytest.raises(TypeError):
            clone.wheels[WHEEL] = "changed"
    expr = item.scale(T["n"], 2)
    assert to_ir(copy.deepcopy(expr)) == to_ir(pickle.loads(pickle.dumps(expr))) == to_ir(expr)


def test_verified_release_urls_and_digest(monkeypatch):
    urls = []
    payload = b"release wheel bytes"

    def fetch(url, timeout):
        urls.append(url)
        if "api.github.com" in url:
            return io.BytesIO(json.dumps({"assets": [{"name": WHEEL}]}).encode())
        return io.BytesIO(payload)

    monkeypatch.setattr(wheels, "_assets", _real_assets)
    monkeypatch.setattr(wheels, "download", _real_download)
    monkeypatch.setattr(wheels.urllib.request, "build_opener", lambda *_: SimpleNamespace(open=fetch))
    assert wheels.release_wheels(GIT, "v1.0") == {WHEEL: "sha256:" + hashlib.sha256(payload).hexdigest()}
    assert urls == ["https://api.github.com/repos/example/oxide-colors/releases/tags/v1.0",
                    f"https://github.com/example/oxide-colors/releases/download/v1.0/{WHEEL}"]


def test_authenticated_release_reuses_metadata_for_missing_digests(monkeypatch, tmp_path):
    base = "https://api.github.com/repos/example/oxide-colors/releases"
    metadata_url = f"{base}/tags/v1.0"
    win_url = f"{base}/assets/101"
    linux_url = f"{base}/assets/102"
    pinned = WHEEL.replace("win_amd64", "macosx_11_0_arm64")
    payloads = {win_url: b"windows wheel", linux_url: b"linux wheel"}
    assets = [{"id": 101, "name": WHEEL}, {"id": 102, "name": LINUX}, {"id": 103, "name": pinned, "digest": HASH}]
    urls = []

    def fetch(request, timeout):
        url = request.full_url
        urls.append(url)
        assert request.get_header("Authorization") == "Bearer test-token"
        if url == metadata_url:
            assert request.get_header("Accept") == "application/vnd.github+json"
            return io.BytesIO(json.dumps({"assets": assets}).encode())
        assert request.get_header("Accept") == "application/octet-stream"
        return io.BytesIO(payloads[url])

    monkeypatch.setenv("OXIDE_PARSE_GITHUB_TOKEN", "test-token")
    monkeypatch.setattr(wheels, "_assets", _real_assets)
    monkeypatch.setattr(wheels, "download", _real_download)
    monkeypatch.setattr(wheels.urllib.request, "build_opener", lambda *_: SimpleNamespace(open=fetch))
    expected = {
        WHEEL: "sha256:" + hashlib.sha256(payloads[win_url]).hexdigest(),
        LINUX: "sha256:" + hashlib.sha256(payloads[linux_url]).hexdigest(),
        pinned: HASH,
    }
    assert wheels.release_wheels(GIT, "v1.0") == expected
    assert urls == [metadata_url, win_url, linux_url]

    urls.clear()
    assert wheels.download(GIT, "v1.0", tmp_path / WHEEL) == expected[WHEEL]
    assert urls == [metadata_url, win_url]


def test_init_python_is_non_destructive(tmp_path):
    folder = tmp_path / "oxide-colors"
    assert main(["plugins", "init", str(folder)]) == 0
    assert sorted(p.name for p in folder.iterdir()) == ["README.md", "oxide_plugin.py"]
    plugin = folder / "oxide_plugin.py"
    assert 'udf("colors:scale")' in plugin.read_text()
    plugin.write_text("local edits")
    assert main(["plugins", "init", str(folder)]) == 1
    assert plugin.read_text() == "local edits"
    assert main(["plugins", "init", str(tmp_path / "bad name")]) == 1
