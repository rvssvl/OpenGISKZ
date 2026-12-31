# Безопасный изолированный деплой OpenGISKZ

Этот гайд рассчитан на то, чтобы **даже в худшем сценарии взлома** OpenGISKZ не мог затронуть ваши остальные проекты, аккаунты или кошелёк.

## 1. Изоляция на уровне инфраструктуры

1. **Отдельный VPS ($5–12/мес) только для OpenGISKZ** (Hetzner / DigitalOcean / отдельный VPS в KZ). Не размещайте OpenGISKZ на одном сервере с личными или коммерческими проектами.
2. **Отдельный SSH-ключ**, вход по паролю отключён (`PasswordAuthentication no`).
3. **0 открытых входящих портов на VPS** благодаря **Cloudflare Tunnel**:
   ```bash
   sudo ufw default deny incoming
   sudo ufw default allow outgoing
   sudo ufw allow ssh   # или закрыть и ходить через Tailscale/Cloudflare Access
   sudo ufw enable
   ```
4. **Отдельный VLM API ключ с жёстким лимитом расходов** (например, через OpenRouter с hard cap `$10/мес` + встроенный `MAX_DAILY_VLM_CALLS=200` в `backend/.env`).

## 2. Запуск через Docker + Cloudflare Tunnel

```bash
git clone <repo-url> OpenGISKZ && cd OpenGISKZ
cp backend/.env.example backend/.env
# Заполните GEMINI_API_KEY (или OPENROUTER_API_KEY) и ADMIN_TOKEN в backend/.env

# Сборка и запуск изолированных контейнеров (непривилегированный backend, read-only FS, cap_drop ALL)
docker compose up -d --build

# Если настроен Cloudflare Tunnel (указывает на http://web:80):
CLOUDFLARE_TUNNEL_TOKEN=<ваш_токен> docker compose --profile tunnel up -d
```

> В Cloudflare Dashboard создайте Zero Trust Tunnel → Public Hostname (например `map.opengiskz.org`) → Service: `http://web:80`. Вы автоматически получите HTTPS (обязательно для работы GPS на телефонах!), защиту от DDoS и скрытый IP сервера.

## 3. Ежедневный открытый бэкап (защита от потери данных)

Добавьте cron на сервере, чтобы раз в сутки выгружать открытые дампы:

```bash
0 3 * * * curl -fsSL http://127.0.0.1:8080/api/export/geojson -o /opt/backups/opengiskz-$(date +\%F).geojson && curl -fsSL http://127.0.0.1:8080/api/export/osm-change -o /opt/backups/opengiskz-$(date +\%F).osc
```

## 4. Открытый протокол анти-фейк валидации (`opengiskz-validator/v1.0`)

- Код валидатора полностью открыт: [`backend/app/validator.py`](../backend/app/validator.py).
- Все подозрительные заявки (расхождение этажности с OSM, далёкий GPS > 250 м, низкий confidence) попадают в публичную очередь `/api/moderation/pending` и **не перезаписывают** подтверждённый дом.
- Явные фейки (не уличная съёмка, водяные знаки 2ГИС/Яндекс/Google, prompt-injection, дубликаты по `pHash`) отклоняются автоматически.
- Любую правку паспорта можно откатить к предыдущей версии в 1 запрос: `POST /api/buildings/{osm_id}/rollback/{version_id}` с заголовком `X-Admin-Token`.
