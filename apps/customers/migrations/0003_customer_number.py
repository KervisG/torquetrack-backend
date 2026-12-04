"""Número legible de cliente (`C10001`). Los clientes existentes lo reciben en
orden de alta, de la misma serie `customer` que usa `next_customer_number`."""
from django.db import migrations, models

FIRST_NUMBER = 10001


def backfill_numbers(apps, schema_editor):
    Customer = apps.get_model("customers", "Customer")
    DocumentSequence = apps.get_model("numbering", "DocumentSequence")
    pending = list(Customer.objects.filter(number__isnull=True).order_by("created_at", "id"))
    if not pending:
        return
    sequence = DocumentSequence.objects.select_for_update().filter(key="customer").first()
    value = sequence.last_value if sequence else FIRST_NUMBER - 1
    for customer in pending:
        value += 1
        customer.number = f"C{value}"
        customer.save(update_fields=["number"])
    if sequence:
        sequence.last_value = value
        sequence.save(update_fields=["last_value"])
    else:
        DocumentSequence.objects.create(key="customer", last_value=value)


class Migration(migrations.Migration):
    dependencies = [
        ("customers", "0002_db_on_delete"),
        ("numbering", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="customer",
            name="number",
            field=models.TextField(blank=True, null=True, unique=True),
        ),
        migrations.RunPython(backfill_numbers, migrations.RunPython.noop),
    ]
