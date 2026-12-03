"""
Professional Purchase Order PDF Generator — Modern Corporate Layout.

Fixes applied:
  1. Removed heavy block colors and gradient bounds for a clean, minimalist design.
  2. Aligned and properly spaced headers for corporate appeal.
  3. Restructured tabular data and signature lines for standard commercial PO format.
"""
import json
import contextvars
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
    BaseDocTemplate, Frame, KeepTogether, PageTemplate,
    Paragraph, Spacer, Table, TableStyle,
)

# ── Palette ───────────────────────────────────────────────────────────────────
ACCENT     = colors.HexColor('#2C3E50') # Dark slate
LIGHT_BLUE = colors.HexColor('#F8FAFC')
MID_GREY   = colors.HexColor('#64748B')
RULE_GREY  = colors.HexColor('#E2E8F0')
DARK_GREY  = colors.HexColor('#1E293B')
WHITE      = colors.white
BLACK      = colors.HexColor('#0F172A')
LIGHT_BG   = colors.HexColor('#F1F5F9')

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


_CURRENCY = contextvars.ContextVar('pdf_currency', default='Rs. ')


def _fmt(amount):
    """Format a number in the organisation's currency (Latin-1 text, the PDF fonts lack ₹/€)."""
    return f'{_CURRENCY.get()}{amount:,.2f}'


# ── Canvas header / footer drawn on every page ────────────────────────────────
def _draw_page(canvas, doc, po, settings, logo_path):
    canvas.saveState()
    margin  = 15 * mm
    band_h  = 35 * mm
    band_y  = H - margin - band_h
    usable  = W - 2 * margin

    # ── Header ────────────────────────────────────────────────────────────────
    logo_w = logo_h = 24 * mm
    logo_drawn = False
    logo_x = margin

    if logo_path:
        for path in _logo_candidates(logo_path):
            if os.path.isfile(path):
                try:
                    canvas.drawImage(
                        path, logo_x,
                        band_y + (band_h - logo_h) / 2 + 3 * mm,
                        width=logo_w, height=logo_h,
                        preserveAspectRatio=True, mask='auto',
                    )
                    logo_drawn = True
                    break
                except Exception:
                    pass

    text_x = logo_x + (logo_w + 6 * mm if logo_drawn else 0)
    
    org_name = _g(settings, 'organization_name', 'Organisation')
    address  = _g(settings, 'shipping_address', '')
    phone    = _g(settings, 'shipping_phone', '')
    gst      = _g(settings, 'shipping_gst', '')

    canvas.setFillColor(BLACK)
    canvas.setFont('Helvetica-Bold', 15)
    canvas.drawString(text_x, band_y + 26 * mm, org_name[:50])

    canvas.setFont('Helvetica', 9)
    canvas.setFillColor(MID_GREY)
    y_pos = band_y + 20 * mm
    
    for part in re.split(r'[,\n]+', address):
        part = part.strip()
        if part:
            canvas.drawString(text_x, y_pos, part[:70])
            y_pos -= 4 * mm

    email = _g(settings, 'contact_email', '')
    contact = ' · '.join(x for x in (f"Phone: {phone[:30]}" if phone else '', email[:50]) if x)
    if contact:
        canvas.drawString(text_x, y_pos, contact)
        y_pos -= 4 * mm
    if gst:
        canvas.drawString(text_x, y_pos, f"GSTIN: {gst[:30]}")

    # Right side text
    right_end = W - margin
    canvas.setFillColor(ACCENT)
    canvas.setFont('Helvetica-Bold', 22)
    canvas.drawRightString(right_end, band_y + 24 * mm, 'PURCHASE ORDER')

    canvas.setFillColor(DARK_GREY)
    canvas.setFont('Helvetica-Bold', 11)
    canvas.drawRightString(right_end, band_y + 16 * mm, f"PO # {po.po_number}")
    
    canvas.setFont('Helvetica', 10)
    canvas.setFillColor(MID_GREY)
    po_date = po.created_at.strftime('%d %b %Y') if hasattr(po.created_at, 'strftime') else str(po.created_at)
    canvas.drawRightString(right_end, band_y + 10 * mm, f"Date: {po_date}")

    # Bottom border of header
    canvas.setStrokeColor(RULE_GREY)
    canvas.setLineWidth(1.5)
    canvas.line(margin, band_y + 2*mm, W - margin, band_y + 2*mm)

    # ── Footer ────────────────────────────────────────────────────────────────
    canvas.setStrokeColor(RULE_GREY)
    canvas.setLineWidth(0.5)
    canvas.line(margin, 12 * mm, W - margin, 12 * mm)
    canvas.setFont('Helvetica', 8)
    canvas.setFillColor(MID_GREY)
    canvas.drawString(margin, 8 * mm,
        f'Generated on {datetime.now().strftime("%d %b %Y, %H:%M")} | Computer-generated document, no signature required.')
    canvas.drawRightString(W - margin, 8 * mm, f'Page {doc.page}')

    canvas.restoreState()


