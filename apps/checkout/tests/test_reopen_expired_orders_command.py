"""`reopen_expired_orders`: devuelve a `PENDING_PAYMENT` los pedidos que el
vencimiento automático canceló sin cobrar. Un test por regla."""
from datetime import timedelta
from decimal import Decimal
from io import StringIO

import pytest
from django.core.management import call_command
from django.utils import timezone

from apps.checkout.models import Order, Payment
from tests.factories import activity_count


def _order(
    order_id, *, status="CANCELLED", payment_status="UNPAID", reason="PAYMENT_EXPIRED", quote=None
):
    data = {"customer": {"email": "buyer@example.com"}}
    if reason:
        data["cancelReason"] = reason
    if quote:
        data["quoteNumber"] = quote
    return Order.objects.create(
        id=order_id,
        number=f"N-{order_id}",
        status=status,
        payment_status=payment_status,
        data=data,
    )


def _payment(order, payment_id, *, reason):
    return Payment.objects.create(
        id=payment_id,
        order=order,
        provider="authorize_net",
        status="CANCELLED",
        amount=Decimal("120.00"),
        data={"cancelReason": reason},
    )


def _run(*args):
    out = StringIO()
    call_command("reopen_expired_orders", *args, stdout=out)
    return out.getvalue()


@pytest.mark.django_db
def test_reopens_orders_cancelled_by_payment_expiry():
    _order("ord_exp", quote="Q1")

    output = _run()

    order = Order.objects.get(pk="ord_exp")
    assert order.status == "PENDING_PAYMENT"
    assert order.payment_status == "UNPAID"
    assert "cancelReason" not in order.data
    assert order.data["quoteNumber"] == "Q1"
    assert activity_count(action="ORDER_REOPENED", entity_id="ord_exp") == 1
    assert "Reopened 1 order(s): N-ord_exp" in output


@pytest.mark.django_db
def test_reopening_revives_the_latest_expired_payment_link():
    order = _order("ord_exp")
    older = _payment(order, "PAY_OLD", reason="PAYMENT_EXPIRED")
    latest = _payment(order, "PAY_NEW", reason="PAYMENT_EXPIRED")
    manual = _payment(order, "PAY_MANUAL", reason="ORDER_CANCELLED")
    now = timezone.now()
    Payment.objects.filter(pk=older.pk).update(created_at=now - timedelta(days=2))
    Payment.objects.filter(pk=latest.pk).update(created_at=now - timedelta(days=1))

    _run()

    latest.refresh_from_db()
    assert latest.status == "PENDING"
    assert "cancelReason" not in latest.data
    older.refresh_from_db()
    assert older.status == "CANCELLED"
    manual.refresh_from_db()
    assert manual.status == "CANCELLED"


@pytest.mark.django_db
def test_leaves_other_cancelled_or_paid_orders_alone():
    _order("ord_manual", reason=None)
    _order("ord_changed", reason="QUOTE_CHANGED")
    _order("ord_paid", payment_status="REFUNDED")
    _order("ord_open", status="OPEN", reason=None)

    output = _run()

    assert Order.objects.get(pk="ord_manual").status == "CANCELLED"
    assert Order.objects.get(pk="ord_changed").status == "CANCELLED"
    assert Order.objects.get(pk="ord_paid").status == "CANCELLED"
    assert Order.objects.get(pk="ord_open").status == "OPEN"
    assert activity_count(action="ORDER_REOPENED") == 0
    assert "Reopened 0 order(s)." in output


@pytest.mark.django_db
def test_skips_an_order_whose_quote_already_has_a_live_order():
    _order("ord_old", quote="Q2")
    _order("ord_new", status="PENDING_PAYMENT", reason=None, quote="Q2")

    output = _run()

    assert Order.objects.get(pk="ord_old").status == "CANCELLED"
    assert "Skipped N-ord_old: quote Q2 already has order N-ord_new" in output


@pytest.mark.django_db
def test_dry_run_lists_orders_without_changing_them():
    _order("ord_exp")

    output = _run("--dry-run")

    assert Order.objects.get(pk="ord_exp").status == "CANCELLED"
    assert activity_count(action="ORDER_REOPENED") == 0
    assert "Would reopen 1 order(s): N-ord_exp" in output


@pytest.mark.django_db
def test_only_the_given_order_numbers_are_reopened():
    _order("ord_a")
    _order("ord_b")

    _run("N-ord_a")

    assert Order.objects.get(pk="ord_a").status == "PENDING_PAYMENT"
    assert Order.objects.get(pk="ord_b").status == "CANCELLED"


@pytest.mark.django_db
def test_running_it_twice_changes_nothing_the_second_time():
    _order("ord_exp")
    _run()

    output = _run()

    assert activity_count(action="ORDER_REOPENED", entity_id="ord_exp") == 1
    assert "Reopened 0 order(s)." in output
