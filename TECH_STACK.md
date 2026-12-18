# Технический стек
- Django/DRF, PostgreSQL, Celery/RabbitMQ с DLQ, Redis только кэш, S3 Selectel.
- Nuxt 3, Pinia, Tailwind; Nginx, Gunicorn, Ubuntu, Docker Compose, GitHub Actions.
- ЮKassa, Яндекс Метрика, email/Яндекс ID/VK ID.
- Предлагаемые версии для старта: Python 3.12, Django 5.2 LTS, PostgreSQL 16; проверить совместимость и зафиксировать lockfiles.

## Структура
backend/config/settings; backend/apps/{users,projects,catalog,generations,payments,integrations}; backend/tests; frontend; infrastructure/{nginx,rabbitmq}; docs; .github/workflows; .env.example; docker-compose.yml.

## Контракты
Settings → Factory → Provider. Один реальный LLM и ImageGenerator после проверки доступа, остальные моки. Typed ProductDTO: source, external_id, title, price_kopecks int (свойство price в Decimal RUB), currency, url, images, availability, category, dimensions, attributes, checked_at, region. Адаптеры реализуют search(requirements, region) и get_product(external_id, region). Использовать разрешённые API/фиды/интерфейсы; не обходить ограничения. Секреты только env. Таймауты, ограниченные retries с backoff, circuit breaker, диагностика по источникам. PostgreSQL хранит каталог, Redis кэш запросов с TTL; Celery обновляет данные. Не использовать Repository поверх ORM.

[Контракт пакетного поиска и очередь catalog](docs/catalog.md). Неизвестные данные передаются как null.

## Pipeline
analysis → product_search → optimization → image_generation → finalization. Сохранять результаты этапов, повторять только неуспешный этап, идемпотентность и блокировка конкурентных запусков. RabbitMQ DLQ на исчерпании попыток; проверить маршрутизацию и отсутствие бесконечного requeue. Не считать внешнюю платную операцию exactly-once: сохранять provider request ID и сверять неопределённые результаты.

## API (предложение)
/auth/, /projects/, /projects/{id}/generations/, /generations/{id}/, /projects/{id}/payments/, /payments/webhook/. Все пользовательские объекты ограничены владельцем. Webhook проверять через доверенный механизм провайдера и сверку суммы/валюты/статуса. Оплата запускает генерацию один раз. Файлы приватные, выдача подписанных URL. Проверять размер, MIME и декодирование изображений; внешние URL ограничить разрешёнными хостами и защитить от SSRF.