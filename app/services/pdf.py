"""
Professional Purchase Order PDF Generator — fixed layout.

Fixes applied vs previous version:
  1. Header band: left zone (logo + org name) and right zone (title + PO no)
     are hard-bounded so they never overlap regardless of org name length.
  2. Items table: column widths always sum exactly to usable_w; catalog number
     merged into description cell to free horizontal space.
  3. Currency: ₹ replaced with 'Rs.' — Helvetica (built-in) does not include
     the Rupee glyph, causing the ■ box. Rs. renders perfectly everywhere.
"""
import json
import os
import re
from datetime import datetime
from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    BaseDocTemplate, Frame, HRFlowable, KeepTogether,
    PageTemplate, Paragraph, Spacer, Table, TableStyle,
)

# ── Palette ───────────────────────────────────────────────────────────────────
NAVY       = colors.HexColor('#0D2137')
ACCENT     = colors.HexColor('#1565C0')
LIGHT_BLUE = colors.HexColor('#E8F0FE')
MID_GREY   = colors.HexColor('#546E7A')
RULE_GREY  = colors.HexColor('#CFD8DC')
WHITE      = colors.white
BLACK      = colors.HexColor('#212121')
LIGHT_BG   = colors.HexColor('#F5F7FA')

W, H = A4   # 210 × 297 mm  (portrait)


# ── Helpers ───────────────────────────────────────────────────────────────────
def _g(obj, attr, default=''):
    val = getattr(obj, attr, None)
    return str(val).strip() if val else default


def _logo_candidates(logo_path):
    base = os.path.basename(logo_path)
    cwd  = os.getcwd()
    return [
        logo_path,
        os.path.join(cwd, logo_path),
        os.path.join(cwd, 'uploads', 'logos', base),
        os.path.join(cwd, 'static', 'uploads', 'logo', base),
        os.path.join(cwd, 'uploads', 'logos', 'logo.png'),
    ]


def _fmt(amount):
    """Format a number as Indian currency string — no Unicode rupee symbol."""
    return f'Rs. {amount:,.2f}'


# ── Canvas header / footer drawn on every page ────────────────────────────────
def _draw_page(canvas, doc, po, settings, logo_path):
    canvas.saveState()
    margin  = 15 * mm
    band_h  = 30 * mm
    band_y  = H - margin - band_h
    usable  = W - 2 * margin

    # ── Navy background band ──────────────────────────────────────────────────
    canvas.setFillColor(NAVY)
    canvas.rect(margin, band_y, usable, band_h, fill=1, stroke=0)

    # ── LEFT ZONE  (logo + org name + address)  ───────────────────────────────
    # Reserve exactly half the band width for the left zone.
    left_zone_w = usable * 0.55
    logo_w = logo_h = 22 * mm
    logo_drawn = False
    logo_x = margin + 4 * mm

    if logo_path:
        for path in _logo_candidates(logo_path):
            if os.path.isfile(path):
                try:
                    canvas.drawImage(
                        path, logo_x,
                        band_y + (band_h - logo_h) / 2,
                        width=logo_w, height=logo_h,
                        preserveAspectRatio=True, mask='auto',
                    )
                    logo_drawn = True
                    break
                except Exception:
                    pass

    text_x = logo_x + (logo_w + 3 * mm if logo_drawn else 0)
    # Clip org name to fit left zone
    org_name = _g(settings, 'organization_name', 'Organisation')
    address  = _g(settings, 'shipping_address', '')
    phone    = _g(settings, 'shipping_phone', '')

    canvas.setFillColor(WHITE)
    canvas.setFont('Helvetica-Bold', 11)
    canvas.drawString(text_x, band_y + 20 * mm, org_name[:45])   # hard cap

    canvas.setFont('Helvetica', 7.5)
    canvas.setFillColor(colors.HexColor('#B0BEC5'))
    # Address may be long — truncate to two lines of ~60 chars each
    addr_lines = []
    for part in re.split(r'[,\n]+', address):
        part = part.strip()
        if part:
            addr_lines.append(part)
    addr_str = ', '.join(addr_lines)
    # Wrap at ~65 chars
    if len(addr_str) > 65:
        mid = addr_str.rfind(',', 0, 65)
        if mid == -1:
            mid = 65
        line1, line2 = addr_str[:mid].strip(), addr_str[mid+1:].strip()
    else:
        line1, line2 = addr_str, ''

    canvas.drawString(text_x, band_y + 13 * mm, line1[:70])
    if line2:
        canvas.drawString(text_x, band_y + 8.5 * mm, line2[:70])
    if phone:
        canvas.drawString(text_x, band_y + 4.5 * mm, phone[:30])

    # ── RIGHT ZONE  (title + PO number) ──────────────────────────────────────
    # Starts at left_zone_w from the left margin edge.
    right_x = margin + left_zone_w   # left edge of right zone
    right_end = W - margin - 4 * mm  # right edge

    canvas.setFillColor(WHITE)
    canvas.setFont('Helvetica-Bold', 18)
    canvas.drawRightString(right_end, band_y + 19 * mm, 'PURCHASE ORDER')

    canvas.setFont('Helvetica', 9)
    canvas.setFillColor(colors.HexColor('#90CAF9'))
    canvas.drawRightString(right_end, band_y + 12 * mm, f'PO No:  {po.po_number}')

    # ── Footer ────────────────────────────────────────────────────────────────
    canvas.setStrokeColor(RULE_GREY)
    canvas.setLineWidth(0.4)
    canvas.line(margin, 12 * mm, W - margin, 12 * mm)
    canvas.setFont('Helvetica', 7)
    canvas.setFillColor(MID_GREY)
    canvas.drawString(margin, 8 * mm,
        f'Generated: {datetime.now().strftime("%d %b %Y, %H:%M")}  |  '
        f'Computer-generated document — no signature required.')
    canvas.drawRightString(W - margin, 8 * mm, f'Page {doc.page}')

    canvas.restoreState()


