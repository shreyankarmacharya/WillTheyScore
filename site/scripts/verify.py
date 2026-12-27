"""Check the complete static link graph and write the production release manifest."""
from hashlib import sha256
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
from urllib.parse import urljoin, urlsplit
from xml.etree import ElementTree

SITE = Path(__file__).resolve().parents[1]
DIST = SITE / "dist"


def material_hash(html):
    # Observation-only refreshes and changes to styling are not indexing events.
    visible = re.sub(r'<(?:style|script)\b[^>]*>.*?</(?:style|script)>', '', html, flags=re.S)
    visible = re.sub(r'<time data-observed[^>]*>.*?</time>', '', visible)
    return sha256(visible.encode()).hexdigest()


class Page(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.ids, self.links, self.canonicals, self.meta = set(), [], [], {}
        self.headings = 0
        self.forecasts = {}
        self.forecast = None
        self.figure = False
        self.schema = []
        self.jsonld = False
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if "data-forecast" in attrs:
            self.forecast = attrs["data-forecast"]
        if self.forecast and attrs.get("class") == "probability-value":
            self.figure = True
        if "id" in attrs:
            assert attrs["id"] not in self.ids, f'Duplicate id {attrs["id"]}'
            self.ids.add(attrs["id"])
        if tag == "a":
            self.links.append(attrs["href"])
        elif tag == "h1":
            self.headings += 1
        elif tag == "link" and attrs.get("rel") == "canonical":
            self.canonicals.append(attrs["href"])
        elif tag == "meta":
            self.meta[attrs.get("property", attrs.get("name"))] = attrs.get("content")
        elif tag == "script":
            self.jsonld = attrs.get("type") == "application/ld+json"

    def handle_data(self, text):
        if self.figure and text.strip():
            assert self.forecast not in self.forecasts and re.fullmatch(r"\d+\.\d%", text.strip()), text
            self.forecasts[self.forecast] = float(text.strip().rstrip("%"))
            self.forecast, self.figure = None, False
        if self.jsonld:
            self.schema.extend(json.loads(text)["@graph"])

    def handle_endtag(self, tag):
        if tag == "script":
            self.jsonld = False


def verify():
    data = json.loads((SITE / "src/data/site.json").read_text())
    preview = os.environ.get("VERCEL_ENV") == "preview"
    sitemap = [e.text for e in ElementTree.parse(DIST / "sitemap.xml").iterfind(".//{*}loc")]
    root = (DIST / "robots.txt").read_text().split("Sitemap: ")[1].strip().removesuffix("sitemap.xml")
    assert root.startswith("https://") and root.endswith("/")
    pages, hashes = {}, {}
    profiles = {f'/players/{p["slug"]}/': p for p in data["players"]}
    assert len(profiles) == len({p["code"] for p in profiles.values()}) == data["featuredCount"]
    expected = {}
    for week in data["weeks"]:
        for row in week["forecasts"]:
            identity = f'{week["number"]}-{row["code"]}-{row["fixture"]}'
            expected[identity] = row["probability"] * 100
    for path in DIST.rglob("index.html"):
        route = "/" if path.parent == DIST else f"/{path.parent.relative_to(DIST)}/"
        url = urljoin(root, route)
        html = path.read_text()
        page = Page(html)
        assert page.headings == 1 and page.canonicals == [url] and page.meta["og:url"] == url, route
        assert page.meta["description"] == page.meta["og:description"] == page.meta["twitter:description"]
        assert page.schema[0]["url"] == url and page.meta["og:title"] == page.schema[0]["name"]
        assert ("noindex" in page.meta.get("robots", "")) == preview
        assert page.schema[1]["@type"] == ("WebSite" if route == "/" else "BreadcrumbList")
        if route != "/":
            assert page.schema[1]["itemListElement"][-1]["item"] == url
        assert 'href="/icon.png"' in html and "undefined" not in html and "NaN%" not in html
        for identity, shown in page.forecasts.items():
            assert abs(shown - expected[identity]) <= 0.05000001, (url, identity, shown)
        if route == "/":
            visible = sum(r["availability"] not in ("no_match", "no_forecast", "departed")
                          for week in data["forecast"]["gameweeks"] for r in week["forecasts"])
            assert len(page.forecasts) == visible
        elif route.startswith("/gameweeks/"):
            assert set(page.forecasts) == {k for k in expected if k.split("-")[0] == route.split("/")[-2]}
        elif route.startswith("/players/"):
            player = profiles[route]
            person = page.schema[0]["about"]
            assert person["@type"] == "Person" and person["name"] == player["name"], route
            assert person.get("alternateName", []) == player["alternateNames"], route
            assert player["name"] in page.meta["og:title"] and player["name"] in page.meta["description"], route
            history = {k for k in expected if k.split("-")[1] == player["code"]}
            assert history and page.forecasts.keys() == history, route
        pages[route] = page
        hashes[url] = material_hash(html)
    assert set(sitemap) == (set() if preview else set(hashes)) and len(sitemap) == len(set(sitemap))
    assert {"forecasts", "results", "method"} <= pages["/"].ids
    assert profiles.keys() <= pages.keys(), "Missing player page"
    for route in ("/", f'/archive/{data["seasonId"]}/'):
        assert profiles.keys() <= set(pages[route].links), f"Missing player link on {route}"
    reachable = {"/"}
    pending = ["/"]
    while pending:
        route = pending.pop()
        for link in pages[route].links:
            target = urlsplit(urljoin(urljoin(root, route), link))
            if target.netloc != urlsplit(root).netloc:
                continue
            assert target.path in pages and not target.query, (route, link)
            assert not target.fragment or target.fragment in pages[target.path].ids, (route, link)
            if target.path not in reachable:
                reachable.add(target.path)
                pending.append(target.path)
    assert reachable == pages.keys(), "Orphaned page"
    for file in (SITE / "public").glob("google*.html"):
        assert (DIST / file.name).read_bytes() == file.read_bytes()
    if not preview:
        key = os.environ.get("INDEXNOW_KEY")
        if key:
            assert re.fullmatch("[a-zA-Z0-9-]{8,128}", key)
            (DIST / f"{key}.txt").write_text(key)
        manifest = {"origin": root, "pages": hashes, "revision": os.environ.get("VERCEL_GIT_COMMIT_SHA"),
                    "state": data["state"], "expires": data["expires"], "issuedAt": data["forecast"]["issuedAt"],
                    "issueCutoff": data["forecast"]["cutoff"]}
        (DIST / "publication.json").write_text(json.dumps(manifest, sort_keys=True) + "\n")
    print(f"Verified {len(pages)} pages, rendered probabilities, all anchors, social metadata, structured data and sitemap.")


if __name__ == "__main__":
    verify()
