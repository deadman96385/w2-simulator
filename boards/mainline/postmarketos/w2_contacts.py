"""Private W2 address book, labeled numbers and selective local CSV import."""
import csv
import io
import json
from pathlib import Path
import re

from w2_services import save

LIMIT = 256*1024
MAX_NUMBERS = 8


def phone_number(value):
    if isinstance(value, str):
        normalized = re.sub(r'[\s().-]', '', value)
        if re.fullmatch(r'\+?[0-9]{1,20}', normalized):
            return normalized
    return ''


def valid_name(value, limit=64):
    return isinstance(value, str) and value.isprintable() and bool(value.strip()) and len(value) <= limit


def numbers(entry):
    if isinstance(entry, str):
        return [['Mobile', entry]]
    return entry['numbers'] if entry else []


def favorite(entry):
    return isinstance(entry, dict) and entry.get('favorite', False)


def entry_for(rows, starred=False):
    if not starred and len(rows) == 1 and rows[0][0] == 'Mobile':
        return rows[0][1]  # The original file format for a single mobile number.
    return dict(numbers=rows, favorite=starred)


def has_number(entry, number):
    return bool(number) and any(value == number for _, value in numbers(entry))


def contact_name(book, number):
    normalized = phone_number(number)
    if not normalized:
        return number or 'Unknown'
    names = [name for name, entry in book.items() if has_number(entry, normalized)]
    return names[0] if len(names) == 1 else number


def validate_book(book):
    if not isinstance(book, dict) or len(book) > 1000:
        raise ValueError('Check contacts')
    for name, entry in book.items():
        if not valid_name(name):
            raise ValueError('Check name')
        if isinstance(entry, dict):
            if set(entry) != {'numbers', 'favorite'} or type(entry['favorite']) is not bool:
                raise ValueError('Invalid contact')
        elif not isinstance(entry, str):
            raise ValueError('Invalid contact')
        rows = numbers(entry)
        if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_NUMBERS:
            raise ValueError('Check numbers')
        seen = set()
        for row in rows:
            if not isinstance(row, list) or len(row) != 2 or not valid_name(row[0], 18):
                raise ValueError('Check label')
            number = phone_number(row[1])
            if not number or number != row[1] or number in seen:
                raise ValueError('Check number')
            seen.add(number)
    return book


def unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('Duplicate key')
    return result


def snapshot(path):
    if path.is_symlink():
        raise ValueError('Check file')
    if not path.exists():
        return None
    if not path.is_file() or path.stat().st_size > LIMIT:
        raise ValueError('Check file size')
    return path.read_bytes()


def load_book(path):
    raw = snapshot(path)
    if raw is None:
        return {}, None
    try:
        return validate_book(json.loads(raw.decode('utf-8'), object_pairs_hook=unique_keys)), raw
    except (ValueError, RecursionError) as error:
        raise ValueError('Check contacts.json') from error


def write_book(path, book, before):
    text = json.dumps(validate_book(book), ensure_ascii=False)
    if len(text.encode()) > LIMIT:
        raise ValueError('Contacts full')
    if snapshot(path) != before:
        raise ValueError('Reload contacts')
    save(path, text, replace=before is not None)
    return text.encode()


def recipient_ok(path, name, number):
    if not name:
        return True
    try:
        book, _ = load_book(path)
        return has_number(book.get(name), number)
    except (ValueError, OSError):
        return False


def preview_csv(path, book):
    """Group numbers by name. Never merge into an existing person's record."""
    if path.parent != Path.home()/'Documents' or path.parent.is_symlink() or path.suffix.lower() != '.csv':
        raise ValueError('Check location')
    raw = snapshot(path)
    if not raw:
        raise ValueError('Empty file')
    reader = csv.reader(io.StringIO(raw.decode('utf-8-sig'), newline=''), strict=True)
    header = [cell.strip().lower() for cell in next(reader, [])]
    if header not in (['name', 'number'], ['name', 'number', 'label']):
        raise ValueError('Use Name,Number,Label')
    occupied = {name.casefold() for name in book}
    used = {value for entry in book.values() for _, value in numbers(entry)}
    proposed = {}
    names = {}
    duplicates = invalid = 0
    for row in reader:
        if not row:
            continue
        if len(row) != len(header):
            invalid += 1
            continue
        name, value = row[0].strip(), phone_number(row[1])
        label = (row[2].strip() if len(row) == 3 else '') or 'Mobile'
        if not valid_name(name) or not value or not valid_name(label, 18):
            invalid += 1
            continue
        key = name.casefold()
        if key in occupied or value in used:
            duplicates += 1
            continue
        name = names.setdefault(key, name)
        if len(proposed.get(name, [])) >= MAX_NUMBERS or (name not in proposed and len(proposed) >= 1000):
            invalid += 1
            continue
        proposed.setdefault(name, []).append([label, value])
        used.add(value)
    return {name: entry_for(rows) for name, rows in proposed.items()}, duplicates, invalid
