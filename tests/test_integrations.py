"""Stage C. No network or real user plugin cache is used."""
import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

from oxide_parse import Integration, MissingIntegrationError, Plan, T, compile, fn, to_ir, udf, unregister
from oxide_parse import integrations as plugins, load_plugin, validate_ir, with_integrations
from oxide_parse.__main__ import main
from oxide_parse.ir_spec import validate_structure
from oxide_parse.routing import derive_match_spec_from_ir

GIT = "https://github.com/example/shop.git"
DIGEST = hashlib.sha256(b"archive").hexdigest()


@fn
def squared(x):
    return x * x


@pytest.fixture(autouse=True)
def local_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("OXIDE_PARSE_PLUGIN_CACHE", str(tmp_path / "cache"))
    monkeypatch.delenv("OXIDE_PARSE_TRUSTED_ORGS", raising=False)
    monkeypatch.delenv("OXIDE_PARSE_TRUSTED_SHA256", raising=False)
    monkeypatch.setattr(plugins, "_download", lambda *_: pytest.fail("unexpected network access"))


def plugin(rev="v1.0", digest=DIGEST):
    return Integration("stagec", git=GIT, rev=rev, sha256=digest)


def expression(item):
    return squared(T.css("b").text().int().pipe(item.call("scale", 2)))


def put_fixture(dest: Path, factor=1):
    dest.mkdir(parents=True)
    (dest / "test_stage_plugin.py").write_text(
        f"def multiply(x, k): return x*k*{factor}\nexports = {{'scale': multiply}}\n", encoding="utf8"
    )
    metadata = dest / "stagec-1.0.dist-info"
    metadata.mkdir()
    (metadata / "METADATA").write_text("Name: stagec\nVersion: 1.0\n", encoding="utf8")
    (metadata / "entry_points.txt").write_text(
        "[oxide_parse.plugins]\nstagec = test_stage_plugin:exports\n", encoding="utf8"
    )


@pytest.mark.parametrize("fmt", ["json", "toml", "yaml", "python"])
def test_manifest_roundtrip_with_fn(fmt):
    if fmt == "yaml":
        pytest.importorskip("yaml")

    @udf("stagec:scale")
    def scale(x, k):
        return x * k

    try:
        item = plugin()
        plan = compile(expression(item), backend="lite")
        explicit = compile(squared(scale(T.css("b").text().int(), 2)), integrations=[item])
        assert explicit.ir == plan.ir
        assert explicit.ir["oxide_ir"] == "1.0"
        assert derive_match_spec_from_ir(plan.ir).root_css == "b"
        assert not validate_structure(plan.ir)
        restored = Plan.loads(plan.dumps(fmt), fmt, backend="lite")
        assert restored.integrations == (item,)
        assert restored.ir == plan.ir
        assert restored.extract("<b>4</b>") == 64
        assert "integrations" not in compile(T.text()).ir
    finally:
        unregister("stagec:scale")


def test_cli_sync_and_version_isolation(monkeypatch, tmp_path, capsys):
    requests = []
    def download(url, file):
        requests.append(url)
        file.write_bytes(b"archive")

    monkeypatch.setattr(plugins, "_download", download)
    monkeypatch.setattr(plugins, "_install_archive", lambda _, dest: put_fixture(dest, len(requests)))
    monkeypatch.setenv("OXIDE_PARSE_TRUSTED_ORGS", "other, Example")
    before = list(sys.path)
    path = tmp_path / "schema.json"
    path.write_text(json.dumps(to_ir(expression(plugin()))), encoding="utf8")
    html = tmp_path / "doc.html"
    html.write_text("<b>3</b>", encoding="utf8")
    with pytest.raises(MissingIntegrationError, match="plugins sync"):
        Plan.load(path)
    assert not requests
    assert main(["plugins", "sync", str(path)]) == 0
    capsys.readouterr()
    p1 = Plan.load(path)
    assert main(["run", str(path), str(html)]) == 0
    assert json.loads(capsys.readouterr().out) == 36
    path.write_text(json.dumps(to_ir(expression(plugin("v2.0")))), encoding="utf8")
    assert main(["run", str(path), str(html), "--install-integrations"]) == 0
    assert json.loads(capsys.readouterr().out) == 144
    assert requests == [f"https://codeload.github.com/example/shop/zip/v{n}.0" for n in (1, 2)]
    assert p1.extract("<b>3</b>") == 36
    assert sys.path == before


