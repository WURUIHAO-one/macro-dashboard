#!/usr/bin/env python3
"""Stage the static site for GitHub Pages with atomic asset cache-busting.

Copies static site files into an output directory (default: `_site/`) without
mutating repository working files, computes a deterministic 10-character
SHA-256 content hash over all files under `assets/`, and stamps:
  1. `_site/index.html` (`./assets/styles.css?v=<hash>` and `./assets/app.js?v=<hash>`)
  2. Every `_site/assets/**/*.js` static relative import specifier
     (`from './...js'` / `from '../...js'`) with `?v=<hash>`

Pure Python standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import sys
from typing import Sequence

EXCLUDE_TOP = frozenset(
    {
        ".git",
        ".github",
        ".gitignore",
        "_site",
        "scripts",
        "tests",
        "docs",
        "AGENTS.md",
        "README.md",
        "__pycache__",
        ".venv",
        "venv",
        "node_modules",
    }
)

INDEX_CSS_RE = re.compile(r"""(["'])(\./assets/styles\.css)\1""")
INDEX_JS_RE = re.compile(r"""(["'])(\./assets/app\.js)\1""")
STATIC_REL_IMPORT_RE = re.compile(
    r"""(\bfrom\s*)(['"])((?:\./|\.\./)[^'"?\n#]+\.js)\2"""
)


def compute_assets_hash(assets_dir: str, length: int = 10) -> str:
    """Compute a deterministic SHA-256 hex prefix over all files under `assets_dir`."""
    if not os.path.isdir(assets_dir):
        raise SystemExit(f"Missing assets directory: {assets_dir}")

    entries: list[tuple[str, str]] = []
    for root, dirs, filenames in os.walk(assets_dir):
        dirs.sort()
        for name in sorted(filenames):
            full_path = os.path.join(root, name)
            rel_posix = os.path.relpath(full_path, assets_dir).replace("\\", "/")
            entries.append((rel_posix, full_path))

    entries.sort(key=lambda item: item[0])
    if not entries:
        raise SystemExit(f"No files found under assets directory: {assets_dir}")

    hasher = hashlib.sha256()
    for rel_posix, full_path in entries:
        with open(full_path, "rb") as fh:
            payload = fh.read()
        hasher.update(rel_posix.encode("utf-8"))
        hasher.update(b"\0")
        hasher.update(str(len(payload)).encode("ascii"))
        hasher.update(b"\0")
        hasher.update(payload)
        hasher.update(b"\0")

    return hasher.hexdigest()[:length]


def stamp_index_html(html: str, assets_hash: str) -> str:
    """Stamp `./assets/styles.css` and `./assets/app.js` in index.html with `?v=<hash>`."""
    stamped, css_count = INDEX_CSS_RE.subn(rf"\1\2?v={assets_hash}\1", html)
    if css_count < 1:
        raise SystemExit("Failed to stamp ./assets/styles.css in staged index.html")
    stamped, js_count = INDEX_JS_RE.subn(rf"\1\2?v={assets_hash}\1", stamped)
    if js_count < 1:
        raise SystemExit("Failed to stamp ./assets/app.js in staged index.html")
    return stamped


def stamp_js_imports(js_text: str, assets_hash: str) -> tuple[str, int]:
    """Append `?v=<hash>` to static relative `.js` ES module specifiers (`from './...js'`, `from '../...js'`)."""
    return STATIC_REL_IMPORT_RE.subn(rf"\1\2\3?v={assets_hash}\2", js_text)


def stage_site(src_dir: str, out_dir: str) -> dict[str, object]:
    """Stage the static site from `src_dir` into `out_dir` and stamp staged assets."""
    src_abs = os.path.abspath(src_dir)
    out_abs = os.path.abspath(out_dir)

    if out_abs == src_abs or src_abs.startswith(out_abs + os.sep):
        raise SystemExit(f"Refusing to stage into source/ancestor directory: {out_abs}")

    assets_src = os.path.join(src_abs, "assets")
    index_src = os.path.join(src_abs, "index.html")
    cname_src = os.path.join(src_abs, "CNAME")
    llms_src = os.path.join(src_abs, "llms.txt")

    if not os.path.isfile(index_src):
        raise SystemExit(f"Missing root index.html in {src_abs}")
    if not os.path.isdir(assets_src):
        raise SystemExit(f"Missing root assets/ directory in {src_abs}")
    if not os.path.isfile(cname_src):
        raise SystemExit("Missing root CNAME file required for custom domain Pages deploy")
    if not os.path.isfile(llms_src):
        raise SystemExit("Missing root llms.txt file required for AI agent discovery")

    assets_hash = compute_assets_hash(assets_src, length=10)

    if os.path.exists(out_abs):
        shutil.rmtree(out_abs)
    os.makedirs(out_abs, exist_ok=True)

    for entry in sorted(os.listdir(src_abs)):
        if entry in EXCLUDE_TOP or entry.startswith("."):
            continue
        src_path = os.path.join(src_abs, entry)
        if os.path.abspath(src_path) == out_abs:
            continue
        dst_path = os.path.join(out_abs, entry)
        if os.path.isdir(src_path):
            shutil.copytree(src_path, dst_path)
        else:
            shutil.copy2(src_path, dst_path)

    # Explicitly preserve required root discovery / domain / Pages marker files
    shutil.copy2(cname_src, os.path.join(out_abs, "CNAME"))
    shutil.copy2(llms_src, os.path.join(out_abs, "llms.txt"))

    nojekyll_src = os.path.join(src_abs, ".nojekyll")
    nojekyll_dst = os.path.join(out_abs, ".nojekyll")
    if os.path.isfile(nojekyll_src):
        shutil.copy2(nojekyll_src, nojekyll_dst)
    else:
        with open(nojekyll_dst, "wb"):
            pass

    # Stamp staged index.html (never mutating repo working files)
    staged_index = os.path.join(out_abs, "index.html")
    with open(staged_index, "r", encoding="utf-8", newline="") as fh:
        index_html = fh.read()
    stamped_html = stamp_index_html(index_html, assets_hash)
    with open(staged_index, "w", encoding="utf-8", newline="") as fh:
        fh.write(stamped_html)

    # Stamp every staged JS module's static relative ES imports
    staged_assets = os.path.join(out_abs, "assets")
    js_files_scanned = 0
    js_files_rewritten = 0
    imports_stamped = 0

    for root, dirs, filenames in os.walk(staged_assets):
        dirs.sort()
        for name in sorted(filenames):
            if not name.endswith(".js"):
                continue
            js_files_scanned += 1
            js_path = os.path.join(root, name)
            with open(js_path, "r", encoding="utf-8", newline="") as fh:
                original = fh.read()
            updated, count = stamp_js_imports(original, assets_hash)
            if count > 0:
                with open(js_path, "w", encoding="utf-8", newline="") as fh:
                    fh.write(updated)
                js_files_rewritten += 1
                imports_stamped += count

    return {
        "out_dir": out_abs,
        "assets_hash": assets_hash,
        "js_files_scanned": js_files_scanned,
        "js_files_rewritten": js_files_rewritten,
        "imports_stamped": imports_stamped,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Stage static site into output directory with atomic asset ?v=<hash> cache-busting."
    )
    parser.add_argument(
        "--src",
        default=".",
        help="Source repository root directory (default: current directory).",
    )
    parser.add_argument(
        "--out",
        default="_site",
        help="Output directory for staged site (default: _site).",
    )
    args = parser.parse_args(argv)
    summary = stage_site(args.src, args.out)
    print(
        f"[stage_pages] staged={summary['out_dir']} "
        f"assets_hash={summary['assets_hash']} "
        f"js_scanned={summary['js_files_scanned']} "
        f"js_rewritten={summary['js_files_rewritten']} "
        f"imports_stamped={summary['imports_stamped']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
