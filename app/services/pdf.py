"""Purchase-order PDF.

Layout (A4 portrait):
  * Letterhead: logo, organisation details and GSTIN; title block with PO number,
    date, quotation reference, project, raised-by and place of supply.
  * Vendor / Ship to / Bill to boxes of equal height.
  * Line items with taxable value, tax and amount, plus a totals row.
  * Amount in words and a tax breakup beside the totals panel.
  * Commercial terms (payment, delivery, quality) from the organisation settings,
    numbered terms and conditions, and a two-party signature block.
  * Running header on continuation pages and "Page n of m" footers.

Money is computed with Decimal and rounded half-up per line, so every printed
figure adds up exactly. In India (INR) tax is split into CGST + SGST when the
vendor and the delivery address are in the same state (by GSTIN), IGST otherwise.
"""
import json
import os
import re
import uuid
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas as rl_canvas
from reportlab.platypus import (
    BaseDocTemplate, Frame, Image, KeepTogether, NextPageTemplate,
    PageTemplate, Paragraph, Spacer, Table, TableStyle,
)

# ── Palette ───────────────────────────────────────────────────────────────────
INK         = colors.HexColor('#0F172A')
BODY        = colors.HexColor('#1E293B')
MUTED       = colors.HexColor('#64748B')
RULE        = colors.HexColor('#CBD5E1')
HAIR        = colors.HexColor('#E2E8F0')
PANEL       = colors.HexColor('#F8FAFC')
ACCENT      = colors.HexColor('#1E3A5F')
ACCENT_SOFT = colors.HexColor('#EAF0F6')
DANGER      = colors.HexColor('#B91C1C')
WHITE       = colors.white
MUTED_HEX   = '#64748B'

W, H = A4
MARGIN = 14 * mm
USABLE = W - 2 * MARGIN
FOOTER_H = 16 * mm
RUNNING_HEADER_H = 14 * mm

CENT = Decimal('0.01')

# Currency names for "amount in words": (major unit, minor unit).
_CURRENCY_WORDS = {
    'INR': ('Rupees', 'Paise'), 'USD': ('US Dollars', 'Cents'), 'EUR': ('Euros', 'Cents'),
    'GBP': ('Pounds Sterling', 'Pence'), 'JPY': ('Yen', None), 'CNY': ('Yuan', 'Fen'),
    'AUD': ('Australian Dollars', 'Cents'), 'CAD': ('Canadian Dollars', 'Cents'),
    'SGD': ('Singapore Dollars', 'Cents'), 'AED': ('UAE Dirhams', 'Fils'),
    'CHF': ('Swiss Francs', 'Rappen'), 'ZAR': ('Rand', 'Cents'),
}