def test_no_implicit_trust_and_hash_before_build(monkeypatch):
    ir = to_ir(expression(plugin()))
    with pytest.raises(PermissionError, match="untrusted"):
        Plan.from_ir(ir, auto_install=True)
    with pytest.raises(TypeError, match="boolean"):
        Plan.from_ir(ir, auto_install="false")
    monkeypatch.setenv("OXIDE_PARSE_TRUSTED_ORGS", "example")
    with pytest.raises(ValueError, match="sha256"):
        compile(expression(plugin(digest=None)), auto_install=True)
    monkeypatch.setattr(plugins, "_download", lambda url, file: file.write_bytes(b"tampered"))
    monkeypatch.setattr(plugins, "_install_archive", lambda *_: pytest.fail("bad archive reached installer"))
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        Plan.from_ir(ir, auto_install=True)
    assert not plugins._cache(plugin()).exists()


@pytest.mark.parametrize("bad", [
    {"name": "../bad"}, {"git": "file:///local"}, {"git": "https://github.com@example.com/org/x"},
    {"git": "https://github.com/example/repo.git?arg=1"}, {"rev": "main"},
    {"rev": "../v1.0"}, {"sha256": "abc"},
])
def test_manifest_validation(bad):
    with pytest.raises(ValueError):
        Integration(**{"name": "stagec", "git": GIT, "rev": "v1.0", **bad})


def test_reject_conflicts_and_bad_versions():
    with pytest.raises(ValueError, match="conflicting"):
        compile(expression(plugin()), integrations=[plugin("v2.0")])
    ir = to_ir(expression(plugin()))
    ir["oxide_ir"] = "2.0"
    assert validate_structure(ir)
    with pytest.raises(ValueError, match="oxide_ir"):
        Plan.from_ir(ir)


def test_installed_entry_point():
    pytest.importorskip("oxide_demo")
    demo = Integration("demo", git=GIT, rev="v1.0")
    schema = T["value"].pipe(demo.call("scale", 3))
    assert not validate_ir(schema, backend="json")
    with pytest.raises(MissingIntegrationError, match="load_plugin"):
        compile(schema, backend="json")
    names = load_plugin("demo")
    try:
        plan = compile(schema, backend="json")
        assert plan.extract({"value": 6}) == 18
    finally:
        for name in names:
            unregister(name)
    with pytest.raises(Exception, match="unregistered extension"):
        compile(T.call("demo:scale", 3), backend="json")


def test_plugin_scoped_to_cache_and_schema(tmp_path, monkeypatch):
    item = plugin()
    target = plugins._cache(item)
    put_fixture(target)
    (target / ".oxide-source.json").write_text(json.dumps(item._spec()), encoding="utf8")
    (target / "test_stage_plugin.py").write_text(
        "from oxide_parse import udf\n@udf('stagec:scale')\ndef exports(x, k): return x*k\n", encoding="utf8"
    )
    expr = {"lit": T["x"].pipe(item.call("scale", 3))}
    with pytest.raises(PermissionError, match="untrusted"):
        compile(expr, backend="json")
    monkeypatch.setenv("OXIDE_PARSE_TRUSTED_ORGS", "example")
    plan = compile(expr, backend="json")
    assert plan.extract({"x": 4}) == {"lit": 12}
    assert Plan.loads(plan.to_json(), backend="json").extract({"x": 2}) == {"lit": 6}
    monkeypatch.delenv("OXIDE_PARSE_TRUSTED_ORGS")
    with pytest.raises(PermissionError, match="untrusted"):
        Plan.loads(plan.to_json(), backend="json")
    assert plan.extract({"x": 2}) == {"lit": 6}
    with pytest.raises(Exception, match="unregistered extension"):
        compile(T.call("stagec:scale", 3), backend="json")


def test_full_commit_also_requires_archive_hash(monkeypatch):
    monkeypatch.setenv("OXIDE_PARSE_TRUSTED_ORGS", "example")
    item = plugin("f" * 40, None)
    with pytest.raises(ValueError, match="sha256"):
        compile(expression(item), auto_install=True)
    pinned = plugin("f" * 40)
    with pytest.raises(PermissionError, match="OXIDE_PARSE_TRUSTED_SHA256"):
        compile(expression(pinned), auto_install=True)
    monkeypatch.setenv("OXIDE_PARSE_TRUSTED_SHA256", DIGEST.upper())
    assert plugins._source(pinned).endswith("/zip/" + pinned.rev)


