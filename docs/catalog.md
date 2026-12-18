# Каталог RoomAI после Stage 1

В проект добавлены пакетный поиск и отдельный воркер. [Яндекс Маркет](yandex-market.md) доступен для пилота по явному включению. Остальные четыре адаптера возвращают `not_implemented`. Тестовые данные не загружаются в рабочий каталог.

## Вызов из Django

```python
from apps.catalog.tasks import search_catalog

job = search_catalog.delay(
    positions=[
        {
            "id": "seat",
            "query": "Массе-М",
            "city": "Москва",
            "max_price_kopecks": 6500000,
            "max_width_mm": 2300,
        },
        {"id": "light", "query": "торшер", "city": "Санкт-Петербург"},
    ],
    sources=["divan", "hoff"],
)
```

Обязательны непустая пачка, уникальный `id`, непустые `query` и `city`. Строковые ID очищаются от внешних пробелов, целочисленные ID переводятся в строки для ключей JSON. Дубликат после нормализации, пустой список источников, неизвестное поле и некорректный лимит приводят к ошибке входа до обращения к провайдерам. Без `sources` опрашивается весь реестр. Повторный slug обрабатывается один раз. Город каждой позиции передаётся адаптеру как `region`.

Лимиты `max_price_kopecks`, `max_width_mm`, `max_depth_mm`, `max_height_mm` включают границу. Это положительные целые числа на одну позицию. Пропущенный лимит или `null` снимает соответствующее ограничение. Если при заданном ограничении значение неизвестно, кандидат отсеивается. Явное отсутствие на складе исключает товар. Неизвестное наличие сохраняется как `null`, его нельзя считать подтверждением наличия.

В текущей конфигурации ответ на пример выше имеет следующий вид.

```json
{
  "candidates": {"seat": [], "light": []},
  "sources": {
    "divan": {
      "status": "not_implemented",
      "positions": {"seat": "not_implemented", "light": "not_implemented"}
    },
    "hoff": {
      "status": "not_implemented",
      "positions": {"seat": "not_implemented", "light": "not_implemented"}
    }
  }
}
```

Каждая запрошенная позиция присутствует даже при пустой выдаче. Внутри `sources` ключи совпадают с запрошенными slug. Статус `ok` допускает ноль совпадений, `disabled` означает выключенный реализованный источник, `unknown_source` — отсутствие в реестре. `timeout` и `error` изолированы по магазину и позиции. `partial` означает сочетание успешных и неуспешных позиций. При нескольких разных ошибках без успехов итоговый статус магазина — `error`. Подробности остаются в `positions` в виде кодов. Если сайт показал CAPTCHA или отказ в доступе, магазин получает `captcha` или `access_denied` даже после успешных позиций. Последующие позиции этого магазина получают `skipped`. Кандидаты предыдущих позиций сохраняются. Код `region_mismatch` означает, что запрошенный город не удалось подтвердить.

## Контракт и подключение

В [contracts.py](../backend/apps/catalog/contracts.py) определены `Position`, `SearchRequirements`, `ProductDTO`, `StoreAdapter` и `BatchResult`. Адаптер отвечает за текстовый поиск, идентичность товара, привязку города и допустимое время сетевого ожидания. [Сервис](../backend/apps/catalog/service.py) проверяет источник и город перед добавлением результатов, применяет ограничения и собирает статусы.

```python
def search(self, requirements: SearchRequirements, region: str) -> list[ProductDTO]: ...
def get_product(self, external_id: str, region: str) -> ProductDTO | None: ...
```

Кандидат содержит обязательные `source`, `external_id`, `title`, `region`. Остальные данные включают прямой HTTPS-адрес `url`, целую цену `price_kopecks` в RUB, `images`, `dimensions` с полями `width_mm`, `depth_mm`, `height_mm`, `availability`, `checked_at` в UTC ISO 8601, `category` и `attributes`. Отсутствующие значения передаются явно как `null`. Пустой список фото отличается от неизвестного. Свойство Python `price` преобразует копейки в Decimal RUB без float для будущего сохранения в текущую модель Django. На этом этапе DTO не записываются в таблицу Product.

[Исторический пример JSON](../backend/tests/fixtures/catalog.json) взят из московской выборки Divan.ru 17 декабря 2026 года. Это только тестовая фикстура. Она доступна через адаптер из `tests` при переопределении настроек, в образ приложения не включена.

| Slug | Точка реализации в apps/catalog | Обязателен для запуска |
|---|---|---|
| divan | [DivanAdapter](../backend/apps/catalog/adapters/divan.py) | Да |
| lemana | [LemanaAdapter](../backend/apps/catalog/adapters/lemana.py) | Да |
| yandex_market | [YandexMarketAdapter](../backend/apps/catalog/adapters/yandex_market.py) | Да |
| wildberries | [WildberriesAdapter](../backend/apps/catalog/adapters/wildberries.py) | Да |
| hoff | [HoffAdapter](../backend/apps/catalog/adapters/hoff.py) | Нет, входит в MVP |

После пилота замените наследование от `PendingAdapter` реализацией обоих методов. Конструктор не должен выполнять сетевые вызовы. [Реестр CATALOG_ADAPTERS](../backend/config/settings/__init__.py) содержит доверенные пути, [фабрика](../backend/apps/catalog/factory.py) проверяет интерфейс. Задача не принимает пути импорта от клиента. Реализованный адаптер доступен при `ProductSource.is_active=True`. Для выпуска после отдельной live-приёмки отметьте подтверждённые магазины в `CATALOG_VERIFIED_SOURCES`.

`python manage.py check_catalog_launch` проверяет состав, активацию и отметки о пилотах четырёх обязательных источников. Это статическая проверка допуска к выпуску, она не оценивает текущую доступность магазинов. Сейчас команда ожидаемо завершается с ошибкой. Она не блокирует разработку, старт контейнеров, проверку частичных результатов или тестовый CI.

## Очереди и тесты

В [Compose](../docker-compose.yml) обычный `worker` слушает только `roomai`, а `catalog-worker` только `catalog`. Настройки маршрутизируют `search_catalog` и `read_market_card` автоматически. Только образ `roomai-catalog` содержит Playwright и Chromium. Отклонённые без возврата сообщения направляются в соответствующие `roomai.dlq` и `catalog.dlq`. Ответ задачи возвращается через RabbitMQ RPC. Остальные задачи по умолчанию игнорируют результат. RPC-ответ временный, его читает один раз создавший задачу клиент. Для проверки из того же Django shell используйте `job.get(timeout=15)`. В HTTP-обработчике или другой Celery-задаче ждать ответ синхронно нельзя. Для будущей оркестрации используйте продолжение цепочки и снимок этапа в PostgreSQL.

После [запуска Compose](development.md) из корня проекта выполните команды ниже.

```bash
docker compose run --rm --no-deps -T -v "$PWD/backend/tests:/app/tests:ro" backend python manage.py test --noinput
docker compose run --rm --no-deps -T -v "$PWD/backend/tests:/app/tests:ro" backend python manage.py test tests.broker_catalog --noinput
docker compose exec -T backend python - < infrastructure/rabbitmq/check.py
docker compose exec -T backend python manage.py check_catalog_launch
```

Тест с брокером использует временную очередь и отдельную тестовую БД. Проверка инфраструктуры отправляет сообщение штатным маршрутом с незарегистрированным slug и сверяет подписки обоих воркеров. В обоих случаях обращения к магазинам исключены.