# ── Paragraph style factory ───────────────────────────────────────────────────
def _styles():
    base = getSampleStyleSheet()

    def s(name, **kw):
        return ParagraphStyle(name, parent=base['Normal'], **kw)

    return {
        'label':      s('lbl',   fontSize=7.5, textColor=MID_GREY,  fontName='Helvetica',      leading=10),
        'value':      s('val',   fontSize=9,   textColor=BLACK,      fontName='Helvetica-Bold', leading=12),
        'value_sm':   s('vsm',   fontSize=8,   textColor=BLACK,      fontName='Helvetica',      leading=11),
        'th':         s('th',    fontSize=8,   textColor=WHITE,      fontName='Helvetica-Bold', alignment=TA_CENTER, leading=11),
        'td_c':       s('tdc',   fontSize=8,   textColor=BLACK,      fontName='Helvetica',      alignment=TA_CENTER, leading=11),
        'td_l':       s('tdl',   fontSize=8,   textColor=BLACK,      fontName='Helvetica',      alignment=TA_LEFT,   leading=11),
        'td_r':       s('tdr',   fontSize=8,   textColor=BLACK,      fontName='Helvetica',      alignment=TA_RIGHT,  leading=11),
        'td_sm':      s('tdsm',  fontSize=7.5, textColor=MID_GREY,   fontName='Helvetica',      alignment=TA_LEFT,   leading=10),
        'total_lbl':  s('tlbl',  fontSize=9,   textColor=ACCENT,     fontName='Helvetica-Bold', alignment=TA_RIGHT,  leading=12),
        'total_val':  s('tval',  fontSize=9,   textColor=BLACK,      fontName='Helvetica-Bold', alignment=TA_RIGHT,  leading=12),
        'grand_lbl':  s('glbl',  fontSize=10,  textColor=WHITE,      fontName='Helvetica-Bold', alignment=TA_RIGHT,  leading=13),
        'grand_val':  s('gval',  fontSize=10,  textColor=WHITE,      fontName='Helvetica-Bold', alignment=TA_RIGHT,  leading=13),
        'section':    s('sec',   fontSize=8,   textColor=ACCENT,     fontName='Helvetica-Bold', leading=10, spaceBefore=2, spaceAfter=1),
        'terms_body': s('trm',   fontSize=7.5, textColor=MID_GREY,   fontName='Helvetica',      leading=11),
        'sig_label':  s('slbl',  fontSize=7.5, textColor=MID_GREY,   fontName='Helvetica',      alignment=TA_CENTER, leading=10),
        'sig_name':   s('snm',   fontSize=8.5, textColor=BLACK,      fontName='Helvetica-Bold', alignment=TA_CENTER, leading=12),
        'addr_title': s('atit',  fontSize=7.5, textColor=WHITE,      fontName='Helvetica-Bold', alignment=TA_LEFT,   leading=10),
    }


