"""Exercise the built site through a real browser under a Pages-style URL."""
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sys
import threading
from urllib.parse import urlsplit

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    raise SystemExit('Install Playwright and Chromium as described in README.md')

ROOT = Path(__file__).resolve().parents[2]
SITE = ROOT / 'build/w2-browser'
sys.path.insert(0, str(ROOT / 'boards/mainline/postmarketos'))
from w2_registry import GROUPS, INTERNAL


class Handler(SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def do_GET(self):
        prefix = '/w2-simulator/'
        if not self.path.startswith(prefix):
            self.send_error(404)
            return
        self.path = self.path[len(prefix)-1:]
        super().do_GET()


def check_phones(page, tap, expect):
    from playwright.sync_api import expect as verify

    page.set_viewport_size({'width': 1360, 'height': 850})
    page.click('[data-client=w2]')
    link = page.frame_locator('#linkFrame')
    link.locator('#connect').click()
    verify(link.locator('#charge')).to_have_text('78%')
    page.click('[data-client=watch]')
    verify(page.locator('#controls')).to_be_visible()
    verify(page.locator('[data-client=w2]')).to_have_class('connected')
    page.click('[data-client=w2]')
    verify(link.locator('#state')).to_have_text('Connected')
    def tab(name):
        link.locator(f'#tabs [data-group="{name}"]').click()

    tab('Share')
    link.locator('#sendTest').click()
    verify(link.locator('#state')).to_have_text('Delivered to W2')
    tab('Watch')
    link.locator('#goApps').click()
    link.locator('#app2').click(timeout=5000)
    expect('calc')
    link.locator('#back').click()
    link.locator('#goSettings').click()
    verify(link.locator('#designStatus')).to_contain_text('Loaded')
    link.locator('#designAccent').select_option(index=2)
    link.locator('#designSend').click()
    verify(link.locator('#designStatus')).to_have_text('Applied on W2.')
    expect('home')
    link.locator('#designLoad').click()
    verify(link.locator('#designStatus')).to_contain_text('Loaded')
    assert link.locator('#designAccent').evaluate('el => el.selectedIndex') == 2
    link.locator('#sectionChoice').select_option('4')
    verify(link.locator('#designSettings')).to_be_visible()
    timeout = link.locator('#designSettings select').first
    timeout.select_option(index=(timeout.evaluate('el => el.selectedIndex') + 1) % 3)
    link.locator('#designSend').click()
    verify(link.locator('#designStatus')).to_have_text('Applied on W2.')
    tab('Watch')
    link.locator('#goLive').click()
    link.locator('#receiveShot').click()
    verify(link.locator('#shotStatus')).to_contain_text('Live', timeout=12000)
    assert link.locator('#shotImage').evaluate('el => el.naturalWidth') == 400
    link.locator('#freeze').click()
    verify(link.locator('#shotSave')).to_be_visible(timeout=6000)
    tab('Files')
    link.locator('#goBackup').click()
    link.locator('#receiveBackup').click()
    verify(link.locator('#shotImage')).to_be_hidden()
    verify(link.locator('#backupStatus')).to_contain_text('Preferences', timeout=10000)
    link.locator('#backupChoice').select_option('Contacts')
    link.locator('#receiveBackup').click()
    verify(link.locator('#backupStatus')).to_contain_text('Contacts')
    verify(link.locator('#saveBackup')).to_be_visible()
    with page.expect_download() as download:
        link.locator('#saveBackup').click()
    assert download.value.suggested_filename.startswith('W2-Contacts-')
    link.locator('#confirmBackup').click()
    verify(link.locator('#backupStatus')).to_have_text('Backup received.')
    tab('Share')
    link.locator('#sections [data-page=turnPanel]').click()
    link.locator('#cue').click()
    verify(link.locator('#delivery')).to_have_text('Sent to watch.')
    expect('phoneturn')
    tab('Watch')
    link.locator('#goClock').click()
    link.locator('#snapshot').click()
    expect('phonetime')
    tab('Files')
    link.locator('#file').set_input_files({'name': 'trail.txt', 'mimeType': 'text/plain',
                                          'buffer': b'Take the trail to the left.'})
    link.locator('#offer').click()
    verify(link.locator('#transfer')).to_contain_text('Saved on watch', timeout=10000)
    expect('phonefile')
    tab('Watch')
    link.locator('#goFind').click()
    link.locator('#locate').click()
    verify(link.locator('#locator')).to_contain_text('Watch confirmed')
    link.locator('#stopFind').click()
    verify(link.locator('#allowPhone')).to_be_enabled()
    link.locator('#allowPhone').click()
    verify(link.locator('#locator')).to_contain_text('Here I am')
    link.locator('#stopFind').click()
    print('W2 Link - direct app launch, settings, live view, backup, turns, time, file and Find passed')

    page.click('[data-client=gb]')
    verify(link.locator('#state')).to_have_text('Disconnected')
    page.click('#gbConnect')
    verify(page.locator('#gbBattery')).to_have_text('78%')
    page.click('#gbSend')
    verify(page.locator('#gbResult')).to_have_text('Alert sent to W2')
    page.click('#gbRemove')
    verify(page.locator('#gbResult')).to_have_text('Removal sent to W2')
    page.click('#gbCall')
    verify(page.locator('#gbCall')).to_have_text('End call')
    page.click('#gbCall')
    verify(page.locator('#gbResult')).to_have_text('Call ended')
    page.click('#gbFind')
    verify(page.locator('#gbFind')).to_have_text('Stop ringing')
    page.click('#gbFind')
    verify(page.locator('#gbFind')).to_have_text('Find watch')
    for _ in range(3):
        page.click('#gbTime')
        verify(page.locator('#gbResult')).to_have_text('Clock comparison opened on W2')
        expect('phonetime')
        page.click('#gbWeather')
        verify(page.locator('#gbResult')).to_have_text('Portland forecast sent to W2')
        expect('weather')
    page.set_viewport_size({'width': 390, 'height': 844})
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    page.click('#gbPlay')
    verify(page.locator('#track')).to_contain_text('Playing')
    expect('musicphone')
    page.click('#gbNext')
    verify(page.locator('#track')).to_contain_text('City lights')
    # The watch can still control the phone after the phone starts playback.
    tap(200, 246)
    verify(page.locator('#track')).to_contain_text('Paused')
    page.click('#gbConnect')
    verify(page.locator('#gbState')).to_have_text('Disconnected')
    verify(page.locator('#gbSend')).to_be_disabled()
    print('Gadgetbridge - direct alerts, calls, Find, time, weather and two-way media passed')


def check(browser, url):
    page = browser.new_page(viewport={'width': 1280, 'height': 800}, has_touch=True)
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('console', lambda msg: errors.append(msg.text) if msg.type == 'error' else None)
    # Live view decodes an in-memory PNG with a blob URL owned by the site.
    local = (url, 'blob:http://' + urlsplit(url).netloc + '/')
    page.on('request', lambda request: errors.append(request.url) if not request.url.startswith(local) else None)
    # Capture both startup messages even when the worker finishes before the first assertion.
    page.add_init_script("""
        window.bootMessages = new Set();
        new MutationObserver(() => {
            const progress = document.querySelector('#progress');
            if (progress) window.bootMessages.add(progress.textContent);
        }).observe(document, {childList: true, subtree: true});
    """)
    page.goto(url)
    canvas = page.locator('canvas')

    def expect(name):
        page.wait_for_selector(f'canvas[data-page="{name}"]', timeout=60000 if name == 'home' else 10000)
        if errors:
            raise AssertionError(errors)

    def xy(x, y):
        box = canvas.bounding_box()
        return box['x'] + x * box['width']/400, box['y'] + y * box['height']/400

    def swipe(x, y):
        page.mouse.move(*xy(200, 200))
        page.mouse.down()
        page.mouse.move(*xy(x, y), steps=4)
        page.mouse.up()

    def tap(x, y):
        page.touchscreen.tap(*xy(x, y))

    def open_app(name):
        page.click('#browse')
        page.get_by_role('dialog').get_by_role('button', name=name, exact=True).click()

    try:
        expect('home')
        messages = page.evaluate('Array.from(window.bootMessages)')
        assert messages == ['Loading simulator…', 'Starting watch…'], messages
        for width in (320, 390, 768, 1280):
            page.set_viewport_size({'width': width, 'height': 800})
            for name in ('Watch', 'W2 Link', 'Gadgetbridge'):
                button = page.get_by_role('navigation').get_by_role('button', name=name, exact=True)
                box = button.bounding_box()
                assert box and box['x'] >= 0 and box['x'] + box['width'] <= width, name
        page.click('[data-client=gb]')
        page.wait_for_selector('#gbConnect')
        page.click('[data-client=watch]')
        swipe(200, 350)
        expect('quick')
        brightness = canvas.evaluate('c => c.style.filter')
        tap(120, 130)
        page.wait_for_function('old => document.querySelector("canvas").style.filter !== old',
                               arg=brightness, timeout=3000)
        tap(214, 130)
        page.keyboard.press('Escape')
        expect('home')
        page.mouse.move(*xy(200, 175))
        page.mouse.down()
        expect('faceconfig')
        page.mouse.up()
        page.click('[data-open=home]')
        expect('home')
        swipe(200, 50)
        expect('inbox')
        page.click('.side.power')
        expect('home')
        tap(200, 180)
        expect('launcher')
        swipe(50, 200)
        tap(200, 254)
        expect('browser')
        page.click('.side.back')
        expect('launcher')
        for shape, width, height in [('circle', 1280, 800), ('square', 390, 844)]:
            page.set_viewport_size({'width': width, 'height': height})
            page.click(f'button[data-shape={shape}]')
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            for app in [a for group in GROUPS for a in group.apps] + list(INTERNAL):
                open_app(app.title)
                expect(app.page)
            print(f'{shape} - checked launcher and additional apps', flush=True)

        page.click('[data-open=faces]')
        expect('faces')
        tap(200, 220)
        expect('home')
        page.click('button[data-shape=circle]')
        page.click('#notify')
        page.wait_for_timeout(350)
        tap(200, 99)
        expect('detail')
        open_app('Notes')
        expect('notes')
        tap(131, 297)
        expect('editor')
        page.click('[data-open=home]')
        expect('home')
        page.keyboard.press('p')
        page.get_by_text('Dimmed', exact=True).wait_for()
        page.keyboard.press('p')
        page.get_by_text('Running', exact=True).wait_for()
        open_app('Stopwatch')
        expect('stop')
        tap(134, 261)
        page.wait_for_timeout(350)
        before = canvas.evaluate('c => c.toDataURL()')
        page.wait_for_function('before => document.querySelector("canvas").toDataURL() !== before',
                               arg=before, timeout=3000)
        tap(134, 261)
        expect('stop')
        print('Gestures, keys, notifications, editor and live stopwatch passed')
        check_phones(page, tap, expect)
    finally:
        page.close()
        if errors:
            raise AssertionError(errors)


if __name__ == '__main__':
    with ThreadingHTTPServer(('127.0.0.1', 0), partial(Handler, directory=SITE)) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                check(browser, f'http://127.0.0.1:{server.server_port}/w2-simulator/')
                browser.close()
        finally:
            server.shutdown()
