"""Forms for the researcher-facing experiment interface."""

from django import forms
from django.utils import timezone

from core.choices import VariableType
from core.constants import (
    DEFAULT_MAX_WAIT_TIME_MS,
    DEFAULT_MIN_WAIT_TIME_MS,
)

from .models import (
    CLOSING_DATE_FUTURE_ERROR,
    PARTICIPANT_LIMIT_BELOW_COUNT_ERROR,
    PUBLISHED_CLOSING_DATE_EXTENSION_ERROR,
    PUBLISHED_PARTICIPANT_LIMIT_INCREASE_ERROR,
    Experiment,
    Variable,
    VariableOption,
)


def _configure_bootstrap_fields(form):
    for field in form.fields.values():
        css_class = (
            "form-check-input"
            if isinstance(field.widget, forms.CheckboxInput)
            else "form-control"
        )
        field.widget.attrs.setdefault("class", css_class)

    if "closing_date" in form.fields:
        form.fields["closing_date"].widget.attrs["min"] = (
            timezone.localtime().strftime("%Y-%m-%dT%H:%M")
        )


def _datetime_local_minute(value):
    if timezone.is_naive(value):
        value = timezone.make_aware(
            value,
            timezone.get_current_timezone(),
        )
    return timezone.localtime(value).replace(second=0, microsecond=0)