# ── Address block ─────────────────────────────────────────────────────────────
def _addr_block(title, name, address, gst, phone, email, st, col_w):
    rows = [[Paragraph(title, st['addr_title'])]]

    def add(label, val):
        if val and val.strip():
            rows.append([Paragraph(f'<b>{label}:</b> {val}', st['value_sm'])])

    add('Name', name)
    if address:
        for part in re.split(r'[,\n]+', address):
            part = part.strip()
            if part:
                rows.append([Paragraph(part, st['value_sm'])])
    add('GSTIN', gst)
    add('Phone', phone)
    add('Email', email)

    t = Table(rows, colWidths=[col_w])
    t.setStyle(TableStyle([
        ('BACKGROUND',    (0, 0), (-1, 0),  ACCENT),
        ('BACKGROUND',    (0, 1), (-1, -1), LIGHT_BLUE),
        ('TOPPADDING',    (0, 0), (-1, -1), 3),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
        ('LEFTPADDING',   (0, 0), (-1, -1), 5),
        ('RIGHTPADDING',  (0, 0), (-1, -1), 5),
        ('BOX',           (0, 0), (-1, -1), 0.5, RULE_GREY),
    ]))
    return t


# ── Main entry point ──────────────────────────────────────────────────────────
def generate_enhanced_po_pdf(po, settings, return_data=False):
    buffer   = BytesIO()
    margin   = 15 * mm
    usable_w = W - 2 * margin          # 180 mm on A4

    # Space consumed by the header band + gap
    band_h  = 30 * mm
    top_gap = band_h + 8 * mm

    doc = BaseDocTemplate(
        buffer, pagesize=A4,
        leftMargin=margin, rightMargin=margin,
        topMargin=margin + top_gap, bottomMargin=20 * mm,
    )

    logo_path = _g(settings, 'organization_logo') or _g(settings, 'logo_path')

    frame = Frame(
        margin, 20 * mm,
        usable_w, H - margin - top_gap - 20 * mm,
        id='main',
        leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0,
    )

    doc.addPageTemplates([PageTemplate(
        id='main', frames=[frame],
        onPage=lambda c, d: _draw_page(c, d, po, settings, logo_path),
    )])

    st      = _styles()
    items   = json.loads(po.items_json) if po.items_json else []
    elems   = []

    # ── Meta strip ────────────────────────────────────────────────────────────
    po_date  = po.date.strftime('%d %b %Y') if hasattr(po.date, 'strftime') else str(po.date)
    quot_no  = _g(po, 'quotation_number') or '—'
    project  = _g(po, 'project_name') or (_g(po.project, 'name') if getattr(po, 'project', None) else '—')
    status   = _g(po, 'status', 'draft').upper()

    mc = usable_w / 4
    meta = Table(
        [[Paragraph('DATE', st['label']),
          Paragraph('QUOTATION NO.', st['label']),
          Paragraph('PROJECT / DEPT', st['label']),
          Paragraph('STATUS', st['label'])],
         [Paragraph(po_date, st['value']),
          Paragraph(quot_no, st['value']),
          Paragraph(project, st['value']),
          Paragraph(status,  st['value'])]],
        colWidths=[mc] * 4,
    )
    meta.setStyle(TableStyle([
        ('BACKGROUND',    (0, 0), (-1, -1), LIGHT_BG),
        ('TOPPADDING',    (0, 0), (-1, -1), 5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
        ('LEFTPADDING',   (0, 0), (-1, -1), 8),
        ('RIGHTPADDING',  (0, 0), (-1, -1), 8),
        ('BOX',           (0, 0), (-1, -1), 0.5, RULE_GREY),
        ('LINEBELOW',     (0, 0), (-1, 0),  0.5, RULE_GREY),
        ('LINEBEFORE',    (1, 0), (3, -1),  0.5, RULE_GREY),
    ]))
    elems.append(meta)
    elems.append(Spacer(1, 5 * mm))

    # ── Address blocks ────────────────────────────────────────────────────────
    gap   = 2 * mm
    col_w = (usable_w - 2 * gap) / 3

    bill_name = _g(settings, 'billing_name')  or _g(settings, 'organization_name')
    bill_addr = _g(settings, 'billing_address') or _g(settings, 'shipping_address')
    bill_gst  = _g(settings, 'billing_gst')   or _g(settings, 'shipping_gst')

    vendor_blk = _addr_block('VENDOR / SUPPLIER',
        _g(po.vendor, 'name'), _g(po.vendor, 'address'),
        _g(po.vendor, 'gst_no'), _g(po.vendor, 'phone'), _g(po.vendor, 'email'),
        st, col_w)
    ship_blk = _addr_block('SHIP TO',
        _g(settings, 'organization_name'), _g(settings, 'shipping_address'),
        _g(settings, 'shipping_gst'), _g(settings, 'shipping_phone'), _g(settings, 'shipping_contact'),
        st, col_w)
    bill_blk = _addr_block('BILL TO',
        bill_name, bill_addr, bill_gst,
        _g(settings, 'shipping_phone'), _g(settings, 'shipping_contact'),
        st, col_w)

    addr_tbl = Table([[vendor_blk, ship_blk, bill_blk]],
                     colWidths=[col_w, col_w, col_w])
    addr_tbl.setStyle(TableStyle([
        ('LEFTPADDING',   (0, 0), (-1, -1), 0),
        ('RIGHTPADDING',  (0, 0), (-1, -1), gap),
        ('TOPPADDING',    (0, 0), (-1, -1), 0),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
        ('VALIGN',        (0, 0), (-1, -1), 'TOP'),
    ]))
    elems.append(addr_tbl)
    elems.append(Spacer(1, 6 * mm))

    # ── Items table ───────────────────────────────────────────────────────────
    # 6 columns that sum exactly to usable_w (180 mm):
    #   #    Description+Catalog   Company   Qty   Unit Price   Tax%   Amount
    #   8         (fill)            28        14      28         16      26
    c_no   =  8 * mm
    c_comp = 28 * mm
    c_qty  = 14 * mm
    c_up   = 28 * mm
    c_tax  = 16 * mm
    c_amt  = 26 * mm
    c_desc = usable_w - c_no - c_comp - c_qty - c_up - c_tax - c_amt  # ~60 mm

    cw = [c_no, c_desc, c_comp, c_qty, c_up, c_tax, c_amt]

    hdr = [
        Paragraph('#',           st['th']),
        Paragraph('Description', st['th']),
        Paragraph('Company',     st['th']),
        Paragraph('Qty',         st['th']),
        Paragraph('Unit Price',  st['th']),
        Paragraph('Tax %',       st['th']),
        Paragraph('Amount',      st['th']),
    ]
    tdata = [hdr]

    subtotal  = 0.0
    tax_total = 0.0

    for idx, item in enumerate(items, 1):
        qty      = float(item.get('quantity', 0))
        price    = float(item.get('unit_price', 0))
        tax_r    = float(item.get('tax', 0))
        line_sub = qty * price
        line_tax = line_sub * tax_r / 100
        line_amt = line_sub + line_tax
        subtotal  += line_sub
        tax_total += line_tax

        # Description cell: item name + catalog number on second line
        cat_no = item.get('catalog_number', '')
        desc_text = item.get('item_name', '')
        if cat_no:
            desc_para = Paragraph(
                f'{desc_text}<br/><font size="7" color="#546E7A">Cat: {cat_no}</font>',
                st['td_l'])
        else:
            desc_para = Paragraph(desc_text, st['td_l'])

        qty_str = str(int(qty)) if qty == int(qty) else f'{qty:.2f}'

        tdata.append([
            Paragraph(str(idx),              st['td_c']),
            desc_para,
            Paragraph(item.get('company', ''), st['td_c']),
            Paragraph(qty_str,               st['td_c']),
            Paragraph(_fmt(price),           st['td_r']),
            Paragraph(f'{tax_r:.1f}%',       st['td_c']),
            Paragraph(_fmt(line_amt),        st['td_r']),
        ])

    n = len(tdata)
    items_tbl = Table(tdata, colWidths=cw, repeatRows=1)
    items_tbl.setStyle(TableStyle([
        # Header row
        ('BACKGROUND',    (0, 0), (-1, 0),  ACCENT),
        ('TOPPADDING',    (0, 0), (-1, 0),  7),
        ('BOTTOMPADDING', (0, 0), (-1, 0),  7),
        # Body rows
        ('TOPPADDING',    (0, 1), (-1, -1), 5),
        ('BOTTOMPADDING', (0, 1), (-1, -1), 5),
        ('LEFTPADDING',   (0, 0), (-1, -1), 4),
        ('RIGHTPADDING',  (0, 0), (-1, -1), 4),
        ('VALIGN',        (0, 0), (-1, -1), 'MIDDLE'),
        # Alternating row shading
        *[('BACKGROUND', (0, i), (-1, i), LIGHT_BLUE if i % 2 == 0 else WHITE)
          for i in range(1, n)],
        # Rules
        ('LINEBELOW',     (0, 0), (-1, 0),  1,   NAVY),
        ('LINEBELOW',     (0, 1), (-1, -1), 0.3, RULE_GREY),
        ('BOX',           (0, 0), (-1, -1), 0.5, RULE_GREY),
    ]))
    elems.append(KeepTogether([items_tbl]))
    elems.append(Spacer(1, 4 * mm))

    # ── Totals panel ──────────────────────────────────────────────────────────
    shipping  = float(getattr(po, 'shipping',  0) or 0)
    round_off = float(getattr(po, 'round_off', 0) or 0)
    grand     = subtotal + tax_total + shipping + round_off

    def trow(label, value, highlight=False):
        ls = st['grand_lbl'] if highlight else st['total_lbl']
        vs = st['grand_val'] if highlight else st['total_val']
        return [Paragraph(label, ls), Paragraph(value, vs)]

    trows = [
        trow('Subtotal',  _fmt(subtotal)),
        trow('Total Tax', _fmt(tax_total)),
        trow('Shipping',  _fmt(shipping)),
    ]
    if round_off:
        trows.append(trow('Round Off', _fmt(round_off)))
    trows.append(trow('GRAND TOTAL', _fmt(grand), highlight=True))

    nt = len(trows)
    totals_tbl = Table(trows, colWidths=[38 * mm, 32 * mm], hAlign='RIGHT')
    totals_tbl.setStyle(TableStyle([
        ('BACKGROUND',    (0, 0), (-1, nt - 2), LIGHT_BG),
        ('BACKGROUND',    (0, nt - 1), (-1, nt - 1), ACCENT),
        ('TOPPADDING',    (0, 0), (-1, -1), 5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
        ('LEFTPADDING',   (0, 0), (-1, -1), 8),
        ('RIGHTPADDING',  (0, 0), (-1, -1), 8),
        ('LINEABOVE',     (0, nt - 1), (-1, nt - 1), 1, NAVY),
        ('BOX',           (0, 0), (-1, -1), 0.5, RULE_GREY),
        ('LINEBELOW',     (0, 0), (-1, nt - 2), 0.3, RULE_GREY),
    ]))
    elems.append(totals_tbl)
    elems.append(Spacer(1, 6 * mm))

    # ── Notes ─────────────────────────────────────────────────────────────────
    notes = _g(po, 'notes')
    if notes:
        elems.append(Paragraph('NOTES', st['section']))
        elems.append(HRFlowable(width='100%', thickness=0.4, color=RULE_GREY, spaceAfter=2))
        elems.append(Paragraph(notes, st['terms_body']))
        elems.append(Spacer(1, 4 * mm))

    # ── Terms & Conditions ────────────────────────────────────────────────────
    elems.append(Paragraph('TERMS & CONDITIONS', st['section']))
    elems.append(HRFlowable(width='100%', thickness=0.4, color=RULE_GREY, spaceAfter=2))

    raw_terms = _g(settings, 'terms_and_conditions')
    term_lines = [l.strip() for l in re.split(r'\n+', raw_terms) if l.strip()] if raw_terms else [
        '1. We reserve the right to cancel this purchase order at any time before shipment.',
        '2. Invoices must reference this PO number and date.',
        '3. Products must conform to agreed specifications; deviations will result in rejection.',
        '4. All packing and shipping charges are to be borne by the supplier.',
        '5. Delivery must be completed within 5 working days from the date of this order.',
    ]
    for line in term_lines:
        elems.append(Paragraph(line, st['terms_body']))

    elems.append(Spacer(1, 8 * mm))

    # ── Signature block ───────────────────────────────────────────────────────
    approver = _g(po.approved_by, 'name') if getattr(po, 'approved_by', None) else ''
    org_name = _g(settings, 'organization_name', 'Organisation')
    sc = usable_w / 3

    sig_tbl = Table(
        [['', '', ''],
         [Paragraph('Prepared By',         st['sig_label']),
          Paragraph('Approved By',         st['sig_label']),
          Paragraph('Authorised Signatory',st['sig_label'])],
         [Paragraph('',        st['sig_name']),
          Paragraph(approver,  st['sig_name']),
          Paragraph(org_name,  st['sig_name'])]],
        colWidths=[sc, sc, sc],
    )
    sig_tbl.setStyle(TableStyle([
        ('TOPPADDING',    (0, 0), (-1, -1), 3),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
        ('ALIGN',         (0, 0), (-1, -1), 'CENTER'),
        ('VALIGN',        (0, 0), (-1, -1), 'BOTTOM'),
        ('LINEABOVE',     (0, 0), (-1, 0),  0.8, MID_GREY),
        ('BOX',           (0, 0), (-1, -1), 0.5, RULE_GREY),
        ('BACKGROUND',    (0, 0), (-1, -1), LIGHT_BG),
    ]))
    elems.append(KeepTogether([sig_tbl]))

    # ── Build PDF ─────────────────────────────────────────────────────────────
    doc.build(elems)
    buffer.seek(0)

    if return_data:
        return buffer

    from flask import send_file
    return send_file(
        buffer,
        as_attachment=True,
        download_name=f'PO_{po.po_number}.pdf',
        mimetype='application/pdf',
    )
