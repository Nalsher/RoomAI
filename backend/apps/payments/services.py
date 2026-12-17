from decimal import Decimal
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import transaction

from apps.generations.models import Generation
from apps.payments.models import Payment
from apps.projects.models import Project


@transaction.atomic
def create_payment(
    *,
    user_id: UUID,
    project_id: UUID,
    generation_id: UUID | None = None,
    amount: Decimal,
    idempotency_key: str,
    provider: str,
    tariff_snapshot: dict[str, object],
) -> Payment:
    """Create a pending record only. Lock the parents until the FK checks and insert finish."""
    if not Project.objects.select_for_update().filter(pk=project_id, user_id=user_id).exists():
        raise ValidationError("Project does not belong to this user")
    if (
        generation_id is not None
        and not Generation.objects.select_for_update()
        .filter(pk=generation_id, project_id=project_id)
        .exists()
    ):
        raise ValidationError("Generation does not belong to this project")
    return Payment.objects.create(
        user_id=user_id,
        project_id=project_id,
        generation_id=generation_id,
        amount=amount,
        idempotency_key=idempotency_key,
        provider=provider,
        tariff_snapshot=tariff_snapshot,
    )
