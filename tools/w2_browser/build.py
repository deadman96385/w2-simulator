"""Build a self-contained, relocatable static W2 simulator with Python 3.10+."""
import hashlib
import json
from pathlib import Path
import shutil
import tarfile
import urllib.request
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SOURCE = ROOT / 'boards/mainline/postmarketos'
CACHE = ROOT / 'build/w2-browser-cache'
SITE = ROOT / 'build/w2-browser'
CDN = 'https://cdn.jsdelivr.net/pyodide/v0.29.3/full/'
RUNTIME = {
    'pyodide.js': '718d40f1c015dd25ec724cc8fc4e2325d6a45a92ae225121ff6953f224a16f72',
    'pyodide.asm.js': '1263f02b5b26099b96112378156f242dd98b39a8201ba7765e5fe3d455c5ce91',
    'pyodide.asm.wasm': 'e2f4ee75b325e35eb31bfb8c613d4dd5098f5502c156a97847686875b5025480',
    'python_stdlib.zip': '4298b6ee445cb724c3973437da47789752b9e6ff4e26619026b283ec801fc46b',
    'pyodide-lock.json': '3256ffc76388de0e37f4b34d42ab484268d1afc675179ff97b2a5bb14f84ccac',
}
PACKAGES = ('pillow', 'regex', 'ssl', 'hashlib', 'tzdata', 'lzma')
PYPI = 'https://files.pythonhosted.org/packages/'
WHEELS = {
    'dd/b8/d2d6d731733f51684bbf76bf34dab3b70a9148e8f2cef2bb544fccec681a/qrcode-8.2-py3-none-any.whl':
        '16e64e0716c14960108e85d853062c9e8bba5ca8252c0b4d0231b9df4060ff4f',
    'b0/7a/620f945b96be1f6ee357d211d5bf74ab1b7fe72a9f1525aafbfe3aee6875/mutagen-1.47.0-py3-none-any.whl':
        'edd96f50c5907a9539d8e5bba7245f62c9f520aef333d13392a79a4f70aca719',
    'd2/fc/c0a3f4c4eaa5a22fbef91713474666e13d0ea2a69c84532579490a9f2cc8/dbus_next-0.2.3-py3-none-any.whl':
        '58948f9aff9db08316734c0be2a120f6dc502124d9642f55e90ac82ffb16a18b',
    'fc/b8/ff33610932e0ee81ae7f1269c890f697d56ff74b9f5b2ee5d9b7fa2c5355/python_xlib-0.33-py2.py3-none-any.whl':
        'c3534038d42e0df2f1392a1b30a15a4ff5fdc2b86cfa94f072bf11b10a164398',
    'b7/ce/149a00dd41f10bc29e5921b496af8b574d8413afcd5e30dfa0ed46c2cc5e/six-1.17.0-py2.py3-none-any.whl':
        '4721f391ed90541fddacab5acf947aa0d3dc7d27b2e1e8eda2be8970586c3274',
}
FONTS = 'https://registry.npmjs.org/dejavu-fonts-ttf/-/dejavu-fonts-ttf-2.37.3.tgz'


def fetch(url, digest):
    path = CACHE / url.split('/')[-1]
    if not path.exists():
        print('Fetching', path.name, flush=True)
        with urllib.request.urlopen(url, timeout=90) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f'Unexpected download for {url}')
        path.write_bytes(data)
    elif hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError(f'Corrupt cache entry. Remove {path} and rebuild.')
    return path


def bundle(target):
    # Never include a watch home, guest image, local configuration or review captures.
    with zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(SOURCE.glob('w2_*.py')):
            archive.write(path, path.name)
        archive.write(SOURCE / 'feedback.json', 'feedback.json')
        archive.write(HERE / 'simulator.py', 'simulator.py')
        archive.write(HERE / 'phone.py', 'phone.py')
        for wheel, digest in WHEELS.items():
            with zipfile.ZipFile(fetch(PYPI + wheel, digest)) as package:
                for name in package.namelist():
                    archive.writestr(name, package.read(name))
        fonts = fetch(FONTS, 'b7013ac58f9225250619db82cfb72e99c37ca8195f2b5a06a9e6a95bc5e1c84a')
        with tarfile.open(fonts) as package:
            for member in ('ttf/DejaVuSans.ttf', 'ttf/DejaVuSans-Bold.ttf', 'LICENSE'):
                stream = package.extractfile('package/' + member)
                if stream is None:
                    raise ValueError(f'Missing DejaVu file {member}')
                archive.writestr('DejaVu-LICENSE' if member == 'LICENSE' else Path(member).name,
                                 stream.read())


