"""Tax invoice for a vendor subscription payment (GST inclusive)."""
from __future__ import annotations

from io import BytesIO

from flask import current_app
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from xml.sax.saxutils import escape

from app.services.pdf import _GST_STATES, amount_in_words
from app.vendor.billing import gst_split


def _money(value) -> str:
    return f'Rs. {value:,.2f}'


def render_invoice(payment) -> bytes:
    cfg = current_app.config
    vendor = payment.vendor
    rate = cfg.get('VENDOR_PLAN_GST_PERCENT', 18)
    taxable, gst, total = gst_split(payment.amount)
    platform_gstin = (cfg.get('PLATFORM_GSTIN') or '').upper()
    buyer_gstin = (vendor.gstin or '').upper()
    intra = bool(platform_gstin and buyer_gstin and platform_gstin[:2] == buyer_gstin[:2])

    styles = getSampleStyleSheet()
    small = ParagraphStyle('small', parent=styles['Normal'], fontSize=8.5, leading=11)
    body = ParagraphStyle('body', parent=styles['Normal'], fontSize=9.5, leading=13)
    title = ParagraphStyle('title', parent=styles['Title'], fontSize=16, spaceAfter=2, alignment=0)

    def p(text, style=body):
        return Paragraph(text, style)

    seller = [f'<b>{escape(cfg.get("PLATFORM_LEGAL_NAME") or "LABCORE")}</b>']
    if cfg.get('PLATFORM_ADDRESS'):
        seller.append(escape(cfg['PLATFORM_ADDRESS']).replace('\n', '<br/>'))
    if platform_gstin:
        seller.append(f'GSTIN: {escape(platform_gstin)}')
    buyer = [f'<b>{escape(vendor.legal_name or vendor.business_name)}</b>']
    place = ', '.join(x for x in (vendor.city, _GST_STATES.get(vendor.state_code or '', ''), vendor.pincode) if x)
    if vendor.address_line:
        buyer.append(escape(vendor.address_line).replace('\n', '<br/>'))
    if place:
        buyer.append(escape(place))
    if buyer_gstin:
        buyer.append(f'GSTIN: {escape(buyer_gstin)}')
    buyer.append(escape(vendor.email))

    paid = payment.paid_at.strftime('%d %b %Y') if payment.paid_at else ''
    period = ''
    if payment.period_start and payment.period_end:
        period = f'{payment.period_start.strftime("%d %b %Y")} to {payment.period_end.strftime("%d %b %Y")}'

    story = [
        p('TAX INVOICE', title),
        p(f'Invoice no. <b>{escape(payment.invoice_number)}</b> &nbsp;·&nbsp; Date {paid}', small),
        Spacer(1, 6 * mm),
        Table([[p('<br/>'.join(seller)), p('<b>Billed to</b><br/>' + '<br/>'.join(buyer))]],
              colWidths=[85 * mm, 85 * mm],
              style=TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP')])),
        Spacer(1, 6 * mm),
    ]
    rows = [['Description', 'SAC', 'Taxable value', 'Amount']]
    desc = 'LABCORE supplier marketplace listing (monthly)'
    if period:
        desc += f'<br/><font size="8">Period {period}</font>'
    rows.append([p(desc), '998431', _money(taxable), _money(taxable)])
    if intra:
        rows.append(['', '', f'CGST {rate / 2:g}%', _money(gst / 2)])
        rows.append(['', '', f'SGST {rate / 2:g}%', _money(gst - gst / 2)])
    else:
        rows.append(['', '', f'IGST {rate:g}%', _money(gst)])
    rows.append(['', '', 'Total', _money(total)])
    if payment.amount_refunded:
        rows.append(['', '', 'Refunded', '-' + _money(payment.amount_refunded)])
    table = Table(rows, colWidths=[90 * mm, 20 * mm, 35 * mm, 25 * mm])
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0f766e')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 9),
        ('ALIGN', (2, 0), (-1, -1), 'RIGHT'),
        ('LINEBELOW', (0, 1), (-1, 1), 0.5, colors.HexColor('#cbd5e1')),
        ('FONTNAME', (2, -1), (-1, -1), 'Helvetica-Bold'),
        ('LINEABOVE', (2, -1), (-1, -1), 0.8, colors.HexColor('#0f172a')),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('TOPPADDING', (0, 0), (-1, -1), 5), ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
    ]))
    story += [table, Spacer(1, 4 * mm),
              p(f'Amount in words: <b>{escape(amount_in_words(total, "INR"))}</b>', small),
              p(f'Paid via Razorpay ({escape(payment.method or "online")}), payment id {escape(payment.gateway_payment_id)}.',
                small),
              Spacer(1, 8 * mm),
              p('This is a computer-generated invoice and needs no signature.', small)]
    out = BytesIO()
    SimpleDocTemplate(out, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=18 * mm,
                      bottomMargin=18 * mm, title=f'Invoice {payment.invoice_number}').build(story)
    return out.getvalue()
