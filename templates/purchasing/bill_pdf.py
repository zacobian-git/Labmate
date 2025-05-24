# Bill PDF Generation Functions

def generate_bill_pdf(bill_id):
    """
    Generate a PDF for a bill/invoice
    """
    bill = Bill.query.get_or_404(bill_id)
    
    # Create a BytesIO buffer to receive PDF data
    buffer = BytesIO()
    
    # Create the PDF object using ReportLab
    doc = SimpleDocTemplate(buffer, pagesize=letter)
    styles = getSampleStyleSheet()
    elements = []
    
    # Add title
    title_style = styles['Heading1']
    title_style.alignment = 1  # Center alignment
    elements.append(Paragraph(f"INVOICE", title_style))
    elements.append(Spacer(1, 20))
    
    # Add company and bill information
    company_info = [
        ["Lab Inventory Management System", ""],
        ["123 Lab Street, Science Building", f"Invoice #: {bill.bill_number}"],
        ["City, State, ZIP", f"Date: {bill.date.strftime('%Y-%m-%d')}"],
        ["Phone: (123) 456-7890", f"PO #: {bill.purchase_order.po_number if bill.purchase_order else 'N/A'}"],
        ["Email: lab@example.com", ""]
    ]
    
    company_table = Table(company_info, colWidths=[300, 200])
    company_table.setStyle(TableStyle([
        ('ALIGN', (0, 0), (0, -1), 'LEFT'),
        ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
        ('FONTNAME', (0, 0), (0, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (0, 0), 14),
    ]))
    elements.append(company_table)
    elements.append(Spacer(1, 20))
    
    # Add vendor information
    vendor = bill.vendor
    elements.append(Paragraph("Vendor:", styles['Heading3']))
    vendor_info = [
        [f"{vendor.name}"],
        [f"{vendor.contact_person if vendor.contact_person else ''}"],
        [f"{vendor.address if vendor.address else ''}"],
        [f"Phone: {vendor.phone if vendor.phone else 'N/A'}"],
        [f"Email: {vendor.email if vendor.email else 'N/A'}"],
    ]
    
    vendor_table = Table(vendor_info, colWidths=[500])
    vendor_table.setStyle(TableStyle([
        ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
        ('FONTNAME', (0, 0), (0, 0), 'Helvetica-Bold'),
    ]))
    elements.append(vendor_table)
    elements.append(Spacer(1, 20))
    
    # Add bill details
    elements.append(Paragraph("Bill Details:", styles['Heading3']))
    
    # If this bill is linked to a PO, get the items from the PO
    if bill.purchase_order and bill.purchase_order.items_json:
        items = json.loads(bill.purchase_order.items_json)
        data = [["Item", "Description", "Quantity", "Unit Price", "Total"]]
        
        for item in items:
            data.append([
                item.get('item_name', 'N/A'),
                item.get('description', ''),
                item.get('quantity', 0),
                f"₹{float(item.get('unit_price', 0)):.2f}",
                f"₹{float(item.get('quantity', 0)) * float(item.get('unit_price', 0)):.2f}"
            ])
    else:
        # If no PO is linked, just show the bill totals
        data = [["Description", "Amount"]]
        data.append(["Bill Total", f"₹{bill.total_amount:.2f}"])
        if bill.tax > 0:
            data.append(["Tax", f"₹{bill.tax:.2f}"])
        if bill.shipping > 0:
            data.append(["Shipping", f"₹{bill.shipping:.2f}"])
    
    # Create the table with the data
    if bill.purchase_order and bill.purchase_order.items_json:
        table = Table(data, colWidths=[100, 200, 50, 70, 80])
    else:
        table = Table(data, colWidths=[400, 100])
    
    # Add style to the table
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.grey),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
        ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, 0), 12),
        ('BOTTOMPADDING', (0, 0), (-1, 0), 12),
        ('BACKGROUND', (0, 1), (-1, -1), colors.beige),
        ('GRID', (0, 0), (-1, -1), 1, colors.black),
        ('ALIGN', (-2, 1), (-1, -1), 'RIGHT'),
    ]))
    elements.append(table)
    elements.append(Spacer(1, 20))
    
    # Add summary
    summary_data = [
        ["Subtotal:", f"₹{bill.total_amount - bill.tax - bill.shipping:.2f}"],
        ["Tax:", f"₹{bill.tax:.2f}"],
        ["Shipping:", f"₹{bill.shipping:.2f}"],
        ["Total:", f"₹{bill.total_amount:.2f}"]
    ]
    
    summary_table = Table(summary_data, colWidths=[400, 100])
    summary_table.setStyle(TableStyle([
        ('ALIGN', (0, 0), (0, -1), 'RIGHT'),
        ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
        ('FONTNAME', (0, -1), (1, -1), 'Helvetica-Bold'),
        ('LINEABOVE', (0, -1), (1, -1), 1, colors.black),
        ('LINEBELOW', (0, -1), (1, -1), 1, colors.black),
    ]))
    elements.append(summary_table)
    elements.append(Spacer(1, 20))
    
    # Add payment information
    elements.append(Paragraph("Payment Information:", styles['Heading3']))
    payment_info = [
        ["Status:", f"{bill.payment_status.capitalize()}"],
    ]
    
    if bill.payment_status == 'paid':
        payment_info.append(["Payment Method:", f"{bill.payment_method if bill.payment_method else 'N/A'}"])
        payment_info.append(["Payment Date:", f"{bill.payment_date.strftime('%Y-%m-%d') if bill.payment_date else 'N/A'}"])
    
    payment_table = Table(payment_info, colWidths=[150, 350])
    payment_table.setStyle(TableStyle([
        ('ALIGN', (0, 0), (0, -1), 'LEFT'),
        ('ALIGN', (1, 0), (1, -1), 'LEFT'),
    ]))
    elements.append(payment_table)
    elements.append(Spacer(1, 20))
    
    # Add notes if any
    if bill.notes:
        elements.append(Paragraph("Notes:", styles['Heading3']))
        elements.append(Paragraph(bill.notes, styles['Normal']))
    
    # Build the PDF
    doc.build(elements)
    
    # Get the value of the BytesIO buffer and return it
    pdf = buffer.getvalue()
    buffer.close()
    return pdf

@app.route('/bills/download_pdf/<int:bill_id>')
@login_required
def download_bill_pdf(bill_id):
    bill = Bill.query.get_or_404(bill_id)
    pdf = generate_bill_pdf(bill_id)
    
    # Create a response with the PDF
    response = make_response(pdf)
    response.headers['Content-Type'] = 'application/pdf'
    response.headers['Content-Disposition'] = f'attachment; filename=bill_{bill.bill_number}.pdf'
    
    return response