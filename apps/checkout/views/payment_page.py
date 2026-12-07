import logging

from django.http import HttpResponse, HttpResponseRedirect
from django.middleware.csrf import get_token
from django.utils.html import format_html, format_html_join
from django.utils.safestring import mark_safe
from rest_framework.authentication import CSRFCheck
from rest_framework.permissions import AllowAny
from rest_framework.views import APIView

from apps.auth.utils.throttling import PaymentPageRateThrottle
from apps.checkout.models import Payment, PaymentStatus
from apps.checkout.services.payments import (
    CHARGED_PAYMENT_STATUSES,
    CLOSED_ORDER_STATUSES,
    PROVIDER,
    card_choice_totals,
    choose_card_type,
    create_payment_form,
    needs_card_choice,
)
from apps.common.links import app_url
from apps.integrations.exceptions import ProviderError

logger = logging.getLogger(__name__)

PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>TorqueTrack secure payment</title>
<style>
body {{ font-family: system-ui, sans-serif; background: #f5f5f4; color: #1c1917;
  display: flex; min-height: 100vh; align-items: center; justify-content: center; margin: 0; }}
main {{ background: #fff; padding: 2rem; border-radius: 12px; max-width: 420px;
  margin: 1rem; text-align: center; box-shadow: 0 1px 4px rgba(0,0,0,.08); }}
fieldset {{ border: 0; padding: 0; margin: 0 0 1rem; text-align: left; }}
label.option {{ display: block; border: 1px solid #d6d3d1; border-radius: 8px;
  padding: .75rem; margin-bottom: .5rem; cursor: pointer; }}
