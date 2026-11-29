"""The page loads only same-origin assets and keeps to the CSP (WP-05, spec 4.1/7).

CSP is `default-src 'self'`: no inline scripts, no inline styles, no event
handler attributes, no external URLs. Data is written with textContent only.
"""

import os
import re
import unittest
from html.parser import HTMLParser

STATIC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "ai_agent_monitoring", "static")
PAGE_FILES = ("app.js", "store.js", "app.css")


def read(name):
    with open(os.path.join(STATIC, name), encoding="utf-8") as fh:
        return fh.read()


class _Collector(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = []
        self.inline_scripts = 0
        self.style_tags = 0
        self.style_attrs = []
        self.handler_attrs = []
        self.scripts = []
        self._in_script = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        for name, value in attrs:
            if name in ("src", "href", "action", "poster", "data") and value is not None:
                self.urls.append(value)
            if name == "style":
                self.style_attrs.append(tag)
            if name.startswith("on"):
                self.handler_attrs.append(name)
        if tag == "script":
            self._in_script = True
            self.scripts.append(a)
        if tag == "style":
            self.style_tags += 1

    def handle_endtag(self, tag):
        if tag == "script":
            self._in_script = False

    def handle_data(self, data):
        if self._in_script and data.strip():
            self.inline_scripts += 1


class StaticPageTest(unittest.TestCase):
    def setUp(self):
        self.page = _Collector()
        self.page.feed(read("index.html"))

    def test_only_same_origin_root_relative_urls(self):
        self.assertTrue(self.page.urls)
        for url in self.page.urls:
            self.assertTrue(url.startswith("/") and not url.startswith("//"), url)
            self.assertNotIn(":", url, url)

    def test_expected_assets_referenced(self):
        self.assertEqual(sorted(self.page.urls), ["/app.css", "/app.js", "/favicon.svg", "/map.js"])

    def test_favicon_and_header_mark_match_logo_master(self):
        # WP-12: same circles and handover lines as assets/logo.svg (shape unchanged).
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "assets", "logo.svg"), encoding="utf-8") as fh:
            master = fh.read()

        def parts(text):
            return (re.findall(r"<circle [^>]*>", text), re.findall(r"<path [^>]*>", text))

        want = parts(master)
        self.assertEqual(len(want[0]), 7)
        self.assertEqual(parts(read("favicon.svg")), want)
        page = read("index.html")
        mark = page[page.index('<svg class="brand-mark"'):page.index("</svg>")]
        circles, paths = parts(mark)
        norm = lambda tags: [t.replace("/>", ">").replace(" >", ">") for t in tags]
        self.assertEqual(norm(circles), norm(want[0]))
        self.assertEqual(norm(paths), norm(want[1]))
        self.assertIn('aria-hidden="true"', mark)

    def test_map_is_classic_script_before_app_module(self):
        srcs = [(s.get("src"), s.get("type")) for s in self.page.scripts]
        self.assertEqual(srcs, [("/map.js", None), ("/app.js", "module")])

    def test_no_inline_script_style_or_handlers(self):
        self.assertEqual(self.page.inline_scripts, 0)
        self.assertEqual(self.page.style_tags, 0)
        self.assertEqual(self.page.style_attrs, [])
        self.assertEqual(self.page.handler_attrs, [])

    def test_assets_load_nothing_external(self):
        for name in PAGE_FILES:
            text = read(name)
            self.assertIsNone(re.search(r"https?://|//[a-z0-9.-]+\.[a-z]{2,}/", text, re.I), name)
            self.assertNotIn("@import", text, name)
            self.assertNotIn("url(", text, name)

    def test_module_imports_are_relative(self):
        for name in ("app.js", "store.js"):
            for spec in re.findall(r"""^\s*import\b[^'"]*['"]([^'"]+)['"]""", read(name), re.M):
                self.assertTrue(spec.startswith("./"), (name, spec))
            self.assertNotIn("import(", read(name), name)

    def test_no_html_injection_or_eval(self):
        for name in ("app.js", "store.js"):
            text = read(name)
            for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
                self.assertNotIn(bad, text, (name, bad))

    def test_api_calls_send_the_token_header(self):
        app = read("app.js")
        store = read("store.js")
        self.assertIn("'X-Token'", app)
        self.assertIn("'X-Token'", store)
        self.assertIn("history.replaceState", app)

    def test_copy_has_no_em_dash(self):
        for name in ("index.html",) + PAGE_FILES:
            self.assertNotIn("—", read(name), name)


if __name__ == "__main__":
    unittest.main()
