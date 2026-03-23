# Zabbix Telegram Notifier

Интеграция Zabbix с Telegram для отправки уведомлений о проблемах с поддержкой графиков и интерактивных кнопок.

## Возможности

- 📨 **Отправка уведомлений** о проблемах из Zabbix в Telegram
- 📊 **Автоматические графики** — прикрепляются к сообщению (если в событии есть itemid)
- 🎯 **Интерактивные кнопки**:
  - **График** — запрос графика по событию
  - **Детали** — показывает:
    - Имя ВМ (из инвентаря Zabbix)
    - IP-адрес (из сообщения Zabbix)
    - Количество срабатываний триггера за 30 дней
- 🖼️ **Watermark** на графиках
- 🏷️ **Теги** в сообщениях (`#eid_...`, `#iid_...`, `#hid_...`)
- 💾 **Redis** для хранения данных о сообщениях
- 🔄 **Защита от дублей** — одно событие = одно уведомление
- 🧩 **Работа с доменными учётными записями** Zabbix

## Структура проекта
zabbix-telegram-push-graphics/
├── app.py # Основной скрипт (Flask + Telebot)
├── compose.yml # Docker Compose конфигурация
├── Dockerfile # Docker образ
├── Flask.yml # Медиатип для импорта в Zabbix
├── requirements.txt # Зависимости Python
├── redis/ # Данные Redis (persistent volume)
│ ├── data/
│ │ └── dump.rdb # Redis база данных
│ └── redis.conf # Конфигурация Redis
├── app.log # Лог приложения
└── README.md # Эта документация

## Требования

- Docker и Docker Compose
- Zabbix Server 6.0+
- Telegram Bot Token (от [@BotFather](https://t.me/BotFather))

## Быстрая установка

### 1. Клонирование репозитория

```bash
git clone https://github.com/your-repo/zabbix-telegram-push-graphics.git /opt/zabbix-telegram-push-graphics
cd /opt/zabbix-telegram-push-graphics

nano .env
```
В файле '.env' задать переменные

```bash
# Telegram
TELEGRAM_BOT_TOKEN=1234567890:ABCdefGHIjklMNOpqrsTUVwxyz
TELEGRAM_CHAT_ID=-1001234567890
DELAY=14400

# Прокси для Telegram (если нужен)
TG_PROXY=socks5h://proxy-server:1080

# Zabbix
ZABBIX_URL=https://zabbix.example.com/
ZABBIX_USER=zabbix_user
ZABBIX_PASS=your_password
ZABBIX_DOMAIN=your.domain  # Только для доменных учёток
ZABBIX_VERIFY=
```

Параметры:

Переменная	Описание
TELEGRAM_BOT_TOKEN	Токен бота от @BotFather
TELEGRAM_CHAT_ID	ID чата/группы для отправки уведомлений
DELAY	Время жизни данных в Redis (сек). По умолчанию 14400 (4 часа)
TG_PROXY	Прокси для Telegram (формат socks5h://ip:port)
ZABBIX_URL	URL Zabbix сервера
ZABBIX_USER	Имя пользователя Zabbix (без домена)
ZABBIX_PASS	Пароль
ZABBIX_DOMAIN	Домен (только для доменных учёток)
ZABBIX_VERIFY	Проверка SSL (False для самоподписанных)

### 2. Запуск контейнера

```Bash
docker-compose up -d --build

# Проверяем логи
docker-compose logs -f
```

### 3. Настройка в Zabbix

В веб-интерфейсе Zabbix перейди в Оповещения → Способы оповещений

Нажми Импорт и выбери файл Flask.yml

После импорта появится медиатип Flask



Важно: В сообщении действия обязательно добавь переменные:

text
trigger_name: {EVENT.NAME}
host_name: {HOST.NAME}
host_ip: {HOST.IP}
severity: {EVENT.SEVERITY}
event_time: {EVENT.TIME}
last_value: {ITEM.LASTVALUE}
event_id: {EVENT.ID}
item_id: {ITEM.ID}
trigger_id: {TRIGGER.ID}
host_id: {HOST.ID}




### Лицензия
MIT

### Благодарности
Основано на sergkstudio/zabbix-telegram-notification