# RoomAI · локальная разработка

## Первый запуск

Нужны Docker с Compose v2 и Python 3 для генерации локальных секретов. Выполняйте команды из корня репозитория.

```bash
python3 scripts/init-env.py
docker compose config --quiet
docker compose build
docker compose up --wait --wait-timeout 180
scripts/smoke.sh
```

Скрипт один раз создаёт закрытый файл `.env` по шаблону `.env.example`. Он не перезаписывает существующий файл. Сохраните локальные пароли при повторном использовании томов PostgreSQL и RabbitMQ. Если занят порт 3000, укажите другой `HTTP_PORT` перед запуском. Внешний доступ к БД, брокеру и Redis закрыт.

- [Стартовая страница](http://127.0.0.1:3000/) показывает описание будущего сценария. Nuxt 3 работает в режиме SSR.
- [Готовность API](http://127.0.0.1:3000/api/health/) проверяет Django и PostgreSQL. При недоступной БД возвращается HTTP 503.
- Одноразовый сервис `migrate` должен завершиться с кодом 0. Он создаёт таблицы, шесть категорий и пять выключенных источников. После миграций стартуют Gunicorn и Celery.
- Воркеры `worker` и `catalog-worker` раздельно слушают `roomai` и `catalog`. У каждой очереди есть DLQ без потребителей. [Контракт каталога, подключение магазинов и проверки](catalog.md).
- Redis используется только как кэш. Для локальной проверки не нужны ключи S3, доступ к магазинам и платным провайдерам.

Для диагностики используйте `docker compose ps --all` и `docker compose logs migrate`. Команда `docker compose down` остановит сервисы и сохранит именованные тома. После правок пересоберите образы и повторите запуск.

## Проверки

В работающем Compose можно запустить тесты в отдельной тестовой БД. Django сам создаёт и удаляет её.

```bash
docker compose run --rm --no-deps -T -v "$PWD/backend/tests:/app/tests:ro" backend python manage.py test --noinput
scripts/smoke.sh
```

Скрипт проверяет обе страницы через Nginx, конфигурацию Nginx, Django checks, состояние миграций, потребителей RabbitMQ и чтение после записи в Redis.

Для локальной разработки нужны Python 3.12, uv 0.13.9, Node.js 24 и npm.

```bash
cd backend
uv sync --locked
.venv/bin/ruff check . ../scripts ../infrastructure
.venv/bin/ruff format --check . ../scripts ../infrastructure

cd ../frontend
npm ci
npm run lint
npm run typecheck
npm run build
npm run test:smoke
```

## Границы этапа

Правила записи смет и платежей находятся в `apps/generations/services.py` и `apps/payments/services.py`. Пишите через эти функции. Прямые обновления ORM обходят проверку владельца, блокировку изменений завершённой сметы и сверку бюджета со снимком. Операции оплаты и запуска генерации ещё не подключены.

Для последующей работы с файлами потребуется приватный бакет Selectel с запрещённым публичным доступом. Укажите endpoint, регион, имя бакета и отдельные тестовые ключи в переменных `S3_*`. В БД хранится ключ объекта. Срок действия подписанных ссылок задан в 300 секунд. Загрузка и live-проверки S3 в этот этап не входят.

GitHub Actions проверяет PR и изменения в `main`. После успешного запуска на `main` архив двух образов доступен в Actions в течение суток. Чтобы повторно запустить сборку из архива, выполните `docker image load -i roomai.tar.gz` и `docker compose up --no-build --wait` с конфигурацией из того же коммита. Автоматического деплоя нет.