_GSTIN_RE = re.compile(r'^(\d{2})[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$')
_GST_STATES = {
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

DEFAULT_TERMS = [
    'Please quote our purchase order number on all invoices, delivery challans and correspondence.',
    'Goods must match the specifications, quantities and prices in this order. Non-conforming goods '
    'may be rejected and returned at the supplier\'s cost.',
    'Prices are fixed for this order. Any change needs our written approval before dispatch.',
    'Invoices are payable as per the agreed payment terms, after receipt and acceptance of the goods.',
    'We may cancel this order, in whole or in part, if delivery is not made as agreed.',
]


# ── Small helpers ─────────────────────────────────────────────────────────────
def _txt(value):
    """Trimmed text, '' for None."""
    return str(value).strip() if value is not None else ''


def _g(obj, attr):
    return _txt(getattr(obj, attr, None)) if obj is not None else ''


def _x(value):
    """Escape user text for a Paragraph; keep line breaks."""
    return escape(_txt(value)).replace('\r\n', '\n').replace('\n', '<br/>')


def _dec(value):
    try:
        return Decimal(str(value)) if value not in (None, '') else Decimal('0')
    except (InvalidOperation, ValueError):
        return Decimal('0')


def _r2(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def _group(amount, indian):
    """1234567.5 → '12,34,567.50' (Indian) or '1,234,567.50'."""
    amount = _r2(amount)
    sign = '-' if amount < 0 else ''
    whole, frac = f'{abs(amount):.2f}'.split('.')
    if indian and len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        whole = ','.join(parts + [tail])
    elif not indian:
        whole = f'{int(whole):,}'
    return f'{sign}{whole}.{frac}'


def _qty(value):
    q = _dec(value).normalize()
    text = format(q, 'f')
    return text.rstrip('0').rstrip('.') if '.' in text else text


def _pct(value):
    return f'{_qty(value)}%'


def _fmt_date(value):
    if isinstance(value, (datetime, date)):
        return value.strftime('%d %b %Y')
    return _txt(value) or '-'


# ── Amount in words ───────────────────────────────────────────────────────────
_ONES = ['', 'One', 'Two', 'Three', 'Four', 'Five', 'Six', 'Seven', 'Eight', 'Nine', 'Ten',
         'Eleven', 'Twelve', 'Thirteen', 'Fourteen', 'Fifteen', 'Sixteen', 'Seventeen',
         'Eighteen', 'Nineteen']
_TENS = ['', '', 'Twenty', 'Thirty', 'Forty', 'Fifty', 'Sixty', 'Seventy', 'Eighty', 'Ninety']


def _two(n):
    if n < 20:
        return _ONES[n]
    return _TENS[n // 10] + (f'-{_ONES[n % 10]}' if n % 10 else '')


def _three(n):
    hundreds, rest = divmod(n, 100)
    parts = [f'{_ONES[hundreds]} Hundred'] if hundreds else []
    if rest:
        parts.append(_two(rest))
    return ' '.join(parts)


def _words_indian(n):
    if n == 0:
        return 'Zero'
    parts = []
    crore, n = divmod(n, 10 ** 7)
    if crore:
        parts.append(f'{_words_indian(crore)} Crore')
    lakh, n = divmod(n, 10 ** 5)
    if lakh:
        parts.append(f'{_two(lakh)} Lakh')
    thousand, n = divmod(n, 1000)
    if thousand:
        parts.append(f'{_two(thousand)} Thousand')
    if n:
        parts.append(_three(n))
    return ' '.join(parts)


def _words_intl(n):
    if n == 0:
        return 'Zero'
    parts = []
    for size, name in ((10 ** 12, 'Trillion'), (10 ** 9, 'Billion'), (10 ** 6, 'Million'), (1000, 'Thousand')):
        q, n = divmod(n, size)
        if q:
            parts.append(f'{_three(q) if q < 1000 else _words_intl(q)} {name}')
    if n:
        parts.append(_three(n))
    return ' '.join(parts)


def amount_in_words(amount, code='INR'):
    """'Rupees Twelve Thousand Three Hundred Forty-Five and Fifty Paise Only'."""
    amount = _r2(_dec(amount))
    major_name, minor_name = _CURRENCY_WORDS.get(code, (code, 'Cents'))
    whole = int(abs(amount))
    minor = int((abs(amount) - whole) * 100)
    words = _words_indian(whole) if code == 'INR' else _words_intl(whole)
    text = f'{major_name} {words}'
    if minor and minor_name:
        text += f' and {_two(minor)} {minor_name}'
    return ('Minus ' if amount < 0 else '') + text + ' Only'


# ── GST ───────────────────────────────────────────────────────────────────────
def _gst_state(gstin):
    m = _GSTIN_RE.match(re.sub(r'\s+', '', _txt(gstin)).upper())
    return m.group(1) if m else None


def tax_mode(currency, supplier_gstin, delivery_gstin):
    """'intra' (CGST+SGST), 'inter' (IGST), 'gst' (state unknown) or 'tax' (outside India)."""
    if currency != 'INR':
        return 'tax'
    a, b = _gst_state(supplier_gstin), _gst_state(delivery_gstin)
    if a and b:
        return 'intra' if a == b else 'inter'
    return 'gst'


# ── Figures ───────────────────────────────────────────────────────────────────
def compute_po(items, shipping=0, round_off=0):
    """Line and order totals, rounded half-up per line so the printed figures add up."""
    lines, by_rate = [], {}
    for item in items:
        qty, price, rate = _dec(item.get('quantity')), _dec(item.get('unit_price')), _dec(item.get('tax'))
        taxable = _r2(qty * price)
        tax = _r2(taxable * rate / 100)
        lines.append({'item': item, 'qty': qty, 'price': price, 'rate': rate,
                      'taxable': taxable, 'tax': tax, 'amount': taxable + tax})
        slot = by_rate.setdefault(rate, {'taxable': Decimal('0'), 'tax': Decimal('0')})
        slot['taxable'] += taxable
        slot['tax'] += tax
    taxable = sum((l['taxable'] for l in lines), Decimal('0'))
    tax = sum((l['tax'] for l in lines), Decimal('0'))
    shipping, round_off = _r2(_dec(shipping)), _r2(_dec(round_off))
    return {'lines': lines, 'by_rate': dict(sorted(by_rate.items())), 'taxable': taxable, 'tax': tax,
            'shipping': shipping, 'round_off': round_off,
            'grand': taxable + tax + shipping + round_off}


def _split(tax):
    """CGST/SGST halves that always add back to the tax."""
    half = _r2(tax / 2)
    return half, tax - half


# ── Styles ────────────────────────────────────────────────────────────────────
def _styles():
    def s(name, size=8.5, color=BODY, bold=False, align=TA_LEFT, leading=None, **kw):
        return ParagraphStyle(name, fontName='Helvetica-Bold' if bold else 'Helvetica', fontSize=size,
                              textColor=color, alignment=align, leading=leading or size * 1.35, **kw)
    return {
        'org':       s('org', 14, INK, True, leading=17),
        'org_line':  s('orgl', 8.5, MUTED),
        'title':     s('title', 19, ACCENT, True, TA_RIGHT, leading=22),
        'tag':       s('tag', 8, DANGER, True, TA_RIGHT),
        'meta_lbl':  s('ml', 7.5, MUTED, True),
        'meta_val':  s('mv', 8.5, INK, True, TA_RIGHT),
        'box_title': s('bt', 7.5, ACCENT, True),
        'box_name':  s('bn', 9.5, INK, True, leading=12),
        'box_line':  s('bl', 8.5, BODY),
        'th':        s('th', 7.5, WHITE, True),
        'th_r':      s('thr', 7.5, WHITE, True, TA_RIGHT),
        'th_c':      s('thc', 7.5, WHITE, True, TA_CENTER),
        'td':        s('td', 8.5, BODY),
        'td_b':      s('tdb', 8.5, INK, True),
        'td_r':      s('tdr', 8.5, BODY, align=TA_RIGHT),
        'td_rb':     s('tdrb', 8.5, INK, True, TA_RIGHT),
        'td_c':      s('tdc', 8.5, MUTED, align=TA_CENTER),
        'td_sm':     s('tdsm', 7.5, MUTED),
        'caption':   s('cap', 7.5, MUTED, align=TA_RIGHT),
        'section':   s('sec', 8, ACCENT, True, spaceAfter=3),
        'words':     s('wd', 8.5, INK, True),
        'tot_lbl':   s('tl', 8.5, BODY),
        'tot_val':   s('tv', 8.5, INK, align=TA_RIGHT),
        'grand_lbl': s('gl', 10, WHITE, True),
        'grand_val': s('gv', 10, WHITE, True, TA_RIGHT),
        'small':     s('sm', 8, BODY),
        'small_r':   s('smr', 7.5, BODY, align=TA_RIGHT),
        'term_no':   s('tn', 8, MUTED, align=TA_RIGHT),
        'term':      s('tm', 8, BODY),
        'sig_lbl':   s('sl', 8, MUTED),
        'sig_name':  s('sn', 8.5, INK, True),
    }


# ── Logo ──────────────────────────────────────────────────────────────────────
def _logo_source(settings):
    """The logo as bytes from storage, or a local file path; None if unavailable."""
    path = _g(settings, 'organization_logo') or _g(settings, 'logo_path')
    if not path or path.startswith(('http://', 'https://')):
        return None
    if '/' in path:
        try:
            from app.services.storage import StorageService
            data = StorageService.download_file('logos', path)
            if data:
                return data
        except Exception:
            pass
    candidates = [path, os.path.join(os.getcwd(), path)]
    try:
        from flask import current_app
        candidates.append(os.path.join(current_app.static_folder, path.lstrip('/\\')))
    except Exception:
        pass
    return next((c for c in candidates if os.path.isfile(c)), None)


def _logo_flowable(settings, max_w=30 * mm, max_h=20 * mm):
    """A scaled logo Image, or None. A missing or unreadable logo never breaks the PDF."""
    source = _logo_source(settings)
    if source is None:
        return None
    try:
        fp = BytesIO(source) if isinstance(source, bytes) else source
        iw, ih = ImageReader(fp).getSize()
        if not iw or not ih:
            return None
        if isinstance(fp, BytesIO):
            fp.seek(0)
        scale = min(max_w / iw, max_h / ih)
        img = Image(fp, width=iw * scale, height=ih * scale)
        img.hAlign = 'LEFT'
        return img
    except Exception:
        return None


# ── Page decoration ───────────────────────────────────────────────────────────
def _numbered_canvas(po_number, org_name):
    class NumberedCanvas(rl_canvas.Canvas):
        """Draws the footer after layout so it can say 'Page n of m'."""
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._pages = []

        def showPage(self):
            self._pages.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            total = len(self._pages)
            for state in self._pages:
                self.__dict__.update(state)
                self._footer(total)
                super().showPage()
            super().save()

        def _footer(self, total):
            self.saveState()
            self.setStrokeColor(HAIR)
            self.setLineWidth(0.6)
            self.line(MARGIN, 12 * mm, W - MARGIN, 12 * mm)
            self.setFont('Helvetica', 7.5)
            self.setFillColor(MUTED)
            left = f'Purchase Order {po_number}' + (f'  |  {org_name}' if org_name else '')
            self.drawString(MARGIN, 8 * mm, left[:110])
            self.drawRightString(W - MARGIN, 8 * mm, f'Page {self._pageNumber} of {total}')
            self.restoreState()
    return NumberedCanvas


def _on_page(po_number, org_name, watermark):
    def draw(canv, doc):
        canv.saveState()
        if watermark:
            canv.setFillColor(DANGER)
            canv.setFillAlpha(0.07)
            canv.setFont('Helvetica-Bold', 96)
            canv.translate(W / 2, H / 2)
            canv.rotate(40)
            canv.drawCentredString(0, -30, watermark)
        canv.restoreState()
        if doc.page > 1:
            canv.saveState()
            top = H - MARGIN
            canv.setFont('Helvetica-Bold', 9.5)
            canv.setFillColor(INK)
            canv.drawString(MARGIN, top - 4 * mm, org_name[:70])
            canv.setFont('Helvetica', 8.5)
            canv.setFillColor(MUTED)
            canv.drawRightString(W - MARGIN, top - 4 * mm, f'Purchase Order {po_number} (continued)')
            canv.setStrokeColor(RULE)
            canv.setLineWidth(0.8)
            canv.line(MARGIN, top - 7 * mm, W - MARGIN, top - 7 * mm)
            canv.restoreState()
    return draw


# ── Building blocks ───────────────────────────────────────────────────────────
def _letterhead(po, settings, st, meta_rows, status_tag):
    org = _g(settings, 'organization_name') or 'Organisation'
    lines = [Paragraph(_x(org), st['org'])]
    if _g(settings, 'shipping_address'):
        lines.append(Paragraph(_x(settings.shipping_address), st['org_line']))
    contact = [_x(v) for v in (
        f"Phone: {_g(settings, 'contact_phone') or _g(settings, 'shipping_phone')}"
        if (_g(settings, 'contact_phone') or _g(settings, 'shipping_phone')) else '',
        _g(settings, 'contact_email'), _g(settings, 'website')) if v]
    if contact:
        lines.append(Paragraph(' &nbsp;|&nbsp; '.join(contact), st['org_line']))
    gstin = _g(settings, 'shipping_gst') or _g(settings, 'billing_gst')
    if gstin:
        lines.append(Paragraph(f'GSTIN: <b>{_x(gstin)}</b>', st['org_line']))

    right_w = 68 * mm
    left_w = USABLE - right_w - 6 * mm
    logo = _logo_flowable(settings)
    if logo:
        left = Table([[logo, lines]], colWidths=[logo.drawWidth + 4 * mm, left_w - logo.drawWidth - 4 * mm])
        left.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP'),
                                  ('LEFTPADDING', (0, 0), (-1, -1), 0), ('RIGHTPADDING', (0, 0), (-1, -1), 0),
                                  ('TOPPADDING', (0, 0), (-1, -1), 0), ('BOTTOMPADDING', (0, 0), (-1, -1), 0)]))
    else:
        left = lines

    meta = Table([[Paragraph(label, st['meta_lbl']), Paragraph(value, st['meta_val'])] for label, value in meta_rows],
                 colWidths=[31 * mm, right_w - 31 * mm])
    meta.setStyle(TableStyle([
        ('BOX', (0, 0), (-1, -1), 0.6, RULE),
        ('LINEBELOW', (0, 0), (-1, -2), 0.4, HAIR),
        ('BACKGROUND', (0, 0), (0, -1), PANEL),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 2.6), ('BOTTOMPADDING', (0, 0), (-1, -1), 2.6),
        ('LEFTPADDING', (0, 0), (-1, -1), 5), ('RIGHTPADDING', (0, 0), (-1, -1), 5),
    ]))
    right = [Paragraph('PURCHASE ORDER', st['title'])]
    if status_tag:
        right.append(Paragraph(status_tag, st['tag']))
    right += [Spacer(1, 2.5 * mm), meta]

    head = Table([[left, '', right]], colWidths=[left_w, 6 * mm, right_w])
    head.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LEFTPADDING', (0, 0), (-1, -1), 0), ('RIGHTPADDING', (0, 0), (-1, -1), 0),
        ('TOPPADDING', (0, 0), (-1, -1), 0), ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
    ]))
    rule = Table([['']], colWidths=[USABLE], rowHeights=[1])
    rule.setStyle(TableStyle([('LINEABOVE', (0, 0), (-1, 0), 1.4, ACCENT)]))
    return [head, Spacer(1, 3.5 * mm), rule, Spacer(1, 3.5 * mm)]