.note {{ color: #57534e; font-size: .875rem; }}
.error {{ color: #b91c1c; }}
button, a.button {{ background: #b45309; color: #fff; border: 0; border-radius: 8px;
  padding: .75rem 1.5rem; font-size: 1rem; cursor: pointer; text-decoration: none;
  display: inline-block; }}
</style>
</head>
<body><main>{}</main></body>
</html>"""


def _page(body, status: int) -> HttpResponse:
    response = HttpResponse(format_html(PAGE, body), status=status)
    # El token del form es de un solo uso y vence: ni cache ni historial.
    response["Cache-Control"] = "no-store"
    response["Referrer-Policy"] = "no-referrer"
    return response


def _message(title: str, text: str, link_url: str, link_text: str, status: int) -> HttpResponse:
    return _page(
        format_html(
            '<h1>{}</h1><p>{}</p><p><a class="button" href="{}">{}</a></p>',
            title,
            text,
            link_url,
            link_text,
        ),
        status,
    )


def _expired() -> HttpResponse:
    return _message(
        "Payment link expired",
        "This payment link is no longer active. Please contact us or start a new "
        "checkout to complete your order.",
        app_url("/"),
        "Back to the store",
        410,
    )


CARD_LABELS = {"CREDIT": "Credit card", "DEBIT": "Debit card"}


def _csrf_failed(request) -> bool:
    """Como `SessionAuthentication.enforce_csrf`, pero también sin sesión: el
    link llega por correo y el que paga no inicia sesión."""
    check = CSRFCheck(lambda _request: None)
    check.process_request(request)
    return check.process_view(request, None, (), {}) is not None


def _card_choice_page(request, payment: Payment, error: str = "", status: int = 200):
    """Crédito o débito antes de Authorize.net. Las reglas de Visa y
    Mastercard exigen avisar el recargo antes de cobrar, así que cada opción
    muestra su total."""
    choice = card_choice_totals(payment)
    selected = choice["selected"]
    options = format_html_join(
        "",
        '<label class="option"><input type="radio" name="cardType" value="{}" required{}> '
        "<strong>{}</strong> &middot; ${}<br><span class=\"note\">{}</span></label>",
        (
            (
                card_type,
                mark_safe(" checked") if card_type == selected else "",
                CARD_LABELS[card_type],
                f"{choice[card_type]['total']:,.2f}",
                note,
            )
            for card_type, note in (
                ("CREDIT", "Credit cards include a 3% processing fee."),
                ("DEBIT", "No processing fee."),
            )
        ),
    )
    return _page(
        format_html(
            "<h1>How will you pay?</h1>"
            "<p>Order {}</p>"
            "{}"
            '<form method="post">'
            '<input type="hidden" name="csrfmiddlewaretoken" value="{}">'
            "<fieldset>{}"
            '<label><input type="checkbox" name="debitConfirmed" value="1"> '
            "I confirm this is a debit card</label>"
            '<p class="note">Required when paying with a debit card.</p>'
            "</fieldset>"
            '<button type="submit">Continue to payment</button>'
            "</form>",
            payment.order.number,
            format_html('<p class="error" role="alert">{}</p>', error) if error else "",
            get_token(request),
            options,
        ),
        status,
    )


class PaymentPageView(APIView):
    """Puente al formulario de Accept Hosted. El token de Authorize.net vence
    a los 15 minutos, así que se pide al abrir este link (que sí puede ir por
    correo) y la página lo envía por POST a la pasarela.

    El id del pago (prefijo + 12 hex al azar) hace de llave: no revela nada
    del pedido y solo sirve mientras el pago está PENDING.

    Antes del formulario se pregunta crédito o débito (`POST`, con CSRF de
    Django): es el único paso común al checkout, la cotización, el link de
    pago y el cobro del panel, y el recargo se fija antes de pedir el token."""

    # Sin autenticación de DRF: el CSRF se exige siempre en `post`, con o sin
    # sesión del panel abierta.
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [PaymentPageRateThrottle]

    def _active_payment(self, payment_id: str):
        """`(payment, None)` si el pago se puede cobrar, o `(None, respuesta)`."""
        payment = (
            Payment.objects.select_related("order")
            .filter(pk=payment_id, provider=PROVIDER)
            .first()
        )
        if payment is None or payment.order is None:
            return None, _message(
                "Payment link not found",
                "This payment link is not valid.",
                app_url("/"),
                "Back to the store",
                404,
            )
        order = payment.order
        if payment.status in CHARGED_PAYMENT_STATUSES:
            return None, HttpResponseRedirect(app_url(f"/checkout-success?order_id={order.pk}"))
        if payment.status != PaymentStatus.PENDING or order.status in CLOSED_ORDER_STATUSES:
            return None, _expired()
        return payment, None

    def post(self, request, payment_id: str):
        payment, response = self._active_payment(payment_id)
        if response is not None:
            return response
        if _csrf_failed(request._request):
            return _card_choice_page(
                request, payment, "Your session expired. Please choose again.", 403
            )
        result = choose_card_type(
            payment,
            request.data.get("cardType"),
            debit_confirmed=request.data.get("debitConfirmed") == "1",
        )
        if result.get("status") == 410:
            return _expired()
        if "error" in result:
            return _card_choice_page(request, payment, result["error"], result["status"])
        # POST/redirect/GET: recargar la página no reenvía la elección.
        return HttpResponseRedirect(request.build_absolute_uri(), status=303)

    def get(self, request, payment_id: str):
        payment, response = self._active_payment(payment_id)
        if response is not None:
            return response
        if needs_card_choice(payment):
            return _card_choice_page(request, payment)
        order = payment.order

        try:
            form = create_payment_form(payment)
        except ProviderError as exc:
            logger.warning("Payment form for payment %s failed: %s", payment.pk, exc)
            return _message(
                "Payment page unavailable",
                "We couldn't open the secure payment page. Please try again in a moment.",
                request.build_absolute_uri(),
                "Try again",
                502,
            )

        return _page(
            format_html(
                "<h1>Redirecting to secure payment…</h1>"
                '<form method="post" action="{}" id="payment-form">'
                '<input type="hidden" name="token" value="{}">'
                "<p>Order {}</p>"
                '<button type="submit">Continue to payment</button>'
                "</form>"
                "<script>document.getElementById('payment-form').submit();</script>",
                form["formUrl"],
                form["token"],
                order.number,
            ),
            200,
        )
