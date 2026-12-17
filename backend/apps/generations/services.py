from decimal import Decimal
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F, Sum

from apps.catalog.models import Product
from apps.generations.models import Generation, GenerationProduct, GenerationStatus
from apps.projects.models import Project


@transaction.atomic
def snapshot_project(project_id: UUID) -> Generation:
    """Freeze inputs for a new record without scheduling a task."""
    project = Project.objects.select_for_update().get(pk=project_id)
    return Generation.objects.create(
        project=project,
        input_snapshot={
            "budget": str(project.budget),
            "prompt": project.prompt,
            "room_type": project.room_type,
            "input_type": project.input_type,
            "source_image": project.source_image.name,
        },
    )


@transaction.atomic
def add_estimate_item(
    *,
    generation_id: UUID,
    product_id: int,
    quantity: int,
    relevance_score: float,
    selection_reason: str,
) -> GenerationProduct:
    # Serialize writers on the parent even when no line items exist yet.
    generation = Generation.objects.select_for_update().get(pk=generation_id)
    if generation.status == GenerationStatus.COMPLETED:
        raise ValidationError("Completed estimates cannot be changed")
    product = Product.objects.select_related("source").get(pk=product_id)
    item = generation.items.create(
        product=product,
        quantity=quantity,
        unit_price=product.price,
        relevance_score=relevance_score,
        selection_reason=selection_reason,
        product_snapshot={
            "price": str(product.price),
            "title": product.title,
            "url": product.url,
            "affiliate_url": product.affiliate_url if product.source.affiliate_enabled else None,
            "images": product.images,
            "region": product.region,
            "checked_at": product.checked_at.isoformat(),
        },
    )
    total = generation.items.aggregate(total=Sum(F("quantity") * F("unit_price")))["total"]
    if total > Decimal(generation.input_snapshot["budget"]):
        raise ValidationError("Estimate exceeds the original budget")
    generation.total_products_cost = total
    generation.save(update_fields=["total_products_cost"])
    return item