def _party(st, name, attn=None, address=None, gstin=None, phone=None, email=None):
    out = [Paragraph(_x(name) or '-', st['box_name'])]
    if attn:
        out.append(Paragraph(f"<font color='{MUTED_HEX}'>Attn:</font> {_x(attn)}", st['box_line']))
    if address:
        out.append(Paragraph(_x(address), st['box_line']))
    for label, value in (('GSTIN', gstin), ('Phone', phone), ('Email', email)):
        if value:
            out.append(Paragraph(f"<font color='{MUTED_HEX}'>{label}:</font> {_x(value)}", st['box_line']))
    return out


def _parties(st, boxes):
    gap = 4 * mm
    col = (USABLE - 2 * gap) / 3
    titles, bodies = [], []
    for i, (title, body) in enumerate(boxes):
        if i:
            titles.append('')
            bodies.append('')
        titles.append(Paragraph(title.upper(), st['box_title']))
        bodies.append(body)
    tbl = Table([titles, bodies], colWidths=[col, gap, col, gap, col])
    style = [
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LEFTPADDING', (0, 0), (-1, -1), 6), ('RIGHTPADDING', (0, 0), (-1, -1), 6),
        ('TOPPADDING', (0, 0), (-1, 0), 4), ('BOTTOMPADDING', (0, 0), (-1, 0), 4),
        ('TOPPADDING', (0, 1), (-1, 1), 5), ('BOTTOMPADDING', (0, 1), (-1, 1), 6),
    ]
    for c in (0, 2, 4):
        style += [('BOX', (c, 0), (c, 1), 0.6, RULE), ('BACKGROUND', (c, 0), (c, 0), ACCENT_SOFT),
                  ('LINEBELOW', (c, 0), (c, 0), 0.6, RULE)]
    tbl.setStyle(TableStyle(style))
    return tbl


