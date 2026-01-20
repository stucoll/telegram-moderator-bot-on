# moderator_bot.py
# Полностью совместим с Python 3.13.9
from __future__ import annotations

import logging
import sqlite3
import time
import asyncio
import random
from datetime import datetime, timedelta
from typing import Any
from telegram import Update, ChatMember
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ChatMemberHandler,
    ContextTypes,
    filters
)
from telegram.constants import ChatMemberStatus

import os

# Вместо BOT_TOKEN = 'ваш_токен'
BOT_TOKEN = os.getenv('7813475259:AAGTUMile7l9vGUGeCRDV3vUJeAetZfQ1y0')

# === КОНФИГУРАЦИЯ ===
BOT_TOKEN: str = '7813475259:AAGTUMile7l9vGUGeCRDV3vUJeAetZfQ1y0'
GROUP_CHAT_ID: int = -1003165531121      # Основная группа
ADMIN_CHAT_ID: int = -1003330844839      # Приватная группа админов

FORBIDDEN_KEYWORDS: set[str] = {'спам', 'мошенник', 'кидала', 'http://', 'https://'}

# === РОЛИ ===
ROLE_HIERARCHY: dict[str, int] = {
    'member': 0,
    'moderator': 1,
    'junior_admin': 2,
    'senior_admin': 3,
    'co_owner': 4,
    'owner': 5
}
VALID_ROLES: list[str] = list(ROLE_HIERARCHY.keys())

# === ИНИЦИАЛИЗАЦИЯ БАЗЫ ===
def init_db() -> None:
    conn = sqlite3.connect('moderator.db', check_same_thread=False)
    c = conn.cursor()
    c.execute('''
        CREATE TABLE IF NOT EXISTS blacklist (
            user_id INTEGER PRIMARY KEY,
            reason TEXT
        )
    ''')
    c.execute('''
        CREATE TABLE IF NOT EXISTS message_history (
            user_id INTEGER,
            chat_id INTEGER,
            message_text TEXT,
            timestamp REAL,
            PRIMARY KEY (user_id, chat_id, timestamp)
        )
    ''')
    c.execute('''
        CREATE TABLE IF NOT EXISTS user_stats (
            user_id INTEGER,
            chat_id INTEGER,
            message_count INTEGER DEFAULT 0,
            first_seen REAL,
            last_seen REAL,
            PRIMARY KEY (user_id, chat_id)
        )
    ''')
    c.execute('''
        CREATE TABLE IF NOT EXISTS user_roles (
            user_id INTEGER PRIMARY KEY,
            role TEXT DEFAULT 'member'
        )
    ''')
    c.execute('''
        CREATE TABLE IF NOT EXISTS rests (
            user_id INTEGER PRIMARY KEY,
            start_date TEXT,
            end_date TEXT,
            reason TEXT,
            issued_by INTEGER
        )
    ''')
    conn.commit()
    conn.close()

# === ЧЁРНЫЙ СПИСОК ===
def add_to_blacklist(user_id: int, reason: str) -> None:
    conn = sqlite3.connect('moderator.db')
    c = conn.cursor()
    c.execute('INSERT OR REPLACE INTO blacklist (user_id, reason) VALUES (?, ?)', (user_id, reason))
    conn.commit()
    conn.close()

def remove_from_blacklist(user_id: int) -> bool:
    conn = sqlite3.connect('moderator.db')
    c = conn.cursor()
    c.execute('DELETE FROM blacklist WHERE user_id = ?', (user_id,))
    changed = c.rowcount > 0
    conn.commit()
    conn.close()
    return changed

def is_blacklisted(user_id: int) -> bool:
    conn = sqlite3.connect('moderator.db')
    c = conn.cursor()
    c.execute('SELECT 1 FROM blacklist WHERE user_id = ?', (user_id,))
    result = c.fetchone()
    conn.close()
    return result is not None

# === СТАТИСТИКА ===
def increment_message_count(user_id: int, chat_id: int) -> None:
    conn = sqlite3.connect('moderator.db')
    c = conn.cursor()
    now = time.time()
    c.execute('''
        INSERT INTO user_stats (user_id, chat_id, message_count, first_seen, last_seen)
        VALUES (?, ?, 1, ?, ?)
        ON CONFLICT(user_id, chat_id) DO UPDATE SET
            message_count = message_count + 1,
            last_seen = ?
    ''', (user_id, chat_id, now, now, now))
    conn.commit()
    conn.close()

def add_message_to_history(user_id: int, chat_id: int, text: str) -> None:
    conn = sqlite3.connect('moderator.db')
    c = conn.cursor()
    now = time.time()
    c.execute('DELETE FROM message_history WHERE timestamp < ?', (now - 3 * 24 * 3600,))
    c.execute('INSERT INTO message_history (user_id, chat_id, message_text, timestamp) VALUES (?, ?, ?, ?)',
              (user_id, chat_id, text, now))
    conn.commit()
    conn.close()

