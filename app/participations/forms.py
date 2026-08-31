"""Dynamic forms for public experiment participations."""

from django import forms

from core.choices import VariableType


def variable_field_name(variable):
    """Return the stable form-field name for an experiment variable."""

    return f"variable_{variable.pk}"


def _coerce_boolean(value):
    """Convert the two admitted choice values to Python booleans."""

    return value == "true"


class ParticipationVariablesForm(forms.Form):
    """Build one required input for every variable in an experiment."""

    def __init__(self, participation, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.participation = participation

        variables = participation.experiment.variables.prefetch_related(
            "options"
        ).all()
        for variable in variables:
            common_options = {
                "required": True,
                "label": variable.name,
                "help_text": variable.description or "",
            }

            if variable.type == VariableType.NUMERIC:
                field = forms.DecimalField(
                    widget=forms.NumberInput(attrs={"class": "form-control"}),
                    **common_options,
                )
            elif variable.type == VariableType.BOOLEAN:
                field = forms.TypedChoiceField(
                    choices=(("true", "Sí"), ("false", "No")),
                    coerce=_coerce_boolean,
                    empty_value=None,
                    widget=forms.Select(attrs={"class": "form-select"}),
                    **common_options,
                )
            elif variable.type == VariableType.SINGLE_CHOICE:
                field = forms.ModelChoiceField(
                    queryset=variable.options.all(),
                    widget=forms.RadioSelect(
                        attrs={"class": "form-check-input"}
                    ),
                    **common_options,
                )
            else:
                field = forms.ModelMultipleChoiceField(
                    queryset=variable.options.all(),
                    widget=forms.CheckboxSelectMultiple(
                        attrs={"class": "form-check-input"}
                    ),
                    error_messages={
                        "required": "Seleccioná al menos una opción.",
                    },
                    **common_options,
                )

            self.fields[variable_field_name(variable)] = field