def _items_table(st, fig, mode, indian, pack_sizes):
    tax_head = {'intra': 'GST', 'inter': 'IGST', 'gst': 'GST', 'tax': 'TAX'}[mode]
    cw = [7 * mm, None, 16 * mm, 24 * mm, 26 * mm, 22 * mm, 27 * mm]
    cw[1] = USABLE - sum(c for c in cw if c)
    rows = [[Paragraph('#', st['th_c']), Paragraph('ITEM &amp; DESCRIPTION', st['th']),
             Paragraph('QTY', st['th_r']), Paragraph('RATE', st['th_r']),
             Paragraph('TAXABLE VALUE', st['th_r']), Paragraph(tax_head, st['th_r']),
             Paragraph('AMOUNT', st['th_r'])]]

    for idx, line in enumerate(fig['lines'], 1):
        item = line['item']
        details = []
        for label, value in (('Make', item.get('company')), ('Cat. No.', item.get('catalog_number')),
                             ('Pack', pack_sizes.get(str(item.get('item_id') or '')))):
            if _txt(value):
                details.append(f"{label}: {_x(value)}")
        desc = [Paragraph(_x(item.get('item_name')) or '-', st['td_b'])]
        if details:
            desc.append(Paragraph(' &nbsp;|&nbsp; '.join(details), st['td_sm']))
        tax_cell = Paragraph(
            f"{_group(line['tax'], indian)}<br/><font size='7' color='{MUTED_HEX}'>@ {_pct(line['rate'])}</font>",
            st['td_r'])
        rows.append([Paragraph(str(idx), st['td_c']), desc,
                     Paragraph(_qty(line['qty']), st['td_r']),
                     Paragraph(_group(line['price'], indian), st['td_r']),
                     Paragraph(_group(line['taxable'], indian), st['td_r']),
                     tax_cell,
                     Paragraph(_group(line['amount'], indian), st['td_rb'])])

    n = len(fig['lines'])
    if not n:
        rows.append(['', Paragraph('No line items on this order.', st['td_sm']), '', '', '', '', ''])
    rows.append(['', Paragraph(f"Total ({n} item{'s' if n != 1 else ''})", st['td_b']), '', '',
                 Paragraph(_group(fig['taxable'], indian), st['td_rb']),
                 Paragraph(_group(fig['tax'], indian), st['td_rb']),
                 Paragraph(_group(fig['taxable'] + fig['tax'], indian), st['td_rb'])])

    tbl = Table(rows, colWidths=cw, repeatRows=1)
    style = [
        ('BACKGROUND', (0, 0), (-1, 0), ACCENT),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('VALIGN', (0, 0), (-1, 0), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, 0), 5), ('BOTTOMPADDING', (0, 0), (-1, 0), 5),
        ('TOPPADDING', (0, 1), (-1, -1), 4), ('BOTTOMPADDING', (0, 1), (-1, -1), 4),
        ('LEFTPADDING', (0, 0), (-1, -1), 4), ('RIGHTPADDING', (0, 0), (-1, -1), 4),
        ('LINEBELOW', (0, 1), (-1, -2), 0.4, HAIR),
        ('BOX', (0, 0), (-1, -1), 0.6, RULE),
        ('BACKGROUND', (0, -1), (-1, -1), ACCENT_SOFT),
        ('LINEABOVE', (0, -1), (-1, -1), 0.8, RULE),
    ]
    for r in range(2, len(rows) - 1, 2):
        style.append(('BACKGROUND', (0, r), (-1, r), PANEL))
    tbl.setStyle(TableStyle(style))
    return tbl


