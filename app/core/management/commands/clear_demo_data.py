"""Delete only the records reserved for the Chronex TFI demonstration."""

from django.core.management.base import BaseCommand

from core.demo_data import clear_demo_data


class Command(BaseCommand):
    help = "Delete only the reserved synthetic Chronex demonstration data."

    def handle(self, *args, **options):
        counts = clear_demo_data()
        self.stdout.write(self.style.SUCCESS("Datos DEMO eliminados."))
        self.stdout.write(f"Usuarios identificados: {counts['users']}")
        self.stdout.write(f"Usuarios eliminados: {counts['users_deleted']}")
        self.stdout.write(f"Experimentos eliminados: {counts['experiments']}")
        self.stdout.write(
            f"Participaciones eliminadas: {counts['participations']}"
        )
        self.stdout.write(f"Intentos eliminados: {counts['attempts']}")
        self.stdout.write(f"Respuestas eliminadas: {counts['responses']}")
        self.stdout.write(
            f"Eventos de auditoría eliminados: {counts['audit_events']}"
        )
