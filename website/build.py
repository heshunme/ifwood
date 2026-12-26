"""Build Ifwood's static Pages site, without a web server or model access."""

import re
from html import escape
from pathlib import Path
from string import Template

from markdown_it import MarkdownIt

from .ferry import readings

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
REPO = "https://github.com/heshunme/ifwood"
SITE = "https://heshunme.github.io/ifwood/"
ASSETS = ("ifwood.css", "ifwood.js", "harbour.svg", "sprig.svg")


def template(name: str, **values: str) -> str:
    return Template((HERE / name).read_text(encoding="utf-8")).substitute(repo=REPO, **values)


def homepage() -> str:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    commands = re.findall(r"^```bash\n(.*?)^```", readme, re.M | re.S)[0].strip()
    if "examples/last_ferry.py" not in commands:
        raise ValueError("The first README example should be the ferry")
    results = []
    for row in readings():
        label = f"{row.passenger}上船" if row.passenger != "还没选" else "还没选乘客"
        results.append(
            f'<div class="reading" data-passenger="{escape(row.passenger)}" data-limit="{row.limit}">'
            f'<span class="case">{escape(label)} · 最多 {row.limit} 人</span>'
            f'<p class="verdict">{escape(row.title)}</p><p>{escape(row.reason)}</p></div>'
        )
    return template("home.html", commands=escape(commands), readings="\n".join(results))


def manual() -> str:
    md = MarkdownIt("commonmark", {"html": False}).enable("table")
    tokens = md.parse((ROOT / "MANUAL.md").read_text(encoding="utf-8"))
    anchors = set()
    chapters = []
    for index, token in enumerate(tokens):
        if token.type != "heading_open":
            continue
        title = tokens[index + 1].content
        slug = "".join(c for c in title.lower() if c.isalnum() or c in " -_").replace(" ", "-")
        if not slug or slug in anchors:
            raise ValueError(f"Missing or duplicate manual heading ID for {title}")
        anchors.add(slug)
        token.attrSet("id", slug)
        if token.tag == "h2":
            chapters.append(f'<li><a href="#{slug}">{escape(title)}</a></li>')
    return (
        '<nav class="contents" aria-label="手册目录"><strong>作者手册</strong>'
        f'<ol>{"".join(chapters)}</ol><a href="#content">回到页首 ↑</a></nav>'
        f'<article class="prose">{md.renderer.render(tokens, md.options, {})}'
        '<p><a href="#content">回到手册目录 ↑</a></p></article>'
    )


def build(output: Path) -> None:
    pages = {
        "index.html": template(
            "base.html",
            view="home",
            title="Ifwood · 若木",
            summary="若木是供作者和 AI 助手在本地构建架空世界的工具。改一条规则，看看哪些情节可能发生，哪些结局已经注定。",
            url=SITE,
            content=homepage(),
            manual_current="",
        ),
        "manual.html": template(
            "base.html",
            view="manual",
            title="作者手册 · Ifwood 若木",
            summary="从第一个王国开始，学习如何写下规则、推演剧情、核对证据和保留世界的不同版本。",
            url=SITE + "manual.html",
            content=manual(),
            manual_current=' aria-current="page"',
        ),
    }
    output.mkdir(parents=True, exist_ok=True)
    files = {name: html.encode() for name, html in pages.items()}
    files.update({name: (HERE / name).read_bytes() for name in ASSETS})
    # The deploy job uploads this entire folder. Never include extra files such as local worlds.
    for item in output.iterdir():
        if item.is_symlink() or not item.is_file() or item.name not in files:
            raise ValueError(f"Unexpected file in site output: {item.name}")
    for name, data in files.items():
        (output / name).write_bytes(data)


if __name__ == "__main__":
    build(ROOT / "build" / "pages")
