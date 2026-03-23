#!/usr/bin/env python3
import os
import json
import logging
import requests
import redis
import io
from PIL import Image, ImageDraw, ImageFont
from flask import Flask, request, jsonify
import telebot
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton
from dotenv import load_dotenv
import urllib3
from datetime import datetime
import time
import threading
import html

# Отключаем warnings для самоподписанных сертификатов
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

load_dotenv()

# Конфигурация из переменных окружения
TELEGRAM_BOT_TOKEN = os.getenv('TELEGRAM_BOT_TOKEN')
TELEGRAM_CHAT_ID = os.getenv('TELEGRAM_CHAT_ID')
REDIS_HOST = os.getenv('REDIS_HOST', 'redis')
REDIS_PORT = int(os.getenv('REDIS_PORT', 6379))
REDIS_DB = int(os.getenv('REDIS_DB', 0))
DELAY = int(os.getenv('DELAY', 14400))

# Параметры для Zabbix
ZABBIX_URL = os.getenv('ZABBIX_URL', 'https://zabbix.ru/')    # Данные по умолчанию
ZABBIX_USER = os.getenv('ZABBIX_USER', 'zabbix_user')    # Данные по умолчанию
ZABBIX_PASS = os.getenv('ZABBIX_PASS', 'pas123')    # Данные по умолчанию
ZABBIX_DOMAIN = os.getenv('ZABBIX_DOMAIN', 'domain.ru')    # Данные по умолчанию
ZABBIX_VERIFY = False

# Настройки watermark
WATERMARK = True
WATERMARK_LABEL = 'Zabbix-2line'  # Настройка метки для водяного знака
WATERMARK_FONT = '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'
WATERMARK_MINIMAL_HEIGHT = 30
WATERMARK_TEXT_COLOR = (60, 60, 60)

# Настройка прокси для Telegram
TG_PROXY = os.getenv('TG_PROXY', None)

# Инициализация
app = Flask(__name__)

