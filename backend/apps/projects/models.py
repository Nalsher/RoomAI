import uuid

from django.conf import settings
from django.db import models


class Project(models.Model):
    class Status(models.TextChoices):
        DRAFT = "DRAFT"
        PENDING_PAYMENT = "PENDING_PAYMENT"
        PROCESSING = "PROCESSING"
        COMPLETED = "COMPLETED"
        FAILED = "FAILED"

    class RoomType(models.TextChoices):
        LIVING_ROOM = "living_room"
        BEDROOM = "bedroom"

    class InputType(models.TextChoices):
        PHOTO = "photo"
        DRAWING = "drawing"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="projects"
    )
    title = models.CharField(max_length=255)
    prompt = models.TextField()
    budget = models.DecimalField(max_digits=12, decimal_places=2)
    room_type = models.CharField(max_length=32, choices=RoomType)
    input_type = models.CharField(max_length=16, choices=InputType, default=InputType.PHOTO)
    source_image = models.FileField(upload_to="projects/", max_length=512)
    status = models.CharField(max_length=24, choices=Status, default=Status.DRAFT)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = (
            models.CheckConstraint(
                condition=models.Q(budget__gt=0), name="project_budget_positive"
            ),
        )
        indexes = (models.Index(fields=["user", "created_at"]),)