def _tax_breakup(st, fig, mode, indian):
    if not fig['tax']:
        return None
    if mode == 'intra':
        head = ['RATE', 'TAXABLE', 'CGST', 'SGST', 'TOTAL TAX']
    elif mode == 'inter':
        head = ['RATE', 'TAXABLE', 'IGST', 'TOTAL TAX']
    else:
        head = ['RATE', 'TAXABLE', 'GST' if mode == 'gst' else 'TAX']
    rows = [[Paragraph(h, st['meta_lbl'] if i == 0 else ParagraphStyle('h', parent=st['meta_lbl'], alignment=TA_RIGHT))
             for i, h in enumerate(head)]]
    for rate, slot in fig['by_rate'].items():
        if not slot['taxable'] and not slot['tax']:
            continue
        if mode == 'intra':
            half = _pct(rate / 2)
            cgst, sgst = _split(slot['tax'])
            cells = [f'{_pct(rate)} ({half} + {half})', _group(slot['taxable'], indian),
                     _group(cgst, indian), _group(sgst, indian), _group(slot['tax'], indian)]
        elif mode == 'inter':
            cells = [_pct(rate), _group(slot['taxable'], indian), _group(slot['tax'], indian),
                     _group(slot['tax'], indian)]
        else:
            cells = [_pct(rate), _group(slot['taxable'], indian), _group(slot['tax'], indian)]
        rows.append([Paragraph(cells[0], st['small'])] + [Paragraph(c, st['small_r']) for c in cells[1:]])
    if len(rows) == 2 and mode != 'intra':
        return None   # a single rate is already shown in the totals panel
    widths = {5: [30 * mm, 19 * mm, 17 * mm, 17 * mm, 19 * mm], 4: [26 * mm, 26 * mm, 25 * mm, 25 * mm],
              3: [30 * mm, 36 * mm, 36 * mm]}[len(head)]
    tbl = Table(rows, colWidths=widths, hAlign='LEFT')
    tbl.setStyle(TableStyle([
        ('BOX', (0, 0), (-1, -1), 0.6, RULE),
        ('BACKGROUND', (0, 0), (-1, 0), PANEL),
        ('LINEBELOW', (0, 0), (-1, -2), 0.4, HAIR),
        ('TOPPADDING', (0, 0), (-1, -1), 3), ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
        ('LEFTPADDING', (0, 0), (-1, -1), 4), ('RIGHTPADDING', (0, 0), (-1, -1), 4),
    ]))
    return tbl


