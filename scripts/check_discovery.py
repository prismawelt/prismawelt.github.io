#!/usr/bin/env python3
"""Check generated metadata, translation links, feeds and comment mapping."""
import datetime
import json
from html.parser import HTMLParser
from pathlib import Path
import re
import sys
from urllib.parse import unquote, urljoin, urlsplit
from urllib.robotparser import RobotFileParser
import xml.etree.ElementTree as ET

BASE = "https://prismawelt.github.io"
LANGUAGES = ("ko", "en", "ja")


class Page(HTMLParser):
    def __init__(self, path):
        super().__init__(convert_charrefs=True)
        self.meta, self.links, self.comments, self.schemas = {}, [], [], []
        self.headings, self.anchors, self.toc_targets = [], [], []
        self.in_toc = False
        self.body_divs = 0
        self.article_images = {}
        self.in_title = False
        self.title = ""
        self.http_equiv = {}
        self.lang, self.in_schema, self.schema = None, False, ""
        self.feed(path.read_text(encoding="utf-8"))

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "html":
            self.lang = attrs.get("lang")
        if tag == "title":
            self.in_title = True
        if tag == "img" and self.body_divs and attrs.get("src", "").startswith("/assets/"):
            self.article_images[urljoin(BASE, attrs["src"])] = attrs.get("alt", "")
        if tag == "meta":
            self.meta[attrs.get("name", attrs.get("property"))] = attrs.get("content")
        if tag == "meta" and "http-equiv" in attrs:
            self.http_equiv[attrs["http-equiv"]] = attrs.get("content")
        if tag == "div" and (self.body_divs or "detail-body" in attrs.get("class", "").split()):
            self.body_divs += 1
        if self.body_divs and tag in {"h2", "h3", "h4", "h5", "h6"} and attrs.get("id"):
            self.headings.append((tag, attrs["id"]))
        if tag == "nav" and "article-toc" in attrs.get("class", "").split():
            self.in_toc = True
        if tag == "a" and attrs.get("href"):
            self.anchors.append(attrs["href"])
            if self.in_toc:
                self.toc_targets.append(unquote(attrs["href"]))
        if tag == "link":
            self.links.append(attrs)
        if "data-comments" in attrs:
            self.comments.append(attrs)
        if tag == "script" and attrs.get("type") == "application/ld+json":
            self.in_schema, self.schema = True, ""

    def handle_data(self, text):
        if self.in_title:
            self.title += text
        if self.in_schema:
            self.schema += text

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        if tag == "nav":
            self.in_toc = False
        if tag == "div" and self.body_divs:
            self.body_divs -= 1
        if tag == "script" and self.in_schema:
            self.schemas.append(json.loads(self.schema))
            self.in_schema = False

    def canonical(self):
        links = [link["href"] for link in self.links if link.get("rel") == "canonical"]
        assert len(links) == 1
        return links[0]

    def alternates(self):
        return {link["hreflang"]: link["href"] for link in self.links if "hreflang" in link}


