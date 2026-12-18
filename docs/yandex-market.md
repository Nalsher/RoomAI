# Яндекс Маркет в каталоге RoomAI

## Границы пилота

Использованы [session.py и services/catalog.py из marketplace-mcp](https://github.com/wdzeroagents/marketplace-mcp/tree/c9275c8c44ee08e5d7fc6f39226f0195cb5d2f93/src/marketplace_mcp/adapters/yandex_market). Сохранена [лицензия MIT, © 2026 Alexander Zhukov](../backend/apps/catalog/adapters/market/LICENSE). Лицензия на код не предоставляет права на использование данных магазина.

Исходный сервер требует Python 3.13 и зависит от MCP, orjson, Playwright, curl-cffi, Pydantic, pydantic-settings, prometheus-client и Uvicorn. RoomAI остаётся на Python 3.12. Только у образа воркера каталога есть дополнительная группа `catalog` с Playwright 1.62.0 и установлен Chromium. Из исходника адаптированы поиск по ссылкам `snippet-link`, проверка пути карточки, поиск по числовому ID и чтение Product из JSON-LD с поддержкой `@graph`. Убрано автоматическое присвоение типа первой найденной сумме. Корзина, заказы, избранное, вход, сохранение сессии, партнёрские сценарии и операции записи отсутствуют.

Каждый вызов открывает временный анонимный контекст. Используется публичная выдача `/search?text=…`, до 16 позиций на запрос, без пагинации. Переход на выбранную карточку выполняется по HTTPS-ссылке `market.yandex.ru/card/<slug>/<id>`. Параметры варианта, включая `do-waremd5`, сохраняются. Рекламные метки вроде `cpc` исключены. Числовой ID разрешается через поиск только при единственном совпадении. Для выбора конкретного варианта передавайте URL. Поля `external_id`, `sku`, `offer_id` и `variant_id` разделены. Если страница подменяет идентификаторы, цена не переносится. Время проверки относится к текущему чтению. Данные выдачи и карточки не объединяются в одну пару цен.

## Оценка

- `region` задаёт город запроса. Для пилота поддержаны Барнаул и Москва. Параметр региона служит подсказкой. Для оценки обязательно совпадение с городом в заголовке доставки `delivery_context`, иначе возвращается `region_mismatch`.
- Подсказка «Укажите адрес» допускает оценку товаров. Флаги `delivery_cost_requires_address` и `delivery_eta_requires_address` предупреждают о необходимости адреса. Наличие товара и город не подтверждают доставку предложения. Без подтверждения `delivery_confirmed`, `delivery_cost_kopecks` и `delivery_eta` остаются `null`. В этом пилоте расчёта доставки заказа нет.
- `price_regular`, `price_pay`, `price_reference` и выбранная `price_kopecks` передаются в целых копейках. В одном блоке предложения учитываются явные подписи способов оплаты и маркер `yaBank`. Противоречащие друг другу значения одного типа дают `null`. Зачёркнутая сумма только справочная. Поля `price`, `offers.price` и `withDiscount` сами по себе не подтверждают обычную цену. Экономия не вычисляется.
- Для бюджета выбирается меньшая подтверждённая текущая сумма, при равенстве обычная. Поле `price_type` принимает `pay`, `regular` или `null`. Без текущей цены товар не проходит жёсткий лимит. [Смета](../backend/apps/catalog/estimate.py) считает количества по выбранным позициям одного города. При неизвестной сумме строки итог товаров неизвестен. Для итога без Пэй нужны обычные цены всех строк. Доставка не включена и не приравнена к нулю. Изменений таблиц Product и GenerationProduct нет.

Пример по данным пилота владельца, одна позиция в Барнауле без адреса, цена с Пэй 30 255 ₽, зачёркнуто 55 566 ₽. Сокращённый результат расчёта имеет вид

```json
{
  "lines": [{
    "quantity": 1,
    "product": {
      "price_type": "pay", "price_kopecks": 3025500,
      "price_pay": 3025500, "price_regular": null, "price_reference": 5556600,
      "delivery_context": "Барнаул", "delivery_confirmed": null
    },
    "subtotal_kopecks": 3025500
  }],
  "label": "Итого с Яндекс Пэй",
  "total_kopecks": 3025500,
  "total_without_pay_kopecks": null,
  "delivery_kopecks": null,
  "total_with_delivery_kopecks": null
}
```

## Результаты проверок

| Проверка | Наблюдение | Что остаётся открытым |
|---|---|---|
| Пилот владельца по описанию задачи, DOCX недоступен | 4 успешных поиска в одной серии, 15 уникальных товаров, 1 карточка. Второй переход остановил лимит теста | Нет независимого подтверждения второй карточки или отказа Маркета на ней |
| Отдельная серия RoomAI в Cloud, 18 декабря 2026, 16:22 UTC, Chromium | Первый запрос «диван» для Барнаула вернул HTTP 403 и `access_denied`. Остальные три запроса и переходы на карточки отменены. Подтверждённых товаров в этой серии нет | Причина 403 и город фактически показанной страницы неизвестны. Признаков CAPTCHA для такого вывода недостаточно |
| Локальное воспроизведение шести сохранённых 17 декабря московских страниц категорий в Chromium | Кровати, диваны, столы, шкафы, освещение, декор. Прочитано 80 позиций с фото, 78 разных ID карточек. На 75 позициях распознана цена Пэй | Это исторические вхождения в выдачу, актуальность цен не проверялась |
| Автоматические тесты | [Сокращённый реальный фрагмент выдачи](../backend/tests/fixtures/market_search.html) и отдельно синтетический DOM карточки. Проверены конфликтующие цены, ссылка варианта, неизвестные поля, остановка при отказе и RPC | Для карточки нет сохранённого оригинала. Её DOM, подтверждение обычной цены и сравнение предложений нужно проверить вживую |

Запуск источника не одобрен. Нужен разрешённый повтор в Барнауле с несколькими карточками разных категорий и проверкой соответствия варианта, актуальных цен, доставки и стабильности доступа. **Поиск по всему покупательскому ассортименту остаётся отдельным критерием запуска.** Этот этап не включает долговременный кэш каталога или оптимизацию комплекта.

## Воспроизведение

Источник отключён в начальных данных и отсутствует в `CATALOG_VERIFIED_SOURCES`. Для офлайн-тестов не требуется включение источника. Из каталога backend с настроенными переменными окружения и тестовыми PostgreSQL и RabbitMQ выполните

```sh
uv sync --locked --extra catalog
.venv/bin/playwright install --only-shell chromium
.venv/bin/python manage.py test --noinput
.venv/bin/python manage.py test tests.browser_market --noinput
.venv/bin/python manage.py test tests.broker_catalog --noinput
```

Для установленного в системе Chromium можно задать `CHROMIUM_EXECUTABLE_PATH`. Чтобы повторить **live**-серию при наличии разрешённого доступа, в тестовой БД включите `ProductSource.is_active` для `yandex_market`, запустите `catalog-worker` и выполните в Django shell производителя

```python
from apps.catalog.contracts import ProductDTO
from apps.catalog.estimate import estimate_products
from apps.catalog.tasks import search_catalog, read_market_card

city = "Барнаул"
rows = [{"id": q, "query": q, "city": city} for q in ("диван", "кровать", "стол", "светильник")]
batch = search_catalog.delay(rows, ["yandex_market"]).get(timeout=180)
state = batch["sources"]["yandex_market"]
print(state)
if state["status"] == "ok":
    for candidates in batch["candidates"].values():
        if not candidates:
            continue
        reply = read_market_card.delay(candidates[0]["url"], city).get(timeout=60)
        print(reply["status"])
        if reply["status"] in ("captcha", "access_denied"):
            break
        if reply["product"]:
            item = ProductDTO.from_dict(reply["product"])
            if item.availability is not False:
                print(estimate_products([(item, 1)]))
```

При отказе отдельного чтения карточки ранее полученный `batch` остаётся у вызывающей стороны. При CAPTCHA или отказе доступа во время поиска оставшиеся запросы магазина пропускаются. Автоматического повтора и обхода ограничений нет.