def phone_client():
    """Keep the production W2 Link forms and packet encoders in the browser build."""
    page = (SOURCE / 'w2-link.html').read_text(encoding='utf8')
    if page.count('navigator.bluetooth') != 2 or page.count('<script>') != 1:
        raise ValueError('Check the W2 Link transport before rebuilding the demo')
    page = page.replace('navigator.bluetooth', 'window.simulatedBluetooth')
    page = page.replace('navigator.mediaDevices', 'window.unavailableCamera')
    page = page.replace("if(!phone && !confirm('Alert '+(device.name||'the connected W2')+"
                        "' for up to 12 seconds?'))return", "")
    # The Android client normally explains how to prepare the physical watch.
    # In this build the worker performs those steps when the phone initiates a request.
    for original, demo in {
        'Choose Allow once on W2.': 'Ready to launch apps.',
        'Allow one edit on the watch.': 'Choose a section to edit.',
        'Choose Allow on W2.': 'Ready to receive a backup.',
        'Tap Share on the watch first.': 'Ready for live view.',
        'Allow turns on your watch.': 'Ready for directions.',
        'Tap Receive on your watch.': 'Ready to send files.',
        'Loaded · edit one draft before permission expires.': 'Loaded · edit and apply to W2.',
        'Offer file': 'Send file',
        ' · Next, tap Done and Receive on W2.': ' · Ready for the next file.',
        '. Tap Done on watch.': '.',
        'Directions ended. Allow turns again to restart.': 'Directions ended.',
        'Receipt confirmed. Keep or delete the watch export on W2.': 'Backup received.',
        'Expired. Allow again on W2.': 'Expired. Reload the app list.',
        'App list closed. Stop access on W2 or let it expire.': 'App list closed.',
    }.items():
        page = page.replace(original, demo)
    # On a cold Pages load the button can render before the transport arrives.
    # Only enable it after the client has installed its click handler.
    page = page.replace('<button id="connect">', '<button id="connect" disabled>')
    page = page.replace('</style>', '</style><link rel="stylesheet" href="link.css">')
    page = page.replace('</script>', "\nif (window.simulatedBluetooth) $('connect').disabled = false;\n</script>")
    page = page.replace('<script>', '<script src="link.js"></script><script>')
    page = page.replace('<title>', '<meta http-equiv="Content-Security-Policy" '
                        'content="connect-src \'none\'; object-src \'none\'"><title>')
    (SITE / 'link.html').write_text(page, encoding='utf8')


def main():
    CACHE.mkdir(parents=True, exist_ok=True)
    SITE.mkdir(exist_ok=True)
    for name, digest in RUNTIME.items():
        shutil.copyfile(fetch(CDN + name, digest), SITE / name)
    packages = json.loads((SITE / 'pyodide-lock.json').read_bytes())['packages']
    pending, included = set(PACKAGES), set()
    while pending:
        key = pending.pop()
        info = packages[key]
        name = info['file_name']
        shutil.copyfile(fetch(CDN + name, info['sha256']), SITE / name)
        included.add(key)
        pending.update(set(info['depends']) - included)
    (SITE / 'packages.json').write_text(json.dumps(PACKAGES))
    bundle(SITE / 'watch.zip')
    phone_client()
    for name in ('index.html', 'style.css', 'app.js', 'worker.js', 'phone.js', 'link.css', 'link.js'):
        shutil.copyfile(HERE / name, SITE / name)
    (SITE / '.nojekyll').touch()
    print('Built', SITE)


if __name__ == '__main__':
    main()
