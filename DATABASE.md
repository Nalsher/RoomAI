# База данных MVP
UUID для User, Project, Generation, GenerationStep, Payment; BigAutoField для каталога и связей. Деньги Decimal(12,2), RUB; фактическая стоимость API Decimal(14,6), nullable если неизвестна. UTC. Django ORM, миграции.

| Модель | Поля (помимо id) |
|---|---|
| User | AbstractUser, email unique, first_name, is_active, date_joined; email как USERNAME_FIELD, корректный manager |
| Project | user FK, title, prompt, budget, room_type, input_type, source_image S3, status, created_at, updated_at |
| Generation | project FK, status, input_snapshot JSON, requirements JSON, budget_allocation JSON, result_image S3 nullable, total_products_cost nullable, actual_generation_cost nullable, image_provider, llm_provider, error_message, started_at, completed_at, created_at |
| GenerationStep | generation FK, step, status, attempts, output JSON, error_message, cost nullable, duration_ms nullable, started_at, completed_at |
| ProductSource | name, slug unique, base_url, is_active, affiliate_enabled, last_sync_at nullable |
| Category | name, slug unique, parent self FK nullable |
| Product | source FK, category FK, external_id, title, description, price, url, affiliate_url nullable, images JSON, attributes JSON, width_mm/height_mm/depth_mm nullable, is_available, region, checked_at, updated_at |
| GenerationProduct | generation FK, product FK nullable, quantity, unit_price, product_snapshot JSON, relevance_score, selection_reason |
| Payment | user FK, project FK, generation FK nullable, external_id nullable unique, idempotency_key unique, amount, status, provider, tariff_snapshot JSON, created_at, paid_at nullable |

## Constraints
- Product unique(source, external_id, region) — регион добавлен для корректности цены/наличия.
- GenerationStep unique(generation, step); GenerationProduct unique(generation, product) для ненулевого product.
- Payment: один успешный платёж на конкретную генерацию (условный unique); user должен совпадать с владельцем project, generation принадлежать project; проверять в сервисе транзакционно.
- Неотрицательные цены/затраты, budget > 0, quantity > 0. Итог сметы = сумма quantity × unit_price; не превышать budget из snapshot.
- Индексы Product(category, region, is_available, price), Product(source, checked_at), Project(user, created_at), Generation(project, created_at), Payment(project, status).
- Product FK в GenerationProduct SET_NULL, snapshot неизменяем после завершения. ProductSource/Category PROTECT при наличии товаров. Финансовые записи не удалять каскадно при удалении проекта; политика удаления/анонимизации требует отдельного решения.
- JSON defaults callable; snapshot хранит цену, название, URL, изображения, регион, время проверки и исходный ключ файла проекта (не временную подписанную ссылку).

## Статусы
Project: DRAFT, PENDING_PAYMENT, PROCESSING, COMPLETED, FAILED. Generation/Step: PENDING, RUNNING, COMPLETED, FAILED. Payment: PENDING, SUCCEEDED, CANCELED, FAILED. Переходы контролируются сервисами; завершённый результат не перезаписывать при новой генерации.

## Seed
Источники: lemana, divan, hoff, wildberries, yandex_market. Не активировать непроверенные интеграции в production. Категории: диваны, кровати, столы, шкафы, освещение, декор.