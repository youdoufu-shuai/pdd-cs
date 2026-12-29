"""检查仓库首页在 GitHub 渲染时需要的相对链接和版本标识。"""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pytest

from pdd_cs import __version__

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("doc", ["README.md", "docs/beginner.md", "docs/upgrade-2.3.md"])
def test_document_local_links_and_previews_exist(doc):
    source = ROOT / doc
    text = source.read_text(encoding="utf-8")
    targets = re.findall(r'\]\(([^)\s]+)\)|(?:src|href)="([^"]+)"', text)
    assert targets
    for md, html in targets:
        link = urlsplit(md or html)
        if link.scheme or link.netloc:
            continue
        if link.path:
            path = (source.parent / unquote(link.path)).resolve()
            assert path.is_relative_to(ROOT) and path.is_file(), link.path
            if path.suffix == ".png":
                assert path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"), path
        elif link.fragment:
            assert f"## {unquote(link.fragment)}\n" in text


def test_readme_version_and_walkthrough_are_in_sync():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert f"v{__version__}" in readme
    assert "python -m pdd_cs demo" in readme
    assert "bash start.sh --demo" in readme
    assert "DEMO-2876" in readme and "DEMO-2876" in (
        ROOT / "pdd_cs" / "demo" / "session.py"
    ).read_text(encoding="utf-8")
