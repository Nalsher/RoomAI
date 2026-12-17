from django.db import models


class ProductSource(models.Model):
    name = models.CharField(max_length=128)
    slug = models.SlugField(unique=True)
    base_url = models.URLField(max_length=2048)
    is_active = models.BooleanField(default=False)
    affiliate_enabled = models.BooleanField(default=False)
    last_sync_at = models.DateTimeField(null=True, blank=True)

    def __str__(self) -> str:
        return self.name


class Category(models.Model):
    name = models.CharField(max_length=128)
    slug = models.SlugField(unique=True)
    parent = models.ForeignKey(
        "self", on_delete=models.PROTECT, related_name="children", null=True, blank=True
    )

    def __str__(self) -> str:
        return self.name


class Product(models.Model):
    source = models.ForeignKey(ProductSource, on_delete=models.PROTECT, related_name="products")
    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name="products")
    external_id = models.CharField(max_length=255)
    title = models.CharField(max_length=512)
    description = models.TextField(blank=True)
    price = models.DecimalField(max_digits=12, decimal_places=2)
    url = models.URLField(max_length=2048)
    affiliate_url = models.URLField(max_length=2048, null=True, blank=True)
    images = models.JSONField(default=list, blank=True)
    attributes = models.JSONField(default=dict, blank=True)
    width_mm = models.PositiveIntegerField(null=True, blank=True)
    height_mm = models.PositiveIntegerField(null=True, blank=True)
    depth_mm = models.PositiveIntegerField(null=True, blank=True)
    is_available = models.BooleanField(default=False)
    region = models.CharField(max_length=128)
    checked_at = models.DateTimeField()
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=["source", "external_id", "region"], name="product_unique_in_region"
            ),
            models.CheckConstraint(
                condition=models.Q(price__gte=0), name="product_price_nonnegative"
            ),
        )
        indexes = (
            models.Index(fields=["category", "region", "is_available", "price"]),
            models.Index(fields=["source", "checked_at"]),
        )

    def __str__(self) -> str:
        return self.title
