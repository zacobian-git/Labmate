"""Input validation for vendor registration: business IDs, contact details, uploads."""
from __future__ import annotations

import hashlib
import re
from io import BytesIO

# GST state codes (first two digits of a GSTIN). Shared with the PO PDF.
GST_STATES = {
    '01': 'Jammu and Kashmir', '02': 'Himachal Pradesh', '03': 'Punjab', '04': 'Chandigarh',
    '05': 'Uttarakhand', '06': 'Haryana', '07': 'Delhi', '08': 'Rajasthan', '09': 'Uttar Pradesh',
    '10': 'Bihar', '11': 'Sikkim', '12': 'Arunachal Pradesh', '13': 'Nagaland', '14': 'Manipur',
    '15': 'Mizoram', '16': 'Tripura', '17': 'Meghalaya', '18': 'Assam', '19': 'West Bengal',
    '20': 'Jharkhand', '21': 'Odisha', '22': 'Chhattisgarh', '23': 'Madhya Pradesh',
    '24': 'Gujarat', '26': 'Dadra and Nagar Haveli and Daman and Diu', '27': 'Maharashtra',
    '29': 'Karnataka', '30': 'Goa', '31': 'Lakshadweep', '32': 'Kerala', '33': 'Tamil Nadu',
    '34': 'Puducherry', '35': 'Andaman and Nicobar Islands', '36': 'Telangana',
    '37': 'Andhra Pradesh', '38': 'Ladakh', '97': 'Other Territory',
}
STATE_CHOICES = sorted(GST_STATES.items(), key=lambda kv: kv[1])

_GSTIN_RE = re.compile(r'^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$')
_PAN_RE = re.compile(r'^[A-Z]{3}[ABCFGHLJPT][A-Z]\d{4}[A-Z]$')
_UDYAM_RE = re.compile(r'^UDYAM-[A-Z]{2}-\d{2}-\d{7}$')
_MOBILE_RE = re.compile(r'^(?:\+?91|0)?([6-9]\d{9})$')
_PIN_RE = re.compile(r'^[1-9]\d{5}$')
_EMAIL_RE = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')
_GSTIN_CHARS = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ'

ID_TYPE_LABELS = {
    'gstin': 'GSTIN',
    'pan': 'PAN',
    'udyam': 'Udyam registration',
    'other': 'Trade licence / other',
}
DOCUMENT_KINDS = {
    'gst_certificate': 'GST registration certificate',
    'pan_card': 'PAN card',
    'udyam_certificate': 'Udyam certificate',
    'trade_license': 'Trade licence',
    'other': 'Other supporting document',
}
DOCUMENT_FOR_ID = {'gstin': 'gst_certificate', 'pan': 'pan_card', 'udyam': 'udyam_certificate',
                   'other': 'trade_license'}
PAN_HOLDER_TYPES = {'C': 'Company', 'P': 'Individual', 'H': 'HUF', 'F': 'Firm', 'A': 'Association of persons',
                    'T': 'Trust', 'B': 'Body of individuals', 'L': 'Local authority',
                    'J': 'Artificial juridical person', 'G': 'Government'}

from app.services.storage import MAX_UPLOAD_BYTES as MAX_DOCUMENT_BYTES, MAX_UPLOAD_LABEL  # noqa: E402  (bucket limit)
MAX_DOCUMENTS = 4
_SIGNATURES = (
    (b'%PDF-', 'pdf', 'application/pdf'),
    (b'\x89PNG\r\n\x1a\n', 'png', 'image/png'),
    (b'\xff\xd8\xff', 'jpg', 'image/jpeg'),
)


def normalise(value: str | None) -> str:
    """Upper-case and drop spaces/dashes-around-whitespace: ' 27aapfu 0939f1zv ' → '27AAPFU0939F1ZV'."""
    return re.sub(r'\s+', '', value or '').upper()


def gstin_check_char(first14: str) -> str:
    """The GSTIN check character (mod-36 checksum over the first 14 characters)."""
    total = 0
    for i, ch in enumerate(first14):
        product = _GSTIN_CHARS.index(ch) * (2 if i % 2 else 1)
        total += product // 36 + product % 36
    return _GSTIN_CHARS[(36 - total % 36) % 36]


