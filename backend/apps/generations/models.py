import uuid

from django.db import models

from apps.catalog.models import Product
from apps.projects.models import Project


class GenerationStatus(models.TextChoices):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class Generation(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="generations")
    status = models.CharField(
        max_length=16, choices=GenerationStatus, default=GenerationStatus.PENDING
    )
    input_snapshot = models.JSONField(default=dict)
    requirements = models.JSONField(default=dict, blank=True)
    budget_allocation = models.JSONField(default=dict, blank=True)
    result_image = models.FileField(upload_to="results/", max_length=512, null=True, blank=True)
    total_products_cost = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True
    )
    actual_generation_cost = models.DecimalField(
        max_digits=14, decimal_places=6, null=True, blank=True
    )
    image_provider = models.CharField(max_length=64, blank=True)
    llm_provider = models.CharField(max_length=64, blank=True)
    error_message = models.TextField(blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = (
            models.CheckConstraint(
                condition=models.Q(total_products_cost__gte=0),
                name="total_products_cost_nonnegative",
            ),
            models.CheckConstraint(
                condition=models.Q(actual_generation_cost__gte=0),
                name="generation_cost_nonnegative",
            ),
        )
        indexes = (models.Index(fields=["project", "created_at"]),)


class GenerationStep(models.Model):
    class Step(models.TextChoices):
        ANALYSIS = "analysis"
        PRODUCT_SEARCH = "product_search"
        OPTIMIZATION = "optimization"
        IMAGE_GENERATION = "image_generation"
        FINALIZATION = "finalization"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    generation = models.ForeignKey(Generation, on_delete=models.CASCADE, related_name="steps")
    step = models.CharField(max_length=32, choices=Step)
    status = models.CharField(
        max_length=16, choices=GenerationStatus, default=GenerationStatus.PENDING
    )
    attempts = models.PositiveIntegerField(default=0)
    output = models.JSONField(default=dict, blank=True)
    error_message = models.TextField(blank=True)
    cost = models.DecimalField(max_digits=14, decimal_places=6, null=True, blank=True)
    duration_ms = models.PositiveIntegerField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(fields=["generation", "step"], name="unique_generation_step"),
            models.CheckConstraint(condition=models.Q(cost__gte=0), name="step_cost_nonnegative"),
        )


class GenerationProduct(models.Model):
    generation = models.ForeignKey(Generation, on_delete=models.CASCADE, related_name="items")
    product = models.ForeignKey(
        Product, on_delete=models.SET_NULL, null=True, blank=True, related_name="generation_items"
    )
    quantity = models.PositiveIntegerField(default=1)
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)
    product_snapshot = models.JSONField(default=dict)
    relevance_score = models.FloatField(default=0)
    selection_reason = models.TextField(blank=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=["generation", "product"],
                condition=models.Q(product__isnull=False),
                name="unique_generation_product",
            ),
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="quantity_positive"),
            models.CheckConstraint(
                condition=models.Q(unit_price__gte=0), name="unit_price_nonnegative"
            ),
        )
