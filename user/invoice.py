
from io import BytesIO
from decimal import Decimal

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT, TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (
    SimpleDocTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
    HRFlowable,
)


def generate_invoice_pdf(order):

    buffer = BytesIO()

    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=18 * mm,
        leftMargin=18 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        title=f"Invoice {order.order_number}",
        author="Aura Fashions",
    )

    styles = getSampleStyleSheet()

    styles.add(ParagraphStyle(
        name="StoreTitle",
        parent=styles["Title"],
        fontSize=23,
        leading=28,
        textColor=colors.HexColor("#171717"),
        alignment=0,
        spaceAfter=4,
    ))

    styles.add(ParagraphStyle(
        name="SmallText",
        parent=styles["Normal"],
        fontSize=8,
        leading=12,
        textColor=colors.HexColor("#666666"),
    ))

    styles.add(ParagraphStyle(
        name="RightText",
        parent=styles["Normal"],
        alignment=TA_RIGHT,
        fontSize=9,
        leading=14,
    ))

    styles.add(ParagraphStyle(
        name="SectionTitle",
        parent=styles["Heading3"],
        fontSize=10,
        leading=14,
        textColor=colors.HexColor("#222222"),
        spaceAfter=7,
    ))

    story = []

    # --------------------------------
    # BUSINESS HEADER
    # --------------------------------

    header = [
        [
            Paragraph("AURA FASHIONS", styles["StoreTitle"]),
            Paragraph(
                "<b>INVOICE</b><br/>"
                f"Invoice No: INV-{order.order_number}<br/>"
                f"Order No: {order.order_number}<br/>"
                f"Date: {order.created_at.strftime('%d %b %Y')}",
                styles["RightText"],
            ),
        ]
    ]

    header_table = Table(
        header,
        colWidths=[90 * mm, 80 * mm],
    )

    header_table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ALIGN", (1, 0), (1, 0), "RIGHT"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 12),
    ]))

    story.append(header_table)
    story.append(HRFlowable(
        width="100%",
        thickness=1,
        color=colors.HexColor("#222222"),
    ))
    story.append(Spacer(1, 12))

    # --------------------------------
    # CUSTOMER INFORMATION
    # --------------------------------

    story.append(Paragraph(
        "BILL TO / SHIP TO",
        styles["SectionTitle"],
    ))

    address_parts = [
        order.address_line1,
        order.address_line2,
        order.landmark,
        order.city,
        order.state,
        order.postal_code,
        order.country,
    ]

    address = "<br/>".join(
        str(part).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        for part in address_parts
        if part
    )

    customer_name = (
        str(order.full_name)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )

    customer = (
        f"<b>{customer_name}</b><br/>"
        f"{address}<br/>"
        f"Phone: {order.phone}"
    )

    customer_table = Table(
        [[Paragraph(customer, styles["Normal"])]],
        colWidths=[170 * mm],
    )

    customer_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F7F7F7")),
        ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#DDDDDD")),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
        ("RIGHTPADDING", (0, 0), (-1, -1), 10),
        ("TOPPADDING", (0, 0), (-1, -1), 10),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
    ]))

    story.append(customer_table)
    story.append(Spacer(1, 18))

    # --------------------------------
    # PRODUCT TABLE
    # --------------------------------

    story.append(Paragraph(
        "ORDER ITEMS",
        styles["SectionTitle"],
    ))

    data = [
        [
            "Product",
            "Variant",
            "Qty",
            "Unit Price",
            "Total",
        ]
    ]

    for item in order.items.all():

        title = (
            str(item.product_title)
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
        )

        variant = (
            str(item.variant_label)
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
        )

        data.append([
            Paragraph(title, styles["Normal"]),
            Paragraph(variant or "-", styles["Normal"]),
            str(item.quantity),
            f"Rs. {item.unit_price:,.2f}",
            f"Rs. {item.line_total:,.2f}",
        ])

    product_table = Table(
        data,
        colWidths=[
            65 * mm,
            30 * mm,
            12 * mm,
            30 * mm,
            33 * mm,
        ],
        repeatRows=1,
    )

    product_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#222222")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#DDDDDD")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ALIGN", (2, 1), (-1, -1), "RIGHT"),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [
            colors.white,
            colors.HexColor("#F8F8F8"),
        ]),
    ]))

    story.append(product_table)
    story.append(Spacer(1, 18))

    # --------------------------------
    # ORDER SUMMARY
    # --------------------------------

    summary = [
        ["Subtotal", f"Rs. {order.subtotal:,.2f}"],
    ]

    if order.coupon_discount > Decimal("0.00"):
        summary.append([
            "Coupon Discount",
            f"- Rs. {order.coupon_discount:,.2f}",
        ])

    summary.extend([
        ["Shipping Fee", f"Rs. {order.shipping_fee:,.2f}"],
        ["Grand Total", f"Rs. {order.total:,.2f}"],
    ])

    summary_table = Table(
        summary,
        colWidths=[75 * mm, 45 * mm],
        hAlign="RIGHT",
    )

    summary_table.setStyle(TableStyle([
        ("ALIGN", (1, 0), (1, -1), "RIGHT"),
        ("FONTNAME", (0, 0), (-1, -2), "Helvetica"),
        ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("TEXTCOLOR", (0, -1), (-1, -1), colors.HexColor("#111111")),
        ("LINEABOVE", (0, -1), (-1, -1), 1, colors.black),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
    ]))

    story.append(summary_table)
    story.append(Spacer(1, 20))

    # --------------------------------
    # PAYMENT INFORMATION
    # --------------------------------

    story.append(Paragraph(
        f"<b>Payment Method:</b> {order.get_payment_method_display()}",
        styles["Normal"],
    ))

    story.append(Paragraph(
        f"<b>Payment Status:</b> {order.get_payment_status_display()}",
        styles["Normal"],
    ))

    story.append(Spacer(1, 25))

    story.append(HRFlowable(
        width="100%",
        thickness=0.5,
        color=colors.HexColor("#DDDDDD"),
    ))

    story.append(Spacer(1, 10))

    story.append(Paragraph(
        "<b>Thank you for shopping with Aura Fashions!</b>",
        ParagraphStyle(
            "Footer",
            parent=styles["Normal"],
            alignment=TA_CENTER,
            fontSize=10,
        ),
    ))

    story.append(Paragraph(
        "This document contains your order and payment details.",
        ParagraphStyle(
            "FooterSmall",
            parent=styles["Normal"],
            alignment=TA_CENTER,
            fontSize=8,
            textColor=colors.grey,
        ),
    ))

    doc.build(story)

    buffer.seek(0)

    return buffer