# ── Paragraph style factory ───────────────────────────────────────────────────
def _styles():
    base = getSampleStyleSheet()

    def s(name, **kw):
        return ParagraphStyle(name, parent=base['Normal'], **kw)

    return {
        'label':      s('lbl',   fontSize=8,   textColor=MID_GREY,   fontName='Helvetica-Bold', leading=11, spaceAfter=2),
        'value':      s('val',   fontSize=9,   textColor=BLACK,      fontName='Helvetica', leading=12),
        'value_bold': s('vb',    fontSize=9,   textColor=BLACK,      fontName='Helvetica-Bold', leading=12),
        'th':         s('th',    fontSize=8.5, textColor=DARK_GREY,  fontName='Helvetica-Bold', alignment=TA_CENTER, leading=11),
        'th_l':       s('th_l',  fontSize=8.5, textColor=DARK_GREY,  fontName='Helvetica-Bold', alignment=TA_LEFT, leading=11),
        'th_r':       s('th_r',  fontSize=8.5, textColor=DARK_GREY,  fontName='Helvetica-Bold', alignment=TA_RIGHT, leading=11),
        'td_c':       s('tdc',   fontSize=8.5, textColor=DARK_GREY,  fontName='Helvetica',      alignment=TA_CENTER, leading=12),
        'td_l':       s('tdl',   fontSize=8.5, textColor=DARK_GREY,  fontName='Helvetica',      alignment=TA_LEFT,   leading=12),
        'td_r':       s('tdr',   fontSize=8.5, textColor=DARK_GREY,  fontName='Helvetica',      alignment=TA_RIGHT,  leading=12),
        'td_sm':      s('tdsm',  fontSize=7.5, textColor=MID_GREY,   fontName='Helvetica',      alignment=TA_LEFT,   leading=10),
        'total_lbl':  s('tlbl',  fontSize=9,   textColor=MID_GREY,   fontName='Helvetica-Bold', alignment=TA_RIGHT,  leading=12),
        'total_val':  s('tval',  fontSize=9,   textColor=BLACK,      fontName='Helvetica-Bold', alignment=TA_RIGHT,  leading=12),
        'grand_lbl':  s('glbl',  fontSize=11,  textColor=BLACK,      fontName='Helvetica-Bold', alignment=TA_RIGHT,  leading=13),
        'grand_val':  s('gval',  fontSize=11,  textColor=BLACK,      fontName='Helvetica-Bold', alignment=TA_RIGHT,  leading=13),
        'section':    s('sec',   fontSize=9,   textColor=DARK_GREY,  fontName='Helvetica-Bold', leading=12, spaceBefore=4, spaceAfter=2),
        'terms_body': s('trm',   fontSize=8,   textColor=MID_GREY,   fontName='Helvetica',      leading=11),
        'sig_label':  s('slbl',  fontSize=8,   textColor=MID_GREY,   fontName='Helvetica',      alignment=TA_CENTER, leading=10),
        'sig_name':   s('snm',   fontSize=9.5, textColor=BLACK,      fontName='Helvetica-Bold', alignment=TA_CENTER, leading=12),
        'addr_title': s('atit',  fontSize=9,   textColor=MID_GREY,   fontName='Helvetica-Bold', alignment=TA_LEFT,   leading=11, spaceAfter=4),
    }


