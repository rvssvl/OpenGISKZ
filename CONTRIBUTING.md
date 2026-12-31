# Вклад в OpenGISKZ (Contributing Guide)

Спасибо за интерес к **OpenGISKZ**! Приветствуются вклад как от людей (разработчиков, мапперов OSM, дизайнеров, водителей и курьеров), так и PR, подготовленные с помощью ИИ-агентов (см. [AGENTS.md](AGENTS.md)).

## Быстрый старт локально

Требования: **Python 3.12+**, **Node.js 20+**, **ffmpeg**.

```bash
git clone https://github.com/rvssvl/OpenGISKZ.git
cd OpenGISKZ

# Бэкенд
python3 -m venv backend/.venv
backend/.venv/bin/pip install -r backend/requirements.txt
backend/.venv/bin/python backend/app/seed_demo.py

# Фронтенд
cd frontend && npm install && cd ..

# Запуск всего стека
./scripts/dev.sh
```

Откройте **http://localhost:5173** (API Swagger: **http://localhost:8000/docs**).

## Как выбрать задачу

- Посмотрите [ROADMAP.md](ROADMAP.md) и открытые [Issues](https://github.com/rvssvl/OpenGISKZ/issues) с метками `good first issue` и `agent-ready`.
- Перед крупными изменениями архитектуры откройте Issue или короткое обсуждение, чтобы не делать двойную работу.

## Правила Pull Request

1. Работайте в отдельной ветке (`feat/...`, `fix/...`, `docs/...`).
2. Прогоните проверки перед PR:
   ```bash
   cd backend && PYTHONPATH=. .venv/bin/pytest -v
   cd ../frontend && npm run build
   ```
3. Соблюдайте принципы открытых данных ([OPEN_DATA.md](OPEN_DATA.md)):
   - Никаких проприетарных данных (2ГИС, Яндекс, Google).
   - Никаких кодов домофонов и персональных данных.
   - Не коммитьте `.env`, `.db`, загруженные медиафайлы.
4. Лицензирование: весь код принимается под **MIT License** ([LICENSE](LICENSE)), геоданные — под **ODbL 1.0 / CC0** ([OPEN_DATA.md](OPEN_DATA.md)).

## Активация GitHub Actions CI (для мейнтейнера)

Готовый workflow лежит в [`docs/ci.yml`](docs/ci.yml). Чтобы активировать его в GitHub Actions (требуется `workflow`-скоуп GitHub токена):

```bash
gh auth refresh -s workflow
mkdir -p .github/workflows && mv docs/ci.yml .github/workflows/ci.yml
git add -A && git commit -m "ci: enable GitHub Actions workflow" && git push
```