class ExperimentForm(forms.ModelForm):
    """Capture the basic editable configuration for a new experiment."""

    class Meta:
        model = Experiment
        fields = (
            "name",
            "description",
            "closing_date",
            "participant_limit",
            "practice_attempts",
            "official_attempts",
            "min_wait_time_ms",
            "max_wait_time_ms",
            "minimum_valid_reaction_time_ms",
            "maximum_valid_reaction_time_ms",
            "show_average",
            "show_median",
            "show_minimum",
            "show_maximum",
            "show_valid_attempts",
            "show_invalid_attempts",
        )
        labels = {
            "name": "Nombre",
            "description": "Descripción",
            "closing_date": "Fecha de cierre",
            "participant_limit": "Límite de participantes",
            "practice_attempts": "Intentos de práctica",
            "official_attempts": "Intentos oficiales",
            "min_wait_time_ms": "Espera mínima (ms)",
            "max_wait_time_ms": "Espera máxima (ms)",
            "minimum_valid_reaction_time_ms": (
                "Tiempo de reacción válido mínimo (ms)"
            ),
            "maximum_valid_reaction_time_ms": (
                "Tiempo de reacción válido máximo (ms)"
            ),
            "show_average": "Mostrar promedio",
            "show_median": "Mostrar mediana",
            "show_minimum": "Mostrar mínimo",
            "show_maximum": "Mostrar máximo",
            "show_valid_attempts": "Mostrar intentos válidos",
            "show_invalid_attempts": "Mostrar intentos inválidos",
        }
        help_texts = {
            "closing_date": (
                "Opcional. Después de esta fecha no se aceptarán participantes."
            ),
            "participant_limit": (
                "Opcional. Cantidad máxima de participaciones iniciadas."
            ),
            "practice_attempts": (
                "Cantidad de intentos de entrenamiento antes de la prueba oficial."
            ),
            "official_attempts": (
                "Cantidad de intentos que formarán parte del análisis."
            ),
            "min_wait_time_ms": (
                "Tiempo mínimo antes de presentar el estímulo. Valor sugerido: "
                "1000 ms. Rango orientativo: 500–2000 ms."
            ),
            "max_wait_time_ms": (
                "Tiempo máximo antes de presentar el estímulo. Valor sugerido: "
                "3000 ms. Rango orientativo: 1500–5000 ms."
            ),
            "minimum_valid_reaction_time_ms": (
                "Respuestas más rápidas se conservarán como intentos inválidos."
            ),
            "maximum_valid_reaction_time_ms": (
                "Respuestas más lentas se conservarán como intentos inválidos."
            ),
            "show_average": "Muestra la media al finalizar la participación.",
            "show_median": "Muestra la mediana al finalizar la participación.",
            "show_minimum": "Muestra el menor tiempo válido registrado.",
            "show_maximum": "Muestra el mayor tiempo válido registrado.",
            "show_valid_attempts": "Muestra la cantidad de intentos válidos.",
            "show_invalid_attempts": (
                "Muestra la cantidad de intentos oficiales inválidos."
            ),
        }
        widgets = {
            "description": forms.Textarea(attrs={"rows": 4}),
            "closing_date": forms.DateTimeInput(
                attrs={"type": "datetime-local"},
                format="%Y-%m-%dT%H:%M",
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _configure_bootstrap_fields(self)
        if not self.is_bound and not self.instance.pk:
            self.fields["min_wait_time_ms"].initial = (
                DEFAULT_MIN_WAIT_TIME_MS
            )
            self.fields["max_wait_time_ms"].initial = (
                DEFAULT_MAX_WAIT_TIME_MS
            )

    def clean_closing_date(self):
        """Reject new past values while preserving historical stored dates."""

        closing_date = self.cleaned_data.get("closing_date")
        if closing_date is None or closing_date > timezone.now():
            return closing_date

        original_closing_date = self.instance.closing_date
        if (
            self.instance.pk
            and original_closing_date is not None
            and _datetime_local_minute(closing_date)
            == _datetime_local_minute(original_closing_date)
        ):
            return original_closing_date

        raise forms.ValidationError(CLOSING_DATE_FUTURE_ERROR)


class PublishedExperimentOperationalForm(forms.ModelForm):
    """Allow safe operational and presentation changes while active."""

    class Meta:
        model = Experiment
        fields = (
            "closing_date",
            "participant_limit",
            "show_average",
            "show_median",
            "show_minimum",
            "show_maximum",
            "show_valid_attempts",
            "show_invalid_attempts",
        )
        labels = {
            "closing_date": "Fecha de cierre",
            "participant_limit": "Límite de participantes",
            "show_average": "Mostrar promedio",
            "show_median": "Mostrar mediana",
            "show_minimum": "Mostrar mínimo",
            "show_maximum": "Mostrar máximo",
            "show_valid_attempts": "Mostrar intentos válidos",
            "show_invalid_attempts": "Mostrar intentos inválidos",
        }
        help_texts = {
            "closing_date": (
                "Solo puede establecerse una fecha futura o ampliar la actual."
            ),
            "participant_limit": (
                "Solo puede establecerse un límite o aumentar el actual."
            ),
            "show_average": "Muestra la media al finalizar la participación.",
            "show_median": "Muestra la mediana al finalizar la participación.",
            "show_minimum": "Muestra el menor tiempo válido registrado.",
            "show_maximum": "Muestra el mayor tiempo válido registrado.",
            "show_valid_attempts": "Muestra la cantidad de intentos válidos.",
            "show_invalid_attempts": (
                "Muestra la cantidad de intentos oficiales inválidos."
            ),
        }
        widgets = {
            "closing_date": forms.DateTimeInput(
                attrs={"type": "datetime-local"},
                format="%Y-%m-%dT%H:%M",
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _configure_bootstrap_fields(self)

    def clean_closing_date(self):
        closing_date = self.cleaned_data.get("closing_date")
        original = self.instance.closing_date

        if original is not None:
            if closing_date is None:
                raise forms.ValidationError(
                    PUBLISHED_CLOSING_DATE_EXTENSION_ERROR
                )
            if (
                _datetime_local_minute(closing_date)
                == _datetime_local_minute(original)
            ):
                return original
            if closing_date < original:
                raise forms.ValidationError(
                    PUBLISHED_CLOSING_DATE_EXTENSION_ERROR
                )

        if closing_date is not None and closing_date <= timezone.now():
            raise forms.ValidationError(CLOSING_DATE_FUTURE_ERROR)
        return closing_date

    def clean_participant_limit(self):
        participant_limit = self.cleaned_data.get("participant_limit")
        original = self.instance.participant_limit

        if original is not None:
            if participant_limit is None or participant_limit < original:
                raise forms.ValidationError(
                    PUBLISHED_PARTICIPANT_LIMIT_INCREASE_ERROR
                )

        participation_count = self.instance.participations.count()
        if (
            participant_limit is not None
            and participant_limit < participation_count
        ):
            raise forms.ValidationError(
                PARTICIPANT_LIMIT_BELOW_COUNT_ERROR
            )
        return participant_limit


class VariableForm(forms.ModelForm):
    """Edit the public configuration fields of one experiment variable."""

    class Meta:
        model = Variable
        fields = ("name", "description", "type", "order")
        labels = {
            "name": "Nombre",
            "description": "Descripción",
            "type": "Tipo",
            "order": "Orden",
        }
        widgets = {
            "description": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _configure_bootstrap_fields(self)

    def clean_type(self):
        variable_type = self.cleaned_data["type"]
        if (
            self.instance.pk
            and self.instance.options.exists()
            and variable_type not in {
                VariableType.SINGLE_CHOICE,
                VariableType.MULTIPLE_CHOICE,
            }
        ):
            raise forms.ValidationError(
                "Eliminá primero las opciones configuradas antes de cambiar "
                "el tipo de variable."
            )
        return variable_type


class VariableOptionForm(forms.ModelForm):
    """Edit the public fields of an option belonging to a choice variable."""

    class Meta:
        model = VariableOption
        fields = ("value", "order")
        labels = {
            "value": "Valor",
            "order": "Orden",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _configure_bootstrap_fields(self)
