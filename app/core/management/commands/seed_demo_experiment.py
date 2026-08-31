"""Create reproducible synthetic data for the Chronex TFI demonstration."""

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core.demo_data import (
    DEMO_CORRELATIONS_NAME,
    DEMO_DEFAULT_PASSWORD,
    DEMO_EMAIL,
    DEMO_LIVE_NAME,
    clear_demo_data,
    create_demo_data,
    demo_exists,
)


class Command(BaseCommand):
    help = "Create reproducible synthetic Chronex demonstration data."

    def add_arguments(self, parser):
        parser.add_argument(
            "--password",
            default=DEMO_DEFAULT_PASSWORD,
            help="Development password assigned to the demo researcher.",
        )
        parser.add_argument(
            "--reset",
            action="store_true",
            help="Delete and regenerate only the reserved demo data.",
        )
        parser.add_argument(
            "--force",
            action="store_true",
            help="Allow execution when DEBUG is disabled.",
        )

    def handle(self, *args, **options):
        if not settings.DEBUG and not options["force"]:
            raise CommandError(
                "Demo data is disabled when DEBUG=False. Use --force only "
                "when this is an intentional non-production operation."
            )
        if demo_exists() and not options["reset"]:
            self.stdout.write(
                self.style.WARNING(
                    "La demo ya existe. Use --reset para regenerarla."
                )
            )
            return

        try:
            with transaction.atomic():
                if options["reset"]:
                    clear_demo_data()
                result = create_demo_data(password=options["password"])
        except ValueError as exc:
            raise CommandError(str(exc)) from exc

        self.stdout.write(self.style.SUCCESS("Demo creada correctamente."))
        self.stdout.write("")
        self.stdout.write(f"Usuario: {DEMO_EMAIL}")
        if options["password"] == DEMO_DEFAULT_PASSWORD:
            self.stdout.write(
                f"Contraseña de desarrollo: {DEMO_DEFAULT_PASSWORD}"
            )
        else:
            self.stdout.write(
                "Contraseña de desarrollo: configurada con el valor indicado "
                "en --password."
            )
        self.stdout.write(f"Experimento: {DEMO_CORRELATIONS_NAME}")
        self.stdout.write(f"Participaciones: {result['participation_count']}")
        self.stdout.write("Estado: FINISHED")
        self.stdout.write("")
        self.stdout.write("Correlaciones verificadas:")
        self.stdout.write(
            "Edad vs tiempo medio: "
            f"r = {result['age_correlation']:.2f}"
        )
        self.stdout.write(
            "Horas de sueño vs tiempo medio: "
            f"r = {result['sleep_correlation']:.2f}"
        )
        self.stdout.write("")
        self.stdout.write(f"Experimento en vivo: {DEMO_LIVE_NAME}")
        self.stdout.write(
            "Ruta pública: "
            f"/join/{result['live_experiment'].public_token}/"
        )
        self.stdout.write(
            "Los datos son sintéticos y se usan exclusivamente para "
            "demostración y pruebas."
        )