def get_last_messages(user_id: int, chat_id: int, limit: int = 5) -> list[str]:
    conn = sqlite3.connect('moderator.db')
    c = conn.cursor()
    c.execute('''
        SELECT message_text FROM message_history
        WHERE user_id = ? AND chat_id = ?
        ORDER BY timestamp DESC
        LIMIT ?
    ''', (user_id, chat_id, limit))
    rows = c.fetchall()
    conn.close()
    return [row[0] for row in rows]

def get_messages_last_24h(user_id: int, chat_id: int) -> int:
    conn = sqlite3.connect('moderator.db')
    c = conn.cursor()
    day_ago = time.time() - 24 * 3600
    c.execute('SELECT COUNT(*) FROM message_history WHERE user_id = ? AND chat_id = ? AND timestamp >= ?', 
              (user_id, chat_id, day_ago))
    count = c.fetchone()[0]
    conn.close()
    return count

def get_top_users(chat_id: int, limit: int = 10) -> list[tuple[int, int]]:
    conn = sqlite3.connect('moderator.db')
    c = conn.cursor()
    c.execute('''
        SELECT user_id, message_count FROM user_stats
        WHERE chat_id = ?
        ORDER BY message_count DESC
        LIMIT ?
    ''', (chat_id, limit))
    rows = c.fetchall()
    conn.close()
    return rows

# === РОЛИ ===
def set_user_role(user_id: int, role: str) -> None:
    conn = sqlite3.connect('moderator.db')
    c = conn.cursor()
    c.execute('INSERT OR REPLACE INTO user_roles (user_id, role) VALUES (?, ?)', (user_id, role))
    conn.commit()
    conn.close()

def get_user_role(user_id: int) -> str:
    conn = sqlite3.connect('moderator.db')
    c = conn.cursor()
    c.execute('SELECT role FROM user_roles WHERE user_id = ?', (user_id,))
    row = c.fetchone()
    conn.close()
    return row[0] if row else 'member'

def has_permission(user_id: int, required_role: str) -> bool:
    user_role = get_user_role(user_id)
    return ROLE_HIERARCHY.get(user_role, 0) >= ROLE_HIERARCHY.get(required_role, 0)

# === РЕКСТ ===
def grant_rest(user_id: int, end_date: str, reason: str, issued_by: int) -> None:
    start_date = datetime.now().strftime("%d.%m")
    conn = sqlite3.connect('moderator.db')
    c = conn.cursor()
    c.execute('''
        INSERT OR REPLACE INTO rests (user_id, start_date, end_date, reason, issued_by)
        VALUES (?, ?, ?, ?, ?)
    ''', (user_id, start_date, end_date, reason, issued_by))
    conn.commit()
    conn.close()

def get_active_rests() -> list[tuple[int, str, str, str]]:
    today = datetime.now().strftime("%d.%m")
    conn = sqlite3.connect('moderator.db')
    c = conn.cursor()
    c.execute('''
        SELECT user_id, start_date, end_date, reason FROM rests
        WHERE ? BETWEEN start_date AND end_date
    ''', (today,))
    rows = c.fetchall()
    conn.close()
    return rows

# === ВСПОМОГАТЕЛЬНЫЕ ===
async def animate_and_send(
    update: Update,
    frames: list[str],
    final_text: str,
    delay: float = 0.4
) -> None:
    if not frames:
        await update.message.reply_text(final_text)
        return
    sent_msg = await update.message.reply_text(frames[0])
    for frame in frames[1:]:
        await asyncio.sleep(delay)
        await sent_msg.edit_text(frame)
    await asyncio.sleep(delay)
    await sent_msg.edit_text(final_text)