def _totals_panel(st, fig, mode, indian, symbol, code, width):
    rows = [('Taxable value', _group(fig['taxable'], indian))]
    if mode == 'intra':
        cgst = sgst = Decimal('0')
        for slot in fig['by_rate'].values():
            c, s = _split(slot['tax'])
            cgst += c
            sgst += s
        rows += [('CGST', _group(cgst, indian)), ('SGST', _group(sgst, indian))]
    elif mode == 'inter':
        rows.append(('IGST', _group(fig['tax'], indian)))
    else:
        rows.append(('GST' if mode == 'gst' else 'Tax', _group(fig['tax'], indian)))
    if fig['shipping']:
        rows.append(('Shipping &amp; handling', _group(fig['shipping'], indian)))
    if fig['round_off']:
        sign = '+' if fig['round_off'] > 0 else ''
        rows.append(('Round off', sign + _group(fig['round_off'], indian)))

    data = [[Paragraph(label, st['tot_lbl']), Paragraph(value, st['tot_val'])] for label, value in rows]
    data.append([Paragraph(f'Total ({code})', st['grand_lbl']),
                 Paragraph(f"{escape(symbol)}{_group(fig['grand'], indian)}", st['grand_val'])])
    tbl = Table(data, colWidths=[width * 0.46, width * 0.54])
    tbl.setStyle(TableStyle([
        ('BOX', (0, 0), (-1, -1), 0.6, RULE),
        ('LINEBELOW', (0, 0), (-1, -3), 0.4, HAIR),
        ('BACKGROUND', (0, -1), (-1, -1), ACCENT),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -2), 3.5), ('BOTTOMPADDING', (0, 0), (-1, -2), 3.5),
        ('TOPPADDING', (0, -1), (-1, -1), 6), ('BOTTOMPADDING', (0, -1), (-1, -1), 6),
        ('LEFTPADDING', (0, 0), (-1, -1), 6), ('RIGHTPADDING', (0, 0), (-1, -1), 6),
    ]))
    return tbl


def _term_lines(raw):
    lines = [l.strip() for l in re.split(r'\r?\n+', raw or '') if l.strip()]
    # Drop any numbering the user typed; the PDF numbers clauses itself.
    return [re.sub(r'^(\(?\d{1,2}[.)]|[-*•])\s*', '', l) for l in lines] or DEFAULT_TERMS


def _pack_sizes(po, items):
    ids = []
    for item in items:
        try:
            ids.append(uuid.UUID(str(item.get('item_id'))))
        except (ValueError, TypeError, AttributeError):
            continue
    if not ids:
        return {}
    try:
        from app.models import InventoryItem
        rows = (InventoryItem.query
                .filter(InventoryItem.organization_id == po.organization_id, InventoryItem.id.in_(ids))
                .with_entities(InventoryItem.id, InventoryItem.pack_size).all())
        return {str(i): _txt(p) for i, p in rows if _txt(p)}
    except Exception:
        return {}


def _load_items(po):
    try:
        items = json.loads(po.items_json) if po.items_json else []
    except (TypeError, ValueError):
        return []
    return [i for i in items if isinstance(i, dict)]