# Настройка логирования
logging.basicConfig(level=logging.INFO, format='%(asctime)s - __main__ - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# Подключение к Redis
try:
    r = redis.Redis(host=REDIS_HOST, port=REDIS_PORT, db=REDIS_DB, decode_responses=True)
    r.ping()
    logger.info(f"Подключение к Redis на {REDIS_HOST}:{REDIS_PORT} установлено")
except redis.ConnectionError as e:
    logger.error(f"Ошибка подключения к Redis: {e}")
    r = None

# Настройка бота
import telebot.apihelper
if TG_PROXY:
    telebot.apihelper.proxy = {'https': TG_PROXY, 'http': TG_PROXY}

# Удаляем все старые вебхуки
try:
    temp_bot = telebot.TeleBot(TELEGRAM_BOT_TOKEN)
    temp_bot.remove_webhook()
    time.sleep(2)
    logger.info("Старые вебхуки удалены")
except Exception as e:
    logger.error(f"Ошибка при удалении вебхука: {e}")

bot = telebot.TeleBot(TELEGRAM_BOT_TOKEN)

# ========== ФУНКЦИИ ДЛЯ РАБОТЫ С ZABBIX ==========

def get_web_session():
    """Получение сессии для веб-интерфейса Zabbix (для графиков)"""
    session = requests.Session()
    session.verify = ZABBIX_VERIFY

    # Для веб-логина используем username@domain
    web_username = ZABBIX_USER
    if ZABBIX_DOMAIN:
        web_username = f"{ZABBIX_USER}@{ZABBIX_DOMAIN}"

    login_data = {
        "name": web_username,
        "password": ZABBIX_PASS,
        "enter": "Sign in"
    }

    try:
        logger.debug(f"Попытка веб-авторизации для {web_username}")
        response = session.post(
            ZABBIX_URL.rstrip('/') + '/index.php',
            data=login_data,
            timeout=10,
            allow_redirects=True
        )

        # Проверяем наличие нужной куки
        if 'zbx_sessionid' in [c.name for c in session.cookies] or 'zbx_session' in [c.name for c in session.cookies]:
            logger.info("Успешная веб-авторизация в Zabbix")
            return session
        else:
            logger.error("Не удалось получить сессию: куки не найдены")
            return None
    except Exception as e:
        logger.error(f"Ошибка веб-авторизации: {e}")
        return None

def api_request(method, params):
    """Универсальная функция для запросов к Zabbix API (без domain)"""
    try:
        session = requests.Session()
        session.verify = ZABBIX_VERIFY
        
        # Авторизация через API (только username, без domain)
        auth_data = {
            "jsonrpc": "2.0",
            "method": "user.login",
            "params": {
                "username": ZABBIX_USER,
                "password": ZABBIX_PASS
            },
            "id": 1
        }

        auth_response = session.post(
            ZABBIX_URL.rstrip('/') + '/api_jsonrpc.php',
            json=auth_data,
            headers={'Content-Type': 'application/json-rpc'},
            timeout=10
        )
        
        if auth_response.status_code != 200:
            logger.error(f"API авторизация: статус {auth_response.status_code}")
            return None
        
        auth_result = auth_response.json()
        if 'error' in auth_result:
            logger.error(f"Ошибка авторизации в API: {auth_result['error']}")
            return None
        
        auth_token = auth_result['result']
        
        # Основной запрос
        request_data = {
            "jsonrpc": "2.0",
            "method": method,
            "params": params,
            "auth": auth_token,
            "id": 1
        }
        
        response = session.post(
            ZABBIX_URL.rstrip('/') + '/api_jsonrpc.php',
            json=request_data,
            headers={'Content-Type': 'application/json-rpc'},
            timeout=10
        )
        
        if response.status_code == 200:
            result = response.json()
            if 'error' in result:
                logger.error(f"Ошибка API: {result['error']}")
                return None
            return result.get('result')
        else:
            logger.error(f"HTTP ошибка: {response.status_code}")
            return None
            
    except Exception as e:
        logger.error(f"Ошибка API запроса: {e}")
        return None

def get_host_details(host_name):
    """Получение детальной информации о хосте (инвентарь)"""
    try:
        params = {
            "filter": {"host": [host_name]},
            "selectInventory": "extend",
            "output": ["hostid", "host", "name", "status"]
        }
        
        result = api_request("host.get", params)
        
        if result and len(result) > 0:
            logger.info(f"Хост {host_name} найден")
            return result[0]
        else:
            logger.error(f"Хост {host_name} не найден")
            return None
            
    except Exception as e:
        logger.error(f"Ошибка при получении деталей хоста: {e}")
        return None

def get_trigger_count(triggerid, days=30):
    """Получение количества срабатываний триггера за указанное количество дней"""
    try:
        if not triggerid:
            logger.error("Не указан triggerid")
            return 0
            
        time_from = int(time.time()) - (days * 24 * 60 * 60)
        
        params = {
            "triggerids": triggerid,
            "time_from": time_from,
            "value": 1,
            "countOutput": "true"
        }
        
        result = api_request("event.get", params)
        
        if result is not None:
            logger.info(f"Триггер {triggerid} срабатывал {result} раз за {days} дней")
            return result
        else:
            return 0
            
    except Exception as e:
        logger.error(f"Ошибка при подсчете срабатываний триггера: {e}")
        return 0

def get_graph(itemid, graph_name, period=1800):
    """Получение графика из Zabbix с использованием веб-сессии"""
    try:
        session = get_web_session()
        if not session:
            logger.error("Не удалось получить сессию для графика")
            return None

        params = {
            'name': graph_name[:200],
            'from': f'now-{period}',
            'to': 'now',
            'width': '900',
            'height': '200',
            f'items[0][itemid]': itemid,
            'legend': '1',
            'showtriggers': '1',
            'showworkperiod': '1'
        }

        response = session.get(
            ZABBIX_URL.rstrip('/') + '/chart3.php',
            params=params,
            timeout=15
        )

        if response.status_code == 200:
            content_type = response.headers.get('Content-Type', '')
            if 'image/png' in content_type and len(response.content) > 500:
                logger.info(f"График получен, размер: {len(response.content)} байт")
                if WATERMARK:
                    return watermark_text(response.content)
                return response.content
            else:
                logger.error(f"Zabbix вернул не PNG (размер: {len(response.content)} байт, тип: {content_type})")
                return None
        else:
            logger.error(f"Ошибка получения графика: статус {response.status_code}")
            return None
    except Exception as e:
        logger.error(f"Ошибка при получении графика: {e}")
        return None

def watermark_text(img_bytes):
    """Добавление watermark на изображение"""
    if not WATERMARK:
        return img_bytes
    
    try:
        image = Image.open(io.BytesIO(img_bytes))
        
        try:
            font = ImageFont.truetype(WATERMARK_FONT, 10)
        except:
            font = ImageFont.load_default()
        
        try:
            bbox = font.getbbox(WATERMARK_LABEL)
            text_width = bbox[2] - bbox[0]
            line_height = bbox[3] - bbox[1] + 2
        except:
            text_width, line_height = 100, 12
        
        txt_img = Image.new('RGBA', (text_width + 10, line_height), (0, 0, 0, 0))
        d = ImageDraw.Draw(txt_img)
        d.text((5, 1), WATERMARK_LABEL, font=font, fill=WATERMARK_TEXT_COLOR)
        
        if image.height > WATERMARK_MINIMAL_HEIGHT:
            image.paste(txt_img, (0, image.height - txt_img.height), txt_img)
        
        img_io = io.BytesIO()
        image.save(img_io, format='PNG')
        return img_io.getvalue()
    except Exception as e:
        logger.error(f"Ошибка при добавлении watermark: {e}")
        return img_bytes

# ========== ФУНКЦИИ ДЛЯ TELEGRAM ==========

def create_keyboard(event_id):
    """Создание клавиатуры с кнопками"""
    keyboard = InlineKeyboardMarkup()
    keyboard.row_width = 2
    keyboard.add(
        InlineKeyboardButton("📊 График", callback_data=f"graph_{event_id}"),
        InlineKeyboardButton("📋 Детали", callback_data=f"details_{event_id}")
    )
    return keyboard

def escape_html(text):
    """Экранирование HTML символов для Telegram"""
    if not text:
        return ""
    text = str(text)
    text = text.replace('&', '&amp;')
    text = text.replace('<', '&lt;')
    text = text.replace('>', '&gt;')
    return text

def format_message(event_data):
    """Форматирование сообщения с эмодзи"""
    status = event_data.get('status', 'PROBLEM').upper()
    severity = event_data.get('severity', 'High')
    
    emoji_map = {
        "PROBLEM": "‼️🤬😩😢",
        "RESOLVED": "✅😁👍",
        "High": "❤️",
        "Average": "🧡",
        "Warning": "💛",
        "Information": "💙",
        "Disaster": "💔",
        "Not classified": "⁉️"
    }
    
    status_emoji = emoji_map.get(status, "❓")
    severity_emoji = emoji_map.get(severity, "")
    
    host = escape_html(event_data.get('host', 'Unknown'))
    name = escape_html(event_data.get('name', 'Unknown'))
    time_str = escape_html(event_data.get('time', datetime.now().strftime('%H:%M:%S')))
    last_value = escape_html(event_data.get('last_value', ''))
    
    message = f"<b>{status_emoji} {status} {severity_emoji}</b>\n\n"
    message += f"📟 Хост: {host}\n"
    message += f"⚠️ Проблема: {name}\n"
    message += f"⏱ Время: {time_str}\n"
    
    if last_value:
        message += f"📊 Последнее значение: {last_value}\n"
    
    tags = []
    if event_data.get('eventid'):
        tags.append(f"#eid_{event_data['eventid']}")
    if event_data.get('itemid'):
        tags.append(f"#iid_{event_data['itemid']}")
    if event_data.get('hostid'):
        tags.append(f"#hid_{event_data['hostid']}")
    
    if tags:
        message += "\n" + " ".join(tags)
    
    return message

def parse_message(message_text):
    """Парсинг сообщения от Zabbix"""
    data = {}
    
    for line in message_text.split('\n'):
        if ':' in line:
            key, value = line.split(':', 1)
            key = key.strip().lower()
            value = value.strip()
            
            if 'trigger_name' in key:
                data['name'] = value
            elif 'host_name' in key:
                data['host'] = value
            elif 'host_ip' in key:
                data['host_ip'] = value
            elif 'severity' in key:
                data['severity'] = value
            elif 'event_time' in key:
                data['time'] = value
            elif 'last_value' in key:
                data['last_value'] = value
            elif 'event_id' in key:
                data['eventid'] = value
            elif 'item_id' in key or 'itemid' in key:
                data['itemid'] = value
            elif 'trigger_id' in key or 'triggerid' in key:
                data['triggerid'] = value
            elif 'host_id' in key or 'hostid' in key:
                data['hostid'] = value
    
    return data

# ========== ОСНОВНЫЕ ОБРАБОТЧИКИ ==========

@app.route('/webhook', methods=['POST'])
def webhook():
    """Основной вебхук для приема событий от Zabbix"""
    try:
        data = request.json
        logger.info(f"Получено событие: {json.dumps(data, indent=2)}")
        
        chat_id = data.get('chat_id') or data.get('To') or TELEGRAM_CHAT_ID
        subject = data.get('subject', '')
        message_text = data.get('message', '')
        
        parsed_data = parse_message(message_text)
        
        event_data = {
            'status': subject.split()[0] if subject else 'PROBLEM',
            'severity': parsed_data.get('severity', 'High'),
            'host': parsed_data.get('host', 'Unknown'),
            'name': parsed_data.get('name', 'Unknown'),
            'time': parsed_data.get('time', datetime.now().strftime('%H:%M:%S')),
            'last_value': parsed_data.get('last_value', ''),
            'eventid': parsed_data.get('eventid'),
            'itemid': parsed_data.get('itemid'),
            'hostid': parsed_data.get('hostid'),
            'triggerid': parsed_data.get('triggerid')
        }
        
        if r and event_data['eventid']:
            cache_key = f"processed:{event_data['eventid']}"
            if r.exists(cache_key):
                logger.info(f"Событие {event_data['eventid']} уже обработано, пропускаем")
                return jsonify({'status': 'duplicate'}), 200
            r.setex(cache_key, 60, '1')
        
        formatted_message = format_message(event_data)
        
        graph = None
        if event_data.get('itemid'):
            graph_name = f"{event_data['host']} - {event_data['name']} (30m)"
            graph = get_graph(event_data['itemid'], graph_name, 1800)
        
        keyboard = create_keyboard(event_data['eventid'] or str(int(time.time())))
        
        sent_msg = None
        
        if graph:
            try:
                sent_msg = bot.send_photo(
                    chat_id=chat_id,
                    photo=graph,
                    caption=formatted_message,
                    parse_mode='HTML',
                    reply_markup=keyboard
                )
                logger.info(f"Сообщение с графиком отправлено, ID: {sent_msg.message_id}")
            except Exception as e:
                logger.error(f"Ошибка отправки фото: {e}")
                graph = None
        
        if not graph:
            try:
                sent_msg = bot.send_message(
                    chat_id=chat_id,
                    text=formatted_message,
                    parse_mode='HTML',
                    reply_markup=keyboard
                )
                logger.info(f"Сообщение отправлено, ID: {sent_msg.message_id}")
            except Exception as e:
                logger.error(f"Ошибка отправки сообщения: {e}")
                try:
                    sent_msg = bot.send_message(
                        chat_id=chat_id,
                        text=formatted_message.replace('<', '').replace('>', ''),
                        parse_mode=None,
                        reply_markup=keyboard
                    )
                    logger.info(f"Сообщение без HTML отправлено, ID: {sent_msg.message_id}")
                except Exception as e2:
                    logger.error(f"Критическая ошибка отправки: {e2}")
                    return jsonify({'status': 'error', 'error': str(e2)}), 500
        
        if r and event_data['eventid'] and sent_msg:
            try:
                message_key = f"message:{event_data['eventid']}"
                redis_data = {
                    'chat_id': str(chat_id),
                    'message_id': str(sent_msg.message_id),
                    'status': str(event_data['status']),
                    'itemid': str(event_data['itemid']) if event_data['itemid'] else '',
                    'host': str(event_data['host']),
                    'host_ip': str(parsed_data.get('host_ip', '')),
                    'name': str(event_data['name']),
                    'triggerid': str(event_data['triggerid']) if event_data['triggerid'] else '',
                    'timestamp': str(time.time())
                }
                r.hset(message_key, mapping=redis_data)
                r.expire(message_key, DELAY * 2)
                logger.info(f"Данные сохранены в Redis: {message_key}")
            except Exception as e:
                logger.error(f"Ошибка сохранения в Redis: {e}")
        
        return jsonify({'status': 'ok', 'message_id': sent_msg.message_id if sent_msg else 'unknown'}), 200
        
    except Exception as e:
        logger.error(f"Ошибка обработки вебхука: {e}", exc_info=True)
        return jsonify({'status': 'error', 'error': str(e)}), 500

@app.route('/health', methods=['GET'])
def health():
    """Проверка здоровья сервиса"""
    redis_status = 'connected' if r and r.ping() else 'disconnected'
    return jsonify({
        'status': 'healthy',
        'redis': redis_status,
        'bot': 'configured'
    }), 200

@bot.callback_query_handler(func=lambda call: True)
def handle_callback(call):
    """Обработка нажатий на кнопки"""
    try:
        data = call.data
        logger.info(f"Получен callback: {data}")
        
        if data.startswith('graph_'):
            event_id = data.replace('graph_', '')
            
            bot.answer_callback_query(call.id, text="⏳ Загрузка графика...", show_alert=False)
            
            itemid = None
            host = None
            problem_name = None
            if r:
                message_key = f"message:{event_id}"
                msg_data = r.hgetall(message_key)
                itemid = msg_data.get('itemid')
                host = msg_data.get('host')
                problem_name = msg_data.get('name')
                logger.info(f"Получен itemid из Redis: {itemid}")
            
            if itemid and itemid != '':
                graph_name = f"{host} - {problem_name} (30m)" if host and problem_name else f"График по запросу (30m)"
                graph = get_graph(itemid, graph_name, 1800)
                
                if graph:
                    bot.send_photo(
                        chat_id=call.message.chat.id,
                        photo=graph,
                        caption=f"📊 График для события {event_id}",
                        reply_to_message_id=call.message.message_id
                    )
                    bot.answer_callback_query(call.id, text="✅ График отправлен")
                else:
                    bot.answer_callback_query(call.id, text="❌ Не удалось получить график", show_alert=True)
            else:
                bot.answer_callback_query(call.id, text="❌ Нет данных для построения графика", show_alert=True)
            
        elif data.startswith('details_'):
            event_id = data.replace('details_', '')
            
            bot.answer_callback_query(call.id, text="⏳ Загрузка детальной информации...", show_alert=False)
            
            itemid = None
            host = None
            host_ip = None
            problem_name = None
            triggerid = None
            
            if r:
                message_key = f"message:{event_id}"
                msg_data = r.hgetall(message_key)
                itemid = msg_data.get('itemid')
                host = msg_data.get('host')
                host_ip = msg_data.get('host_ip')
                problem_name = msg_data.get('name')
                triggerid = msg_data.get('triggerid')
                logger.info(f"Получены данные из Redis: host={host}, host_ip={host_ip}, triggerid={triggerid}")
            
            if not host:
                bot.send_message(
                    chat_id=call.message.chat.id,
                    text="❌ Не найден хост для этого события",
                    reply_to_message_id=call.message.message_id
                )
                bot.answer_callback_query(call.id, text="❌ Ошибка", show_alert=True)
                return
            
            host_info = get_host_details(host)
            
            vm_name = host
            if host_info:
                if 'inventory' in host_info and host_info['inventory']:
                    inventory = host_info['inventory']
                    vm_name = (inventory.get('name') or 
                              inventory.get('alias') or 
                              inventory.get('os') or 
                              inventory.get('notes') or 
                              host_info.get('name') or 
                              host)
            
            ip_address = host_ip if host_ip else "Не указан"
            
            trigger_count = "N/A"
            if triggerid:
                count = get_trigger_count(triggerid, 30)
                if count is not None:
                    trigger_count = str(count)
            
            details_text = f"📋 <b>Детальная информация о событии</b>\n\n"
            details_text += f"<b>🖥️ Имя ВМ:</b> {escape_html(vm_name)}\n"
            details_text += f"<b>🌐 IP-адрес:</b> {escape_html(ip_address)}\n"
            details_text += f"<b>📊 Срабатываний за 30 дней:</b> {trigger_count}\n"
            
            info_msg = bot.send_message(
                chat_id=call.message.chat.id,
                text=details_text,
                parse_mode='HTML',
                reply_to_message_id=call.message.message_id
            )
            
            if itemid and itemid != '':
                graph_30d = get_graph(itemid, f"{host} - {problem_name} (30d)", 2592000)
                
                if graph_30d:
                    bot.send_photo(
                        chat_id=call.message.chat.id,
                        photo=graph_30d,
                        caption=f"📈 График за последние 30 дней для события {event_id}",
                        reply_to_message_id=info_msg.message_id
                    )
                else:
                    bot.send_message(
                        chat_id=call.message.chat.id,
                        text="❌ Не удалось получить график за 30 дней",
                        reply_to_message_id=info_msg.message_id
                    )
            
            bot.answer_callback_query(call.id, text="✅ Информация отправлена")
            
    except Exception as e:
        logger.error(f"Ошибка обработки callback: {e}", exc_info=True)
        try:
            error_msg = f"❌ Произошла ошибка: {str(e)[:100]}"
            bot.send_message(
                chat_id=call.message.chat.id,
                text=error_msg,
                reply_to_message_id=call.message.message_id
            )
            bot.answer_callback_query(call.id, text="❌ Ошибка", show_alert=True)
        except:
            pass

if __name__ == '__main__':
    try:
        bot.remove_webhook()
        time.sleep(2)
        logger.info("Вебхук удален")
    except Exception as e:
        logger.error(f"Ошибка при удалении вебхука: {e}")
    
    logger.info("Запуск бота в режиме polling...")
    
    def run_bot():
        try:
            bot.infinity_polling(timeout=60, long_polling_timeout=60)
        except Exception as e:
            logger.error(f"Ошибка в polling: {e}")
            time.sleep(5)
            run_bot()
    
    polling_thread = threading.Thread(target=run_bot, daemon=True, name="BotPolling")
    polling_thread.start()
    
    app.run(host='0.0.0.0', port=5000, debug=False)