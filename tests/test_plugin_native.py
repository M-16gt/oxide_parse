"""Build the generated crate offline and consume a real local wheel."""
import hashlib
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import sysconfig
from types import SimpleNamespace
import zipfile

import pytest

from oxide_parse import Integration, Plan, T, compile, integrations
from oxide_parse import _plugin_wheels as wheels
from oxide_parse.__main__ import main
from oxide_parse import _plugin_build as builder


@pytest.mark.parametrize("exists", [True, False])
def test_release_step_handles_existing_tag(tmp_path, exists):
    yaml = pytest.importorskip("yaml")
    bash = shutil.which("bash")
    if os.name == "nt":
        git_bash = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Git/bin/bash.exe"
        bash = str(git_bash) if git_bash.is_file() else None
    if not bash:
        pytest.skip("requires bash")
    template = Path(builder.__file__).with_name("_plugin_workflow.yml")
    step = yaml.safe_load(template.read_text(encoding="utf8"))["jobs"]["publish"]["steps"][-1]["run"]
    (tmp_path / "wheels").mkdir()
    (tmp_path / "wheels/demo.whl").touch()
    # Record commands with a shell function and no executable search path.
    script = """
set -eu
PATH=
GITHUB_REPOSITORY=example/demo
GITHUB_REF_NAME=v1.0
gh() {
  echo "$*" >>calls.txt
  if [[ "$2" == view ]]; then return "$VIEW_STATUS"; fi
}
""" + step
    subprocess.run([bash, "--noprofile", "--norc", "-c", script], cwd=tmp_path, check=True,
                   env={**os.environ, "VIEW_STATUS": "0" if exists else "1"})
    action = "upload" if exists else "create"
    flags = "--clobber" if exists else "--verify-tag --generate-notes"
    assert (tmp_path / "calls.txt").read_text().splitlines() == [
        "release view v1.0 --repo example/demo",
        f"release {action} v1.0 wheels/demo.whl --repo example/demo {flags}",
    ]


def test_free_threaded_build_fails_before_cargo(monkeypatch, tmp_path):
    monkeypatch.setattr(builder, "sysconfig", SimpleNamespace(get_config_var=lambda key: int(key == "Py_GIL_DISABLED")))
    monkeypatch.setattr(builder, "subprocess", SimpleNamespace(run=lambda *_a, **_kw: pytest.fail("ran Cargo")))
    with pytest.raises(RuntimeError, match="free-threaded Python"):
        builder.build_wheel(tmp_path)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("legacy", [True, False])
def test_package_version_reads_utf8_package_section(monkeypatch, tmp_path, legacy):
    if not legacy and sys.version_info < (3, 11):
        pytest.skip("stdlib tomllib requires Python 3.11")
    monkeypatch.setattr(builder, "ROOT", tmp_path)
    if legacy:
        monkeypatch.setattr(builder, "sys", SimpleNamespace(version_info=(3, 9)))
    manifest = tmp_path / "Cargo.toml"
    manifest.write_text(
        "# Версия плагина\n[dependencies.demo]\nversion = '1.0'\n[package] # metadata\n"
        "  version   =   '2.1.3'  # release\n[other]\nversion = '5.0'\n", encoding="utf-8"
    )
    assert builder._package_version() == "2.1.3"
    for bad in ["[package]\nversion = '../a'", "[package]\n[dependencies.x]\nversion = '1.0'"]:
        manifest.write_text(bad, encoding="utf-8")
        with pytest.raises(ValueError, match="package"):
            builder._package_version()