def test_validation_never_discovers_or_loads_plugins(monkeypatch, tmp_path, capsys):
    item = plugin()
    schema = with_integrations({"price": T.css("b").text().call("stagec:scale", 3)}, [item])
    ir = to_ir(schema)
    path = tmp_path / "package.json"
    path.write_text(json.dumps(ir), encoding="utf8")
    monkeypatch.setenv("OXIDE_PARSE_TRUSTED_ORGS", "example")
    monkeypatch.setattr(plugins, "_resolve", lambda *_: pytest.fail("unexpected plugin resolution"))
    monkeypatch.setattr(plugins, "_cache", lambda *_: pytest.fail("unexpected cache lookup"))
    monkeypatch.setattr(plugins.metadata, "entry_points", lambda: pytest.fail("unexpected discovery"))
    assert validate_ir(schema) == []
    assert validate_ir(ir) == []
    assert validate_ir(path.read_text(encoding="utf8")) == []
    assert validate_ir(with_integrations({"p": T.css("p").text()}, [item])) == []
    assert main(["validate", str(path)]) == 0
    assert "ok" in capsys.readouterr().err.lower()
    assert validate_ir(with_integrations(T.css("[").text(), [item]), backend="lite")
    assert validate_ir(with_integrations(T.call("other:missing"), [item]), backend="json")


def test_no_name_based_installed_import(monkeypatch):
    monkeypatch.setattr(plugins.metadata, "entry_points", lambda: pytest.fail("implicit entry point discovery"))
    with pytest.raises(MissingIntegrationError):
        Plan.from_ir(to_ir(expression(plugin())))


@pytest.mark.parametrize("marker", [None, "{", "null", "wrong-source", "valid-without-wheel"])
def test_recover_incomplete_install(monkeypatch, marker):
    item = plugin()
    dest = plugins._cache(item)
    dest.mkdir(parents=True)
    (dest / "partial").write_text("interrupted", encoding="utf8")
    if marker:
        if marker == "valid-without-wheel":
            marker = json.dumps(item._spec())
        (dest / ".oxide-source.json").write_text(marker, encoding="utf8")
    monkeypatch.setenv("OXIDE_PARSE_TRUSTED_ORGS", "example")
    monkeypatch.setattr(plugins, "_download", lambda url, path: path.write_bytes(b"archive"))
    monkeypatch.setattr(plugins, "_install_archive", lambda _, target: put_fixture(target))
    assert not plugins._ready(item, dest)
    assert compile(expression(item), auto_install=True).extract("<b>2</b>") == 16
    assert plugins._ready(item, dest)
    assert not (dest / "partial").exists()
    assert list(dest.parent.iterdir()) == [dest]
    assert compile(expression(item)).extract("<b>3</b>") == 36


def test_replaced_cache_with_identical_mtime(tmp_path):
    dest = tmp_path / "plugin"
    dest.mkdir()
    stamp = (1700000000, 1700000000)
    os.utime(dest, stamp)
    assert not plugins._entries("stagec", dest)
    dest.rename(tmp_path / "previous")
    replacement = tmp_path / "replacement"
    put_fixture(replacement)
    os.utime(replacement, stamp)
    replacement.rename(dest)
    assert len(plugins._entries("stagec", dest)) == 1


def test_declarative_manifest_cli_and_python(monkeypatch, tmp_path, capsys):
    src = (
        "from oxide_parse import T, Integration\n"
        f"shop = Integration('stagec', git={GIT!r}, rev='v1.0', sha256={DIGEST!r})\n"
        "schema = {'p': T.css('b').text().int().pipe(shop.call('scale', 3))}\n"
    )
    path = tmp_path / "schema.py"
    doc = tmp_path / "doc.html"
    path.write_text(src, encoding="utf8")
    doc.write_text("<b>7</b>", encoding="utf8")
    monkeypatch.setenv("OXIDE_PARSE_TRUSTED_ORGS", "example")
    monkeypatch.setattr(plugins, "_download", lambda url, path: path.write_bytes(b"archive"))
    monkeypatch.setattr(plugins, "_install_archive", lambda _, target: put_fixture(target))
    assert main(["validate", str(path)]) == 0
    assert main(["plugins", "sync", str(path)]) == 0
    capsys.readouterr()
    assert main(["run", str(path), str(doc)]) == 0
    assert json.loads(capsys.readouterr().out) == {"p": 21}
    assert Plan.load(path).extract("<b>8</b>") == {"p": 24}
    assert Plan.from_python(src.replace("from oxide_parse import T, Integration", "import oxide_parse as op")
                            .replace("Integration(", "op.Integration(").replace("T.css", "op.T.css")).ir == Plan.load(path).ir
    for attr in ("git", "name", "_spec()", "__class__"):
        with pytest.raises(ValueError, match="attribute"):
            Plan.from_python(src + f"extra = shop.{attr}\n")
    with pytest.raises(ValueError, match="31"):
        plugin().call("scale", *range(32))
    assert len(plugin().call("scale", *range(31)).args) == 31


