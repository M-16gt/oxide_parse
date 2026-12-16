"""Authoring and installing single-file integrations without real network access."""
import hashlib
import io
import json
import zipfile

import pytest

from oxide_parse import Integration, MissingIntegrationError, Plan, T, compile, to_ir, udf, unregister
from oxide_parse import integrations as plugins
from oxide_parse.__main__ import main

SOURCE = "github:example/oxide-colors@v1.0.0"
CODE = """from oxide_parse import udf
@udf('colors:scale')
def scale(value, factor):
    return value * factor
"""


def archive(files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as out:
        for name, code in files.items():
            out.writestr("oxide-colors-1.0.0/" + name, code)
    return buffer.getvalue()


@pytest.fixture(autouse=True)
def requests(tmp_path, monkeypatch):
    requests = []
    monkeypatch.setenv("OXIDE_PARSE_PLUGIN_CACHE", str(tmp_path / "cache"))
    monkeypatch.setenv("OXIDE_PARSE_TRUSTED_ORGS", "example")
    monkeypatch.delenv("OXIDE_PARSE_TRUSTED_SHA256", raising=False)

    def download(url, dest):
        requests.append(url)
        dest.write_bytes(archive({"oxide_plugin.py": CODE}))

    monkeypatch.setattr(plugins, "_download", download)
    monkeypatch.setattr(plugins, "_install_archive", lambda *_: pytest.fail("unexpected build"))
    return requests


def test_syntax_and_legacy_ir(requests):
    colors = Integration(SOURCE)
    assert colors == Integration("colors", git="https://github.com/example/oxide-colors.git", rev="v1.0.0")
    assert Integration("my", git=SOURCE).name == "my"
    assert Integration("github:example/plugin-find-price@1.2").name == "find_price"
    expected = to_ir(T["x"].pipe(colors.call("scale", 3)))
    assert to_ir(colors.scale(T["x"], 3)) == to_ir(T["x"].pipe(colors.scale, 3)) == expected
    assert not requests
    with pytest.raises(AttributeError):
        colors._private
    with pytest.raises(ValueError, match="31"):
        colors.scale(T, *range(32))


@pytest.mark.parametrize("source", [
    "github:example/shop@main", "github:../shop@1.0", "github:example/shop",
    "github:example/sub/shop@1.0", "github:example/shop@1.0?x=1",
])
def test_bad_sources(source):
    with pytest.raises(ValueError):
        Integration(source)


@pytest.mark.parametrize("expr", ["colors.scale(T['x'], 3)", "T['x'].pipe(colors.scale, 3)"])
def test_lock_sync_load(expr, requests, tmp_path, monkeypatch):
    schema = tmp_path / "schema.py"
    schema.write_text(f"from oxide_parse import T, Integration\ncolors = Integration({SOURCE!r})\nschema = {expr}\n")
    path = tmp_path / "schema.json"
    assert main(["plugins", "lock", str(schema), "-o", str(path)]) == 0
    ir = json.loads(path.read_text())
    pin = ir["integrations"]["colors"]["sha256"]
    cached = tmp_path / "cache" / "archives" / (pin + ".zip")
    assert hashlib.sha256(cached.read_bytes()).hexdigest() == pin
    with pytest.raises(MissingIntegrationError):
        Plan.load(path, backend="json")
    assert main(["plugins", "sync", str(path)]) == 0
    assert Plan.load(path, backend="json").extract({"x": 4}) == 12
    assert requests == ["https://codeload.github.com/example/oxide-colors/zip/v1.0.0"]
    monkeypatch.delenv("OXIDE_PARSE_TRUSTED_ORGS")
    with pytest.raises(PermissionError):
        Plan.load(path, backend="json")


@pytest.mark.parametrize("filename", ["oxide_plugin.py", "colors.py"])
def test_lock_no_import_and_separate_consumer(tmp_path, monkeypatch, filename):
    marker = tmp_path / "loaded"
    code = f"from pathlib import Path\nPath({str(marker)!r}).touch()\n" + CODE
    payload = archive({filename: code, "unrelated.py": "raise RuntimeError"})
    monkeypatch.setattr(plugins, "_download", lambda _, p: p.write_bytes(payload))
    plan = compile(Integration(SOURCE).scale(T["x"], 4), backend="json", lock=True)
    assert plan.engine == "json"
    with pytest.raises(MissingIntegrationError):
        plan.extract({"x": 1})
    out = tmp_path / "schema.json"
    plan.dump(out)
    assert not marker.exists()
    monkeypatch.setenv("OXIDE_PARSE_PLUGIN_CACHE", str(tmp_path / "consumer"))
    installed = Plan.load(out, backend="json", auto_install=True)
    assert marker.exists()
    assert installed.extract({"x": 6}) == 24
    assert not list((tmp_path / "consumer").rglob("unrelated.py"))


def test_dump_does_not_change_original_or_replace_pin(requests, tmp_path):
    @udf("colors:scale")
    def scale(value, factor):
        return value * factor

    try:
        plan = compile(Integration(SOURCE).scale(T["x"], 2), backend="json")
        path = tmp_path / "locked.json"
        plan.dump(path, lock=True)
        assert plan.integrations[0].sha256 is None
        assert plan.extract({"x": 3}) == 6
        locked = Plan.load(path, backend="json")
        assert locked.integrations[0].sha256
        assert json.loads(locked.dumps(lock=True)) == locked.ir
        assert len(requests) == 1
    finally:
        unregister("colors:scale")


def test_bad_hash_or_revoked_trust_never_reaches_loader(requests, tmp_path, monkeypatch):
    expr = Integration(SOURCE).scale(T["x"], 3)
    monkeypatch.delenv("OXIDE_PARSE_TRUSTED_ORGS")
    with pytest.raises(PermissionError):
        compile(expr, lock=True)
    assert not requests
    monkeypatch.setenv("OXIDE_PARSE_TRUSTED_ORGS", "example")
    locked = compile(expr, backend="json", lock=True)
    cached = next((tmp_path / "cache" / "archives").glob("*.zip"))
    cached.write_bytes(b"other")
    download = plugins._download

    def changed_tag(url, dest):
        requests.append(url)
        dest.write_bytes(archive({"oxide_plugin.py": "raise AssertionError('must not run')"}))

    monkeypatch.setattr(plugins, "_download", changed_tag)
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        Plan.from_ir(locked.ir, backend="json", auto_install=True)
    assert len(requests) == 2
    assert cached.read_bytes() == b"other"
    monkeypatch.setattr(plugins, "_download", download)
    with pytest.raises(PermissionError, match="OXIDE_PARSE_TRUSTED_SHA256"):
        compile(Integration(SOURCE.replace("v1.0.0", "f" * 40)).scale(T, 2), lock=True)


def test_cached_zip_is_repaired_only_from_original_pin(tmp_path, monkeypatch):
    payload = archive({"oxide_plugin.py": CODE})
    requests = []

    def download(url, dest):
        requests.append(url)
        dest.write_bytes(payload)

    monkeypatch.setattr(plugins, "_download", download)
    locked = compile(Integration(SOURCE).scale(T["x"], 2), backend="json", lock=True)
    cached = next((tmp_path / "cache" / "archives").glob("*.zip"))
    cached.write_bytes(b"truncated")
    assert Plan.from_ir(locked.ir, backend="json", auto_install=True).extract({"x": 4}) == 8
    assert cached.read_bytes() == payload
    assert len(requests) == 2


def test_single_file_limits_actual_reads(tmp_path, monkeypatch):
    path = tmp_path / "source.zip"
    path.write_bytes(archive({"oxide_plugin.py": "small"}))
    dest = tmp_path / "dest"

    class Oversized(io.BytesIO):
        def read(self, size=-1):
            assert size == 4 * 1024 * 1024 + 1
            return b"x" * size

    monkeypatch.setattr(zipfile.ZipFile, "open", lambda *_: Oversized())
    with pytest.raises(ValueError, match="invalid single-file"):
        plugins._single_file(path, dest, "colors")
    assert not dest.exists()


def test_build_metadata_preserves_packaged_plugin(tmp_path):
    for marker in ["pyproject.toml", "Cargo.toml", "setup.py"]:
        path = tmp_path / "source.zip"
        path.write_bytes(archive({"oxide_plugin.py": CODE, marker: ""}))
        assert not plugins._single_file(path, tmp_path / "dest", "colors")


@pytest.mark.parametrize("mode", ["symlink", "oversized", "parent"])
def test_reject_invalid_single_file(tmp_path, mode):
    path = tmp_path / "source.zip"
    dest = tmp_path / "dest"
    root = ".." if mode == "parent" else "repo"
    member = zipfile.ZipInfo(root + "/oxide_plugin.py")
    if mode == "symlink":
        member.external_attr = 0o120777 << 16
    with zipfile.ZipFile(path, "w") as source:
        source.writestr(member, b"x" * (4 * 1024 * 1024 + 1) if mode == "oversized" else b"x")
    with pytest.raises(ValueError):
        plugins._single_file(path, dest, "colors")
    assert not dest.exists()


def test_lock_is_explicit_and_does_not_replace_output_on_failure(tmp_path, requests, monkeypatch):
    expr = Integration(SOURCE).scale(T, 3)
    with pytest.raises(TypeError, match="boolean"):
        compile(expr, lock="false")
    with pytest.raises(ValueError, match="separate"):
        compile(expr, lock=True, auto_install=True)
    path = tmp_path / "schema.json"
    original = json.dumps(to_ir(expr))
    path.write_text(original)
    monkeypatch.delenv("OXIDE_PARSE_TRUSTED_ORGS")
    assert main(["plugins", "lock", str(path), "-o", str(path)]) == 1
    assert path.read_text() == original
    assert not requests