@pytest.mark.skipif(not shutil.which("cargo"), reason="Rust toolchain required for authoring")
@pytest.mark.skipif(bool(sysconfig.get_config_var("Py_GIL_DISABLED")), reason="requires the regular CPython ABI")
def test_generated_native_plugin(tmp_path, monkeypatch):
    folder = tmp_path / "oxide-palette"
    assert main(["plugins", "init", str(folder), "--rust"]) == 0
    assert (folder / ".github/workflows/wheels.yml").exists()
    assert "pyo3" not in (folder / "Cargo.toml").read_text()
    for manifest in ("Cargo.toml", "abi/Cargo.toml"):
        assert 'rust-version = "1.82"' in (folder / manifest).read_text(encoding="utf-8")
    source = folder / "src/lib.rs"
    code = source.read_text()
    assert "unsafe" not in code and "export_plugin!" in code
    code = code.replace("oxide_parse_abi::export_plugin!", """
fn join(a: &str, b: &str) -> String { format!("{a}{b}") }
fn choose(x: bool, y: Option<f64>) -> Option<f64> { if x { y } else { None } }
fn echo(value: &str) -> &str { value }
fn fail(_: i64) -> i64 { panic!("intentional") }
oxide_parse_abi::export_plugin!""").replace('"palette:scale" => scale,', """
    "palette:scale" => scale,
    "palette:choose" => choose,
    "palette:join" => join,
    "palette:echo" => echo,
    "palette:fail" => fail,
""")
    source.write_text(code)
    monkeypatch.setenv("CARGO_NET_OFFLINE", "true")
    subprocess.run([sys.executable, "build_plugin.py"], cwd=folder, check=True, timeout=180)
    wheel, = (folder / "dist").glob("*.whl")
    digest = "sha256:" + hashlib.sha256(wheel.read_bytes()).hexdigest()
    local_linux = "-abi3-linux_" in wheel.name
    if not local_linux and not wheels.compatible({wheel.name: digest}):
        pytest.skip("this interpreter does not support CPython abi3")
    monkeypatch.setenv("OXIDE_PARSE_PLUGIN_CACHE", str(tmp_path / "consumer"))
    monkeypatch.setenv("OXIDE_PARSE_TRUSTED_ORGS", "example")

    def download_source(url, dest):
        with zipfile.ZipFile(dest, "w") as archive:
            for file in folder.rglob("*"):
                rel = file.relative_to(folder)
                if rel.parts[0] not in {"target", "dist"} and file.is_file():
                    archive.write(file, "repo/" + rel.as_posix())

    monkeypatch.setattr(integrations, "_download", download_source)
    monkeypatch.setattr(wheels, "_assets", lambda *_: [{"name": wheel.name, "digest": digest}])
    item = Integration("github:example/oxide-palette@v0.1.0")
    schema = {
        "result": item.scale(T["price"], 2),
        "name": item.join(T["text"], "!"),
        "borrowed": item.echo(T["text"]),
        "number": item.choose(T["enabled"], 3.25),
    }
    out = tmp_path / "plan.json"
    compile(schema, backend="json", lock=True).dump(out)
    calls = []

    def local_wheel(git, rev, dest):
        calls.append(dest.name)
        shutil.copyfile(wheel, dest)
        return "sha256:" + hashlib.sha256(dest.read_bytes()).hexdigest()

    monkeypatch.setattr(wheels, "download", local_wheel)
    monkeypatch.setattr(integrations, "_download", lambda *_: pytest.fail("unexpected ZIP download"))
    plan = Plan.load(out, backend="json", auto_install=True)
    assert plan.extract({"price": 21, "text": "café", "enabled": True}) == {
        "result": 42, "name": "café!", "borrowed": "café", "number": 3.25,
    }
    assert Plan.load(out, backend="json").extract({"price": 3, "text": "", "enabled": False})["number"] is None
    with pytest.raises(Exception, match="overflow"):
        plan.extract({"price": 2**62})
    with pytest.raises(Exception, match="expected integer"):
        plan.extract({"price": "2"})
    # Unrepaired Linux wheels are local-only. Exercise the cached ZIP build there.
    assert calls == ([] if local_linux else [wheel.name])
    locked = plan.integrations[0]
    for fmt in ["json", "python", "yaml", "toml"]:
        if fmt == "yaml" and not importlib.util.find_spec("yaml"):
            continue
        assert Plan.loads(plan.dumps(fmt), fmt, backend="json").ir == plan.ir
    with pytest.raises(Exception, match="plugin panicked"):
        compile(locked.fail(T), backend="json").extract(1)
    assert compile(locked.scale(T, 2), backend="json").extract_batch(["3"] * 64, threads=2) == [6] * 64