# ── Main entry point ──────────────────────────────────────────────────────────
def generate_enhanced_po_pdf(po, settings, return_data=False):
    from app.services.org_settings import currency_code, pdf_currency

    code = currency_code(settings) if settings is not None else 'INR'
    symbol = pdf_currency(settings) if settings is not None else 'Rs. '
    indian = code == 'INR'
    st = _styles()

    supplier = getattr(po, 'supplier', None)
    org_name = _g(settings, 'organization_name') or 'Organisation'
    status = (_g(po, 'status') or 'draft').lower()
    po_number = _g(po, 'po_number') or '-'

    items = _load_items(po)
    fig = compute_po(items, getattr(po, 'shipping', 0), getattr(po, 'round_off', 0))
    delivery_gstin = _g(settings, 'shipping_gst')
    mode = tax_mode(code, _g(supplier, 'gst_no'), delivery_gstin)

    # ── Document ──────────────────────────────────────────────────────────────
    buffer = BytesIO()
    doc = BaseDocTemplate(buffer, pagesize=A4, leftMargin=MARGIN, rightMargin=MARGIN,
                          topMargin=MARGIN, bottomMargin=FOOTER_H,
                          title=f'Purchase Order {po_number}', author=org_name,
                          subject=f"Purchase order to {_g(supplier, 'name')}")
    body_h = H - MARGIN - FOOTER_H
    first = Frame(MARGIN, FOOTER_H, USABLE, body_h, id='first',
                  leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
    later = Frame(MARGIN, FOOTER_H, USABLE, body_h - RUNNING_HEADER_H, id='later',
                  leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
    watermark = 'CANCELLED' if status == 'cancelled' else None
    on_page = _on_page(po_number, org_name, watermark)
    doc.addPageTemplates([PageTemplate(id='first', frames=[first], onPage=on_page),
                          PageTemplate(id='later', frames=[later], onPage=on_page)])

    elems = [NextPageTemplate('later')]

    # ── Letterhead and order details ──────────────────────────────────────────
    project = _g(po, 'project_name') or _g(getattr(po, 'project', None), 'name')
    raised_by = getattr(po, 'approved_by_rel', None)
    raised_by = _g(raised_by, 'full_name') or _g(raised_by, 'name') or _g(raised_by, 'email')
    meta_rows = [('PO NUMBER', _x(po_number)), ('PO DATE', _fmt_date(getattr(po, 'created_at', None)))]
    if _g(po, 'quotation_number'):
        meta_rows.append(('QUOTATION REF.', _x(po.quotation_number)))
    if project:
        meta_rows.append(('PROJECT', _x(project)))
    if raised_by:
        meta_rows.append(('RAISED BY', _x(raised_by)))
    if code == 'INR' and _gst_state(delivery_gstin):
        state = _gst_state(delivery_gstin)
        meta_rows.append(('PLACE OF SUPPLY', f'{escape(_GST_STATES.get(state, "State"))} ({state})'))
    status_tag = {'draft': 'DRAFT - NOT YET ISSUED', 'cancelled': 'CANCELLED'}.get(status)
    elems += _letterhead(po, settings, st, meta_rows, status_tag)

    # ── Parties ───────────────────────────────────────────────────────────────
    same = getattr(settings, 'same_as_shipping', True)
    ship_name = _g(settings, 'shipping_name') or org_name
    if same or not _g(settings, 'billing_address'):
        bill = (_g(settings, 'billing_name') or ship_name, _g(settings, 'shipping_address'),
                _g(settings, 'shipping_gst'))
    else:
        bill = (_g(settings, 'billing_name') or org_name, _g(settings, 'billing_address'),
                _g(settings, 'billing_gst') or _g(settings, 'shipping_gst'))
    elems.append(_parties(st, [
        ('Vendor', _party(st, _g(supplier, 'name'), _g(supplier, 'contact_person'), _g(supplier, 'address'),
                          _g(supplier, 'gst_no'), _g(supplier, 'phone'), _g(supplier, 'email'))),
        ('Ship to', _party(st, ship_name, _g(settings, 'shipping_contact'), _g(settings, 'shipping_address'),
                           _g(settings, 'shipping_gst'), _g(settings, 'shipping_phone'))),
        ('Bill to', _party(st, bill[0], None, bill[1], bill[2], None, _g(settings, 'contact_email'))),
    ]))
    elems.append(Spacer(1, 5 * mm))

    # ── Line items ────────────────────────────────────────────────────────────
    from app.services.org_settings import CURRENCIES
    currency_name = CURRENCIES.get(code, ('', code))[1]
    elems.append(Paragraph(f'All amounts in {escape(currency_name)} ({code})', st['caption']))
    elems.append(Spacer(1, 1.5 * mm))
    elems.append(_items_table(st, fig, mode, indian, _pack_sizes(po, items)))
    elems.append(Spacer(1, 4 * mm))

    # ── Amount in words, tax breakup and totals ───────────────────────────────
    right_w = 74 * mm
    left_w = USABLE - right_w - 6 * mm
    left = [Paragraph('AMOUNT IN WORDS', st['section']),
            Paragraph(escape(amount_in_words(fig['grand'], code)), st['words'])]
    breakup = _tax_breakup(st, fig, mode, indian)
    if breakup is not None:
        left += [Spacer(1, 4 * mm), Paragraph('TAX BREAKUP', st['section']), breakup]
    summary = Table([[left, '', _totals_panel(st, fig, mode, indian, symbol, code, right_w)]],
                    colWidths=[left_w, 6 * mm, right_w])
    summary.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LEFTPADDING', (0, 0), (-1, -1), 0), ('RIGHTPADDING', (0, 0), (-1, -1), 0),
        ('TOPPADDING', (0, 0), (-1, -1), 0), ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
    ]))
    elems.append(KeepTogether([summary]))
    elems.append(Spacer(1, 5 * mm))

    # ── Notes ─────────────────────────────────────────────────────────────────
    notes = _g(po, 'notes')
    if notes:
        box = Table([[Paragraph(_x(notes), st['small'])]], colWidths=[USABLE])
        box.setStyle(TableStyle([
            ('BOX', (0, 0), (-1, -1), 0.6, RULE), ('BACKGROUND', (0, 0), (-1, -1), PANEL),
            ('LEFTPADDING', (0, 0), (-1, -1), 6), ('RIGHTPADDING', (0, 0), (-1, -1), 6),
            ('TOPPADDING', (0, 0), (-1, -1), 5), ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
        ]))
        elems.append(KeepTogether([Paragraph('NOTES / SPECIAL INSTRUCTIONS', st['section']), box]))
        elems.append(Spacer(1, 4 * mm))

    # ── Commercial terms ──────────────────────────────────────────────────────
    commercial = [(label, _g(settings, attr)) for label, attr in (
        ('Payment terms', 'payment_terms'), ('Delivery terms', 'delivery_terms'),
        ('Quality requirements', 'quality_terms')) if _g(settings, attr)]
    if commercial:
        tbl = Table([[Paragraph(label, st['sig_lbl']), Paragraph(_x(value), st['small'])]
                     for label, value in commercial], colWidths=[38 * mm, USABLE - 38 * mm])
        tbl.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('LINEBELOW', (0, 0), (-1, -2), 0.4, HAIR),
            ('BOX', (0, 0), (-1, -1), 0.6, RULE),
            ('BACKGROUND', (0, 0), (0, -1), PANEL),
            ('LEFTPADDING', (0, 0), (-1, -1), 6), ('RIGHTPADDING', (0, 0), (-1, -1), 6),
            ('TOPPADDING', (0, 0), (-1, -1), 2.8), ('BOTTOMPADDING', (0, 0), (-1, -1), 2.8),
        ]))
        elems.append(KeepTogether([Paragraph('COMMERCIAL TERMS', st['section']), tbl]))
        elems.append(Spacer(1, 4 * mm))

    # ── Terms and conditions ──────────────────────────────────────────────────
    terms = _term_lines(_g(settings, 'terms_and_conditions'))
    terms_tbl = Table([[Paragraph(f'{i}.', st['term_no']), Paragraph(_x(t), st['term'])]
                       for i, t in enumerate(terms, 1)], colWidths=[6 * mm, USABLE - 6 * mm])
    terms_tbl.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LEFTPADDING', (0, 0), (-1, -1), 0), ('RIGHTPADDING', (0, 0), (0, -1), 3),
        ('TOPPADDING', (0, 0), (-1, -1), 1), ('BOTTOMPADDING', (0, 0), (-1, -1), 1.5),
    ]))
    terms_block = [Paragraph('TERMS &amp; CONDITIONS', st['section']), terms_tbl, Spacer(1, 7 * mm)]

    # ── Signatures ────────────────────────────────────────────────────────────
    half = (USABLE - 20 * mm) / 2
    sig = Table([
        [Paragraph('Accepted by the supplier', st['sig_lbl']), '',
         Paragraph(f'For <b>{_x(org_name)}</b>', st['sig_lbl'])],
        [Spacer(1, 13 * mm), '', Spacer(1, 13 * mm)],
        [Paragraph(_x(_g(supplier, 'name')) or 'Supplier', st['sig_name']), '',
         Paragraph('Authorised signatory', st['sig_name'])],
        [Paragraph('Signature, seal and date', st['sig_lbl']), '',
         Paragraph(f'Date: {_fmt_date(getattr(po, "created_at", None))}', st['sig_lbl'])],
    ], colWidths=[half, 20 * mm, half])
    sig.setStyle(TableStyle([
        ('LINEBELOW', (0, 1), (0, 1), 0.8, BODY),
        ('LINEBELOW', (2, 1), (2, 1), 0.8, BODY),
        ('LEFTPADDING', (0, 0), (-1, -1), 0), ('RIGHTPADDING', (0, 0), (-1, -1), 0),
        ('TOPPADDING', (0, 0), (-1, -1), 1.5), ('BOTTOMPADDING', (0, 0), (-1, -1), 1.5),
    ]))
    # Terms and signatures move to the next page together rather than leaving
    # the signatures stranded on a page of their own.
    elems.append(KeepTogether(terms_block + [sig]))

    doc.build(elems, canvasmaker=_numbered_canvas(po_number, org_name))
    buffer.seek(0)

    if return_data:
        return buffer

    from flask import send_file
    return send_file(buffer, as_attachment=True, download_name=f'PO_{po_number}.pdf',
                     mimetype='application/pdf')