def check(site):
    def local(url):
        parts = urlsplit(url)
        assert parts.scheme == "https" and parts.netloc == "prismawelt.github.io", url
        path = site / unquote(parts.path).lstrip("/")
        return path / "index.html" if path.is_dir() else path

    pages = {}
    articles = {lang: [] for lang in LANGUAGES}
    for lang in LANGUAGES:
        for path in (site / lang).rglob("*.html"):
            page = Page(path)
            assert page.lang == lang, path
            canonical = page.canonical()
            assert local(canonical) == path, (path, canonical)
            assert page.meta.get("description"), path
            assert page.meta.get("og:url") == canonical, path
            assert page.meta.get("og:description") == page.meta["description"], path
            assert page.title.endswith(" — prismawelt"), path
            directives = {value.strip().lower() for value in page.meta.get("robots", "").split(",")}
            assert not directives.intersection({"noindex", "none", "nosnippet", "max-snippet:0"}), path
            assert "max-image-preview:large" in page.meta.get("robots", ""), path
            assert len(page.schemas) == 1, path
            graph = page.schemas[0]["@graph"]
            webpage, = (node for node in graph if node["@type"] in ("WebPage", "ProfilePage", "CollectionPage"))
            assert webpage["name"] and page.meta.get("twitter:title") == webpage["name"], path
            entries = [entry for entry in graph if entry["@type"] in ("Article", "BlogPosting")]
            for entry in entries:
                assert page.title == f"{entry['headline']} — prismawelt", path
                assert page.toc_targets == ["#" + anchor for _, anchor in page.headings], path
                assert entry["url"] == canonical and entry["inLanguage"] == lang
                datetime.date.fromisoformat(entry["datePublished"])
                modified = datetime.datetime.fromisoformat(entry["dateModified"])
                assert modified.tzinfo is not None
                assert len(page.comments) == 1, path
                comments = page.comments[0]
                assert comments["data-term"] == urlsplit(page.alternates()["ko"]).path
                assert comments["data-language"] == lang
                assert comments["data-repo"] == "prismawelt/prismawelt.github.io"
                assert comments["data-category-id"].startswith("DIC_")
                if lang != "ko":
                    assert entry["translationOfWork"]["url"] == page.alternates()["ko"]
                assert entry["description"] == page.meta["description"], path
                for image in entry.get("image", []):
                    assert image in page.article_images, (path, image)
                    assert page.meta.get("og:image") == image, path
                    assert page.meta.get("og:image:alt") == page.article_images[image], path
                articles[lang].append(canonical)
            for thesis in (node for node in graph if node["@type"] == "Thesis"):
                pdf = thesis["url"]
                assert page.meta["citation_title"] == thesis["name"]
                assert page.meta["citation_pdf_url"] == pdf and local(pdf).is_file()
                assert urlsplit(pdf).path in page.anchors
                assert page.meta["citation_publication_date"].replace("/", "-") == thesis["datePublished"]
            if not entries:
                assert not page.comments, path
            pages[canonical] = page

    for url, page in pages.items():
        alts = page.alternates()
        assert set(alts) == {*LANGUAGES, "x-default"}, url
        assert alts["x-default"] == alts["ko"], url
        for lang in LANGUAGES:
            assert alts[lang] in pages, (url, lang)
            assert pages[alts[lang]].alternates() == alts, url

    article_urls = {url for urls in articles.values() for url in urls}
    # A crawler following the links readers use should reach each language's
    # articles by way of the matching home and section pages.
    for lang, urls in articles.items():
        assert len({pages[url].title for url in urls}) == len(urls), lang
        assert len({pages[url].meta["description"] for url in urls}) == len(urls), lang
        for url in urls:
            page = pages[url]
            graph = page.schemas[0]["@graph"]
            trail, = (node for node in graph if node["@type"] == "BreadcrumbList")
            web, = (node for node in graph if node["@type"] == "WebPage")
            assert web["breadcrumb"]["@id"] == trail["@id"], url
            steps = trail["itemListElement"]
            assert [step["position"] for step in steps] == [1, 2, 3], url
            assert steps[0]["item"] == f"{BASE}/{lang}/" and steps[-1]["item"] == url, url
            for parent, child in zip(steps, steps[1:]):
                source = parent["item"]
                assert pages[source].lang == lang and parent["name"], source
                assert child["item"] in {urljoin(source, ref) for ref in pages[source].anchors}, child

    for url, page in pages.items():
        for node in page.schemas[0]["@graph"]:
            if node["@type"] == "CollectionPage":
                cards = [urljoin(url, href) for href in page.anchors if urljoin(url, href) in article_urls]
                items = node["mainEntity"]["itemListElement"]
                assert node["mainEntity"]["numberOfItems"] == len(cards), url
                assert [item["url"] for item in items] == cards, url

    root = Page(site / "index.html")
    assert root.canonical() == BASE + "/ko/"
    assert root.http_equiv.get("refresh") == "0; url=/ko/"

    sitemap = ET.parse(site / "sitemap.xml")
    namespace = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9",
                 "image": "http://www.google.com/schemas/sitemap-image/1.1"}
    locations = [node.text for node in sitemap.findall("s:url/s:loc", namespace)]
    assert len(locations) == len(set(locations))
    assert set(pages).issubset(locations)
    for url in locations:
        assert local(url).is_file(), url
    for node in sitemap.findall("s:url", namespace):
        url = node.findtext("s:loc", namespaces=namespace)
        if url in article_urls:
            images = [loc.text for loc in node.findall("image:image/image:loc", namespace)]
            assert len(images) == len(set(images)) and set(images) == set(pages[url].article_images), url
            for image in images:
                assert local(image).is_file(), image
    for modified in sitemap.findall("s:url/s:lastmod", namespace):
        datetime.datetime.fromisoformat(modified.text)

    atom = {"a": "http://www.w3.org/2005/Atom"}
    for lang in LANGUAGES:
        feed = ET.parse(site / lang / "feed.xml")
        entries = feed.findall("a:entry", atom)
        assert {entry.find("a:id", atom).text for entry in entries} == set(articles[lang])
        for entry in entries:
            url = entry.findtext("a:id", namespaces=atom)
            assert entry.get("{http://www.w3.org/XML/1998/namespace}base") == url
            alternates = {link.get("hreflang"): link.get("href") for link in entry.findall("a:link", atom)
                          if link.get("rel") == "alternate"}
            assert alternates == {lang: href for lang, href in pages[url].alternates().items()
                                  if lang != "x-default"}
            assert entry.find("a:content", atom).text
            datetime.datetime.fromisoformat(entry.find("a:updated", atom).text)
    index = (site / "llms.txt").read_text()
    for urls in articles.values():
        for url in urls:
            assert url in index, url
    section_urls = {unquote(link) for link in re.findall(r"^  - .*?\]\((https://[^)]+)\)$", index, re.MULTILINE)}
    assert section_urls == {url + "#" + anchor for url in article_urls
                            for tag, anchor in pages[url].headings if tag == "h2"}
    robots = (site / "robots.txt").read_text()
    policy = RobotFileParser()
    policy.parse(robots.splitlines())
    assert BASE + "/sitemap.xml" in (policy.site_maps() or [])
    for agent in ("OAI-SearchBot", "Claude-SearchBot", "PerplexityBot", "Googlebot", "bingbot"):
        assert all(policy.can_fetch(agent, url) for url in article_urls), agent
    for excluded in ("scripts", "tests", "Gemfile", "Gemfile.lock"):
        assert not (site / excluded).exists(), excluded
    print(f"PASS: {len(pages)} pages, {sum(map(len, articles.values()))} articles, "
          f"{len(locations)} sitemap URLs, 3 feeds, AI index, shared comment mappings")


if __name__ == "__main__":
    check(Path(sys.argv[1] if len(sys.argv) > 1 else "_site").resolve())
