from django.core.validators import MinValueValidator


validate_non_negative = MinValueValidator(0)
validate_positive = MinValueValidator(1)
