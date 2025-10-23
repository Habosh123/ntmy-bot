#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Nice to meet you — Telegram dating bot (ntmy)
Requirements:
    pip install aiogram==3.0.0b7     # или последняя стабильная 3.x
(если возникают версии — можно использовать aiogram 2.x, но код написан под 3.x API)

Запуск:
    export BOT_TOKEN="8239648755:AAH5Atfxs4MhsuUsgSMb1EeNIB6MzWhAH1o"
    python3 bot.py

SQLite файл: ntmy.db (будет создан рядом с ботом)
"""

import os
import sqlite3
import asyncio
from typing import Optional, Dict, Any, Tuple

from aiogram import Bot, Dispatcher
from aiogram.types import Message, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.filters import Command
from aiogram.utils.keyboard import InlineKeyboardBuilder

BOT_TOKEN = os.getenv("BOT_TOKEN")
if not BOT_TOKEN:
    raise RuntimeError("Please set BOT_TOKEN environment variable")

bot = Bot(BOT_TOKEN)
dp = Dispatcher()

DB_PATH = "ntmy.db"

# Временное состояние поиска/регистрации (простая state-machine)
# Для реального проекта замените на FSM storage
states: Dict[int, Dict[str, Any]] = {}  # states[user_id] = {"flow": "register"/"search"/..., "step": ..., "data": {...}}

# -------------------------
# DB helpers
# -------------------------
def init_db():
    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.cursor()
        cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            tg_id INTEGER PRIMARY KEY,
            name TEXT,
            age INTEGER,
            gender TEXT,
            city TEXT,
            intent TEXT,
            bio TEXT,
            photo_file_id TEXT
        )
        """)
        cur.execute("""
        CREATE TABLE IF NOT EXISTS likes (
            from_id INTEGER,
            to_id INTEGER,
            PRIMARY KEY (from_id, to_id)
        )
        """)
        conn.commit()

