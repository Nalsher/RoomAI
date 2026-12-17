import uuid

from django.conf import settings
from django.db import models

from apps.generations.models import Generation
from apps.projects.models import Project


class Payment(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING"
        SUCCEEDED = "SUCCEEDED"
        CANCELED = "CANCELED"
        FAILED = "FAILED"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="payments"
    )
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name="payments")
    generation = models.ForeignKey(
        Generation, on_delete=models.PROTECT, null=True, blank=True, related_name="payments"
    )
    external_id = models.CharField(max_length=255, unique=True, null=True, blank=True)
    idempotency_key = models.CharField(max_length=64, unique=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    status = models.CharField(max_length=16, choices=Status, default=Status.PENDING)
    provider = models.CharField(max_length=64)
    tariff_snapshot = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)
    paid_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = (models.Index(fields=["project", "status"]),)
        constraints = (
            models.CheckConstraint(
                condition=models.Q(amount__gte=0), name="payment_amount_nonnegative"
            ),
            models.UniqueConstraint(
                fields=["generation"],
                condition=models.Q(status="SUCCEEDED", generation__isnull=False),
                name="unique_success_per_generation",
            ),
        )
