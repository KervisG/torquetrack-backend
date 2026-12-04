"""Reabre los pedidos que el vencimiento automático de pagos canceló antes de
que se retirara esa cancelación. Se corre una vez a mano; repetirlo no cambia nada."""
from django.core.management.base import BaseCommand

from apps.checkout.services import reopen_expired_orders


class Command(BaseCommand):
    help = "Reopen unpaid orders that were automatically cancelled when their payment link expired."

    def add_arguments(self, parser):
        parser.add_argument("numbers", nargs="*", help="Only reopen these order numbers.")
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="List the orders that would be reopened without changing them.",
        )

    def handle(self, *args, **options):
        dry_run = options["dry_run"]
        reopened, skipped = reopen_expired_orders(options["numbers"] or None, dry_run=dry_run)
        for message in skipped:
            self.stdout.write(self.style.WARNING(message))
        verb = "Would reopen" if dry_run else "Reopened"
        listed = f": {', '.join(reopened)}" if reopened else "."
        self.stdout.write(self.style.SUCCESS(f"{verb} {len(reopened)} order(s){listed}"))
