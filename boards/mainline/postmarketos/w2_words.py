"""Static T9 word indexes. Generate on the build host, map one read-only list on W2."""
from functools import lru_cache
import mmap
from pathlib import Path
from unicodedata import normalize

GROUPS = ('abc', 'def', 'ghi', 'jkl', 'mno', 'pqrs', 'tuv', 'wxyz')
DIGITS = {c: str(i) for i, group in enumerate(GROUPS, 2) for c in group}
LANGUAGES = {'en': 'English', 'es': 'Español', 'fr': 'Français', 'de': 'Deutsch',
             'it': 'Italiano', 'fi': 'Suomi'}
SOURCES = {'es': 'spanish', 'fr': 'french', 'de': 'ngerman', 'it': 'italian', 'fi': 'finnish'}
# Short, common replies first. These also work in host previews without the Alpine lists.
COMMON = {
    'es': 'sí luego vale hola café gracias mañana dónde aquí bien adiós año después también casa ahora',
    'fr': 'oui après merci bonjour café déjà non ici bientôt à où demain ça très bien salut maison',
    'de': 'ja später danke hallo grüße schön für nein über morgen hier heute zuhause gleich bis',
    'it': 'sì dopo grazie ciao caffè perché più qui già domani bene presto oggi casa adesso',
    'fi': 'joo kohta kiitos hei hyvä yö kyllä ei tänään täällä missä vielä kotiin nähdään huomenna',
}
REPLIES = {'en': ('yes', 'later', 'ok'), 'es': ('sí', 'luego', 'vale'),
           'fr': ('oui', 'après', 'merci'), 'de': ('ja', 'später', 'danke'),
           'it': ('sì', 'dopo', 'grazie'), 'fi': ('joo', 'kohta', 'kiitos')}


BASES = {'ß': 's', 'œ': 'o', 'æ': 'a'}


def keypad(word):
    # One key per composed letter. Map ß to S and œ to O.
    try:
        return ''.join(DIGITS[BASES.get(c, normalize('NFD', c)[0])]
                       for c in word)
    except KeyError:
        return ''


def build(source, dest):
    for lang, name in SOURCES.items():
        entries = set()
        with (source/name).open(encoding='utf8') as lines:
            for raw in lines:
                word = normalize('NFC', raw.strip().lower())
                if 1 <= len(word) <= 20 and word.isalpha():
                    code = keypad(word)
                    if code:
                        entries.add(code+' '+word+'\n')
        if len(entries) < 1000:
            raise ValueError('Incomplete word list '+name)
        (dest/f't9-{lang}.txt').write_text(''.join(sorted(entries)), encoding='utf8')
        print(lang, len(entries), 'keypad entries')


@lru_cache(1)
def index(lang):
    if lang not in SOURCES:
        return None
    try:
        with Path(__file__).with_name(f't9-{lang}.txt').open('rb') as src:
            return mmap.mmap(src.fileno(), 0, access=mmap.ACCESS_READ)
    except (OSError, ValueError):
        return None


def lookup(data, token):
    """Lower bound by complete line. Page in just the relevant part of the index."""
    lo, hi = 0, len(data)
    while lo < hi:
        middle = (lo+hi)//2
        start = max(lo, data.rfind(b'\n', lo, middle)+1)
        if data[start:start+len(token)] < token:
            lo = data.find(b'\n', middle)+1
            if not lo:
                return
        else:
            hi = start
    while data[lo:lo+len(token)] == token:
        end = data.find(b'\n', lo)
        if end < 0:
            return
        yield data[lo:end].split(b' ', 1)[1].decode()
        lo = end+1


def local_words(digits, lang):
    if lang not in COMMON or not digits:
        return []
    words = []
    data = index(lang)
    for exact in (True, False):
        for word in COMMON[lang].split():
            code = keypad(word)
            if code.startswith(digits) and (not exact or code == digits):
                part = word[:len(digits)]
                if part not in words:
                    words.append(part)
        if data:
            token = digits.encode() + (b' ' if exact else b'')
            for i, word in enumerate(lookup(data, token)):
                part = word[:len(digits)]
                if part not in words:
                    words.append(part)
                if len(words) >= 12 or i >= 63:
                    break
        if words:
            return words[:12]
    return []


if __name__ == '__main__':
    import sys
    build(Path(sys.argv[1]), Path(sys.argv[2]))
