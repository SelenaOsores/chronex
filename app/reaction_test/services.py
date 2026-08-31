"""Services for recording reaction-test attempts."""

from datetime import datetime

from django.core.exceptions import ValidationError
from django.db import transaction

from core.choices import ParticipationStatus
from participations.models import Participation

from .models import ReactionAttempt


@transaction.atomic
def record_reaction_attempt(
    participation: Participation,
    *,
    stimulus_number: int,
    expected_response: str,
    participant_response: str,
    started_at: datetime,
    responded_at: datetime,
    phase: str,
) -> ReactionAttempt:
    """Calculate, persist, and return one reaction attempt.

    Correctness is determined by an exact response comparison. Validity is
    determined by the inclusive reaction-time limits configured on the
    participation's experiment.
    """

    if participation.status != ParticipationStatus.INCOMPLETE:
        raise ValidationError(
            "Reaction attempts can only be recorded for incomplete "
            "participations."
        )

    elapsed = responded_at - started_at
    reaction_time_ms = int(elapsed.total_seconds() * 1000)
    correct = expected_response == participant_response

    experiment = participation.experiment
    minimum = experiment.minimum_valid_reaction_time_ms
    maximum = experiment.maximum_valid_reaction_time_ms
    is_valid = minimum <= reaction_time_ms <= maximum

    return ReactionAttempt.objects.create(
        participation=participation,
        stimulus_number=stimulus_number,
        expected_response=expected_response,
        participant_response=participant_response,
        reaction_time_ms=reaction_time_ms,
        correct=correct,
        started_at=started_at,
        responded_at=responded_at,
        phase=phase,
        is_valid=is_valid,
    )