# ── Address block ─────────────────────────────────────────────────────────────
def _addr_block(title, name, address, gst, phone, email, st, col_w):
    rows = [[Paragraph(title.upper(), st['addr_title'])]]

    def add(t, is_bold=False):
        if t and str(t).strip():
            rows.append([Paragraph(f"<b>{t}</b>" if is_bold else str(t), st['value'])])

    add(name, is_bold=True)
    if address:
        for part in re.split(r'[,\n]+', address):
            part = part.strip()
            if part:
                add(part)
    if gst:
        add(f"<font color='#64748B'>GSTIN:</font> {gst}")
    if phone:
        add(f"<font color='#64748B'>Phone:</font> {phone}")
    if email:
        add(f"<font color='#64748B'>Email:</font> {email}")

    t = Table(rows, colWidths=[col_w])
    t.setStyle(TableStyle([
        ('LEFTPADDING',   (0, 0), (-1, -1), 0),
        ('RIGHTPADDING',  (0, 0), (-1, -1), 10),
        ('TOPPADDING',    (0, 0), (-1, -1), 1),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 1),
    ]))
    return t


# ── Main entry point ──────────────────────────────────────────────────────────
def generate_enhanced_po_pdf(po, settings, return_data=False):
    from app.services.org_settings import pdf_currency
    _CURRENCY.set(pdf_currency(settings) if settings is not None else 'Rs. ')
    buffer   = BytesIO()
    margin   = 15 * mm
    usable_w = W - 2 * margin          # 180 mm on A4

    band_h  = 35 * mm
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

    # ── Meta strip (Quotation, Project, Status) ───────────────────────────────
    quot_no  = _g(po, 'quotation_number') or '—'
    project  = _g(po, 'project_name') or (_g(po.project, 'name') if getattr(po, 'project', None) else '—')
    status   = _g(po, 'status', 'draft').upper()

    meta = Table(
        [[Paragraph('QUOTATION NO.', st['label']),
          Paragraph('PROJECT / DEPT', st['label']),
          Paragraph('STATUS', st['label'])],
         [Paragraph(quot_no, st['value_bold']),
          Paragraph(project, st['value_bold']),
          Paragraph(status,  st['value_bold'])]],
        colWidths=[usable_w / 3] * 3,
    )
    meta.setStyle(TableStyle([
        ('TOPPADDING',    (0, 0), (-1, -1), 2),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ('LEFTPADDING',   (0, 0), (-1, -1), 0),
        ('LINEBELOW',     (0, 1), (-1, 1),  0.5, RULE_GREY),
    ]))
    elems.append(meta)
    elems.append(Spacer(1, 6 * mm))

    # ── Address blocks ────────────────────────────────────────────────────────
    col_w = usable_w / 3

    bill_name = _g(settings, 'billing_name')  or _g(settings, 'organization_name')
    bill_addr = _g(settings, 'billing_address') or _g(settings, 'shipping_address')
    bill_gst  = _g(settings, 'billing_gst')   or _g(settings, 'shipping_gst')

    vendor_blk = _addr_block('VENDOR / SUPPLIER',
        _g(po.supplier, 'name'), _g(po.supplier, 'address'),
        _g(po.supplier, 'gst_no'), _g(po.supplier, 'phone'), _g(po.supplier, 'email'),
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
        ('RIGHTPADDING',  (0, 0), (-1, -1), 0),
        ('TOPPADDING',    (0, 0), (-1, -1), 0),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
        ('VALIGN',        (0, 0), (-1, -1), 'TOP'),
    ]))
    elems.append(addr_tbl)
    elems.append(Spacer(1, 10 * mm))

    # ── Items table ───────────────────────────────────────────────────────────
    c_no   =  8 * mm
    c_qty  = 16 * mm
    c_up   = 28 * mm
    c_tax  = 18 * mm
    c_amt  = 30 * mm
    c_desc = usable_w - c_no - c_qty - c_up - c_tax - c_amt

    cw = [c_no, c_desc, c_qty, c_up, c_tax, c_amt]

    hdr = [
        Paragraph('#',           st['th_l']),
        Paragraph('ITEM DESCRIPTION', st['th_l']),
        Paragraph('QTY',         st['th_r']),
        Paragraph('UNIT PRICE',  st['th_r']),
        Paragraph('TAX %',       st['th_c'] if 'th_c' in st else st['th']),
        Paragraph('AMOUNT',      st['th_r']),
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

        cat_no = item.get('catalog_number') or ''
        desc_text = item.get('item_name') or ''
        company = item.get('company') or ''
        
        # Build description
        desc_parts = [f"<b>{desc_text}</b>"]
        if company:
            desc_parts.append(f"<font color='#64748B'>Mfr:</font> {company}")
        if cat_no:
            desc_parts.append(f"<font color='#64748B'>Cat:</font> {cat_no}")
            
        desc_para = Paragraph('<br/>'.join(desc_parts), st['td_l'])
        qty_str = str(int(qty)) if qty == int(qty) else f'{qty:.2f}'

        tdata.append([
            Paragraph(str(idx),              st['td_l']),
            desc_para,
            Paragraph(qty_str,               st['td_r']),
            Paragraph(_fmt(price),           st['td_r']),
            Paragraph(f'{tax_r:.1f}%',       st['td_c']),
            Paragraph(_fmt(line_amt),        st['td_r']),
        ])

    items_tbl = Table(tdata, colWidths=cw, repeatRows=1)
    items_tbl.setStyle(TableStyle([
        # Header row
        ('BACKGROUND',    (0, 0), (-1, 0),  LIGHT_BG),
        ('TOPPADDING',    (0, 0), (-1, 0),  8),
        ('BOTTOMPADDING', (0, 0), (-1, 0),  8),
        # Body rows
        ('TOPPADDING',    (0, 1), (-1, -1), 8),
        ('BOTTOMPADDING', (0, 1), (-1, -1), 8),
        ('LEFTPADDING',   (0, 0), (-1, -1), 4),
        ('RIGHTPADDING',  (0, 0), (-1, -1), 4),
        ('VALIGN',        (0, 0), (-1, -1), 'TOP'),
        ('LINEBELOW',     (0, 0), (-1, -1), 0.5, RULE_GREY),
    ]))
    elems.append(items_tbl)
    elems.append(Spacer(1, 8 * mm))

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
    totals_tbl = Table(trows, colWidths=[usable_w - 45 * mm, 45 * mm], hAlign='RIGHT')
    totals_tbl.setStyle(TableStyle([
        ('TOPPADDING',    (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ('LEFTPADDING',   (1, 0), (1, -1), 0),
        ('RIGHTPADDING',  (1, 0), (1, -1), 4),
        ('LINEABOVE',     (0, nt - 1), (-1, nt - 1), 1, DARK_GREY),
        ('LINEBELOW',     (0, nt - 1), (-1, nt - 1), 1.5, DARK_GREY),
    ]))
    elems.append(totals_tbl)
    elems.append(Spacer(1, 10 * mm))

    # ── Notes ─────────────────────────────────────────────────────────────────
    notes = _g(po, 'notes')
    if notes:
        elems.append(Paragraph('NOTES', st['section']))
        elems.append(Paragraph(notes, st['terms_body']))
        elems.append(Spacer(1, 6 * mm))

    # ── Terms & Conditions ────────────────────────────────────────────────────
    elems.append(Paragraph('TERMS & CONDITIONS', st['section']))
    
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

    elems.append(Spacer(1, 25 * mm))

    # ── Signature block ───────────────────────────────────────────────────────
    approver = _g(po.approved_by, 'name') if getattr(po, 'approved_by', None) else 'Authorized'
    org_name = _g(settings, 'organization_name', 'Organisation')
    
    # Modern signature layout
    sig_tbl = Table(
        [[Paragraph('___________________________', st['sig_name']), '', Paragraph('___________________________', st['sig_name'])],
         [Paragraph(approver, st['sig_name']), '', Paragraph('Authorised Signatory', st['sig_name'])],
         [Paragraph('Prepared By', st['sig_label']), '', Paragraph(org_name, st['sig_label'])]],
        colWidths=[ usable_w * 0.35, usable_w * 0.3, usable_w * 0.35 ],
    )
    sig_tbl.setStyle(TableStyle([
        ('TOPPADDING',    (0, 0), (-1, -1), 2),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
        ('ALIGN',         (0, 0), (-1, -1), 'CENTER'),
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
