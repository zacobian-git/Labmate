from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import landscape, letter
from reportlab.lib import colors
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from io import BytesIO
from datetime import datetime, timedelta
import os
from reportlab.pdfbase.pdfmetrics import stringWidth
from flask_login import current_user

def generate_enhanced_po_pdf(po, settings, return_data=False):
    """
    Generate an enhanced purchase order PDF with shipping/billing details and terms
    
    Args:
        po: The purchase order object
        settings: The system settings object containing organization and address details
        return_data: If True, returns the PDF data instead of a response object
        
    Returns:
        BytesIO buffer containing the PDF data or Flask response
    """
    # Create PDF with reduced margins
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=landscape(letter), topMargin=0.5*inch, bottomMargin=0.5*inch, leftMargin=0.5*inch, rightMargin=0.5*inch)
    styles = getSampleStyleSheet()
    elements = []
    # Add custom styles
    styles.add(ParagraphStyle(
        name='RightAlign',
        parent=styles['Normal'],
        alignment=2,  # 2 is right alignment
    ))
    styles.add(ParagraphStyle(name='GrayHeader', fontSize=26, alignment=1, textColor=colors.HexColor('#1976D2'), spaceAfter=16, fontName='Helvetica-Bold'))
    styles.add(ParagraphStyle(name='SectionHeader', fontSize=12, alignment=0, textColor=colors.HexColor('#1976D2'), spaceAfter=6, fontName='Helvetica-Bold'))
    styles.add(ParagraphStyle(name='TableHeader', fontSize=10, alignment=1, textColor=colors.white, fontName='Helvetica-Bold'))
    styles.add(ParagraphStyle(name='TableCell', fontSize=9, alignment=1, textColor=colors.HexColor('#263238'), fontName='Helvetica'))
    styles.add(ParagraphStyle(name='SummaryLabel', fontSize=10, alignment=2, textColor=colors.HexColor('#1976D2'), fontName='Helvetica-Bold'))
    styles.add(ParagraphStyle(name='SummaryValue', fontSize=10, alignment=2, textColor=colors.HexColor('#263238'), fontName='Helvetica-Bold'))

    # Items table with serial numbers
    items = []
    if po.items_json:
        import json
        items = json.loads(po.items_json)

    logo_path = getattr(settings, 'organization_logo', None) or getattr(settings, 'logo_path', None)
    logo_img_inserted = False
    if logo_path:
        possible_paths = []
        if os.path.isabs(logo_path):
            possible_paths.append(logo_path)
        else:
            possible_paths.append(os.path.join(os.getcwd(), logo_path))
            possible_paths.append(os.path.join(os.getcwd(), 'uploads', 'logos', os.path.basename(logo_path)))
            possible_paths.append(os.path.join(os.getcwd(), 'static', 'logos', os.path.basename(logo_path)))
            possible_paths.append(os.path.join(os.getcwd(), 'uploads', 'logos', 'logo.png'))
        for path in possible_paths:
            if os.path.isfile(path):
                try:
                    logo_img = Image(path, width=1.0*inch, height=1.0*inch)
                    logo_img.hAlign = 'CENTER'
                    elements.insert(0, logo_img)
                    elements.insert(1, Spacer(1, 0.05*inch))
                    logo_img_inserted = True
                    elements.insert(2, Paragraph("*PURCHASE ORDER*", styles['GrayHeader']))
                    elements.insert(3, Spacer(1, 0.1*inch))
                    break
                except Exception as e:
                    print(f"Error loading image from {path}: {e}")     

    # --- Vendor Info, Bill To, Ship To in a Single Row ---
    vendor_col = [
        Paragraph('<b>Vendor:</b>', styles['SectionHeader']),
        Paragraph('<b>Supplier Name:</b> ' + getattr(po.vendor, 'name', ''), styles['Normal']),
        Paragraph('<b>Address:</b> ' + getattr(po.vendor, 'address', ''), styles['Normal']),
    ]
    gst = getattr(po.vendor, 'gst_no', None) or getattr(po.vendor, 'gstin', None)
    if gst and str(gst).strip():
        vendor_col.append(Paragraph('<b>GSTIN:</b> ' + str(gst), styles['Normal']))
    vendor_col.extend([
        Paragraph('<b>Contact:</b> ' + getattr(po.vendor, 'phone', ''), styles['Normal']),
        Paragraph('<b>Email:</b> ' + getattr(po.vendor, 'email', ''), styles['Normal'])
    ])

    bill_to_col = [
        Paragraph('<b>Bill To:</b>', styles['SectionHeader']),
        Paragraph(f"{getattr(settings, 'organization_name', '')}", styles['Normal']),
        Paragraph(f"{getattr(settings, 'shipping_address', '')}", styles['Normal']),
        Paragraph(f"GSTIN: {getattr(settings, 'shipping_gst', '')}", styles['Normal']),
        Paragraph(f"Contact: {getattr(settings, 'shipping_phone', '')}", styles['Normal']),
        Paragraph(f"Email: {getattr(settings, 'shipping_contact', '')}", styles['Normal'])
    ]
    ship_to_col = [
        Paragraph('<b>Ship To:</b>', styles['SectionHeader']),
        Paragraph(f"{getattr(settings, 'organization_name', '')}", styles['Normal']),
        Paragraph(f"{getattr(settings, 'shipping_address', '')}", styles['Normal']),
        Paragraph(f"GSTIN: {getattr(settings, 'shipping_gst', '')}", styles['Normal']),
        Paragraph(f"Contact: {getattr(settings, 'shipping_phone', '')}", styles['Normal']),
        Paragraph(f"Email: {getattr(settings, 'shipping_contact', '')}", styles['Normal'])
    ]
    info_table = Table(
        [[vendor_col, bill_to_col, ship_to_col]],
        colWidths=[3.0*inch, 2.5*inch, 2.5*inch],
        hAlign='CENTER'  # Center horizontally
    )
    info_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (2, 0), colors.HexColor('#E3F2FD')),
        ('TEXTCOLOR', (0, 0), (2, 0), colors.HexColor('#263238')),
        ('FONTSIZE', (0, 0), (2, 0), 9),
        ('ALIGN', (0, 0), (2, 0), 'LEFT'),
        ('VALIGN', (0, 0), (2, 0), 'TOP'),
        ('LEFTPADDING', (0, 0), (2, 0), 6),
        ('RIGHTPADDING', (0, 0), (2, 0), 6),
        ('TOPPADDING', (0, 0), (2, 0), 6),
        ('BOTTOMPADDING', (0, 0), (2, 0), 6),
        ('LINEBELOW', (0, 0), (2, 0), 0.5, colors.HexColor('#90CAF9')),
    ]))
    elements.append(info_table)
    elements.append(Spacer(1, 0.18*inch))

    # --- PO Info Table (PO No, PO Date, Created By) ---
    creator_name = getattr(po, 'created_by', None)
    if not creator_name and hasattr(po, 'created_by_id'):
        # Try to fetch from user relationship if available
        try:
            creator = getattr(po, 'created_by', None)
            if creator and hasattr(creator, 'name'):
                creator_name = creator.name
        except Exception:
            creator_name = ''
    if not creator_name and hasattr(current_user, 'name'):
        creator_name = current_user.name
    po_info_data = [
        [
            Paragraph(f'<b>PO No:</b> {po.po_number}', styles['Normal']),
            Paragraph('<b>Quotation No:</b> {}'.format(getattr(po, 'quotation_number', '')), styles['Normal']),
            Paragraph(f'<b>PO Date:</b> {po.date.strftime("%d-%m-%Y")}', styles['Normal']),
            Paragraph(f'<b>Created By:</b> {creator_name}', styles['Normal'])
        ],
      
    ]
    po_info_table = Table(po_info_data, colWidths=[2.0*inch, 2.0*inch])
    po_info_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#E3F2FD')),
        ('FONTSIZE', (0, 0), (-1, -1), 9),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
        ('TOPPADDING', (0, 0), (-1, -1), 2),
        ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LINEBELOW', (0, -1), (-1, -1), 0.5, colors.HexColor('#90CAF9')),
    ]))
    elements.append(po_info_table)
    elements.append(Spacer(1, 0.18*inch))

    # --- Items Table Modernized (colorful header, better alignment) ---
    items_data = [
        [Paragraph('S.No', styles['TableHeader']), Paragraph('Catalog', styles['TableHeader']), Paragraph('Product Name', styles['TableHeader']), Paragraph('Company', styles['TableHeader']), Paragraph('Quantity', styles['TableHeader']), Paragraph('Rate', styles['TableHeader']), Paragraph('Tax', styles['TableHeader']), Paragraph('Amount', styles['TableHeader'])]
    ]
    for idx, item in enumerate(items, 1):
        items_data.append([
            Paragraph(str(idx), styles['TableCell']),
            Paragraph(item.get('catalog_number', ''), styles['TableCell']),
            Paragraph(item.get('item_name', ''), styles['TableCell']),
            Paragraph(item.get('company', ''), styles['TableCell']),
            Paragraph(str(item.get('quantity', '')), styles['TableCell']),
            Paragraph(f"{item.get('unit_price', 0):.2f}", styles['TableCell']),
            Paragraph(f"{item.get('tax', 0):.2f}%", styles['TableCell']),
            Paragraph(f"{(item.get('unit_price', 0) * item.get('quantity', 0) * (1 + item.get('tax', 0)/100)):.2f}", styles['TableCell'])
        ])
    item_col_widths = [1.6*inch, 1.0*inch, 2.2*inch, 0.9*inch, 1.0*inch, 0.8*inch, 1.2*inch, 1.1*inch]
    items_table = Table(items_data, colWidths=item_col_widths, hAlign='LEFT')
    items_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#1976D2')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, 0), 10),
        ('BOTTOMPADDING', (0, 0), (-1, 0), 10),
        ('GRID', (0, 0), (-1, -1), 0.7, colors.HexColor('#90CAF9')),
        ('ALIGN', (0, 1), (-1, -1), 'CENTER'),
        ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
        ('FONTSIZE', (0, 1), (-1, -1), 9),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.HexColor('#E3F2FD'), colors.white]),
    ]))
    elements.append(items_table)
    elements.append(Spacer(1, 0.1*inch))

    # --- Totals and Summary Box (colorful, right-aligned) ---
    subtotal = sum(item.get('unit_price', 0) * item.get('quantity', 0) for item in items)
    tax_total = sum((item.get('unit_price', 0) * item.get('quantity', 0) * item.get('tax', 0)) / 100 for item in items)
    discounts = getattr(po, 'discounts', 0) or 0
    shipping = po.shipping
    round_off = getattr(po, 'round_off', 0) if hasattr(po, 'round_off') else 0
    total = subtotal + tax_total + shipping - discounts + round_off
    summary_data = [
        ['', '', '', '', '', '', Paragraph('Subtotal', styles['SummaryLabel']), Paragraph(f"{subtotal:.2f}", styles['SummaryValue'])],
        ['', '', '', '', '', '', Paragraph('Total Tax', styles['SummaryLabel']), Paragraph(f"{tax_total:.2f}", styles['SummaryValue'])],
        ['', '', '', '', '', '', Paragraph('Shipping', styles['SummaryLabel']), Paragraph(f"{shipping:.2f}", styles['SummaryValue'])],
    ]
    if round_off:
        summary_data.append(['', '', '', '', '', '', Paragraph('Round Off', styles['SummaryLabel']), Paragraph(f"{round_off:.2f}", styles['SummaryValue'])])
    summary_data.append(['', '', '', '', '', '', Paragraph('Grand Total', styles['SummaryLabel']), Paragraph(f"{total:.2f}", styles['SummaryValue'])])
    summary_table = Table(summary_data, colWidths=item_col_widths)
    summary_table.setStyle(TableStyle([
        ('BACKGROUND', (-2, 0), (-1, -1), colors.HexColor('#E3F2FD')),
        ('ALIGN', (-2, 0), (-1, -1), 'RIGHT'),
        ('FONTNAME', (-2, -1), (-1, -1), 'Helvetica-Bold'),
        ('FONTSIZE', (-2, -1), (-1, -1), 10),
        ('LINEABOVE', (-2, -1), (-1, -1), 1, colors.HexColor('#1976D2')),
    ]))
    elements.append(summary_table)
    elements.append(Spacer(1, 0.1*inch))

    # --- Terms and Conditions ---
    terms_text = getattr(settings, 'terms_and_conditions', None)
    if terms_text:
        elements.append(Paragraph('<b>Terms and conditions:</b>', styles['Normal']))
        # Split on both newlines and numbered points for flexibility
        import re
        terms_lines = re.split(r'\n|(?<=\.)\s+(?=\d+\.)', terms_text)
        for line in terms_lines:
            if line.strip():
                elements.append(Paragraph(line.strip(), styles['Normal']))
    else:
        elements.append(Paragraph('<b>Terms and conditions:</b>', styles['Normal']))
        default_terms = [
            '1. We deserve the right to cancel the purchase order anytime before product shipment.',
            '2. Invoice raised to us should contain the details of purchase order with date mentioned.',
            '3. Adherence to agreed product specifications is a must. Any deviation during delivery will result in cancellation of PO.',
            '4. Packing and shipping charges are to be borne by supplier.',
            '5. Delivery should be strictly done within 5 days from the date of purchase order.'
        ]
        for t in default_terms:
            elements.append(Paragraph(t, styles['Normal']))
    elements.append(Spacer(1, 0.15*inch))

    # --- Signature Box ---
    # Remove the institute name from the signature box
    sign_table = Table([
        ['', '', '', '', '', '', '', '']
    ], colWidths=item_col_widths)
    sign_table.setStyle(TableStyle([
        ('ALIGN', (-1, 0), (-1, 0), 'RIGHT'),
        ('FONTNAME', (-1, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (-1, 0), (-1, 0), 11),
        ('TOPPADDING', (0, 0), (-1, 0), 18),
    ]))
    elements.append(sign_table)
    elements.append(Spacer(1, 0.1*inch))

    # Build PDF with custom footer for 'Generated on'
    def footer(canvas, doc):
        canvas.saveState()
        footer_text = f"Generated on: {datetime.now().strftime('%Y-%m-%d')}"
        canvas.setFont('Helvetica-Bold', 8)
        width, height = doc.pagesize
        canvas.drawCentredString(width / 2.0, 0.45 * inch, footer_text)
        canvas.restoreState()

    doc.build(elements, onFirstPage=footer, onLaterPages=footer)
    buffer.seek(0)
    
    if return_data:
        return buffer
    else:
        # For Flask response
        from flask import send_file
        return send_file(buffer, as_attachment=True, download_name=f"purchase_order_{po.po_number}.pdf", mimetype="application/pdf")