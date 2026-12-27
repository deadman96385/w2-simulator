"""Bounded text browser documents. Run the network request in a disposable process."""
from html.parser import HTMLParser
import json
from pathlib import Path
import subprocess
import sys
import time
from urllib.parse import urljoin, urlsplit, parse_qs
from urllib.request import HTTPRedirectHandler, Request, build_opener

LIMIT = 512 * 1024
MAX_URL = 2048
MAX_LINES = 800
MAX_BLOCK = 1600


def absolute(url):
    if (not isinstance(url, str) or not url.startswith(('https://', 'http://'))
            or len(url) > MAX_URL or any(c.isspace() or ord(c) < 32 for c in url)):
        raise ValueError('Invalid web address')
    parsed = urlsplit(url)
    if not parsed.hostname or parsed.username is not None or parsed.port == 0:
        raise ValueError('Invalid web address')
    return url


class Redirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return super().redirect_request(req, fp, code, msg, headers, absolute(newurl))


class Page(HTMLParser):
    breaks = {'p', 'div', 'br', 'li', 'section', 'article', 'h1', 'h2', 'h3', 'h4', 'tr', 'hr', 'a'}
    hidden = {'script', 'style', 'svg', 'noscript', 'head', 'template'}

    def __init__(self, url, square=False, contrast=False, large=False):
        super().__init__()
        self.url = absolute(url)
        self.style = square, contrast, large
        self.skip = None
        self.parts = []
        self.link = None
        self.blocks = []
        self.lines = []
        self.offsets = []
        self.cut = self.script = False
        self.display_cut = False

    def flush(self):
        value = ' '.join(''.join(self.parts).split())
        self.parts = []
        if not value:
            return
        if len(value) > MAX_BLOCK or len(self.blocks) >= MAX_LINES:
            self.cut = True
        if len(self.blocks) < MAX_LINES:
            self.blocks.append((value[:MAX_BLOCK], self.link))

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'noscript'):
            self.script = True
        if self.skip:
            return
        if tag in self.hidden:
            self.skip = tag
            return
        if tag in self.breaks:
            self.flush()
        if tag == 'a':
            self.link = None
            href = dict(attrs).get('href')
            if href and not href.startswith('#'):
                try:
                    link = urljoin(self.url, href)
                    if urlsplit(link).hostname in ('duckduckgo.com', 'html.duckduckgo.com'):
                        link = parse_qs(urlsplit(link).query).get('uddg', [link])[0]
                    self.link = absolute(link)
                except ValueError:
                    pass
        if tag == 'img':
            self.parts.append(dict(attrs).get('alt') or '')

    def handle_endtag(self, tag):
        if self.skip:
            if tag == self.skip:
                self.skip = None
            return
        if tag in self.breaks:
            self.flush()
        if tag == 'a':
            self.link = None

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)

    def close(self):
        super().close()
        self.flush()
        self.reflow(*self.style)

    def reflow(self, square, contrast, large):
        # The network child never lays out a page. Keep Pillow and the
        # grapheme engine out of its startup and memory footprint.
        from w2_art import face
        from w2_text import measured_lines
        self.style = square, contrast, large
        self.lines, self.offsets = [], []
        self.display_cut = False
        metrics = {
            True: (360 if square else 278, face(21 if large else 18).font_variant()),
            False: (352 if square else 303, face(23 if large else 19, contrast).font_variant()),
        }
        for index, (value, link) in enumerate(self.blocks):
            width, font = metrics[bool(link)]
            for start, line in measured_lines(value, width, font.getlength):
                if len(self.lines) == MAX_LINES:
                    self.display_cut = True
                    return
                self.lines.append((line, link))
                self.offsets.append((index, start))
        if not self.lines:
            self.lines = [('Scripts disabled' if self.script else 'No readable text', None)]
            self.offsets = [(0, 0)]

    def snapshot(self):
        return dict(blocks=self.blocks, cut=self.cut, script=self.script, url=self.url)

    @classmethod
    def restore(cls, data, style=None):
        page = cls(data['url'])
        rows = data['blocks']
        if (not isinstance(rows, list) or len(rows) > MAX_LINES
                or type(data['cut']) is not bool or type(data['script']) is not bool):
            raise ValueError('Invalid document')
        for row in rows:
            if not isinstance(row, (tuple, list)) or len(row) != 2:
                raise ValueError('Invalid paragraph')
            value, link = row
            if not isinstance(value, str) or len(value) > MAX_BLOCK:
                raise ValueError('Invalid text')
            page.blocks.append((value, None if link is None else absolute(link)))
        page.cut, page.script = data['cut'], data['script']
        if style:
            page.reflow(*style)
        return page


def download(url):
    request = Request(absolute(url), headers={'User-Agent': 'W2/1.0 (postmarketOS)'})
    with build_opener(Redirect).open(request, timeout=7) as response:
        page = Page(response.geturl())
        mime = response.headers.get_content_type()
        if mime not in ('text/plain', 'text/html', 'application/xhtml+xml'):
            raise ValueError('Unsupported content')
        data = response.read(LIMIT + 1)
        page.cut = len(data) > LIMIT
        try:
            body = data[:LIMIT].decode(response.headers.get_content_charset() or 'utf8', 'replace')
        except (LookupError, UnicodeError):
            body = data[:LIMIT].decode('utf8', 'replace')
        if mime == 'text/plain' and response.headers.get('Content-Type'):
            for line in body.splitlines():
                page.handle_data(line)
                page.flush()
                if len(page.blocks) == MAX_LINES:
                    page.cut = True
                    break
        else:
            page.feed(body)
            HTMLParser.close(page)
            page.flush()
        return page.snapshot()


def load(url, square=False, contrast=False, large=False, cancel=None):
    # A blocked resolver or slow body must also stop on Back. Never place a URL
    # in argv, inherited shell output or a traceback.
    payload = absolute(url).encode()
    deadline = time.monotonic() + 14
    with subprocess.Popen([sys.executable, '-B', str(Path(__file__).resolve())],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as child:
        try:
            while time.monotonic() < deadline and not (cancel and cancel.is_set()):
                try:
                    raw, _ = child.communicate(payload, timeout=.12)
                except subprocess.TimeoutExpired:
                    payload = None
                    continue
                if child.returncode or not raw:
                    return None
                return Page.restore(json.loads(raw), (square, contrast, large))
            return None
        finally:
            if child.poll() is None:
                child.kill()


if __name__ == '__main__':
    try:
        print(json.dumps(download(sys.stdin.buffer.read().decode()), ensure_ascii=False))
    except Exception:
        sys.exit(1)
