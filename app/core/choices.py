from django.db import models


class UserRole(models.TextChoices):
    ADMIN = "ADMIN", "Administrador"
    RESEARCHER = "RESEARCHER", "Investigador"


class ExperimentStatus(models.TextChoices):
    DRAFT = "DRAFT", "Borrador"
    ACTIVE = "ACTIVE", "Activo"
    FINISHED = "FINISHED", "Finalizado"
    CONSOLIDATED = "CONSOLIDATED", "Consolidado"
    ARCHIVED = "ARCHIVED", "Archivado"


class VariableType(models.TextChoices):
    NUMERIC = "NUMERIC", "Numérica"
    BOOLEAN = "BOOLEAN", "Booleana"
    SINGLE_CHOICE = "SINGLE_CHOICE", "Opción única"
    MULTIPLE_CHOICE = "MULTIPLE_CHOICE", "Opción múltiple"


class ParticipationStatus(models.TextChoices):
    INCOMPLETE = "INCOMPLETE", "Incompleta"
    COMPLETED = "COMPLETED", "Completada"

