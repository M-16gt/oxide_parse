"""Standalone PEP 517 backend for generated plugins. Only Python and Cargo are required."""
import base64
import csv
import hashlib
import io
import os
from pathlib import Path
import re
import subprocess
import sys
import sysconfig
import zipfile

MODULE = "__MODULE__"
NAMESPACE = "__NAMESPACE__"
ROOT = Path(__file__).resolve().parent


def _package_version() -> str:
    manifest = (ROOT / "Cargo.toml").read_text(encoding="utf-8")
    if sys.version_info >= (3, 11):
        import tomllib

        version = tomllib.loads(manifest).get("package", {}).get("version")
    else:
        # Python 3.9/3.10 have no stdlib TOML reader. Restrict the fallback to
        # an explicit quoted version in [package], never a dependency version.
        version = None
        in_package = False
        for line in manifest.splitlines():
            if line.lstrip().startswith("["):
                in_package = bool(re.fullmatch(r"\s*\[\s*package\s*\]\s*(?:#.*)?", line))
            elif in_package:
                match = re.fullmatch(r"""\s*version\s*=\s*(["'])([^"']+)\1\s*(?:#.*)?""", line)
                if match:
                    version = match[2]
                    break
    if not isinstance(version, str) or not re.fullmatch(r"[A-Za-z0-9_.+-]+", version):
        raise ValueError("expected an explicit, filename-safe [package].version in Cargo.toml")
    return version


def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):
    if sysconfig.get_config_var("Py_GIL_DISABLED"):
        raise RuntimeError("abi3 Rust plugins are not supported on free-threaded Python")
    version = _package_version()
    platform = sysconfig.get_platform().replace("-", "_").replace(".", "_")
    args = ["cargo", "rustc", "--release", "--lib", "--offline", "--target-dir", str(ROOT / "target")]
    env = os.environ.copy()
    if sys.platform == "darwin":
        import platform as host
        platform = "macosx_11_0_" + host.machine()
        env["MACOSX_DEPLOYMENT_TARGET"] = "11.0"
        args.extend(["--", "-C", "link-arg=-undefined", "-C", "link-arg=dynamic_lookup"])
    subprocess.run(args, cwd=ROOT, env=env, check=True)
    if sys.platform == "win32":
        binary, extension = MODULE + ".dll", ".pyd"
    else:
        binary = "lib" + MODULE + (".dylib" if sys.platform == "darwin" else ".so")
        extension = ".abi3.so"
    dist = f"{MODULE}-{version}"
    tag = "cp39-abi3-" + platform
    filename = f"{dist}-{tag}.whl"
    info = dist + ".dist-info/"
    files = {
        MODULE + extension: (ROOT / "target" / "release" / binary).read_bytes(),
        info + "WHEEL": f"Wheel-Version: 1.0\nGenerator: oxide-parse\nRoot-Is-Purelib: false\nTag: {tag}\n".encode(),
        info + "METADATA": f"Metadata-Version: 2.1\nName: {MODULE}\nVersion: {version}\nRequires-Python: >=3.9\n".encode(),
        info + "entry_points.txt": f"[oxide_parse.plugins]\n{NAMESPACE} = {MODULE}:_oxide_plugin\n".encode(),
        info + "licenses/oxide-parse-abi-LICENSE": (ROOT / "abi" / "LICENSE").read_bytes(),
    }
    records = io.StringIO()
    writer = csv.writer(records)
    with zipfile.ZipFile(Path(wheel_directory) / filename, "w", zipfile.ZIP_DEFLATED) as wheel:
        for name, data in files.items():
            digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
            writer.writerow((name, "sha256=" + digest, len(data)))
            wheel.writestr(name, data)
        writer.writerow((info + "RECORD", "", ""))
        wheel.writestr(info + "RECORD", records.getvalue())
    return filename


if __name__ == "__main__":
    (ROOT / "dist").mkdir(exist_ok=True)
    print(build_wheel(ROOT / "dist"))
