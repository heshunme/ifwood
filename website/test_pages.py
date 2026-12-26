"""Check the site at a project subpath, including the fallback without JavaScript."""

from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

import pytest

from .build import ASSETS, SITE, build
from .ferry import readings


class Page(HTMLParser):
    def __init__(self, source: str):
        super().__init__()
        self.links: list[str] = []
        self.ids: list[str] = []
        self.choices: dict[str, list[str]] = {"passenger": [], "limit": []}
        self.results: list[tuple[str, str]] = []
        self.feed(source)
        self.close()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        fields = dict(attrs)
        if anchor := fields.get("id"):
            self.ids.append(anchor)
        if link := fields.get("href") or fields.get("src"):
            self.links.append(link)
        if tag == "input":
            self.choices[fields["name"]].append(fields["value"])
        if fields.get("class") == "reading":
            self.results.append((fields["data-passenger"], fields["data-limit"]))


def test_ferry_choices_and_scope() -> None:
    rows = {(r.passenger, r.limit): r for r in readings()}
    assert len(rows) == 6
    for passenger, other in (("阿禾", "云舟"), ("云舟", "阿禾")):
        assert rows[passenger, 2].title == f"{other}必须留下守灯。"
        assert rows[passenger, 3].title == f"{other}不一定要守灯。"
    assert "不能一起走" in rows["还没选", 2].reason
    assert "第三个人" in rows["还没选", 3].reason


def test_build_is_static_and_links_resolve_under_project_path(tmp_path: Path) -> None:
    build(tmp_path)
    first = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    assert set(first) == {"index.html", "manual.html", *ASSETS}
    build(tmp_path)
    assert first == {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    pages = {name: Page(first[name].decode()) for name in ("index.html", "manual.html")}
    home = pages["index.html"]
    assert Counter(home.results) == Counter(
        (passenger, limit)
        for passenger in home.choices["passenger"]
        for limit in home.choices["limit"]
    )
    assert len(home.results) == 6
    for name, page in pages.items():
        assert len(page.ids) == len(set(page.ids))
        for link in page.links:
            if link.startswith("https://"):
                continue
            target = urlsplit(urljoin(SITE + name, link))
            assert target.path.startswith(urlsplit(SITE).path)
            path = target.path.removeprefix(urlsplit(SITE).path) or "index.html"
            assert path in first
            if target.fragment:
                assert unquote(target.fragment) in pages[path].ids


def test_refuses_to_deploy_extra_files(tmp_path: Path) -> None:
    (tmp_path / "notes.txt").write_text("not for publication", encoding="utf-8")
    with pytest.raises(ValueError, match="Unexpected file"):
        build(tmp_path)
