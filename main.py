import asyncio
import logging
import os
import random
import secrets
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import Message, CallbackQuery
from aiogram.utils.keyboard import InlineKeyboardBuilder

# Virtual-coin entertainment bot. No deposits, withdrawals or real-money wagering.
TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_IDS = {int(x) for x in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",") if x.isdigit()}
DB_PATH = os.getenv("DB_PATH", "casino.sqlite3")
START_BALANCE = int(os.getenv("START_BALANCE", "1000"))
DAILY_REWARD = int(os.getenv("DAILY_REWARD", "250"))
MIN_BET, MAX_BET = 1, 100000

logging.basicConfig(level=logging.INFO)
dp = Dispatcher()

@contextmanager
def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def init_db():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS users(
          user_id INTEGER PRIMARY KEY, username TEXT, first_name TEXT,
          balance INTEGER NOT NULL DEFAULT 1000, total_bets INTEGER NOT NULL DEFAULT 0,
          total_won INTEGER NOT NULL DEFAULT 0, wins INTEGER NOT NULL DEFAULT 0,
          losses INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL,
          last_daily INTEGER NOT NULL DEFAULT 0, title TEXT NOT NULL DEFAULT 'Новичок'
        );
        CREATE TABLE IF NOT EXISTS promo(
          code TEXT PRIMARY KEY, reward INTEGER NOT NULL, uses_left INTEGER NOT NULL,
          expires_at INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS promo_used(
          user_id INTEGER NOT NULL, code TEXT NOT NULL, PRIMARY KEY(user_id, code)
        );
        CREATE TABLE IF NOT EXISTS history(
          id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
          game TEXT NOT NULL, bet INTEGER NOT NULL, delta INTEGER NOT NULL,
          created_at INTEGER NOT NULL
        );
        """)
        c.execute("INSERT OR IGNORE INTO promo(code,reward,uses_left) VALUES('WELCOME',300,999999)")

def ensure_user(user):
    with db() as c:
        c.execute("""INSERT OR IGNORE INTO users(user_id,username,first_name,balance,created_at)
                      VALUES(?,?,?,?,?)""",
                  (user.id, user.username or "", user.first_name or "", START_BALANCE, int(time.time())))
        c.execute("UPDATE users SET username=?, first_name=? WHERE user_id=?",
                  (user.username or "", user.first_name or "", user.id))

def get_user(uid):
    with db() as c:
        return c.execute("SELECT * FROM users WHERE user_id=?", (uid,)).fetchone()

def change_balance(uid, amount, game=None, bet=0, win=False):
    with db() as c:
        row = c.execute("SELECT balance FROM users WHERE user_id=?", (uid,)).fetchone()
        if not row:
            return False
        if row["balance"] + amount < 0:
            return False
        c.execute("UPDATE users SET balance=balance+? WHERE user_id=?", (amount, uid))
        if game:
            c.execute("""UPDATE users SET total_bets=total_bets+?,
                         total_won=total_won+?, wins=wins+?, losses=losses+? WHERE user_id=?""",
                      (bet, max(0, amount), 1 if win else 0, 0 if win else 1, uid))
            c.execute("INSERT INTO history(user_id,game,bet,delta,created_at) VALUES(?,?,?,?,?)",
                      (uid, game, bet, amount, int(time.time())))
        bal = c.execute("SELECT balance,total_bets FROM users WHERE user_id=?", (uid,)).fetchone()
        title = rank_for(bal["total_bets"])
        c.execute("UPDATE users SET title=? WHERE user_id=?", (title, uid))
    return True

def rank_for(total):
    if total >= 1000000: return "👑 Легенда"
    if total >= 250000: return "💎 Алмазный"
    if total >= 50000: return "🥇 Золотой"
    if total >= 10000: return "🥈 Серебряный"
    if total >= 1000: return "🥉 Бронзовый"
    return "🌱 Новичок"

def money(n):
    return f"{n:,}".replace(",", " ")

def main_kb():
    b = InlineKeyboardBuilder()
    for label, data in [
        ("🎮 Игры", "games"), ("👤 Профиль", "profile"),
        ("🏆 Топ игроков", "top"), ("🎡 Колесо дня", "wheel"),
        ("🎟 Промокод", "promo"), ("ℹ️ Помощь", "help")
    ]:
        b.button(text=label, callback_data=data)
    b.adjust(2, 2, 2)
    return b.as_markup()

def games_kb():
    b = InlineKeyboardBuilder()
    games = [
        ("🎰 Слоты", "g:slots"), ("🎲 Кости", "g:dice"),
        ("🎯 Дартс", "g:darts"), ("🎳 Боулинг", "g:bowling"),
        ("🏀 Баскетбол", "g:basket"), ("⚽ Футбол", "g:football"),
        ("🪙 Монетка", "g:coin"), ("🎡 Рулетка", "g:roulette"),
        ("📈 Краш", "g:crash"), ("🃏 Блэкджек", "g:blackjack"),
    ]
    for label, data in games: b.button(text=label, callback_data=data)
    b.button(text="⬅️ Меню", callback_data="menu")
    b.adjust(2, 2, 2, 2, 2, 1)
    return b.as_markup()

def bet_kb(game):
    b = InlineKeyboardBuilder()
    for n in (10, 50, 100, 250, 500):
        b.button(text=f"{n} 🪙", callback_data=f"play:{game}:{n}")
    b.button(text="⬅️ Игры", callback_data="games")
    b.adjust(3, 2, 1)
    return b.as_markup()

def safe_name(row):
    return ("@" + row["username"]) if row["username"] else (row["first_name"] or f"Игрок {row['user_id']}")

def game_result(game, bet):
    # Return (display text, net delta, is_win). The bet is charged separately by net delta.
    if game == "slots":
        icons = ["🍒", "🍋", "🍇", "🔔", "💎", "7️⃣"]
        reels = [random.choice(icons) for _ in range(3)]
        if len(set(reels)) == 1: mult = 8 if reels[0] == "7️⃣" else 5
        elif len(set(reels)) == 2: mult = 2
        else: mult = 0
        return f"🎰 {' | '.join(reels)}", bet * mult - bet, mult > 0
    if game in ("dice", "darts", "bowling", "basket", "football"):
        emoji = {"dice":"🎲","darts":"🎯","bowling":"🎳","basket":"🏀","football":"⚽"}[game]
        value = random.randint(1, 6)
        win = value >= 5
        return f"{emoji} Результат броска: **{value}/6**", (bet if win else -bet), win
    if game == "coin":
        side = random.choice(["Орёл 🦅", "Решка 🪙"])
        win = side.startswith("Орёл")
        return f"🪙 Выпало: **{side}**", (bet if win else -bet), win
    if game == "roulette":
        n = random.randint(0, 36)
        color = "🟢" if n == 0 else ("🔴" if n in {1,3,5,7,9,12,14,16,18,19,21,23,25,27,30,32,34,36} else "⚫")
        win = n in (0, 7, 17, 27)
        return f"🎡 Шарик остановился на **{color} {n}**", (bet * 5 if win else -bet), win
    if game == "crash":
        mult = round(random.uniform(1.0, 4.0), 2)
        win = mult >= 1.8
        return f"📈 Множитель остановился на **x{mult}**", (bet if win else -bet), win
    if game == "blackjack":
        player = random.randint(15, 23)
        dealer = random.randint(16, 23)
        win = player > dealer or dealer > 21
        tie = player == dealer
        delta = 0 if tie else (bet if win else -bet)
        return f"🃏 Ты: **{player}** · Дилер: **{dealer}**", delta, win or tie
    return "Неизвестная игра", -bet, False

GAME_NAMES = {
    "slots":"Слоты", "dice":"Кости", "darts":"Дартс", "bowling":"Боулинг",
    "basket":"Баскетбол", "football":"Футбол", "coin":"Монетка",
    "roulette":"Рулетка", "crash":"Краш", "blackjack":"Блэкджек"
}

@dp.message(CommandStart())
async def start(message: Message):
    ensure_user(message.from_user)
    await message.answer(
        "🎰 <b>VIRTUAL CASINO</b>\n\nДобро пожаловать! Играй в мини-игры за виртуальные монеты, прокачивай звание и попадай в топ.\n\n"
        "⚠️ Только развлекательные виртуальные монеты. Покупки, денежные ставки и вывод средств отсутствуют.",
        reply_markup=main_kb()
    )

@dp.message(Command("help"))
async def help_cmd(message: Message):
    await message.answer("Команды: /start — меню, /profile — профиль, /top — рейтинг, /daily — ежедневная награда, /promo КОД — промокод.")

@dp.message(Command("profile"))
async def profile_cmd(message: Message):
    ensure_user(message.from_user)
    await show_profile(message, message.from_user.id)

async def show_profile(target, uid):
    u = get_user(uid)
    text = (f"👤 <b>Профиль {safe_name(u)}</b>\n\n"
            f"🏷 Звание: {u['title']}\n🪙 Баланс: <b>{money(u['balance'])}</b>\n"
            f"🎲 Всего поставлено виртуальных монет: {money(u['total_bets'])}\n"
            f"✅ Побед: {u['wins']} · ❌ Поражений: {u['losses']}\n"
            f"💰 Чистая статистика выигрышей: {money(u['total_won'])}")
    if isinstance(target, Message): await target.answer(text, reply_markup=main_kb())
    else: await target.message.edit_text(text, reply_markup=main_kb())

@dp.message(Command("top"))
async def top_cmd(message: Message):
    ensure_user(message.from_user)
    await show_top(message)

async def show_top(target):
    with db() as c:
        rows = c.execute("SELECT * FROM users ORDER BY total_bets DESC, balance DESC LIMIT 10").fetchall()
    lines = ["🏆 <b>ТОП-10 ИГРОКОВ ПО ОБЪЁМУ СТАВОК</b>\n"]
    for i, u in enumerate(rows, 1):
        lines.append(f"{i}. {safe_name(u)} — {money(u['total_bets'])} 🪙 · {u['title']}")
    text = "\n".join(lines)
    if isinstance(target, Message): await target.answer(text, reply_markup=main_kb())
    else: await target.message.edit_text(text, reply_markup=main_kb())

@dp.message(Command("daily"))
async def daily_cmd(message: Message):
    ensure_user(message.from_user)
    await claim_daily(message)

async def claim_daily(target):
    uid = target.from_user.id
    now = int(time.time())
    with db() as c:
        u = c.execute("SELECT last_daily FROM users WHERE user_id=?", (uid,)).fetchone()
        if now - u["last_daily"] < 86400:
            left = 86400 - (now - u["last_daily"])
            msg = f"⏳ Колесо уже использовано. Попробуй через {left//3600} ч. {(left%3600)//60} мин."
        else:
            reward = random.choice([100, 150, 200, 250, 300, 500, 750])
            c.execute("UPDATE users SET balance=balance+?, last_daily=? WHERE user_id=?", (reward, now, uid))
            msg = f"🎡 Колесо фортуны остановилось!\n\n✨ Твоя награда: <b>+{money(reward)} 🪙</b>"
    if isinstance(target, Message): await target.answer(msg, reply_markup=main_kb())
    else: await target.message.edit_text(msg, reply_markup=main_kb())

@dp.message(Command("promo"))
async def promo_cmd(message: Message):
    ensure_user(message.from_user)
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2:
        await message.answer("Использование: <code>/promo КОД</code>")
    else:
        await redeem_promo(message, parts[1].strip().upper())

async def redeem_promo(target, code):
    uid = target.from_user.id
    now = int(time.time())
    with db() as c:
        p = c.execute("SELECT * FROM promo WHERE code=?", (code,)).fetchone()
        used = c.execute("SELECT 1 FROM promo_used WHERE user_id=? AND code=?", (uid, code)).fetchone()
        if not p: msg = "❌ Такого промокода нет."
        elif used: msg = "⚠️ Ты уже активировал этот промокод."
        elif p["uses_left"] <= 0: msg = "Промокод закончился."
        elif p["expires_at"] and p["expires_at"] < now: msg = "Срок действия промокода истёк."
        else:
            c.execute("INSERT INTO promo_used(user_id,code) VALUES(?,?)", (uid, code))
            c.execute("UPDATE promo SET uses_left=uses_left-1 WHERE code=?", (code,))
            c.execute("UPDATE users SET balance=balance+? WHERE user_id=?", (p["reward"], uid))
            msg = f"🎉 Промокод активирован! Начислено <b>+{money(p['reward'])} 🪙</b>"
    if isinstance(target, Message): await target.answer(msg, reply_markup=main_kb())
    else: await target.message.edit_text(msg, reply_markup=main_kb())

@dp.message(Command("makepromo"))
async def makepromo(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        return await message.answer("⛔ Команда доступна только администратору.")
    # /makepromo CODE REWARD USES [HOURS]
    p = (message.text or "").split()
    if len(p) not in (4,5):
        return await message.answer("Формат: /makepromo CODE НАГРАДА КОЛИЧЕСТВО [ЧАСОВ]")
    try:
        code, reward, uses = p[1].upper(), int(p[2]), int(p[3])
        expiry = int(time.time()) + int(p[4])*3600 if len(p)==5 else 0
        if reward <= 0 or uses <= 0: raise ValueError()
        with db() as c:
            c.execute("INSERT INTO promo(code,reward,uses_left,expires_at) VALUES(?,?,?,?)",
                      (code, reward, uses, expiry))
        await message.answer(f"✅ Создан промокод <code>{code}</code>: {reward} монет, активаций: {uses}.")
    except sqlite3.IntegrityError:
        await message.answer("Такой промокод уже существует.")
    except ValueError:
        await message.answer("Нужны положительные целые числа.")

@dp.callback_query(F.data == "menu")
async def menu_cb(call: CallbackQuery):
    await call.message.edit_text("🎰 <b>Главное меню</b>", reply_markup=main_kb())
    await call.answer()

@dp.callback_query(F.data == "games")
async def games_cb(call: CallbackQuery):
    await call.message.edit_text("🎮 <b>Выбери игру</b>\n\nВыбери ставку в виртуальных монетах:", reply_markup=games_kb())
    await call.answer()

@dp.callback_query(F.data == "profile")
async def profile_cb(call: CallbackQuery):
    ensure_user(call.from_user)
    await show_profile(call, call.from_user.id)
    await call.answer()

@dp.callback_query(F.data == "top")
async def top_cb(call: CallbackQuery):
    await show_top(call)
    await call.answer()

@dp.callback_query(F.data == "wheel")
async def wheel_cb(call: CallbackQuery):
    await claim_daily(call)
    await call.answer()

@dp.callback_query(F.data == "promo")
async def promo_cb(call: CallbackQuery):
    await call.message.edit_text("🎟 Чтобы активировать промокод, отправь команду:\n<code>/promo КОД</code>", reply_markup=main_kb())
    await call.answer()

@dp.callback_query(F.data == "help")
async def help_cb(call: CallbackQuery):
    await call.message.edit_text(
        "ℹ️ <b>Правила</b>\n\n• Все монеты виртуальные и не имеют денежной стоимости.\n"
        "• Минимальная ставка — 1, максимальная — 100 000.\n"
        "• Звания зависят от суммарного объёма ставок.\n"
        "• Колесо доступно раз в 24 часа.\n"
        "• Для промокода используй /promo КОД.\n\n"
        "Игры случайны и предназначены только для развлечения.",
        reply_markup=main_kb())
    await call.answer()

@dp.callback_query(F.data.startswith("g:"))
async def choose_game(call: CallbackQuery):
    game = call.data.split(":",1)[1]
    await call.message.edit_text(f"{GAME_NAMES[game]} 🎮\nВыбери размер виртуальной ставки:", reply_markup=bet_kb(game))
    await call.answer()

@dp.callback_query(F.data.startswith("play:"))
async def play(call: CallbackQuery):
    ensure_user(call.from_user)
    _, game, bet_s = call.data.split(":")
    bet = int(bet_s)
    if bet < MIN_BET or bet > MAX_BET:
        return await call.answer("Недопустимая ставка.", show_alert=True)
    u = get_user(call.from_user.id)
    if u["balance"] < bet:
        return await call.answer("Недостаточно монет. Забери ежедневную награду 🎡", show_alert=True)
    # A net delta includes the returned stake on wins; charge exactly once.
    intro = await call.message.edit_text("🎲 Ставка принята...\n🔄 Крутим удачу.")
    await asyncio.sleep(0.7)
    result, delta, won = game_result(game, bet)
    if not change_balance(call.from_user.id, delta, GAME_NAMES[game], bet, won):
        return await call.answer("Не удалось обработать игру.", show_alert=True)
    u = get_user(call.from_user.id)
    outcome = "🎉 ПОБЕДА!" if delta > 0 else ("🤝 НИЧЬЯ!" if delta == 0 else "💔 НЕ ПОВЕЗЛО")
    await intro.edit_text(
        f"{result}\n\n{outcome}\n"
        f"{'📈' if delta > 0 else '📉'} Изменение баланса: <b>{delta:+,}</b> 🪙\n"
        f"💰 Баланс: <b>{money(u['balance'])}</b> 🪙\n"
        f"🏷 Звание: {u['title']}",
        reply_markup=games_kb())
    await call.answer()

@dp.message()
async def fallback(message: Message):
    if message.from_user:
        ensure_user(message.from_user)
    await message.answer("Нажми /start, чтобы открыть меню.", reply_markup=main_kb())

async def main():
    if not TOKEN:
        raise RuntimeError("Не задана переменная окружения BOT_TOKEN")
    init_db()
    bot = Bot(TOKEN)
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