def gstin_error(gstin: str) -> str | None:
    """None if the GSTIN is valid, else a message for the person filling the form."""
    if not _GSTIN_RE.match(gstin):
        return 'Enter a 15-character GSTIN, e.g. 27AAPFU0939F1ZV.'
    if gstin[:2] not in GST_STATES:
        return 'The first two digits of the GSTIN are not a valid state code.'
    if gstin_check_char(gstin[:14]) != gstin[14]:
        return 'This GSTIN is not valid (its check digit does not match). Check for a typo.'
    if _PAN_RE.match(gstin[2:12]) is None:
        return 'Characters 3 to 12 of the GSTIN must be a valid PAN.'
    return None


def pan_error(pan: str) -> str | None:
    if not _PAN_RE.match(pan):
        return 'Enter a 10-character PAN, e.g. AAPFU0939F.'
    return None


def udyam_error(number: str) -> str | None:
    if not _UDYAM_RE.match(number):
        return 'Enter the Udyam number as UDYAM-XX-00-0000000.'
    return None


def id_number_error(id_type: str, number: str) -> str | None:
    if id_type == 'gstin':
        return gstin_error(number)
    if id_type == 'pan':
        return pan_error(number)
    if id_type == 'udyam':
        return udyam_error(number)
    if id_type == 'other':
        return None if 4 <= len(number) <= 40 else 'Enter the licence number (4 to 40 characters).'
    return 'Choose an ID type.'


def pan_from(id_type: str, number: str) -> str | None:
    if id_type == 'gstin':
        return number[2:12]
    if id_type == 'pan':
        return number
    return None


def normalise_mobile(value: str | None) -> str | None:
    """'+91 98765 43210' → '+919876543210'; None if it is not an Indian mobile number."""
    m = _MOBILE_RE.match(re.sub(r'[\s().-]', '', value or ''))
    return f'+91{m.group(1)}' if m else None


def pincode_ok(value: str | None) -> bool:
    return bool(_PIN_RE.match((value or '').strip()))


def email_ok(value: str | None) -> bool:
    return bool(_EMAIL_RE.match((value or '').strip()))


def slugify(text: str) -> str:
    slug = re.sub(r'[^a-z0-9]+', '-', (text or '').lower()).strip('-')
    return slug[:60] or 'vendor'


def sniff_upload(data: bytes) -> tuple[str, str] | None:
    """(extension, content type) from the file's first bytes, or None if not an allowed type."""
    for magic, ext, ctype in _SIGNATURES:
        if data.startswith(magic):
            return ext, ctype
    return None


def strip_image_metadata(data: bytes, ext: str) -> bytes:
    """Re-encode JPEG/PNG without EXIF and other metadata. PDFs are returned unchanged."""
    if ext not in ('jpg', 'png'):
        return data
    try:
        from PIL import Image
        with Image.open(BytesIO(data)) as img:
            img.load()
            clean = Image.new(img.mode, img.size)
            clean.putdata(list(img.getdata()))
            out = BytesIO()
            clean.save(out, format='JPEG' if ext == 'jpg' else 'PNG', quality=92)
            return out.getvalue()
    except Exception:
        return data


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# Passwords so common that a length check alone would allow them.
_COMMON_PASSWORDS = {
    '1234567890', '12345678910', 'qwertyuiop', 'password123', 'password1234', 'iloveyou123',
    '1q2w3e4r5t', 'qwerty12345', 'administrator', 'welcome123', 'abcdefghij', '0123456789',
    'passw0rd123', 'letmein1234', 'india12345', 'admin12345', 'supplier123', 'vendor12345',
}


def password_error(password: str) -> str | None:
    if len(password) < 10:
        return 'Use at least 10 characters.'
    if len(password) > 128:
        return 'Use at most 128 characters.'
    if password.lower() in _COMMON_PASSWORDS or len(set(password)) < 4:
        return 'This password is too easy to guess. Choose another.'
    return None