# === RP-КОМАНДЫ ===
async def rp_hug(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    target = update.message.reply_to_message.from_user if update.message.reply_to_message else None
    final = f"🤗 {user.full_name} обнял(а) {target.full_name}!" if target and target.id != user.id else f"🤗 {user.full_name} обнял(а) всех!"
    await animate_and_send(update, ["🏃‍♂️", "💨", "🤗"], final)

async def rp_kick(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    target = update.message.reply_to_message.from_user if update.message.reply_to_message else None
    final = f"🦵 {user.full_name} пнул(а) {target.full_name}!" if target and target.id != user.id else f"🦵 {user.full_name} пнул(а) всех!"
    await animate_and_send(update, ["🦿", "💨", "🦵"], final)

async def rp_pat(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    target = update.message.reply_to_message.from_user if update.message.reply_to_message else None
    final = f"👋 {user.full_name} погладил(а) {target.full_name} по голове!" if target and target.id != user.id else f"👋 {user.full_name} погладил(а) всех!"
    await animate_and_send(update, ["🖐️", "👐", "👋"], final)

async def rp_feed(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    target = update.message.reply_to_message.from_user if update.message.reply_to_message else None
    food = random.choice(["🍕", "🍔", "🍦", "🍪"])
    final = f"{food} {user.full_name} угостил(а) {target.full_name}!" if target and target.id != user.id else f"{food} {user.full_name} угостил(а) всех!"
    await animate_and_send(update, ["👩‍🍳", "📦", food], final)

async def rp_tea(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    target = update.message.reply_to_message.from_user if update.message.reply_to_message else None
    final = f"☕ {user.full_name} пригласил(а) {target.full_name} на чаёк!" if target and target.id != user.id else f"☕ {user.full_name} пригласил(а) всех!"
    await animate_and_send(update, ["🫖", "☕", "☕✨"], final)

async def rp_bite(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    target = update.message.reply_to_message.from_user if update.message.reply_to_message else None
    final = f"😼 {user.full_name} мягко укусил(а) {target.full_name}!" if target and target.id != user.id else f"😼 {user.full_name} укусил(а) всех!"
    await animate_and_send(update, ["😺", "😸", "😼"], final)

# === ОСНОВНЫЕ ФУНКЦИИ ===

async def auto_mute_for_spam(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    user = update.effective_user
    chat = update.effective_chat

    if not message or not message.text or chat.type == 'private':
        return

    if user.is_bot:
        return

    increment_message_count(user.id, chat.id)
    add_message_to_history(user.id, chat.id, message.text)

    if has_permission(user.id, 'moderator'):
        return

    last_msgs = get_last_messages(user.id, chat.id, 5)
    if len(last_msgs) >= 5 and all(msg == last_msgs[0] for msg in last_msgs):
        try:
            await context.bot.restrict_chat_member(
                chat_id=chat.id,
                user_id=user.id,
                permissions={
                    "can_send_messages": False,
                    "can_send_media_messages": False,
                    "can_send_other_messages": False,
                    "can_add_web_page_previews": False,
                },
                until_date=int((datetime.now() + timedelta(hours=1)).timestamp())
            )
            await message.reply_text(f"🔇 [{user.full_name}](tg://user?id={user.id}) замучен на 1 час за спам.", parse_mode='Markdown')
        except Exception as e:
            logging.error(f"Ошибка мута: {e}")

async def unmute_user(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Снять мут с участника"""
    chat = update.effective_chat
    user = update.effective_user

    # Работает только в группе
    if chat.type == 'private':
        await update.message.reply_text("Команда работает только в группе.")
        return

    # Проверка прав: модератор и выше
    if not has_permission(user.id, 'moderator'):
        await update.message.reply_text("🔒 Требуется роль: модератор или выше.")
        return

    # Проверка аргументов
    if not context.args:
        await update.message.reply_text("Использование: /unmute <user_id> или ответьте на сообщение")
        return

    try:
        # Если команда с ID
        target_id = int(context.args[0])
    except (ValueError, IndexError):
        await update.message.reply_text("ID должен быть числом.")
        return

    # Снимаем мут
    try:
        await context.bot.restrict_chat_member(
            chat_id=chat.id,
            user_id=target_id,
            permissions={
                "can_send_messages": True,
                "can_send_media_messages": True,
                "can_send_other_messages": True,
                "can_add_web_page_previews": True,
                "can_send_polls": True,
                "can_change_info": False,
                "can_invite_users": False,
                "can_pin_messages": False,
            }
        )
        # Получаем имя для отчёта
        try:
            target_member = await context.bot.get_chat_member(chat.id, target_id)
            name = target_member.user.full_name or f"ID {target_id}"
        except:
            name = f"ID {target_id}"

        await update.message.reply_text(f"✅ Мут снят с {name}.")
    except Exception as e:
        logging.error(f"Ошибка снятия мута: {e}")
        await update.message.reply_text("❌ Не удалось снять мут. Убедитесь, что пользователь в чате.")

async def check_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.message
    if not message or not message.text or message.chat.type == 'private':
        return

    user = message.from_user
    chat = message.chat
    text = message.text.lower()

    if any(keyword in text for keyword in FORBIDDEN_KEYWORDS):
        alert_text = (
            f"⚠️ *Потенциальное нарушение* в чате [{chat.title}](https://t.me/c/{str(chat.id)[4:]}/{message.id})\n"
            f"👤 Пользователь: [{user.full_name}](tg://user?id={user.id}) (ID: {user.id})\n"
            f"📝 Текст: `{message.text}`"
        )
        try:
            await context.bot.send_message(chat_id=ADMIN_CHAT_ID, text=alert_text, parse_mode='Markdown')
        except Exception as e:
            logging.error(f"Не удалось отправить уведомление: {e}")

async def track_chat_member(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    my_chat_member = update.my_chat_member
    if not my_chat_member or my_chat_member.chat.id != GROUP_CHAT_ID:
        return

    old_status = my_chat_member.old_chat_member.status
    new_status = my_chat_member.new_chat_member.status
    user = my_chat_member.from_user

    if old_status == ChatMemberStatus.MEMBER and new_status in (ChatMemberStatus.LEFT, ChatMemberStatus.KICKED):
        add_to_blacklist(user.id, "Вышел или удалён из группы")
        try:
            await context.bot.send_message(
                chat_id=ADMIN_CHAT_ID,
                text=f"ℹ️ Пользователь [{user.full_name}](tg://user?id={user.id}) добавлен в чёрный список.",
                parse_mode='Markdown'
            )
        except:
            pass

async def greet_new_member(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    for member in update.message.new_chat_members:
        if member.is_bot and member.id == context.bot.id:
            continue
        if is_blacklisted(member.id):
            try:
                await context.bot.ban_chat_member(chat_id=update.effective_chat.id, user_id=member.id)
                await update.message.reply_text(
                    f"🚫 [{member.full_name}](tg://user?id={member.id}) в чёрном списке и удалён.",
                    parse_mode='Markdown'
                )
            except Exception as e:
                logging.error(f"Ошибка кика: {e}")

async def ping_admins(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    user = update.effective_user
    if chat.type == 'private':
        await update.message.reply_text("Только в группе.")
        return
    if not has_permission(user.id, 'moderator'):
        await update.message.reply_text("Требуется роль: модератор или выше.")
        return

    try:
        admins = await context.bot.get_chat_administrators(chat.id)
        mentions = []
        for admin in admins:
            u = admin.user
            if not u.is_bot:
                if u.username:
                    mentions.append(f"@{u.username}")
                else:
                    mentions.append(f"[{u.full_name}](tg://user?id={u.id})")
        if mentions:
            text = "🔔 Администраторы, вас вызывают:\n" + " ".join(mentions)
            await update.message.reply_text(text, parse_mode='Markdown')
        else:
            await update.message.reply_text("Нет админов для упоминания.")
    except Exception as e:
        logging.error(f"/ping error: {e}")
        await update.message.reply_text("Ошибка.")

async def call_all(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    user = update.effective_user
    if chat.type == 'private':
        await update.message.reply_text("Только в группе.")
        return
    if not has_permission(user.id, 'moderator'):
        await update.message.reply_text("Требуется роль: модератор или выше.")
        return

    try:
        members = []
        offset = 0
        while True:
            partial = await context.bot.get_chat_members(chat.id, limit=200, offset=offset)
            if not partial:
                break
            members.extend(partial)
            if len(partial) < 200:
                break
            offset += 200

        mentions = [f"@{m.user.username}" for m in members if not m.user.is_bot and m.user.username]
        if not mentions:
            await update.message.reply_text("Нет участников с @username.")
            return

        full_text = "🔔 Вызов всех участников:\n\n" + " ".join(mentions)
        if len(full_text) > 4096:
            full_text = full_text[:4090] + " [...]"
        await update.message.reply_text(full_text)
    except Exception as e:
        logging.error(f"/call_all error: {e}")
        await update.message.reply_text("Не удалось вызвать участников.")

async def pin_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message

    if chat.type == 'private':
        await message.reply_text("Команда работает только в группах.")
        return

    if not has_permission(user.id, 'moderator'):
        await message.reply_text("Требуется роль: модератор или выше.")
        return

    if not message.reply_to_message:
        await message.reply_text("Ответьте на сообщение, которое хотите закрепить.")
        return

    try:
        await context.bot.pin_chat_message(chat.id, message.reply_to_message.message_id, disable_notification=True)
        await message.reply_text("📌 Сообщение закреплено!")
    except Exception as e:
        logging.error(f"Ошибка закрепления: {e}")
        await message.reply_text("❌ Не удалось закрепить сообщение.")

async def show_stats(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    user = update.effective_user
    if chat.type == 'private' or not has_permission(user.id, 'moderator'):
        return

    top_users = get_top_users(chat.id, 10)
    if not top_users:
        await update.message.reply_text("Нет данных.")
        return

    lines = []
    for i, (user_id, count) in enumerate(top_users, 1):
        try:
            member = await context.bot.get_chat_member(chat.id, user_id)
            name = member.user.full_name or f"ID {user_id}"
            lines.append(f"{i}. {name} — {count}")
        except:
            lines.append(f"{i}. [удалённый] — {count}")
    await update.message.reply_text("🏆 Топ активных:\n\n" + "\n".join(lines))

async def bot_status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    try:
        conn = sqlite3.connect('moderator.db')
        c = conn.cursor()
        c.execute('SELECT COUNT(*) FROM user_stats WHERE chat_id = ?', (GROUP_CHAT_ID,))
        count = c.fetchone()[0]
        conn.close()
        current_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        await update.message.reply_text(
            f"✅ Бот работает.\n🕒 {current_time}\n📊 Участников: {count}"
        )
    except Exception as e:
        await update.message.reply_text("❌ Ошибка состояния.")

async def promote_user(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    user = update.effective_user
    if chat.type == 'private' or not has_permission(user.id, 'co_owner'):
        await update.message.reply_text("Только совладельцы могут повышать.")
        return

    if len(context.args) < 2:
        await update.message.reply_text("Использование: /promote <id> <роль>")
        return

    try:
        target_id = int(context.args[0])
        role = context.args[1].lower()
    except ValueError:
        await update.message.reply_text("ID должен быть числом.")
        return

    if role not in VALID_ROLES:
        await update.message.reply_text(f"Роли: {', '.join(VALID_ROLES)}")
        return

    grantor_role = get_user_role(user.id)
    if ROLE_HIERARCHY[grantor_role] <= ROLE_HIERARCHY[role]:
        await update.message.reply_text("Нельзя назначать эту роль.")
        return

    set_user_role(target_id, role)
    await update.message.reply_text(f"✅ Пользователь {target_id} получил роль «{role}».")

async def demote_user(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    user = update.effective_user
    if chat.type == 'private' or not has_permission(user.id, 'co_owner'):
        await update.message.reply_text("Только совладельцы могут понижать.")
        return

    if not context.args:
        await update.message.reply_text("Использование: /demote <id>")
        return

    try:
        target_id = int(context.args[0])
    except ValueError:
        await update.message.reply_text("ID должен быть числом.")
        return

    set_user_role(target_id, 'member')
    await update.message.reply_text(f"⬇️ Пользователь {target_id} понижен до участника.")

async def manual_ban(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    user = update.effective_user
    if chat.type == 'private' or not has_permission(user.id, 'moderator'):
        return
    if not context.args:
        await update.message.reply_text("Использование: /ban <id> [причина]")
        return
    try:
        user_id = int(context.args[0])
        reason = " ".join(context.args[1:]) or "Забанен"
        add_to_blacklist(user_id, reason)
        await update.message.reply_text(f"✅ {user_id} в чёрном списке.")
    except ValueError:
        await update.message.reply_text("ID должен быть числом.")

async def manual_unban(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    user = update.effective_user
    if chat.type == 'private' or not has_permission(user.id, 'moderator'):
        return
    if not context.args:
        await update.message.reply_text("Использование: /unban <id>")
        return
    try:
        user_id = int(context.args[0])
        remove_from_blacklist(user_id)
        await context.bot.unban_chat_member(chat.id, user_id, only_if_banned=True)
        await update.message.reply_text(f"✅ {user_id} разблокирован.")
    except ValueError:
        await update.message.reply_text("ID должен быть числом.")

async def get_all_chat_members(context: ContextTypes.DEFAULT_TYPE, chat_id: int) -> list[Any]:
    members = []
    offset = 0
    while True:
        try:
            partial = await context.bot.get_chat_members(chat_id, limit=200, offset=offset)
            if not partial:
                break
            members.extend(partial)
            if len(partial) < 200:
                break
            offset += 200
        except:
            break
    return members

async def weekly_activity_report(context: ContextTypes.DEFAULT_TYPE) -> None:
    try:
        members = await get_all_chat_members(context, GROUP_CHAT_ID)
        report_lines = []
        for member in members:
            user = member.user
            if user.is_bot:
                continue
            msg_count = get_messages_last_24h(user.id, GROUP_CHAT_ID)
            if msg_count < 100:
                name = f"@{user.username}" if user.username else user.full_name or f"ID {user.id}"
                report_lines.append(f"• {name} — {msg_count} сообщений")
        if report_lines:
            full_text = "📊 Отчёт (раз в 7 дней): участники с <100 сообщений за сутки:\n\n" + "\n".join(report_lines)
            for i in range(0, len(full_text), 4096):
                await context.bot.send_message(ADMIN_CHAT_ID, full_text[i:i+4096])
        else:
            await context.bot.send_message(ADMIN_CHAT_ID, "✅ Все активны (≥100 сообщений).")
    except Exception as e:
        logging.error(f"Ошибка отчёта: {e}")

# === АНКЕТЫ И РЕКСТ ===

async def start_private(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat.type != 'private':
        return
    user = update.effective_user
    try:
        member = await context.bot.get_chat_member(GROUP_CHAT_ID, user.id)
        in_group = member.status not in (ChatMemberStatus.LEFT, ChatMemberStatus.KICKED)
    except:
        in_group = False

    if in_group:
        text = (
            "👋 Приветствуем в нашем боте!\n\n"
            "Здесь вы можете:\n"
            "• Заполнить анкету для вступления в чат\n"
            "• Подать заявку на роль администратора (так как вы уже в группе)\n\n"
            "Используйте команды:\n"
            "/apply_join — анкета для вступления\n"
            "/apply_admin — анкета кандидата в администраторы"
        )
    else:
        text = (
            "👋 Приветствуем в нашем боте!\n\n"
            "Здесь вы можете заполнить анкету для вступления в чат.\n\n"
            "Используйте команду:\n"
            "/apply_join — анкета для вступления"
        )
    await update.message.reply_text(text)

async def apply_join(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat.type != 'private':
        return
    rules = (
        "📜 **ПРАВИЛА ЧАТА**\n\n"
        "1. Оскорбление участника/администратора — варн навсегда\n"
        "2. Фото, видео, стикеры, гиф с содержанием 18+ — варн навсегда\n"
        "3. Пиар соцсетей/каналов без разрешения — варн навсегда\n"
        "4. Неактив 7 суток — бан\n"
        "5. Спам одинаковыми медиа — мут (от 1 часа)\n"
        "6. Начинание ссоры — варн навсегда + мут 1 час\n"
        "7. Поддержка ссоры — мут 1 час\n"
        "8. Ссылки для рейда — бан навсегда\n"
        "9. Менее 100 сообщений в неделю — варн\n\n"
        "**Для администрации:**\n"
        "Не злоупотреблять правами — понижение + варн навсегда\n\n"
        "**ПРИМЕЧАНИЕ!**\n"
        "Наказания выдаются строго по правилам без обсуждения. Правила действуют на всех!"
    )
    await update.message.reply_text(rules, parse_mode='Markdown')
    form = (
        "📋 **АНКЕТА ДЛЯ ВСТУПЛЕНИЯ В ГРУППУ**\n\n"
        "Пожалуйста, ответьте на все вопросы **одним сообщением**:\n\n"
        "1. Имя/никнейм:\n"
        "2. Возраст:\n"
        "3. Город:\n"
        "4. Часовой пояс:\n"
        "5. Читал(а) ли ты правила группы и согласен ли ты их соблюдать?\n"
        "6. Что для тебя неприемлемо в общении?\n"
        "7. Готов(а) ли ты проявлять активность, а не просто «молчать» в списке?\n"
        "8. Какая у тебя цель вступления?\n"
        "9. Кратко расскажи о себе\n\n"
        "**❗ ВСЕ ПУНКТЫ ОБЯЗАТЕЛЬНЫ!**\n\n"
        "🕗 Приём анкет: будни 15:00–18:00, выходные 14:00–20:00"
    )
    await update.message.reply_text(form)

async def apply_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat.type != 'private':
        return
    user = update.effective_user
    try:
        member = await context.bot.get_chat_member(GROUP_CHAT_ID, user.id)
        in_group = member.status not in (ChatMemberStatus.LEFT, ChatMemberStatus.KICKED)
    except:
        in_group = False
    if not in_group:
        await update.message.reply_text(
            "❌ Извините, но вы не состоите в чате.\n"
            "Для вступления ознакомьтесь с правилами и заполните анкету через /apply_join."
        )
        return
    form = (
        "📋 **АНКЕТА КАНДИДАТА В АДМИНИСТРАТОРЫ**\n\n"
        "Ответьте на все вопросы **одним сообщением**:\n\n"
        "ОСНОВНАЯ ИНФОРМАЦИЯ\n"
        "1. Имя/никнейм:\n"
        "2. Возраст:\n"
        "3. Часовой пояс:\n"
        "4. Ваш ежедневный онлайн:\n\n"
        "ОПЫТ И НАВЫКИ\n"
        "1. Был ли у вас опыт администрирования в других группах/чатах?\n"
        "2. Знакомы ли вы с правилами нашей группы?\n"
        "3. Владеете ли вы навыками работы с командами бота?\n\n"
        "СИТУАТИВНЫЕ ВОПРОСЫ\n"
        "1. Ваши действия при конфликте с оскорблениями?\n"
        "2. Как поступите, если участник нарушил правило «в шутку»?\n"
        "3. Что бы вы изменили в группе?\n\n"
        "ДОПОЛНИТЕЛЬНО\n"
        "1. Расскажите немного о себе\n\n"
        "**❗ ВСЕ ПУНКТЫ ОБЯЗАТЕЛЬНЫ!**"
    )
    await update.message.reply_text(form)

async def rest_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat.type == 'private':
        await update.message.reply_text("Эта команда работает только в группе.")
        return
    user = update.effective_user
    try:
        await context.bot.send_message(
            chat_id=user.id,
            text=(
                "🕗 Чтобы запросить рекст (перерыв), отправьте в этом чате команду:\n"
                "/request_rest\n\n"
                "Вы получите шаблон для заполнения."
            )
        )
        await update.message.reply_text("📩 Инструкция отправлена вам в личные сообщения!")
    except Exception:
        await update.message.reply_text(
            "❌ Не удалось отправить сообщение. Напишите боту в ЛС: @ваш_бот"
        )

async def request_rest_form(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat.type != 'private':
        return
    user = update.effective_user
    username = f"@{user.username}" if user.username else "[укажите ваш @username]"
    template = (
        "📝 **ПРИМЕР ЗАПРОСА РЕСТА**\n\n"
        f"{username} прошу выдать рест с ХХ.ХХ до ХХ.ХХ, по причине [указать уважительную причину].\n\n"
        "❗ **ВАЖНО:**\n"
        "- Обязательно укажите ваш @username (если есть)\n"
        "- Укажите точные даты (например: с 01.06 до 05.06)\n"
        "- Причина должна быть уважительной («тильт», «лень» — не принимаются)\n\n"
        "📌 **ПРИМЕЧАНИЕ!**\n"
        "РЕСТ БУДЕТ ПРИНИМАТЬСЯ ТОЛЬКО В ЭТОМ ВИДЕ. В ЛЮБОМ ДРУГОМ — ОТКАЗ!"
    )
    await update.message.reply_text(template, parse_mode='Markdown')

async def handle_application_response(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat.type != 'private' or not update.message.text:
        return
    text = update.message.text
    user = update.effective_user
    if "рест" in text.lower() or "рекст" in text.lower():
        has_username = bool(user.username)
        username_tag = f"@{user.username}" if has_username else "—"
        admin_message = (
            "⏸️ **Новая заявка на рекст**\n"
            f"👤 Пользователь: [{user.full_name}](tg://user?id={user.id})\n"
            f"🆔 ID: `{user.id}`\n"
            f"🔖 @username: {username_tag}\n"
            f"📅 {datetime.now().strftime('%Y-%m-%d %H:%M')}\n\n"
            f"📄 **Текст заявки:**\n{text}"
        )
        try:
            await context.bot.send_message(chat_id=ADMIN_CHAT_ID, text=admin_message, parse_mode='Markdown')
            await update.message.reply_text("✅ Заявка на рекст отправлена администрации!")
        except Exception as e:
            logging.error(f"Ошибка отправки рекста: {e}")
            await update.message.reply_text("❌ Не удалось отправить заявку.")
    else:
        if "АНКЕТА" in text:
            title = "📬 Новая заявка" if "АДМИНИСТРАТОРЫ" in text else "📥 Новая анкета на вступление"
        else:
            title = "📄 Новое сообщение от пользователя"
        admin_message = (
            f"{title}\n"
            f"👤 Пользователь: [{user.full_name}](tg://user?id={user.id})\n"
            f"🆔 ID: `{user.id}`\n"
            f"📅 {datetime.now().strftime('%Y-%m-%d %H:%M')}\n\n"
            f"{text}"
        )
        try:
            await context.bot.send_message(chat_id=ADMIN_CHAT_ID, text=admin_message, parse_mode='Markdown')
            await update.message.reply_text("✅ Ваше сообщение отправлено администрации!")
        except Exception as e:
            logging.error(f"Ошибка пересылки: {e}")
            await update.message.reply_text("❌ Не удалось отправить.")

async def grant_rest_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    user = update.effective_user
    if chat.type == 'private':
        await update.message.reply_text("Команда работает только в группе.")
        return
    if not has_permission(user.id, 'co_owner'):
        await update.message.reply_text("🔒 Только владелец и совладелец могут выдавать рекст.")
        return
    if len(context.args) < 2:
        await update.message.reply_text(
            "Использование: /grant_rest <user_id> <окончание> [причина]\n"
            "Пример: /grant_rest 123456789 05.06 Сессия"
        )
        return
    try:
        target_id = int(context.args[0])
        end_date = context.args[1]
        reason = " ".join(context.args[2:]) if len(context.args) > 2 else "Без причины"
    except ValueError:
        await update.message.reply_text("ID должен быть числом.")
        return
    if len(end_date) != 5 or end_date[2] != '.':
        await update.message.reply_text("Дата окончания должна быть в формате ДД.ММ (например, 05.06).")
        return
    grant_rest(target_id, end_date, reason, user.id)
    try:
        target_member = await context.bot.get_chat_member(chat.id, target_id)
        target_user = target_member.user
        name = target_user.full_name or f"ID {target_id}"
        username_tag = f"@{target_user.username}" if target_user.username else name
    except:
        name = f"ID {target_id}"
        username_tag = name
    await update.message.reply_text(
        f"✅ Рекст выдан:\n👤 {name}\n📆 До {end_date}\n📝 Причина: {reason}"
    )
    try:
        await context.bot.send_message(
            chat_id=target_id,
            text=(
                f"🕗 {username_tag}, вам выдан рекст до {end_date}.\n"
                f"Причина: {reason}\n\n"
                "Приятного отдыха! 🌴"
            )
        )
    except:
        pass

async def rest_list_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    user = update.effective_user
    if chat.type == 'private' or not has_permission(user.id, 'co_owner'):
        await update.message.reply_text("🔒 Только владелец и совладелец могут просматривать список.")
        return
    active_rests = get_active_rests()
    if not active_rests:
        await update.message.reply_text("🕗 Никто не находится в рексте.")
        return
    lines = []
    for user_id, start, end, reason in active_rests:
        try:
            member = await context.bot.get_chat_member(chat.id, user_id)
            name = member.user.full_name or f"ID {user_id}"
        except:
            name = f"ID {user_id}"
        lines.append(f"• {name} — с {start} по {end} ({reason})")
    await update.message.reply_text("🕗 **Участники в рексте:**\n\n" + "\n".join(lines))

async def lock_chat(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Запретить всем писать (только владелец и совладелец могут управлять)"""
    chat = update.effective_chat
    user = update.effective_user

    if chat.type == 'private':
        await update.message.reply_text("Команда работает только в группе.")
        return

    # Проверка: только владелец и совладелец
    if not has_permission(user.id, 'co_owner'):
        await update.message.reply_text("🔒 Только владелец и совладелец могут блокировать чат.")
        return

    try:
        # Запрещаем всем отправлять сообщения
        await context.bot.set_chat_permissions(
            chat_id=chat.id,
            permissions={
                "can_send_messages": False,
                "can_send_media_messages": False,
                "can_send_other_messages": False,
                "can_add_web_page_previews": False,
                "can_send_polls": False,
                "can_change_info": False,
                "can_invite_users": False,
                "can_pin_messages": False,
            }
        )
        await update.message.reply_text("🔒 Чат закрыт на запись. Только владелец и совладелец могут управлять.")
    except Exception as e:
        logging.error(f"Ошибка блокировки чата: {e}")
        await update.message.reply_text("❌ Не удалось закрыть чат. Убедитесь, что бот — админ с правами управления.")

async def unlock_chat(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Разрешить всем писать"""
    chat = update.effective_chat
    user = update.effective_user

    if chat.type == 'private':
        await update.message.reply_text("Команда работает только в группе.")
        return

    # Проверка: только владелец и совладелец
    if not has_permission(user.id, 'co_owner'):
        await update.message.reply_text("🔓 Только владелец и совладелец могут открывать чат.")
        return

    try:
        # Разрешаем всем отправлять сообщения
        await context.bot.set_chat_permissions(
            chat_id=chat.id,
            permissions={
                "can_send_messages": True,
                "can_send_media_messages": True,
                "can_send_other_messages": True,
                "can_add_web_page_previews": True,
                "can_send_polls": True,
                "can_change_info": False,      # Эти права остаются у админов
                "can_invite_users": False,
                "can_pin_messages": False,
            }
        )
        await update.message.reply_text("🔓 Чат открыт для всех участников!")
    except Exception as e:
        logging.error(f"Ошибка открытия чата: {e}")
        await update.message.reply_text("❌ Не удалось открыть чат. Убедитесь, что бот — админ с правами управления.")

async def test_members(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.type == 'private':
        return
    try:
        members = await context.bot.get_chat_members(update.effective_chat.id)
        await update.message.reply_text(f"✅ Бот видит {len(members)} участников.")
    except Exception as e:
        await update.message.reply_text(f"❌ Ошибка: {e}")

# === ЗАПУСК ===
def main() -> None:
    logging.basicConfig(level=logging.INFO)
    init_db()

    app = Application.builder().token(BOT_TOKEN).build()

    # Анти-спам и модерация
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, auto_mute_for_spam), group=1)
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, check_message), group=2)
    app.add_handler(CommandHandler("unmute", unmute_user))
    app.add_handler(CommandHandler("lockchat", lock_chat))
    app.add_handler(CommandHandler("unlockchat", unlock_chat))# В main() добавьте ДВА обработчика:
    app.add_handler(CommandHandler("apply_admin", apply_admin))
    app.add_handler(CommandHandler("test_members", test_members))

    # События
    app.add_handler(ChatMemberHandler(track_chat_member, ChatMemberHandler.MY_CHAT_MEMBER))
    app.add_handler(MessageHandler(filters.StatusUpdate.NEW_CHAT_MEMBERS, greet_new_member))

    # Команды
    app.add_handler(CommandHandler("status", bot_status))
    app.add_handler(CommandHandler("stats", show_stats))
    app.add_handler(CommandHandler("ping", ping_admins))
    app.add_handler(CommandHandler("call_all", call_all))
    app.add_handler(CommandHandler("pin", pin_message))
    app.add_handler(CommandHandler("ban", manual_ban))
    app.add_handler(CommandHandler("unban", manual_unban))
    app.add_handler(CommandHandler("promote", promote_user))
    app.add_handler(CommandHandler("demote", demote_user))
    app.add_handler(CommandHandler("rest", rest_command))
    app.add_handler(CommandHandler("grant_rest", grant_rest_command))
    app.add_handler(CommandHandler("rest_list", rest_list_command))
    app.add_handler(CommandHandler("unmute", unmute_user)) 

    # ЛС
    app.add_handler(CommandHandler("start", start_private))
    app.add_handler(CommandHandler("apply_join", apply_join))
    app.add_handler(CommandHandler("apply_admin", apply_admin))
    app.add_handler(CommandHandler("request_rest", request_rest_form))

    # RP-команды
    rp_commands = [
        ("hug", rp_hug),
        ("kick", rp_kick),
        ("pat", rp_pat),
        ("feed", rp_feed),
        ("tea", rp_tea),
        ("bite", rp_bite),
    ]
    for cmd, func in rp_commands:
        app.add_handler(CommandHandler(cmd, func))

    # Обработка ответов в ЛС (должен быть последним!)
    app.add_handler(MessageHandler(filters.TEXT & filters.ChatType.PRIVATE, handle_application_response))

    # Еженедельный отчёт
    app.job_queue.run_repeating(weekly_activity_report, interval=7 * 24 * 3600, first=10)

    app.run_polling()

if __name__ == '__main__':
    main()