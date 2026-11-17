
from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.utils import timezone
from django.utils.html import escape

from .models import Order
import logging

logger = logging.getLogger(__name__)


def send_order_notification_email(order_id):

    try:
        order = Order.objects.prefetch_related("items").get(pk=order_id)

        items = order.items.all()

        order_date = timezone.localtime(order.created_at)

        subject = f"New Order Received - {order.order_number}"

        # Product rows
        product_rows = ""

        for item in items:
            product_rows += f"""
                <tr style="border-bottom:1px solid #eee;">
                    <td style="padding:12px;">
                        {escape(item.product_title)}
                    </td>
                    <td style="padding:12px;">
                        {escape(item.variant_label or '-')}
                    </td>
                    <td style="padding:12px; text-align:center;">
                        {item.quantity}
                    </td>
                    <td style="padding:12px; text-align:right;">
                        ₹{item.unit_price}
                    </td>
                    <td style="padding:12px; text-align:right;">
                        ₹{item.line_total}
                    </td>
                </tr>
            """

        address_parts = [
            order.address_line1,
            order.address_line2,
            order.landmark,
            f"{order.city}, {order.state}",
            order.postal_code,
            order.country,
        ]

        address_html = "<br>".join(
            escape(str(part))
            for part in address_parts
            if part
        )

        coupon_html = ""

        if order.coupon_code:
            coupon_html = f"""
                <tr>
                    <td>Coupon ({escape(order.coupon_code)})</td>
                    <td align="right">- ₹{order.coupon_discount}</td>
                </tr>
            """

        customer_email = escape(order.user.email or "Not available")

        # HTML email content
        html_message = f"""
        <!DOCTYPE html>
        <html>
        <body style="margin:0;padding:25px;background:#f5f5f5;
                     font-family:Arial,sans-serif;color:#333;">

            <div style="max-width:700px;margin:auto;background:white;
                        border-radius:10px;overflow:hidden;">

                <div style="background:#171717;padding:25px;text-align:center;">
                    <h1 style="color:white;margin:0;letter-spacing:3px;">
                        AURA FASHIONS
                    </h1>
                    <p style="color:#ccc;">New Order Notification</p>
                </div>

                <div style="padding:25px;">

                    <h2>New Order Received!</h2>

                    <p>
                        <strong>Order Number:</strong> {escape(order.order_number)}<br>
                        <strong>Date:</strong> {order_date.strftime("%d %b %Y, %I:%M %p")}<br>
                        <strong>Status:</strong> {escape(order.get_status_display())}
                    </p>

                    <hr>

                    <h3>Customer Details</h3>

                    <p>
                        <strong>Name:</strong> {escape(order.full_name)}<br>
                        <strong>Email:</strong> {customer_email}<br>
                        <strong>Phone:</strong> {escape(order.phone)}
                    </p>

                    <hr>

                    <h3>Delivery Address</h3>

                    <p>{address_html}</p>

                    <hr>

                    <h3>Ordered Products</h3>

                    <table width="100%" cellpadding="0" cellspacing="0"
                           style="border-collapse:collapse;font-size:13px;">

                        <thead>
                            <tr style="background:#f2f2f2;">
                                <th align="left" style="padding:12px;">Product</th>
                                <th align="left" style="padding:12px;">Variant</th>
                                <th align="center" style="padding:12px;">Qty</th>
                                <th align="right" style="padding:12px;">Price</th>
                                <th align="right" style="padding:12px;">Total</th>
                            </tr>
                        </thead>

                        <tbody>
                            {product_rows}
                        </tbody>

                    </table>

                    <hr>

                    <h3>Payment Summary</h3>

                    <table width="100%" cellpadding="10">
                        <tr>
                            <td>Subtotal</td>
                            <td align="right">₹{order.subtotal}</td>
                        </tr>

                        {coupon_html}

                        <tr>
                            <td>Shipping Fee</td>
                            <td align="right">₹{order.shipping_fee}</td>
                        </tr>

                        <tr style="background:#f2f2f2;font-weight:bold;
                                   font-size:17px;">
                            <td>Grand Total</td>
                            <td align="right">₹{order.total}</td>
                        </tr>
                    </table>

                    <hr>

                    <h3>Payment Information</h3>

                    <p>
                        <strong>Method:</strong>
                        {escape(order.get_payment_method_display())}<br>

                        <strong>Payment Status:</strong>
                        {escape(order.get_payment_status_display())}
                    </p>


                </div>

                <div style="background:#171717;padding:18px;text-align:center;">
                    <p style="color:white;margin:0;">
                        AURA FASHIONS
                    </p>
                </div>

            </div>

        </body>
        </html>
        """

        # Plain-text fallback
        text_message = (
            f"New Order Received\n"
            f"Order: {order.order_number}\n"
            f"Customer: {order.full_name}\n"
            f"Email: {order.user.email}\n"
            f"Phone: {order.phone}\n"
            f"Subtotal: Rs. {order.subtotal}\n"
            f"Discount: Rs. {order.coupon_discount}\n"
            f"Shipping: Rs. {order.shipping_fee}\n"
            f"Total: Rs. {order.total}\n"
            f"Payment: {order.get_payment_method_display()}\n"
            f"Payment Status: {order.get_payment_status_display()}\n"
        )

        email = EmailMultiAlternatives(
            subject=subject,
            body=text_message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[settings.EMAIL_HOST_USER],
        )

        email.attach_alternative(html_message, "text/html")
        email.send(fail_silently=False)

        logger.info(
            "Order notification sent: %s",
            order.order_number,
        )

    except Exception:
        logger.exception(
            "Failed to send order notification for order ID: %s",
            order_id,
        )
