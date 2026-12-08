"""MkDocs hook preparing `.mkdocs_stage/{en,ru}/` from `docs/` and `docs/ru/`.

Why staging is used:
- Repository tests enforce `docs/<page>.md` (English) + `docs/ru/<page>.md` (Russian) on disk.
- `mkdocs-static-i18n` with `docs_structure: folder` expects `en/<page>.md` and `ru/<page>.md` inside `docs_dir`.
- Staging copies docs, rewrites repository-root relative links (`../llms.txt`, `../../CHANGELOG.ru.md`, etc.) so
  `mkdocs build --strict` reports zero broken links, and stages downloadable `docs/examples/` artifacts.
"""
from __future__ import annotations

import os
import pathlib
import posixpath
import re
import shutil

ROOT = pathlib.Path(__file__).resolve().parents[1]
DOCS_DIR = ROOT / "docs"
STAGE_DIR = ROOT / ".mkdocs_stage"
GITHUB_BLOB_BASE = "https://github.com/M-16gt/oxide_parse/blob/main/"

_FENCE_RE = re.compile(r"^(?P<fence>`{3,}|~{3,})[^\n]*\n.*?^(?P=fence)[ \t]*$", re.M | re.S)
_MD_LINK_RE = re.compile(r"(?P<prefix>!?\[[^\]]*\])\((?P<target>[^)\s]+)(?P<title>\s+\"[^\"]*\")?\)(?P<attrs>\{[^}\n]*\})?")
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")


def _rel_posix(from_dir: pathlib.Path, to_path: pathlib.Path) -> str:
    return posixpath.relpath(to_path.as_posix(), start=from_dir.as_posix())


def _rewrite_links(text: str, src_md: pathlib.Path, stage_md: pathlib.Path, lang: str) -> str:
    lang_root = STAGE_DIR / lang

    # Strip the top-level GitHub manual language switcher line in index pages; Material has its own header switcher.
    lines = text.splitlines(keepends=True)
    if src_md.name == "index.md":
        lines = [
            ln
            for ln in lines
            if ln.strip() not in ("English | [Russian](ru/index.md)", "[English](../index.md) | Русский")
        ]
    text = "".join(lines)

    # Protect fenced code blocks and inline code spans from link rewriting.
    placeholders: dict[str, str] = {}

    def _stash(match: re.Match[str]) -> str:
        key = f"\x00STASH{len(placeholders)}\x00"
        placeholders[key] = match.group(0)
        return key

    protected = _FENCE_RE.sub(_stash, text)
    protected = _INLINE_CODE_RE.sub(_stash, protected)

    def _replace_link(match: re.Match[str]) -> str:
        prefix = match.group("prefix")
        raw_target = match.group("target")
        title = match.group("title") or ""
        attrs = match.group("attrs") or ""
        if raw_target.startswith(("http://", "https://", "mailto:", "#")):
            return match.group(0)

        path_part, sep, frag = raw_target.partition("#")
        frag_suffix = f"#{frag}" if sep else ""
        if not path_part:
            return match.group(0)

        resolved = (src_md.parent / path_part).resolve()
        if resolved in (ROOT / "CHANGELOG.md", ROOT / "CHANGELOG.ru.md"):
            new_rel = _rel_posix(stage_md.parent, lang_root / "changelog.md")
            return f"{prefix}({new_rel}{frag_suffix}{title}){attrs}"

        try:
            rel_docs = resolved.relative_to(DOCS_DIR).as_posix()
        except ValueError:
            rel_docs = None

        if rel_docs is not None:
            if rel_docs == "examples" or rel_docs.startswith("examples/"):
                new_rel = _rel_posix(stage_md.parent, lang_root / rel_docs)
                dl_attrs = attrs or ("" if prefix.startswith("!") else "{ download }")
                return f"{prefix}({new_rel}{frag_suffix}{title}){dl_attrs}"
            if lang == "ru" and rel_docs.startswith("ru/"):
                return match.group(0)
            if lang == "en" and not rel_docs.startswith("ru/"):
                return match.group(0)
            if lang == "en" and rel_docs.startswith("ru/"):
                other_rel = rel_docs[3:]
                url_path = "" if other_rel == "index.md" else f"{other_rel[:-3]}/" if other_rel.endswith(".md") else other_rel
                return f"{prefix}(https://m-16gt.github.io/oxide_parse/ru/{url_path}{frag_suffix}{title}){attrs}"
            if lang == "ru" and not rel_docs.startswith("ru/"):
                url_path = "" if rel_docs == "index.md" else f"{rel_docs[:-3]}/" if rel_docs.endswith(".md") else rel_docs
                return f"{prefix}(https://m-16gt.github.io/oxide_parse/{url_path}{frag_suffix}{title}){attrs}"

        try:
            repo_rel = resolved.relative_to(ROOT).as_posix()
        except ValueError:
            return match.group(0)

        return f"{prefix}({GITHUB_BLOB_BASE}{repo_rel}{frag_suffix}{title}){attrs}"

    rewritten = _MD_LINK_RE.sub(_replace_link, protected)
    for key, orig in placeholders.items():
        rewritten = rewritten.replace(key, orig)
    return rewritten


def _sync_tree(src: pathlib.Path, dst: pathlib.Path) -> None:
    if dst.exists():
        shutil.rmtree(dst, ignore_errors=True)
    if src.exists():
        shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"))


def stage_docs() -> pathlib.Path:
    en_root = STAGE_DIR / "en"
    ru_root = STAGE_DIR / "ru"
    if STAGE_DIR.exists():
        shutil.rmtree(STAGE_DIR, ignore_errors=True)
    en_root.mkdir(parents=True, exist_ok=True)
    ru_root.mkdir(parents=True, exist_ok=True)

    # Copy examples into both language trees so direct relative download links stay local under --strict.
    examples_src = DOCS_DIR / "examples"
    if examples_src.exists():
        _sync_tree(examples_src, en_root / "examples")
        _sync_tree(examples_src, ru_root / "examples")

    for src_md in sorted(DOCS_DIR.rglob("*.md")):
        rel = src_md.relative_to(DOCS_DIR)
        if rel.parts[0] == "ru":
            lang = "ru"
            inner_rel = pathlib.Path(*rel.parts[1:])
        else:
            lang = "en"
            inner_rel = rel
        stage_md = STAGE_DIR / lang / inner_rel
        stage_md.parent.mkdir(parents=True, exist_ok=True)
        raw = src_md.read_text(encoding="utf-8")
        stage_md.write_text(_rewrite_links(raw, src_md, stage_md, lang), encoding="utf-8")

    # Stage bilingual CHANGELOG pages into both language roots.
    for lang, name in (("en", "CHANGELOG.md"), ("ru", "CHANGELOG.ru.md")):
        src_cl = ROOT / name
        if src_cl.is_file():
            dst_cl = STAGE_DIR / lang / "changelog.md"
            raw = src_cl.read_text(encoding="utf-8")
            dst_cl.write_text(_rewrite_links(raw, src_cl, dst_cl, lang), encoding="utf-8")

    # Strip top title link prefix or adjust GitHub links? Keep clean stage dir.
    return STAGE_DIR


def on_config(config):  # type: ignore[no-untyped-def]
    config.docs_dir = str(stage_docs())
    # Ensure pymdownx.snippets keeps pointing at the real docs/ tree and i18n sees staged en/ and ru/.
    return config