def save_user(user: dict):
    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO users (tg_id, name, age, gender, city, intent, bio, photo_file_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(tg_id) DO UPDATE SET
               name=excluded.name, age=excluded.age, gender=excluded.gender, city=excluded.city,
               intent=excluded.intent, bio=excluded.bio, photo_file_id=excluded.photo_file_id
        """, (user["tg_id"], user["name"], user["age"], user.get("gender"),
              user.get("city"), user.get("intent"), user.get("bio"), user.get("photo_file_id")))
        conn.commit()

def get_user(tg_id: int) -> Optional[dict]:
    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.cursor()
        cur.execute("SELECT tg_id,name,age,gender,city,intent,bio,photo_file_id FROM users WHERE tg_id=?", (tg_id,))
        row = cur.fetchone()
        if not row:
            return None
        keys = ["tg_id","name","age","gender","city","intent","bio","photo_file_id"]
        return dict(zip(keys, row))

def find_profiles(filters: dict, skip_ids: Tuple[int] = ()) -> list:
    """
    filters: {min_age, max_age, gender ('any'), intent ('any'), city (None or '' means any)}
    skip_ids: tuple of tg_ids to exclude (including searcher and already shown)
    """
    q = "SELECT tg_id,name,age,gender,city,intent,bio,photo_file_id FROM users WHERE age>=? AND age<=?"
    params = [filters["min_age"], filters["max_age"]]
    if filters.get("gender") and filters["gender"] != "any":
        q += " AND gender=?"
        params.append(filters["gender"])
    if filters.get("intent") and filters["intent"] != "any":
        q += " AND intent=?"
        params.append(filters["intent"])
    if filters.get("city") and filters["city"].strip():
        q += " AND lower(city)=?"
        params.append(filters["city"].strip().lower())
    if skip_ids:
        placeholders = ",".join(["?"] * len(skip_ids))
        q += f" AND tg_id NOT IN ({placeholders})"
        params.extend(list(skip_ids))
    q += " ORDER BY rowid DESC"  # newest first
    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.cursor()
        cur.execute(q, params)
        rows = cur.fetchall()
        keys = ["tg_id","name","age","gender","city","intent","bio","photo_file_id"]
        return [dict(zip(keys, r)) for r in rows]

def add_like(from_id: int, to_id: int):
    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.cursor()
        try:
            cur.execute("INSERT INTO likes (from_id,to_id) VALUES (?,?)", (from_id, to_id))
            conn.commit()
            return True
        except sqlite3.IntegrityError:
            return False  # already liked

def has_liked(from_id: int, to_id: int) -> bool:
    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.cursor()
        cur.execute("SELECT 1 FROM likes WHERE from_id=? AND to_id=?", (from_id, to_id))
        return cur.fetchone() is not None

def check_match(a: int, b: int) -> bool:
    # match if a liked b and b liked a
    return has_liked(a, b) and has_liked(b, a)

# -------------------------
# Keyboard builders
# -------------------------
def menu_kb():
    kb = InlineKeyboardBuilder()
    kb.button(text="📄 Моя анкета", callback_data="profile:view")
    kb.button(text="🔎 Поиск", callback_data="search:start")
    kb.button(text="✏️ Редактировать анкету", callback_data="profile:edit")
    kb.button(text="❌ Удалить анкету", callback_data="profile:delete")
    kb.button(text="ℹ️ Помощь", callback_data="help")
    kb.adjust(2)
    return kb.as_markup()

def profile_view_kb(user_tg_id: int):
    kb = InlineKeyboardBuilder()
    kb.button(text="Редактировать", callback_data="profile:edit")
    kb.button(text="Назад в меню", callback_data="menu")
    kb.adjust(2)
    return kb.as_markup()

def profile_action_kb(target_tg_id: int):
    kb = InlineKeyboardBuilder()
    kb.button(text="❤ Лайк", callback_data=f"action:like:{target_tg_id}")
    kb.button(text="⏭ Дальше", callback_data=f"action:next:{target_tg_id}")
    kb.adjust(2)
    return kb.as_markup()

# -------------------------
# Handlers
# -------------------------
@dp.message(Command(commands=["start"]))
async def cmd_start(message: Message):
    tg_id = message.from_user.id
    user = get_user(tg_id)
    text = "Привет! Это бот знакомств *Nice to meet you* (ntmy).\n\n"
    if user:
        text += f"Рад снова видеть тебя, *{user['name']}*! Выбери действие ниже."
    else:
        text += "Давай создадим твою анкету. Набор данных поможет другим тебя найти.\n\nНажми *Моя анкета* в меню или напиши /profile."
    await message.answer(text, reply_markup=menu_kb(), parse_mode="Markdown")

@dp.callback_query(lambda c: c.data == "menu")
async def cb_menu(query: CallbackQuery):
    await query.message.edit_text("Меню:", reply_markup=menu_kb())
    await query.answer()

@dp.callback_query(lambda c: c.data == "help")
async def cb_help(query: CallbackQuery):
    txt = ("*Инструкции*\n"
           "- /start — показать меню\n"
           "- /profile — посмотреть/создать/редактировать анкету\n"
           "- /search — начать поиск\n\n"
           "Правила: только 18+. Указывайте правдивую информацию. Бот демонстрационный — сообщения не пересылаются напрямую.")
    await query.message.edit_text(txt, parse_mode="Markdown", reply_markup=menu_kb())
    await query.answer()

# /profile text command
@dp.message(Command(commands=["profile"]))
async def cmd_profile(message: Message):
    tg_id = message.from_user.id
    user = get_user(tg_id)
    if not user:
        # start registration
        states[tg_id] = {"flow": "register", "step": "name", "data": {}}
        await message.answer("Давай создадим анкету.\nКак тебя зовут? (имя для профиля, 2–40 символов)")
        return
    # show profile
    text = f"*Твоя анкета*\n\n*{user['name']}*, {user['age']} • {user.get('city','—')} • {user.get('intent','—')}\n\n{user.get('bio','')}"
    if user.get("photo_file_id"):
        await message.answer_photo(user["photo_file_id"], caption=text, parse_mode="Markdown", reply_markup=profile_view_kb(tg_id))
    else:
        await message.answer(text, parse_mode="Markdown", reply_markup=profile_view_kb(tg_id))

@dp.callback_query(lambda c: c.data and c.data.startswith("profile:"))
async def cb_profile_actions(query: CallbackQuery):
    tg_id = query.from_user.id
    action = query.data.split(":", 1)[1]
    if action == "view":
        # same as /profile
        user = get_user(tg_id)
        if not user:
            await query.answer("Анкета не заполнена. Нажми /profile чтобы создать.", show_alert=True)
            return
        text = f"*Твоя анкета*\n\n*{user['name']}*, {user['age']} • {user.get('city','—')} • {user.get('intent','—')}\n\n{user.get('bio','')}"
        if user.get("photo_file_id"):
            await query.message.answer_photo(user["photo_file_id"], caption=text, parse_mode="Markdown", reply_markup=profile_view_kb(tg_id))
        else:
            await query.message.answer(text, parse_mode="Markdown", reply_markup=profile_view_kb(tg_id))
        await query.answer()
    elif action == "edit":
        states[tg_id] = {"flow": "register", "step": "name", "data": get_user(tg_id) or {}}
        await query.message.answer("Редактирование анкеты. Введи имя:")
        await query.answer()
    elif action == "delete":
        # delete user
        with sqlite3.connect(DB_PATH) as conn:
            cur = conn.cursor()
            cur.execute("DELETE FROM users WHERE tg_id=?", (tg_id,))
            cur.execute("DELETE FROM likes WHERE from_id=? OR to_id=?", (tg_id, tg_id))
            conn.commit()
        await query.message.answer("Твоя анкета удалена.")
        await query.message.edit_text("Меню:", reply_markup=menu_kb())
        await query.answer()

# Registration message flow
@dp.message()
async def generic_message_handler(message: Message):
    tg_id = message.from_user.id
    state = states.get(tg_id)
    text = message.text.strip() if message.text else None

    # If we are in registration flow:
    if state and state.get("flow") == "register":
        step = state.get("step")
        data = state.setdefault("data", {})
        if step == "name":
            if not text or not (2 <= len(text) <= 40):
                await message.reply("Имя должно быть от 2 до 40 символов. Введи ещё раз:")
                return
            data["name"] = text
            state["step"] = "age"
            await message.reply("Сколько тебе лет? (число, минимум 18)")
            return
        if step == "age":
            # allow numeric only
            try:
                age = int(text)
            except:
                await message.reply("Пожалуйста, введи возраст числом (например, 25).")
                return
            if age < 18:
                await message.reply("Минимальный возраст — 18. Если тебе меньше 18, бот недоступен.")
                del states[tg_id]
                return
            data["age"] = age
            state["step"] = "gender"
            kb = InlineKeyboardBuilder()
            kb.button(text="Женщина", callback_data="reg_gender:female")
            kb.button(text="Мужчина", callback_data="reg_gender:male")
            kb.button(text="Небинарный", callback_data="reg_gender:nonbinary")
            kb.adjust(2)
            await message.reply("Выбери пол:", reply_markup=kb.as_markup())
            return
        if step == "city":
            data["city"] = text or ""
            state["step"] = "intent"
            kb = InlineKeyboardBuilder()
            kb.button(text="Серьёзно", callback_data="reg_intent:serious")
            kb.button(text="Неформально / Знакомства", callback_data="reg_intent:casual")
            kb.adjust(2)
            await message.reply("Какова цель знакомства?", reply_markup=kb.as_markup())
            return
        if step == "bio":
            data["bio"] = text or ""
            state["step"] = "photo"
            await message.reply("Отлично. Теперь можешь отправить фото профиля (или напиши /skip, чтобы пропустить).")
            return
        # photo step handled by photo handler
        return

    # If we are in search flow steps
    if state and state.get("flow") == "search":
        step = state.get("step")
        data = state.setdefault("data", {})
        if step == "min_age":
            try:
                v = int(text)
            except:
                await message.reply("Введи число (минимальный возраст).")
                return
            data["min_age"] = max(18, v)
            state["step"] = "max_age"
            await message.reply("Максимальный возраст?")
            return
        if step == "max_age":
            try:
                v = int(text)
            except:
                await message.reply("Введи число (максимальный возраст).")
                return
            data["max_age"] = max(data["min_age"], v)
            # ask gender
            kb = InlineKeyboardBuilder()
            kb.button(text="Любой", callback_data="search_gender:any")
            kb.button(text="Женщины", callback_data="search_gender:female")
            kb.button(text="Мужчины", callback_data="search_gender:male")
            kb.button(text="Небинарные", callback_data="search_gender:nonbinary")
            kb.adjust(2)
            state["step"] = "gender"
            await message.reply("Кого ищешь (пол)?", reply_markup=kb.as_markup())
            return
        if step == "city":
            # city optional, empty = any
            data["city"] = text or ""
            # finalize search
            state["step"] = "done"
            await start_search_for_user(message.from_user.id, message)
            return

    # default fallback
    # do nothing / ignore or show menu
    # let simple text commands be processed earlier
    return

# photo handler during registration
@dp.message(lambda m: m.photo)
async def handle_photo(message: Message):
    tg_id = message.from_user.id
    state = states.get(tg_id)
    if state and state.get("flow") == "register" and state.get("step") == "photo":
        # take largest size
        file_id = message.photo[-1].file_id
        state["data"]["photo_file_id"] = file_id
        # finalize registration
        user_data = state["data"]
        user = {
            "tg_id": tg_id,
            "name": user_data.get("name"),
            "age": user_data.get("age"),
            "gender": user_data.get("gender"),
            "city": user_data.get("city"),
            "intent": user_data.get("intent"),
            "bio": user_data.get("bio"),
            "photo_file_id": user_data.get("photo_file_id")
        }
        save_user(user)
        del states[tg_id]
        await message.reply("Анкета сохранена! Можешь открыть меню /start или нажать «Поиск».")
        return
    # else ignore or process as normal message

@dp.message(Command(commands=["skip"]))
async def cmd_skip_photo(message: Message):
    tg_id = message.from_user.id
    state = states.get(tg_id)
    if state and state.get("flow") == "register" and state.get("step") == "photo":
        user_data = state["data"]
        user = {
            "tg_id": tg_id,
            "name": user_data.get("name"),
            "age": user_data.get("age"),
            "gender": user_data.get("gender"),
            "city": user_data.get("city"),
            "intent": user_data.get("intent"),
            "bio": user_data.get("bio"),
            "photo_file_id": None
        }
        save_user(user)
        del states[tg_id]
        await message.reply("Анкета сохранена без фото. Можешь заполнить фото позже через /profile.")
    else:
        await message.reply("Нет шага регистрации, где можно пропустить фото.")

# registration inline callbacks (gender/intent)
@dp.callback_query(lambda c: c.data and c.data.startswith("reg_gender:"))
async def cb_reg_gender(query: CallbackQuery):
    tg_id = query.from_user.id
    val = query.data.split(":", 1)[1]
    st = states.get(tg_id)
    if not st or st.get("flow") != "register":
        await query.answer("Нет активной регистрации.", show_alert=True)
        return
    st["data"]["gender"] = val
    st["step"] = "city"
    await query.message.answer("Напиши город (можно оставить пустым):")
    await query.answer()

@dp.callback_query(lambda c: c.data and c.data.startswith("reg_intent:"))
async def cb_reg_intent(query: CallbackQuery):
    tg_id = query.from_user.id
    val = query.data.split(":", 1)[1]
    st = states.get(tg_id)
    if not st or st.get("flow") != "register":
        await query.answer("Нет активной регистрации.", show_alert=True)
        return
    st["data"]["intent"] = "Серьёзно" if val == "serious" else "Неформально"
    st["step"] = "bio"
    await query.message.answer("Коротко о себе (1–200 символов):")
    await query.answer()

# Start search sequence
@dp.callback_query(lambda c: c.data == "search:start")
async def cb_search_start(query: CallbackQuery):
    tg_id = query.from_user.id
    states[tg_id] = {"flow": "search", "step": "min_age", "data": {}}
    await query.message.answer("Поиск — введите минимальный возраст (>=18):")
    await query.answer()

@dp.callback_query(lambda c: c.data and c.data.startswith("search_gender:"))
async def cb_search_gender(query: CallbackQuery):
    tg_id = query.from_user.id
    val = query.data.split(":", 1)[1]
    st = states.get(tg_id)
    if not st or st.get("flow") != "search" or st.get("step") != "gender":
        await query.answer()
        return
    st["data"]["gender"] = val
    st["step"] = "intent"
    kb = InlineKeyboardBuilder()
    kb.button(text="Любой", callback_data="search_intent:any")
    kb.button(text="Серьёзно", callback_data="search_intent:Серьёзно")
    kb.button(text="Неформально", callback_data="search_intent:Неформально")
    kb.adjust(2)
    await query.message.answer("Цель (intent):", reply_markup=kb.as_markup())
    await query.answer()

@dp.callback_query(lambda c: c.data and c.data.startswith("search_intent:"))
async def cb_search_intent(query: CallbackQuery):
    tg_id = query.from_user.id
    val = query.data.split(":", 1)[1]
    st = states.get(tg_id)
    if not st or st.get("flow") != "search":
        await query.answer()
        return
    st["data"]["intent"] = val if val != "any" else "any"
    st["step"] = "city"
    await query.message.answer("Город (оставь пустым, чтобы любой):")
    await query.answer()

# After collecting search filters, run search
async def start_search_for_user(tg_id: int, message_or_obj):
    st = states.get(tg_id)
    if not st:
        return
    filters = st["data"]
    # ensure defaults
    filters.setdefault("min_age", 18)
    filters.setdefault("max_age", 60)
    filters.setdefault("gender", "any")
    filters.setdefault("intent", "any")
    filters.setdefault("city", "")
    # start results list - store into state
    profiles = find_profiles(filters, skip_ids=(tg_id,))
    st["found"] = profiles
    st["index"] = 0
    st["shown_ids"] = set()
    # show first
    if not profiles:
        await message_or_obj.answer("Ничего не найдено по заданным критериям.")
        del states[tg_id]
        return
    await show_profile_to_searcher(tg_id, message_or_obj)

async def show_profile_to_searcher(tg_id: int, message_or_obj):
    st = states.get(tg_id)
    if not st:
        return
    idx = st.get("index", 0)
    found = st.get("found", [])
    # skip until find a not-shown profile
    while idx < len(found) and found[idx]["tg_id"] in st.get("shown_ids", set()):
        idx += 1
    if idx >= len(found):
        await message_or_obj.answer("Больше профилей нет. Попробуй изменить фильтры.")
        del states[tg_id]
        return
    p = found[idx]
    st["index"] = idx
    st.setdefault("shown_ids", set()).add(p["tg_id"])
    caption = f"*{p['name']}*, {p['age']} • {p.get('city','—')} • {p.get('intent','—')}\n\n{p.get('bio','')}"
    kb = profile_action_kb(p["tg_id"])
    if p.get("photo_file_id"):
        # photo can be file_id or data URL — if data URL, we must send as photo by URL which browsers may not allow.
        # We assume internal file_id or external URL. If data URL, Telegram accepts it only if URL accessible; but for this bot, typical is file_id.
        try:
            await message_or_obj.answer_photo(p["photo_file_id"], caption=caption, parse_mode="Markdown", reply_markup=kb)
        except Exception:
            # fallback: send text and attempt to show URL if present
            await message_or_obj.answer(caption, parse_mode="Markdown", reply_markup=kb)
    else:
        await message_or_obj.answer(caption, parse_mode="Markdown", reply_markup=kb)
    # keep state until user presses like/next

@dp.callback_query(lambda c: c.data and c.data.startswith("action:"))
async def cb_action_buttons(query: CallbackQuery):
    tg_id = query.from_user.id
    parts = query.data.split(":")
    act = parts[1]
    target = int(parts[2])
    st = states.get(tg_id)
    if act == "like":
        # record like
        add_like(tg_id, target)
        # check match
        if check_match(tg_id, target):
            # notify both
            target_user = get_user(target)
            me = get_user(tg_id)
            if target_user:
                try:
                    await bot.send_message(target, f"✨ У вас совпадение с *{me['name']}*! Напиши им в Telegram.", parse_mode="Markdown")
                except:
                    pass
            try:
                await query.message.answer("Это взаимный лайк! У вас совпадение ✨")
            except:
                pass
        else:
            await query.message.answer("Лайк сохранён.")
        # show next profile
        if st:
            st["index"] = st.get("index", 0) + 1
            await show_profile_to_searcher(tg_id, query.message)
        await query.answer()
    elif act == "next":
        if st:
            st["index"] = st.get("index", 0) + 1
            await show_profile_to_searcher(tg_id, query.message)
        await query.answer()

# Startup
async def on_startup():
    init_db()
    print("DB initialized.")

if __name__ == "__main__":
    try:
        asyncio.run(on_startup())
        dp.run_polling(bot)
    finally:
        pass