def test_installed_python_plugin_requires_explicit_registration(tmp_path, monkeypatch):
    installed = tmp_path / "site"
    put_fixture(installed)
    monkeypatch.syspath_prepend(str(installed))
    ir = to_ir(expression(plugin()))
    assert not validate_ir(ir)
    with pytest.raises(MissingIntegrationError):
        Plan.from_ir(ir)
    assert "test_stage_plugin" not in sys.modules
    try:
        assert load_plugin("stagec") == ("stagec:scale",)
        assert Plan.from_ir(ir).extract("<b>3</b>") == 36
    finally:
        unregister("stagec:scale")
        sys.modules.pop("test_stage_plugin", None)


def put_multi_udf(dest, attribute, module):
    put_fixture(dest)
    (dest / "stagec-1.0.dist-info/entry_points.txt").write_text(
        f"[oxide_parse.plugins]\nstagec = {module}{attribute}\n", encoding="utf8"
    )
    (dest / f"{module}.py").write_text(
        "from oxide_parse import udf\n"
        "@udf('stagec:scale')\ndef scale(v, k): return v * k\n"
        "@udf('stagec:offset')\ndef offset(v, k): return v + k\n"
        "def helper(v): return v\n",
        encoding="utf8",
    )


@pytest.mark.parametrize("entry", [":scale", ""])
def test_cached_decorators_survive_plan_reload_and_trust_revocation(entry, monkeypatch):
    item = plugin()
    target = plugins._cache(item)
    put_multi_udf(target, entry, "multi_cached")
    (target / ".oxide-source.json").write_text(json.dumps(item._spec()), encoding="utf8")
    monkeypatch.setenv("OXIDE_PARSE_TRUSTED_ORGS", "example")
    # The first plan requests only one function. Cache the whole set of exports.
    first = compile(T.pipe(item.call("scale", 2)), backend="json")
    assert first.extract(7) == 14
    monkeypatch.setattr(plugins, "_cached_entry", lambda *_: pytest.fail("plugin imported again"))
    plan = compile(T.pipe(item.call("offset", 2)), backend="json")
    assert plan.extract(7) == 9
    assert Plan.loads(plan.to_json(), backend="json").extract(1) == 3
    with pytest.raises(MissingIntegrationError, match="stagec:helper"):
        compile(T.pipe(item.call("helper")), backend="json")
    monkeypatch.delenv("OXIDE_PARSE_TRUSTED_ORGS")
    with pytest.raises(PermissionError, match="untrusted"):
        Plan.loads(plan.to_json(), backend="json")
    assert plan.extract(7) == 9


@pytest.mark.parametrize("entry", [":scale", ""])
def test_installed_multi_udf_can_be_registered_again(entry, tmp_path, monkeypatch):
    installed = tmp_path / "site"
    module = "multi_installed"
    put_multi_udf(installed, entry, module)
    monkeypatch.syspath_prepend(str(installed))
    names = ("stagec:offset", "stagec:scale")
    try:
        for _ in range(2):
            assert load_plugin("stagec") == names
            plan = compile(T.call("stagec:offset", 2), backend="json")
            assert plan.extract(7) == 9
            for name in names:
                unregister(name)
            assert module in sys.modules
            with pytest.raises(Exception, match="unregistered extension"):
                compile(T.call("stagec:offset", 2), backend="json")
    finally:
        for name in names:
            unregister(name)
        sys.modules.pop(module, None)


def test_failed_replacement_restores_previous_directory(monkeypatch):
    item = plugin()
    dest = plugins._cache(item)
    dest.mkdir(parents=True)
    (dest / "partial").write_text("old data", encoding="utf8")
    monkeypatch.setenv("OXIDE_PARSE_TRUSTED_ORGS", "example")
    monkeypatch.setattr(plugins, "_download", lambda url, path: path.write_bytes(b"archive"))
    monkeypatch.setattr(plugins, "_install_archive", lambda _, target: put_fixture(target))
    rename = Path.rename

    def fail_publish(path, target):
        if path.name == "package" and target == dest:
            raise PermissionError("cannot publish")
        return rename(path, target)

    monkeypatch.setattr(Path, "rename", fail_publish)
    with pytest.raises(PermissionError, match="cannot publish"):
        compile(expression(item), auto_install=True)
    assert (dest / "partial").read_text(encoding="utf8") == "old data"
    assert list(dest.parent.iterdir()) == [dest]
