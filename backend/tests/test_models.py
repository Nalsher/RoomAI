from decimal import Decimal
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.test import TestCase
from django.utils import timezone

from apps.catalog.models import Category, Product, ProductSource
from apps.generations.models import Generation, GenerationProduct, GenerationStatus, GenerationStep
from apps.generations.services import add_estimate_item, snapshot_project
from apps.payments.models import Payment
from apps.payments.services import create_payment
from apps.projects.models import Project
from apps.users.models import User


class UserTests(TestCase):
    def test_email_login_and_manager(self) -> None:
        user = User.objects.create_user("test@EXAMPLE.ORG")
        self.assertIsInstance(user.pk, UUID)
        self.assertEqual(user.get_username(), "test@example.org")
        self.assertFalse(user.has_usable_password())
        with self.assertRaises(IntegrityError), transaction.atomic():
            User.objects.create_user(user.email)
        with self.assertRaises(ValueError):
            User.objects.create_user("")
        with self.assertRaises(ValueError):
            User.objects.create_superuser("admin@example.org", is_staff=False)
        admin = User.objects.create_superuser("admin@example.org", "test-only")
        self.assertTrue(admin.is_staff and admin.is_superuser)
        self.assertTrue(admin.check_password("test-only"))


def create_product(region: str) -> Product:
    return Product.objects.create(
        source=ProductSource.objects.get(slug="divan"),
        category=Category.objects.get(slug="sofas"),
        external_id="test-id",
        title="Test sofa",
        price=Decimal("100.01"),
        region=region,
        url="https://example.org/item",
        images=["https://example.org/item.png"],
        checked_at=timezone.now(),
        is_available=True,
    )


class CatalogTests(TestCase):
    def test_seed_contains_disabled_sources_and_no_listings(self) -> None:
        self.assertSetEqual(
            set(ProductSource.objects.values_list("slug", flat=True)),
            {"lemana", "divan", "hoff", "wildberries", "yandex_market"},
        )
        self.assertFalse(ProductSource.objects.filter(is_active=True).exists())
        self.assertFalse(ProductSource.objects.filter(affiliate_enabled=True).exists())
        self.assertEqual(Category.objects.count(), 6)
        self.assertFalse(Product.objects.exists())

    def test_prices_are_regional_and_parent_records_protected(self) -> None:
        product = create_product("Moscow")
        create_product("Kazan")
        with self.assertRaises(IntegrityError), transaction.atomic():
            create_product("Moscow")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Product.objects.update(price=Decimal("-0.01"))
        for parent in (product.category, product.source):
            with self.assertRaises(ProtectedError):
                parent.delete()


class ProjectTests(TestCase):
    def setUp(self) -> None:
        self.user = User.objects.create_user("owner@example.org")
        self.project = Project.objects.create(
            user=self.user,
            title="Test",
            prompt="Test prompt",
            budget=Decimal("300.03"),
            room_type=Project.RoomType.LIVING_ROOM,
            source_image="projects/test.png",
        )
        self.generation = snapshot_project(self.project.pk)

    def test_budget_and_generation_cost_constraints(self) -> None:
        with self.assertRaises(IntegrityError), transaction.atomic():
            Project.objects.update(budget=0)
        self.assertIsNone(self.generation.actual_generation_cost)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Generation.objects.update(actual_generation_cost=Decimal("-0.000001"))
        with self.assertRaises(IntegrityError), transaction.atomic():
            Generation.objects.update(total_products_cost=Decimal("-0.01"))

    def test_step_is_unique_and_cost_has_six_fractional_digits(self) -> None:
        step = self.generation.steps.create(
            step=GenerationStep.Step.ANALYSIS, cost=Decimal("0.000001")
        )
        step.refresh_from_db()
        self.assertEqual(step.cost, Decimal("0.000001"))
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.generation.steps.create(step=step.step)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.generation.steps.update(cost=Decimal("-0.000001"))

    def add_item(self, product: Product, quantity: int) -> GenerationProduct:
        return add_estimate_item(
            generation_id=self.generation.pk,
            product_id=product.pk,
            quantity=quantity,
            relevance_score=0.8,
            selection_reason="Test",
        )

    def test_estimate_uses_original_budget_and_rolls_back_excess(self) -> None:
        Project.objects.update(budget=Decimal("999.99"))
        first, second = create_product("Moscow"), create_product("Kazan")
        self.add_item(first, 2)
        with self.assertRaises(ValidationError):
            self.add_item(second, 2)
        self.assertEqual(self.generation.items.count(), 1)
        self.add_item(second, 1)
        self.generation.refresh_from_db()
        self.assertEqual(self.generation.total_products_cost, Decimal("300.03"))

    def test_estimate_constraints(self) -> None:
        product = create_product("Moscow")
        with self.assertRaises(IntegrityError):
            self.add_item(product, 0)
        self.add_item(product, 1)
        with self.assertRaises(IntegrityError):
            self.add_item(product, 1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.generation.items.update(unit_price=Decimal("-0.01"))

    def test_snapshot_survives_catalog_changes_and_new_generations(self) -> None:
        product = create_product("Moscow")
        # A previous sync may have stored a link before the affiliate opt-out.
        Product.objects.filter(pk=product.pk).update(affiliate_url="https://partner.example/item")
        item = self.add_item(product, 1)
        self.assertIsNone(item.product_snapshot["affiliate_url"])
        Generation.objects.update(status=GenerationStatus.COMPLETED)
        with self.assertRaises(ValidationError):
            self.add_item(create_product("Kazan"), 1)
        Product.objects.update(price=Decimal("75.60"))
        product.delete()
        item.refresh_from_db()
        self.assertIsNone(item.product_id)
        self.assertEqual(item.product_snapshot["price"], "100.01")
        self.assertEqual(item.product_snapshot["checked_at"], product.checked_at.isoformat())
        self.assertEqual(item.product_snapshot["images"], product.images)
        Project.objects.update(source_image="projects/new.png")
        new = snapshot_project(self.project.pk)
        self.generation.refresh_from_db()
        self.assertEqual(new.input_snapshot["source_image"], "projects/new.png")
        self.assertEqual(self.generation.input_snapshot["source_image"], "projects/test.png")

    def payment(self, key: str, user_id: UUID, project_id: UUID) -> Payment:
        return create_payment(
            user_id=user_id,
            project_id=project_id,
            generation_id=self.generation.pk,
            provider="test",
            idempotency_key=key,
            amount=Decimal("1.00"),
            tariff_snapshot={"test": True},
        )

    def test_payment_checks_owner_and_generation(self) -> None:
        other = User.objects.create_user("other@example.org")
        with self.assertRaises(ValidationError):
            self.payment("test", other.pk, self.project.pk)
        self.project.pk = None
        self.project.save()
        with self.assertRaises(ValidationError):
            self.payment("test", self.user.pk, self.project.pk)
        self.assertFalse(Payment.objects.exists())

    def test_payment_uniqueness_and_protection(self) -> None:
        first = self.payment("first", self.user.pk, self.project.pk)
        with self.assertRaises(IntegrityError):
            self.payment("first", self.user.pk, self.project.pk)
        second = self.payment("second", self.user.pk, self.project.pk)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Payment.objects.update(amount=Decimal("-0.01"))
        Payment.objects.filter(pk=first.pk).update(status=Payment.Status.SUCCEEDED)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Payment.objects.filter(pk=second.pk).update(status=Payment.Status.SUCCEEDED)
        with self.assertRaises(ProtectedError):
            self.project.delete()
