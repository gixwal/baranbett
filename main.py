import asyncio
import random
import time
import os
import aiosqlite
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage

# Укажите токен через переменную окружения BOT_TOKEN.
# Например: BOT_TOKEN="ваш_новый_токен" python main.py
BOT_TOKEN = os.getenv("BOT_TOKEN")
if not BOT_TOKEN:
    raise RuntimeError("Не задан BOT_TOKEN. Установите переменную окружения BOT_TOKEN.")

DB_PATH = "casino.db"
START_BALANCE = 1000
WHEEL_COOLDOWN = 86400
BET_AMOUNTS = [50, 100, 500, 1000, 5000]
MAX_DEPOSIT = 1_000_000
MAX_WHEEL_SPINS = 10
FREE_SPIN_BET = 100
RED_NUMBERS = {1,3,5,7,9,12,14,16,18,19,21,23,25,27,30,32,34,36}
CARD_NAMES = {11: "В", 12: "Д", 13: "К", 14: "А"}
SUITS = ["♠️", "♥️", "♦️", "♣️"]
CARD_VALUES = list(range(2, 15))
WHEEL_PRIZES = [(100, 30), (200, 25), (300, 15), (500, 15),
                (1000, 8), (2000, 5), (5000, 2)]
WHEEL_SEGMENTS = ["🎁", "💰", "💎", "🎰", "⭐", "🍀", "🎲", "💵"]
FOOTBALL_ZONES = ["↖️ Левый верх", "⬆️ Центр верх", "↗️ Правый верх",
                  "↙️ Левый низ", "⬇️ Центр низ", "↘️ Правый низ"]
PROMOCODES = {"bonus": {"coins": 1000, "free_spins": 10}}

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())


class BetInput(StatesGroup):
    waiting = State()


class BlackjackGame(StatesGroup):
    playing = State()


class FootballGame(StatesGroup):
    choosing = State()


class PromoInput(StatesGroup):
    waiting = State()


game_msgs = {}
jet_games = {}


def track_game_msg(uid, chat_id, msg_id):
    game_msgs.setdefault(uid, []).append((chat_id, msg_id))


def cancel_jet(uid):
    old = jet_games.get(uid)
    if old and old.get("active") and old.get("cashed_at") is None and old.get("crashed_at") is None:
        old["cancelled"] = True
        old["active"] = False


async def delete_game_msgs(uid):
    cancel_jet(uid)
    msgs = game_msgs.pop(uid, [])
    for chat_id, mid in msgs:
        try:
            await bot.delete_message(chat_id, mid)
        except Exception:
            pass


async def start_game_transition(callback):
    uid = callback.from_user.id
    await delete_game_msgs(uid)
    try:
        await callback.message.delete()
    except Exception:
        pass


async def navigate(callback, text, keyboard):
    uid = callback.from_user.id
    await delete_game_msgs(uid)
    try:
        await callback.message.edit_text(text, reply_markup=keyboard, parse_mode="HTML")
    except Exception:
        await bot.send_message(uid, text, reply_markup=keyboard, parse_mode="HTML")


# ==================== HELPERS ====================

def fmt(n):
    return f"{n:,}".replace(",", " ")


def xp_needed(level):
    return 50 * (level - 1) * level


def get_level(xp):
    level = 1
    while xp_needed(level + 1) <= xp and level < 1000:
        level += 1
    return level


def progress_bar(cur, total, length=12):
    if total <= 0:
        return "▰" * length
    filled = min(length, max(0, int(length * cur / total)))
    return "▰" * filled + "▱" * (length - filled)


def card_name(v):
    return CARD_NAMES.get(v, str(v))


def roulette_color(n):
    if n == 0:
        return "🟢"
    return "🔴" if n in RED_NUMBERS else "⚫"


def roulette_check(gt, n):
    if gt.startswith("num"):
        try:
            return int(gt[3:]) == n
        except ValueError:
            return False
    return {
        "red": n in RED_NUMBERS,
        "black": n != 0 and n not in RED_NUMBERS,
        "zero": n == 0,
        "even": n != 0 and n % 2 == 0,
        "odd": n % 2 == 1,
        "low": 1 <= n <= 18,
        "high": 19 <= n <= 36,
        "d1": 1 <= n <= 12,
        "d2": 13 <= n <= 24,
        "d3": 25 <= n <= 36,
    }.get(gt, False)


def roulette_mult(gt):
    if gt.startswith("num"): return 36
    if gt == "zero": return 14
    if gt in ("d1", "d2", "d3"): return 3
    return 2


def bj_card():
    return random.randint(2, 14)


def bj_value(cards):
    total, aces = 0, 0
    for c in cards:
        if c == 14:
            total += 11
            aces += 1
        elif c >= 11:
            total += 10
        else:
            total += c
    while total > 21 and aces > 0:
        total -= 10
        aces -= 1
    return total


def bj_str(cards):
    return " ".join(card_name(c) for c in cards)


def bj_table_text(player, dealer, hide_dealer=True, final=False):
    pv = bj_value(player)
    if hide_dealer:
        dealer_str = " ".join(card_name(c) for c in dealer[:-1]) + " ❓"
        dv = f"{bj_value(dealer[:-1])}+"
    else:
        dealer_str = " ".join(card_name(c) for c in dealer)
        dv = str(bj_value(dealer))
    text = (f"🃏 <b>Блэкджек</b>\n\n"
            f"👤 Твои: <b>{bj_str(player)}</b> = <b>{pv}</b>\n"
            f"🎩 Дилер: <b>{dealer_str}</b> = <b>{dv}</b>")
    if final:
        if pv > 21:
            text += "\n\n💥 <b>Перебор!</b> Проигрыш."
        elif bj_value(dealer) > 21:
            text += "\n\n🎉 <b>Дилер перебрал!</b> x2"
        elif pv > bj_value(dealer):
            text += "\n\n🎉 <b>Победа! x2</b>"
        elif pv < bj_value(dealer):
            text += "\n\n❌ <b>Проигрыш.</b>"
        else:
            text += "\n\n🤝 <b>Ничья — возврат.</b>"
    return text


def slot_result(value):
    r1 = (value - 1) // 16
    r2 = ((value - 1) // 4) % 4
    r3 = (value - 1) % 4
    sym = ["BAR", "🍇", "🍋", "7️⃣"]
    combo = f"{sym[r1]}  {sym[r2]}  {sym[r3]}"
    if r1 == r2 == r3:
        if r1 == 3: return combo, 15, "jackpot"
        if r1 == 0: return combo, 8, "mini_jackpot"
        return combo, 5, "win"
    if r1 == r2 or r2 == r3 or r1 == r3:
        return combo, 2, "small"
    return combo, 0, "lose"


def format_strip(strip):
    left = f"{roulette_color(strip[0])}{strip[0]} | {roulette_color(strip[1])}{strip[1]}"
    center = f"[ {roulette_color(strip[2])}{strip[2]} ]"
    right = f"{roulette_color(strip[3])}{strip[3]} | {roulette_color(strip[4])}{strip[4]}"
    return f"🎡 {left} | {center} | {right}"


def generate_crash():
    if random.random() < 0.05:
        return 1.0
    u = random.random()
    if u == 0:
        u = 0.0001
    return round(max(1.0, min(0.95 / u, 100.0)), 2)


def jet_display(mult, bet):
    return (f"🚀 <b>Lucky Jet</b>\n\n"
            f"📈 Множитель: <b>x{mult:.2f}</b>\n\n"
            f"💵 Ставка: <b>{fmt(bet)}</b>\n"
            f"💡 Нажми «Забрать», пока не поздно!")


def jet_kb(mult):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"💰 Забрать x{mult:.2f}",
                              callback_data="jet_cashout")]
    ])


# ==================== DATABASE ====================

async def db_init():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY, username TEXT,
                balance INTEGER DEFAULT 1000, max_balance INTEGER DEFAULT 1000,
                total_wagered INTEGER DEFAULT 0, max_win INTEGER DEFAULT 0,
                xp INTEGER DEFAULT 0, custom_bet INTEGER DEFAULT 0,
                last_daily INTEGER DEFAULT 0, wheel_spins INTEGER DEFAULT 0,
                free_spins INTEGER DEFAULT 0
            )""")
        await db.execute("""
            CREATE TABLE IF NOT EXISTS bet_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER,
                game TEXT, bet INTEGER, result INTEGER,
                balance_after INTEGER, created_at INTEGER
            )""")
        await db.execute("""
            CREATE TABLE IF NOT EXISTS used_promocodes (
                user_id INTEGER, code TEXT, used_at INTEGER,
                PRIMARY KEY (user_id, code)
            )""")
        await db.commit()


async def db_migrate():
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("PRAGMA table_info(users)") as cur:
            existing = {row[1] for row in await cur.fetchall()}
        new_cols = {
            "max_balance": "INTEGER DEFAULT 1000",
            "total_wagered": "INTEGER DEFAULT 0",
            "max_win": "INTEGER DEFAULT 0",
            "xp": "INTEGER DEFAULT 0",
            "custom_bet": "INTEGER DEFAULT 0",
            "wheel_spins": "INTEGER DEFAULT 0",
            "free_spins": "INTEGER DEFAULT 0",
        }
        for col, ddl in new_cols.items():
            if col not in existing:
                await db.execute(f"ALTER TABLE users ADD COLUMN {col} {ddl}")
        await db.execute("UPDATE users SET max_balance = balance "
                         "WHERE max_balance IS NULL OR max_balance < balance")
        await db.commit()


async def get_user(user_id, username=None):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT balance, max_balance, total_wagered, max_win, xp, custom_bet, "
            "last_daily, wheel_spins, free_spins FROM users WHERE user_id = ?",
            (user_id,)) as cur:
            row = await cur.fetchone()
        if row is None:
            await db.execute("INSERT INTO users (user_id, username, balance, max_balance) "
                             "VALUES (?, ?, ?, ?)",
                             (user_id, username, START_BALANCE, START_BALANCE))
            await db.commit()
            return {"balance": START_BALANCE, "max_balance": START_BALANCE,
                    "total_wagered": 0, "max_win": 0, "xp": 0,
                    "custom_bet": 0, "last_daily": 0,
                    "wheel_spins": 0, "free_spins": 0}
        return {"balance": row[0], "max_balance": row[1], "total_wagered": row[2],
                "max_win": row[3], "xp": row[4], "custom_bet": row[5],
                "last_daily": row[6], "wheel_spins": row[7], "free_spins": row[8]}


async def update_user(user_id, **kwargs):
    if not kwargs:
        return
    set_clause = ", ".join(f"{k} = ?" for k in kwargs)
    values = list(kwargs.values()) + [user_id]
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(f"UPDATE users SET {set_clause} WHERE user_id = ?", values)
        await db.commit()


async def add_bet_history(user_id, game, bet, result, balance_after):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO bet_history (user_id, game, bet, result, balance_after, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (user_id, game, bet, result, balance_after, int(time.time())))
        await db.execute(
            "DELETE FROM bet_history WHERE user_id = ? AND id NOT IN "
            "(SELECT id FROM bet_history WHERE user_id = ? ORDER BY id DESC LIMIT 50)",
            (user_id, user_id))
        await db.commit()


async def get_bet_history(user_id, limit=10):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT game, bet, result, balance_after, created_at FROM bet_history "
            "WHERE user_id = ? ORDER BY id DESC LIMIT ?", (user_id, limit)) as cur:
            return await cur.fetchall()


async def resolve_bet(user_id, bet, multiplier, game="unknown", free=False):
    user = await get_user(user_id)
    if not free and (bet > user['balance'] or bet <= 0):
        return None
    if multiplier > 0:
        profit = int(bet * (multiplier - 1))
    elif free:
        profit = 0
    else:
        profit = -bet
    nb = user['balance'] + profit
    old_lvl = get_level(user['xp'])
    new_xp = user['xp'] + bet
    new_lvl = get_level(new_xp)
    await update_user(user_id, balance=nb,
                      max_balance=max(user['max_balance'], nb),
                      total_wagered=user['total_wagered'] + bet,
                      max_win=max(user['max_win'], profit if profit > 0 else 0),
                      xp=new_xp)
    await add_bet_history(user_id, game, bet, profit, nb)
    return {"balance": nb, "profit": profit, "won": profit > 0,
            "leveled_up": new_lvl > old_lvl, "new_level": new_lvl}


def levelup_note(result):
    if result and result.get('leveled_up'):
        return f"\n\n🎉 <b>Новый уровень: {result['new_level']}!</b>"
    return ""


# ==================== KEYBOARDS ====================

def menu_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎮 Игры", callback_data="games")],
        [InlineKeyboardButton(text="👤 Профиль", callback_data="profile"),
         InlineKeyboardButton(text="🏆 Топ", callback_data="top")],
        [InlineKeyboardButton(text="🎡 Колесо фортуны", callback_data="wheel"),
         InlineKeyboardButton(text="🎁 Промокоды", callback_data="promocodes")],
        [InlineKeyboardButton(text="📋 Команды", callback_data="commands")],
    ])


def games_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎲 Кости", callback_data="game:dice"),
         InlineKeyboardButton(text="🎰 Слоты", callback_data="game:slots")],
        [InlineKeyboardButton(text="🪙 Монетка", callback_data="game:coin"),
         InlineKeyboardButton(text="🎡 Рулетка", callback_data="game:roulette")],
        [InlineKeyboardButton(text="🏀 Баскетбол", callback_data="game:basket"),
         InlineKeyboardButton(text="⚽ Футбол", callback_data="game:football")],
        [InlineKeyboardButton(text="🎳 Боулинг", callback_data="game:bowl"),
         InlineKeyboardButton(text="🎯 Дартс", callback_data="game:darts")],
        [InlineKeyboardButton(text="🃏 Карты", callback_data="game:card"),
         InlineKeyboardButton(text="♠️ Блэкджек", callback_data="game:blackjack")],
        [InlineKeyboardButton(text="🚀 Lucky Jet", callback_data="game:jet")],
        [InlineKeyboardButton(text="📊 История ставок", callback_data="history")],
        [InlineKeyboardButton(text="⬅️ В меню", callback_data="menu")],
    ])


def bet_keyboard(game, custom_bet=0, free_spins=0):
    rows, row = [], []
    for amt in BET_AMOUNTS:
        row.append(InlineKeyboardButton(text=fmt(amt), callback_data=f"bet:{game}:{amt}"))
        if len(row) == 3:
            rows.append(row); row = []
    if row:
        rows.append(row)
    if custom_bet > 0:
        rows.append([
            InlineKeyboardButton(text=f"✏️ {fmt(custom_bet)}",
                                 callback_data=f"bet:{game}:{custom_bet}"),
            InlineKeyboardButton(text="🔧 Изменить", callback_data=f"setbet:{game}"),
        ])
    else:
        rows.append([InlineKeyboardButton(text="➕ Своя ставка",
                                          callback_data=f"setbet:{game}")])
    rows.append([InlineKeyboardButton(text="🔥 Всё (all in)",
                                      callback_data=f"bet:{game}:all")])
    if game == "slots" and free_spins > 0:
        rows.append([InlineKeyboardButton(
            text=f"🎫 Фриспин ×{FREE_SPIN_BET} (есть: {free_spins})",
            callback_data=f"freespin:{FREE_SPIN_BET}")])
    rows.append([InlineKeyboardButton(text="⬅️ Назад к играм", callback_data="games")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def post_game_kb(game, bet, free_spins=0):
    rows = []
    if game == "slots" and free_spins > 0:
        rows.append([InlineKeyboardButton(
            text=f"🎫 Фриспин ×{FREE_SPIN_BET} (есть: {free_spins})",
            callback_data=f"freespin:{FREE_SPIN_BET}")])
    rows.append([InlineKeyboardButton(text="🔁 Играть ещё",
                                      callback_data=f"replay:{game}:{bet}")])
    rows.append([InlineKeyboardButton(text="✏️ Изменить ставку",
                                      callback_data=f"game:{game}"),
                 InlineKeyboardButton(text="⬅️ В меню", callback_data="menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def freespin_post_kb(remaining_free):
    rows = []
    if remaining_free > 0:
        rows.append([InlineKeyboardButton(
            text=f"🎫 Ещё фриспин (осталось {remaining_free})",
            callback_data=f"freespin:{FREE_SPIN_BET}")])
    rows.append([InlineKeyboardButton(text="✏️ Изменить ставку", callback_data="game:slots"),
                 InlineKeyboardButton(text="⬅️ В меню", callback_data="menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def football_post_kb(bet, streak):
    next_prob = min(0.5 + 0.1 * streak, 0.9)
    next_mult = 2 + 0.5 * streak
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text=f"⚽ Ещё удар (x{next_mult:g}, поймают {int(next_prob*100)}%)",
            callback_data=f"fb_again:{bet}:{streak}")],
        [InlineKeyboardButton(text="✏️ Изменить ставку", callback_data="game:football"),
         InlineKeyboardButton(text="⬅️ В меню", callback_data="menu")],
    ])


def bj_action_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Взять карту", callback_data="bj:hit"),
         InlineKeyboardButton(text="✋ Хватит", callback_data="bj:stand")],
    ])


def wheel_result_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎡 Крутить ещё", callback_data="wheel")],
        [InlineKeyboardButton(text="⬅️ В меню", callback_data="menu")],
    ])


def wheel_cooldown_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⬅️ В меню", callback_data="menu")]
    ])


GAME_NAMES = {
    "dice": "🎲 Кости", "slots": "🎰 Слоты", "coin": "🪙 Монетка",
    "roulette": "🎡 Рулетка", "basket": "🏀 Баскетбол", "football": "⚽ Футбол",
    "bowl": "🎳 Боулинг", "darts": "🎯 Дартс", "jet": "🚀 Lucky Jet",
    "card": "🃏 Карты", "blackjack": "♠️ Блэкджек",
}
GAME_ICONS = {
    "dice": "🎲", "slots": "🎰", "coin": "🪙", "roulette": "🎡",
    "basket": "🏀", "football": "⚽", "bowl": "🎳", "darts": "🎯",
    "jet": "🚀", "card": "🃏", "blackjack": "♠️",
}


# ==================== COMMANDS ====================

@dp.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext):
    await state.clear()
    await delete_game_msgs(message.from_user.id)
    user = await get_user(message.from_user.id, message.from_user.username)
    await message.answer(
        f"🎰 <b>Казино</b>\n\n"
        f"👤 {message.from_user.first_name}\n"
        f"💰 Баланс: <b>{fmt(user['balance'])}</b>\n"
        f"⭐ Уровень: <b>{get_level(user['xp'])}</b>\n"
        f"🎟 Прокруток: <b>{user['wheel_spins']}</b>\n"
        f"🎫 Фриспинов: <b>{user['free_spins']}</b>\n\n"
        f"Выбирай раздел 👇",
        reply_markup=menu_kb(), parse_mode="HTML")


@dp.message(Command("balance"))
async def cmd_balance(message: Message):
    await delete_game_msgs(message.from_user.id)
    user = await get_user(message.from_user.id)
    await message.answer(f"💰 Баланс: <b>{fmt(user['balance'])}</b>", parse_mode="HTML")


@dp.message(Command("help"))
async def cmd_help(message: Message):
    await message.answer(
        "📋 <b>Команды:</b>\n\n/start — меню\n/balance — баланс\n"
        "/profile — профиль\n/top — топ\n/daily — колесо\n/help — справка",
        parse_mode="HTML")


@dp.message(Command("profile"))
async def cmd_profile(message: Message):
    await delete_game_msgs(message.from_user.id)
    user = await get_user(message.from_user.id, message.from_user.username)
    await message.answer(build_profile_text(user, message.from_user),
                         parse_mode="HTML", reply_markup=menu_kb())


@dp.message(Command("top"))
async def cmd_top(message: Message):
    await delete_game_msgs(message.from_user.id)
    await message.answer(await build_top_text(), parse_mode="HTML",
                         reply_markup=menu_kb())


@dp.message(Command("daily"))
async def cmd_daily(message: Message):
    await delete_game_msgs(message.from_user.id)
    await do_wheel_spin(message.from_user.id, message.chat.id)


@dp.message(Command("deposit"))
async def cmd_deposit(message: Message, state: FSMContext):
    await state.clear()
    user = await get_user(message.from_user.id, message.from_user.username)
    parts = message.text.split()
    if len(parts) != 2:
        await message.answer(f"Использование: <code>/deposit &lt;сумма&gt;</code>\n"
                             f"0 &lt; сумма &lt; {fmt(MAX_DEPOSIT)}", parse_mode="HTML")
        return
    try:
        amount = int(parts[1])
    except ValueError:
        await message.answer("Нужно целое число."); return
    if not (0 < amount < MAX_DEPOSIT):
        await message.answer(f"❌ 0 &lt; n &lt; {fmt(MAX_DEPOSIT)}", parse_mode="HTML"); return
    nb = user['balance'] + amount
    await update_user(message.from_user.id, balance=nb,
                      max_balance=max(user['max_balance'], nb))
    await message.answer(f"💰 +<b>{fmt(amount)}</b>\n💼 Баланс: <b>{fmt(nb)}</b>",
                         parse_mode="HTML")


@dp.message(Command("fortune"))
async def cmd_fortune(message: Message):
    parts = message.text.split()
    if len(parts) != 2:
        await message.answer("Использование: <code>/fortune n</code>, 1 ≤ n ≤ 10",
                             parse_mode="HTML"); return
    try:
        n = int(parts[1])
    except ValueError:
        await message.answer("Нужно число от 1 до 10."); return
    if not (1 <= n <= 10):
        await message.answer("❌ n от 1 до 10."); return
    user = await get_user(message.from_user.id, message.from_user.username)
    cur = user['wheel_spins']
    new_spins = min(MAX_WHEEL_SPINS, cur + n)
    added = new_spins - cur
    await update_user(message.from_user.id, wheel_spins=new_spins)
    await message.answer(f"🎟 Добавлено: <b>+{added}</b>\nВсего: <b>{new_spins}</b>",
                         parse_mode="HTML", reply_markup=menu_kb())


# ==================== PROFILE / TOP / HISTORY ====================

def build_profile_text(user, tg_user):
    level = get_level(user['xp'])
    cur = xp_needed(level)
    nxt = xp_needed(level + 1)
    xp_in = user['xp'] - cur
    xp_for = nxt - cur
    bar = progress_bar(xp_in, xp_for)
    return (f"👤 <b>{tg_user.first_name}</b>\n\n"
            f"⭐ Уровень: <b>{level}</b>\n"
            f"{bar} <code>{fmt(xp_in)}/{fmt(xp_for)} XP</code>\n\n"
            f"💰 Баланс: <b>{fmt(user['balance'])}</b>\n"
            f"🏆 Макс: <b>{fmt(user['max_balance'])}</b>\n"
            f"🎲 Сыграно: <b>{fmt(user['total_wagered'])}</b>\n"
            f"💎 Макс. выигрыш: <b>{fmt(user['max_win'])}</b>\n"
            f"🎟 Прокруток: <b>{user['wheel_spins']}</b>\n"
            f"🎫 Фриспинов: <b>{user['free_spins']}</b>")


async def build_top_text():
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT username, balance, xp FROM users ORDER BY balance DESC LIMIT 10"
        ) as cur:
            rows = await cur.fetchall()
    if not rows:
        return "Пока никого нет 😐"
    medals = ["🥇", "🥈", "🥉"]
    lines = []
    for i, (name, bal, xp) in enumerate(rows):
        prefix = medals[i] if i < 3 else f"{i+1}."
        lines.append(f"{prefix} {name or 'Аноним'} [⭐{get_level(xp)}] — {fmt(bal)}")
    return "🏆 <b>Топ игроков</b>\n\n" + "\n".join(lines)


async def build_history_text(user_id):
    rows = await get_bet_history(user_id, 10)
    if not rows:
        return "📊 <b>История ставок</b>\n\nПока пусто. Сделай первую ставку!"
    lines = ["📊 <b>Последние 10 ставок</b>\n"]
    for i, (game, bet, result, balance, ts) in enumerate(rows, 1):
        icon = GAME_ICONS.get(game, "🎮")
        if result > 0:
            res_str = f"✅ <b>+{fmt(result)}</b>"
        elif result < 0:
            res_str = f"❌ <b>{fmt(result)}</b>"
        else:
            res_str = "🤝 возврат"
        tm = time.strftime("%d.%m %H:%M", time.localtime(ts))
        lines.append(f"{i}. {icon} {fmt(bet)} → {res_str} · <i>{tm}</i>")
    return "\n".join(lines)


# ==================== WHEEL ====================

async def do_wheel_spin(user_id, chat_id):
    user = await get_user(user_id)
    if user['wheel_spins'] > 0:
        await update_user(user_id, wheel_spins=user['wheel_spins'] - 1)
    else:
        now = int(time.time())
        if now - user['last_daily'] < WHEEL_COOLDOWN:
            rem = WHEEL_COOLDOWN - (now - user['last_daily'])
            await bot.send_message(
                chat_id,
                f"⏳ <b>Колесо фортуны</b>\n\n"
                f"Следующее бесплатное колесо через "
                f"<b>{rem // 3600}ч {(rem % 3600) // 60}м</b>\n\n"
                f"🎟 У тебя нет прокруток в запасе.",
                parse_mode="HTML", reply_markup=wheel_cooldown_kb())
            return
        await update_user(user_id, last_daily=now)

    msg = await bot.send_message(chat_id, "🎡 Крутим...")
    for _ in range(6):
        seg = " ".join(random.choice(WHEEL_SEGMENTS) for _ in range(3))
        try:
            await msg.edit_text(f"🎡 {seg}")
        except Exception:
            pass
        await asyncio.sleep(0.13)

    prize = random.choices([p[0] for p in WHEEL_PRIZES],
                           weights=[p[1] for p in WHEEL_PRIZES])[0]
    user = await get_user(user_id)
    nb = user['balance'] + prize
    await update_user(user_id, balance=nb, max_balance=max(user['max_balance'], nb))
    await msg.edit_text(
        f"🎡 <b>Колесо фортуны!</b>\n\n🎉 <b>+{fmt(prize)}</b>\n\n"
        f"💰 Баланс: <b>{fmt(nb)}</b>\n🎟 Осталось: <b>{user['wheel_spins']}</b>",
        reply_markup=wheel_result_kb(), parse_mode="HTML")


# ==================== NAVIGATION ====================

@dp.callback_query(F.data == "menu")
async def on_menu(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    uid = callback.from_user.id
    await delete_game_msgs(uid)
    user = await get_user(uid)
    text = (f"🎰 <b>Главное меню</b>\n\n"
            f"💰 Баланс: <b>{fmt(user['balance'])}</b>\n"
            f"⭐ Уровень: <b>{get_level(user['xp'])}</b>\n"
            f"🎟 Прокруток: <b>{user['wheel_spins']}</b>\n"
            f"🎫 Фриспинов: <b>{user['free_spins']}</b>")
    try:
        await callback.message.edit_text(text, reply_markup=menu_kb(), parse_mode="HTML")
    except Exception:
        await bot.send_message(uid, text, reply_markup=menu_kb(), parse_mode="HTML")
    await callback.answer()


@dp.callback_query(F.data == "games")
async def on_games(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    uid = callback.from_user.id
    await delete_game_msgs(uid)
    user = await get_user(uid)
    text = f"🎮 <b>Игры</b>\n\n💰 Баланс: <b>{fmt(user['balance'])}</b>\n\nВыбирай:"
    try:
        await callback.message.edit_text(text, reply_markup=games_kb(), parse_mode="HTML")
    except Exception:
        await bot.send_message(uid, text, reply_markup=games_kb(), parse_mode="HTML")
    await callback.answer()


@dp.callback_query(F.data == "profile")
async def on_profile(callback: CallbackQuery):
    user = await get_user(callback.from_user.id, callback.from_user.username)
    await navigate(callback, build_profile_text(user, callback.from_user), menu_kb())
    await callback.answer()


@dp.callback_query(F.data == "top")
async def on_top(callback: CallbackQuery):
    await navigate(callback, await build_top_text(), menu_kb())
    await callback.answer()


@dp.callback_query(F.data == "history")
async def on_history(callback: CallbackQuery):
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⬅️ К играм", callback_data="games")]
    ])
    await navigate(callback, await build_history_text(callback.from_user.id), kb)
    await callback.answer()


@dp.callback_query(F.data == "wheel")
async def on_wheel(callback: CallbackQuery):
    await callback.answer()
    await delete_game_msgs(callback.from_user.id)
    try:
        await callback.message.delete()
    except Exception:
        pass
    await do_wheel_spin(callback.from_user.id, callback.message.chat.id)


@dp.callback_query(F.data == "commands")
async def on_commands(callback: CallbackQuery):
    await navigate(callback,
        "📋 <b>Команды:</b>\n\n/start — меню\n/balance — баланс\n"
        "/profile — профиль\n/top — топ\n/daily — колесо\n/help — справка",
        InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⬅️ Назад", callback_data="menu")]
        ]))
    await callback.answer()


# ==================== PROMOCODES ====================

@dp.callback_query(F.data == "promocodes")
async def on_promocodes(callback: CallbackQuery, state: FSMContext):
    await state.set_state(PromoInput.waiting)
    await delete_game_msgs(callback.from_user.id)
    text = "🎁 <b>Промокоды</b>\n\nВведи промокод и отправь сообщением 👇"
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⬅️ В меню", callback_data="menu")]
    ])
    try:
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
    except Exception:
        await bot.send_message(callback.from_user.id, text, reply_markup=kb, parse_mode="HTML")
    await callback.answer()


@dp.message(PromoInput.waiting, F.text)
async def on_promo_input(message: Message, state: FSMContext):
    if message.text.startswith("/"):
        return
    await state.clear()
    code = message.text.strip().lower()
    if code not in PROMOCODES:
        await message.answer(f"❌ Промокод <b>{code}</b> не существует.",
                             parse_mode="HTML", reply_markup=menu_kb())
        return
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT 1 FROM used_promocodes WHERE user_id = ? AND code = ?",
            (message.from_user.id, code)) as cur:
            if await cur.fetchone():
                await message.answer("❌ Вы уже использовали этот промокод.",
                                     reply_markup=menu_kb())
                return
        await db.execute(
            "INSERT INTO used_promocodes (user_id, code, used_at) VALUES (?, ?, ?)",
            (message.from_user.id, code, int(time.time())))
        await db.commit()
    user = await get_user(message.from_user.id)
    reward = PROMOCODES[code]
    new_balance = user['balance'] + reward['coins']
    new_free = user['free_spins'] + reward['free_spins']
    await update_user(message.from_user.id, balance=new_balance,
                      max_balance=max(user['max_balance'], new_balance),
                      free_spins=new_free)
    await message.answer(
        f"✅ <b>Промокод активирован!</b>\n\n"
        f"💰 +{fmt(reward['coins'])} монет\n"
        f"🎫 +{reward['free_spins']} фриспинов (слоты, ставка {FREE_SPIN_BET})\n\n"
        f"💼 Баланс: <b>{fmt(new_balance)}</b>",
        parse_mode="HTML", reply_markup=menu_kb())


# ==================== GAME SELECTION ====================

@dp.callback_query(F.data.startswith("game:"))
async def on_game(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    game = callback.data.split(":")[1]
    user = await get_user(callback.from_user.id)
    await delete_game_msgs(callback.from_user.id)
    text = (f"{GAME_NAMES[game]}\n\n"
            f"💰 Баланс: <b>{fmt(user['balance'])}</b>\n\n💵 Выбери ставку:")
    kb = bet_keyboard(game, user['custom_bet'], user['free_spins'])
    try:
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
    except Exception:
        await bot.send_message(callback.from_user.id, text, reply_markup=kb, parse_mode="HTML")
    await callback.answer()


@dp.callback_query(F.data.startswith("setbet:"))
async def on_setbet(callback: CallbackQuery, state: FSMContext):
    game = callback.data.split(":")[1]
    await state.set_state(BetInput.waiting)
    await state.update_data(game=game)
    try:
        await callback.message.edit_text(
            "✏️ Введи сумму ставки (> 0):",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="⬅️ Отмена", callback_data=f"game:{game}")]
            ]))
    except Exception:
        pass
    await callback.answer()


@dp.message(BetInput.waiting, F.text)
async def on_bet_input(message: Message, state: FSMContext):
    if message.text.startswith("/"):
        return
    try:
        amount = int(message.text.strip())
    except ValueError:
        await message.answer("❌ Нужно целое число."); return
    if amount <= 0:
        await message.answer("❌ Ставка > 0."); return
    data = await state.get_data()
    game = data.get('game', 'dice')
    await state.clear()
    await update_user(message.from_user.id, custom_bet=amount)
    user = await get_user(message.from_user.id)
    await message.answer(
        f"✅ Ставка: <b>{fmt(amount)}</b>\n\n"
        f"{GAME_NAMES[game]}\n💰 Баланс: <b>{fmt(user['balance'])}</b>",
        reply_markup=bet_keyboard(game, amount, user['free_spins']),
        parse_mode="HTML")


# ==================== BET HANDLER ====================

@dp.callback_query(F.data.startswith("bet:"))
async def on_bet(callback: CallbackQuery, state: FSMContext):
    _, game, amount = callback.data.split(":")
    user = await get_user(callback.from_user.id)
    bet = user['balance'] if amount == "all" else int(amount)
    if bet <= 0:
        await callback.answer("Нет монет! 🎡", show_alert=True); return
    if bet > user['balance']:
        await callback.answer("Недостаточно монет!", show_alert=True); return

    await state.clear()
    await callback.answer()
    await start_game_transition(callback)
    uid = callback.from_user.id

    if game == "slots":
        await play_slots(uid, bet)
    elif game == "blackjack":
        await play_blackjack_start(uid, bet, state)
    elif game == "football":
        await state.set_state(FootballGame.choosing)
        await state.update_data(bet=bet, streak=0)
        await show_football_zones(uid, bet, 0)
    elif game == "bowl":
        await play_bowl(uid, bet)
    elif game == "darts":
        await play_darts(uid, bet)
    elif game == "jet":
        await play_jet(uid, bet)
    else:
        await show_guess_options(uid, game, bet)


@dp.callback_query(F.data.startswith("replay:"))
async def on_replay(callback: CallbackQuery, state: FSMContext):
    _, game, bet_str = callback.data.split(":")
    bet = int(bet_str)
    user = await get_user(callback.from_user.id)
    if bet > user['balance']:
        await callback.answer("Недостаточно монет!", show_alert=True); return
    await state.clear()
    await callback.answer()
    await start_game_transition(callback)
    uid = callback.from_user.id

    if game == "slots":
        await play_slots(uid, bet)
    elif game == "blackjack":
        await play_blackjack_start(uid, bet, state)
    elif game == "football":
        await state.set_state(FootballGame.choosing)
        await state.update_data(bet=bet, streak=0)
        await show_football_zones(uid, bet, 0)
    elif game == "bowl":
        await play_bowl(uid, bet)
    elif game == "darts":
        await play_darts(uid, bet)
    elif game == "jet":
        await play_jet(uid, bet)
    else:
        await show_guess_options(uid, game, bet)


# ==================== FREE SPIN ====================

@dp.callback_query(F.data.startswith("freespin:"))
async def on_freespin(callback: CallbackQuery, state: FSMContext):
    _, bet_str = callback.data.split(":")
    virtual_bet = int(bet_str)
    user = await get_user(callback.from_user.id)
    if user['free_spins'] <= 0:
        await callback.answer("У вас нет фриспинов", show_alert=True); return
    await callback.answer()
    await update_user(callback.from_user.id, free_spins=user['free_spins'] - 1)
    await state.clear()
    await start_game_transition(callback)
    await play_slots(callback.from_user.id, virtual_bet, free=True)


# ==================== GUESS SCREENS ====================

async def show_guess_options(uid, game, bet):
    if game == "dice":
        rows = [
            [InlineKeyboardButton(text=f"{n} (x5)", callback_data=f"guess:dice:{bet}:{n}")
             for n in (1, 2, 3)],
            [InlineKeyboardButton(text=f"{n} (x5)", callback_data=f"guess:dice:{bet}:{n}")
             for n in (4, 5, 6)],
            [InlineKeyboardButton(text="Чёт (x2)", callback_data=f"guess:dice:{bet}:even"),
             InlineKeyboardButton(text="Нечет (x2)", callback_data=f"guess:dice:{bet}:odd")],
            [InlineKeyboardButton(text="1-3 (x2)", callback_data=f"guess:dice:{bet}:low"),
             InlineKeyboardButton(text="4-6 (x2)", callback_data=f"guess:dice:{bet}:high")],
        ]
        text = f"🎲 <b>Кости</b>\n💵 Ставка: <b>{fmt(bet)}</b>\n\nУгадай результат 🎲:"
    elif game == "coin":
        rows = [
            [InlineKeyboardButton(text="🪙 Орёл (x2)", callback_data=f"guess:coin:{bet}:heads"),
             InlineKeyboardButton(text="🪙 Решка (x2)", callback_data=f"guess:coin:{bet}:tails")],
        ]
        text = f"🪙 <b>Монетка</b>\n💵 Ставка: <b>{fmt(bet)}</b>\n\nВыбери сторону:"
    elif game == "roulette":
        rows = [
            [InlineKeyboardButton(text="🔴 Красное x2", callback_data=f"guess:roulette:{bet}:red"),
             InlineKeyboardButton(text="⚫ Чёрное x2", callback_data=f"guess:roulette:{bet}:black")],
            [InlineKeyboardButton(text="🟢 Зеро x14", callback_data=f"guess:roulette:{bet}:zero")],
            [InlineKeyboardButton(text="Чёт x2", callback_data=f"guess:roulette:{bet}:even"),
             InlineKeyboardButton(text="Нечет x2", callback_data=f"guess:roulette:{bet}:odd")],
            [InlineKeyboardButton(text="1-18 x2", callback_data=f"guess:roulette:{bet}:low"),
             InlineKeyboardButton(text="19-36 x2", callback_data=f"guess:roulette:{bet}:high")],
            [InlineKeyboardButton(text="1-12 x3", callback_data=f"guess:roulette:{bet}:d1"),
             InlineKeyboardButton(text="13-24 x3", callback_data=f"guess:roulette:{bet}:d2"),
             InlineKeyboardButton(text="25-36 x3", callback_data=f"guess:roulette:{bet}:d3")],
            [InlineKeyboardButton(text="🔢 Выбор номера (x36)",
                                  callback_data=f"roulette_num:{bet}")],
        ]
        text = f"🎡 <b>Рулетка</b>\n💵 Ставка: <b>{fmt(bet)}</b>\n\nНа что ставишь?"
    elif game == "basket":
        rows = [
            [InlineKeyboardButton(text="🎯 Попадёт (x1.5)",
                                  callback_data=f"guess:basket:{bet}:hit"),
             InlineKeyboardButton(text="❌ Промахнётся (x2.2)",
                                  callback_data=f"guess:basket:{bet}:miss")],
        ]
        text = f"🏀 <b>Баскетбол</b>\n💵 Ставка: <b>{fmt(bet)}</b>\n\nПопадёт мяч в кольцо?"
    elif game == "card":
        first = random.choice(CARD_VALUES)
        rows = [
            [InlineKeyboardButton(text="⬆️ Больше (x2)",
                                  callback_data=f"guess:card:{bet}:higher:{first}"),
             InlineKeyboardButton(text="⬇️ Меньше (x2)",
                                  callback_data=f"guess:card:{bet}:lower:{first}")],
        ]
        text = (f"🃏 <b>Карты</b>\n💵 Ставка: <b>{fmt(bet)}</b>\n\n"
                f"Твоя карта: <b>{card_name(first)}</b>\n"
                f"Следующая больше или меньше?\n<i>(равенство — проигрыш)</i>")
    else:
        return
    rows.append([InlineKeyboardButton(text="⬅️ В меню", callback_data="menu")])
    msg = await bot.send_message(uid, text,
                                 reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
                                 parse_mode="HTML")
    track_game_msg(uid, msg.chat.id, msg.message_id)


@dp.callback_query(F.data.startswith("roulette_num:"))
async def on_roulette_num(callback: CallbackQuery):
    _, bet_str = callback.data.split(":")
    bet = int(bet_str)
    user = await get_user(callback.from_user.id)
    if bet > user['balance']:
        await callback.answer("Недостаточно монет!", show_alert=True); return
    rows = []
    for start in range(1, 37, 6):
        row = []
        for n in range(start, start + 6):
            color = "🔴" if n in RED_NUMBERS else "⚫"
            row.append(InlineKeyboardButton(text=f"{color}{n}",
                                             callback_data=f"guess:roulette:{bet}:num{n}"))
        rows.append(row)
    rows.append([InlineKeyboardButton(text="⬅️ Назад", callback_data=f"game:roulette")])
    try:
        await callback.message.edit_text(
            f"🎡 <b>Ставка на номер</b>\n💵 <b>{fmt(bet)}</b>\n\nВыбери число (x36):",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=rows), parse_mode="HTML")
    except Exception:
        pass
    await callback.answer()


# ==================== 🎲 DICE ====================

@dp.callback_query(F.data.startswith("guess:dice:"))
async def guess_dice(callback: CallbackQuery):
    _, _, bet_str, guess = callback.data.split(":")
    bet = int(bet_str)
    user = await get_user(callback.from_user.id)
    if bet > user['balance']:
        await callback.answer("Недостаточно монет!", show_alert=True); return
    await callback.answer()
    await start_game_transition(callback)
    uid = callback.from_user.id

    dice_msg = await bot.send_dice(uid, emoji="🎲")
    track_game_msg(uid, dice_msg.chat.id, dice_msg.message_id)
    value = dice_msg.dice.value
    await asyncio.sleep(2.5)

    mult = 0
    if guess.isdigit() and int(guess) == value: mult = 5
    elif guess == "even" and value % 2 == 0: mult = 2
    elif guess == "odd" and value % 2 == 1: mult = 2
    elif guess == "low" and value < 4: mult = 2
    elif guess == "high" and value > 3: mult = 2

    result = await resolve_bet(uid, bet, mult, game="dice")
    if result is None: return

    if result['won']:
        text = (f"🎲 <b>Выпало: {value}</b>\n\n"
                f"✅ x{mult}: <b>+{fmt(result['profit'])}</b>\n"
                f"💰 Баланс: <b>{fmt(result['balance'])}</b>")
    else:
        text = (f"🎲 <b>Выпало: {value}</b>\n\n"
                f"❌ <b>-{fmt(bet)}</b>\n"
                f"💰 Баланс: <b>{fmt(result['balance'])}</b>")
    text += levelup_note(result)
    msg = await bot.send_message(uid, text, reply_markup=post_game_kb("dice", bet),
                                 parse_mode="HTML")
    track_game_msg(uid, msg.chat.id, msg.message_id)


# ==================== 🎰 SLOTS ====================

async def play_slots(uid, bet, free=False):
    dice_msg = await bot.send_dice(uid, emoji="🎰")
    track_game_msg(uid, dice_msg.chat.id, dice_msg.message_id)
    value = dice_msg.dice.value
    await asyncio.sleep(2.7)

    combo, mult, kind = slot_result(value)
    result = await resolve_bet(uid, bet, mult, game="slots", free=free)
    if result is None: return

    user = await get_user(uid)
    remaining = user['free_spins']

    if kind == "jackpot": header = "🎰💎 <b>ДЖЕКПОТ!</b> 💎🎰"
    elif kind == "mini_jackpot": header = "🎰⭐ <b>МИНИ-ДЖЕКПОТ!</b> ⭐🎰"
    elif kind == "win": header = "🎰✅ <b>Три в ряд!</b>"
    elif kind == "small": header = "🎰 <b>Два совпадения</b>"
    else: header = "🎰 <b>Мимо</b>"

    free_mark = " 🎫" if free else ""
    if result['won']:
        text = (f"{header}{free_mark}\n\n{combo}\n\n"
                f"💰 Выигрыш x{mult}: <b>+{fmt(result['profit'])}</b>\n"
                f"💼 Баланс: <b>{fmt(result['balance'])}</b>")
    elif free:
        text = (f"{header}{free_mark}\n\n{combo}\n\n"
                f"🆓 Фриспин — без потерь\n"
                f"💼 Баланс: <b>{fmt(result['balance'])}</b>")
    else:
        text = (f"{header}\n\n{combo}\n\n"
                f"❌ <b>-{fmt(bet)}</b>\n"
                f"💼 Баланс: <b>{fmt(result['balance'])}</b>")
    text += levelup_note(result)

    kb = freespin_post_kb(remaining) if free else post_game_kb("slots", bet, remaining)
    msg = await bot.send_message(uid, text, reply_markup=kb, parse_mode="HTML")
    track_game_msg(uid, msg.chat.id, msg.message_id)


# ==================== 🪙 COIN ====================

@dp.callback_query(F.data.startswith("guess:coin:"))
async def guess_coin(callback: CallbackQuery):
    _, _, bet_str, guess = callback.data.split(":")
    bet = int(bet_str)
    user = await get_user(callback.from_user.id)
    if bet > user['balance']:
        await callback.answer("Недостаточно монет!", show_alert=True); return
    await callback.answer()
    await start_game_transition(callback)
    uid = callback.from_user.id

    msg = await bot.send_message(uid, "🪙 Подбрасываем...")
    track_game_msg(uid, msg.chat.id, msg.message_id)

    spin_frames = ["🪙", "🌀", "🪙", "✨", "🪙", "🌟", "🪙", "💫"]
    for face in spin_frames:
        try:
            await msg.edit_text(f"🪙 Подбрасываем...  {face}")
        except Exception:
            pass
        await asyncio.sleep(0.12)

    flip = random.choice(["heads", "tails"])
    flip_str = "🪙 <b>Орёл!</b>" if flip == "heads" else "🪙 <b>Решка!</b>"
    mult = 2 if flip == guess else 0
    result = await resolve_bet(uid, bet, mult, game="coin")
    if result is None: return

    if result['won']:
        text = (f"{flip_str}\n\n✅ x2: <b>+{fmt(result['profit'])}</b>\n"
                f"💰 Баланс: <b>{fmt(result['balance'])}</b>")
    else:
        text = (f"{flip_str}\n\n❌ <b>-{fmt(bet)}</b>\n"
                f"💰 Баланс: <b>{fmt(result['balance'])}</b>")
    text += levelup_note(result)
    try:
        await msg.edit_text(text, reply_markup=post_game_kb("coin", bet), parse_mode="HTML")
    except Exception:
        pass


# ==================== 🏀 BASKETBALL ====================

@dp.callback_query(F.data.startswith("guess:basket:"))
async def guess_basket(callback: CallbackQuery):
    _, _, bet_str, guess = callback.data.split(":")
    bet = int(bet_str)
    user = await get_user(callback.from_user.id)
    if bet > user['balance']:
        await callback.answer("Недостаточно монет!", show_alert=True); return
    await callback.answer()
    await start_game_transition(callback)
    uid = callback.from_user.id

    dice_msg = await bot.send_dice(uid, emoji="🏀")
    track_game_msg(uid, dice_msg.chat.id, dice_msg.message_id)
    value = dice_msg.dice.value
    await asyncio.sleep(2.5)

    actual_hit = value >= 3
    actual_str = "🎯 <b>Попадание!</b>" if actual_hit else "❌ <b>Промах!</b>"
    won = (guess == "hit" and actual_hit) or (guess == "miss" and not actual_hit)
    mult = (1.5 if guess == "hit" else 2.2) if won else 0

    result = await resolve_bet(uid, bet, mult, game="basket")
    if result is None: return

    if result['won']:
        text = (f"🏀 {actual_str}\n\n✅ x{mult:g}: <b>+{fmt(result['profit'])}</b>\n"
                f"💰 Баланс: <b>{fmt(result['balance'])}</b>")
    else:
        text = (f"🏀 {actual_str}\n\n❌ <b>-{fmt(bet)}</b>\n"
                f"💰 Баланс: <b>{fmt(result['balance'])}</b>")
    text += levelup_note(result)
    msg = await bot.send_message(uid, text, reply_markup=post_game_kb("basket", bet),
                                 parse_mode="HTML")
    track_game_msg(uid, msg.chat.id, msg.message_id)


# ==================== ⚽ FOOTBALL ====================

async def show_football_zones(uid, bet, streak):
    catch_prob = min(0.5 + 0.1 * streak, 0.9)
    mult = 2 + 0.5 * streak
    text = (f"⚽ <b>Футбол</b>\n\n"
            f"💵 Ставка: <b>{fmt(bet)}</b>\n"
            f"🧤 Шанс, что поймают: <b>{int(catch_prob*100)}%</b>\n"
            f"💎 Выплата: <b>x{mult:g}</b>\n")
    if streak > 0:
        text += f"🔥 Серия: <b>{streak}</b>\n"
    text += "\nКуда бьёшь?"
    rows = [
        [InlineKeyboardButton(text="↖️", callback_data="fb_zone:0"),
         InlineKeyboardButton(text="⬆️", callback_data="fb_zone:1"),
         InlineKeyboardButton(text="↗️", callback_data="fb_zone:2")],
        [InlineKeyboardButton(text="↙️", callback_data="fb_zone:3"),
         InlineKeyboardButton(text="⬇️", callback_data="fb_zone:4"),
         InlineKeyboardButton(text="↘️", callback_data="fb_zone:5")],
        [InlineKeyboardButton(text="⬅️ В меню", callback_data="menu")],
    ]
    msg = await bot.send_message(uid, text,
                                 reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
                                 parse_mode="HTML")
    track_game_msg(uid, msg.chat.id, msg.message_id)


@dp.callback_query(F.data.startswith("fb_again:"))
async def on_fb_again(callback: CallbackQuery, state: FSMContext):
    _, bet_str, streak_str = callback.data.split(":")
    bet = int(bet_str); streak = int(streak_str)
    user = await get_user(callback.from_user.id)
    if bet > user['balance']:
        await callback.answer("Недостаточно монет!", show_alert=True); return
    await callback.answer()
    await start_game_transition(callback)
    await state.set_state(FootballGame.choosing)
    await state.update_data(bet=bet, streak=streak)
    await show_football_zones(callback.from_user.id, bet, streak)


@dp.callback_query(F.data.startswith("fb_zone:"))
async def on_fb_zone(callback: CallbackQuery, state: FSMContext):
    zone_idx = int(callback.data.split(":")[1])
    data = await state.get_data()
    bet = data.get('bet', 0); streak = data.get('streak', 0)
    if bet <= 0:
        await callback.answer("Ошибка", show_alert=True); return
    user = await get_user(callback.from_user.id)
    if bet > user['balance']:
        await callback.answer("Недостаточно монет!", show_alert=True); return
    await state.clear()
    await callback.answer()
    await start_game_transition(callback)
    await play_football(callback.from_user.id, bet, streak, zone_idx)


async def play_football(uid, bet, streak, zone_idx):
    dice_msg = await bot.send_dice(uid, emoji="⚽")
    track_game_msg(uid, dice_msg.chat.id, dice_msg.message_id)
    await asyncio.sleep(2.5)

    catch_prob = min(0.5 + 0.1 * streak, 0.9)
    caught = random.random() < catch_prob
    zone_str = FOOTBALL_ZONES[zone_idx]

    if caught:
        result = await resolve_bet(uid, bet, 0, game="football")
        new_streak = 0
        text = (f"⚽ Удар: <b>{zone_str}</b>\n\n🧤 <b>Вратарь поймал!</b>\n\n"
                f"❌ <b>-{fmt(bet)}</b>\n"
                f"💰 Баланс: <b>{fmt(result['balance'])}</b>")
    else:
        mult = 2 + 0.5 * streak
        result = await resolve_bet(uid, bet, mult, game="football")
        new_streak = streak + 1
        text = (f"⚽ Удар: <b>{zone_str}</b>\n\n🎉 <b>ГОЛ!</b>\n\n"
                f"✅ x{mult:g}: <b>+{fmt(result['profit'])}</b>\n"
                f"💰 Баланс: <b>{fmt(result['balance'])}</b>")
        if new_streak >= 1:
            text += f"\n🔥 Серия: <b>{new_streak}</b>"
    text += levelup_note(result)
    msg = await bot.send_message(uid, text,
                                 reply_markup=football_post_kb(bet, new_streak),
                                 parse_mode="HTML")
    track_game_msg(uid, msg.chat.id, msg.message_id)


# ==================== 🎳 BOWLING ====================

async def play_bowl(uid, bet):
    dice_msg = await bot.send_dice(uid, emoji="🎳")
    track_game_msg(uid, dice_msg.chat.id, dice_msg.message_id)
    value = dice_msg.dice.value
    await asyncio.sleep(2.5)

    if value == 6:
        mult = 3; header = "🎳💥 <b>STRIKE!</b> Все кегли сбиты!"
    elif value == 5:
        mult = 2; header = "🎳✅ <b>7-9 кеглей!</b>"
    elif value == 4:
        mult = 1; header = "🎳 <b>4-6 кеглей</b>"
    else:
        mult = 0; header = "🎳 <b>Мимо!</b>"

    result = await resolve_bet(uid, bet, mult, game="bowl")
    if result is None: return

    if mult > 1:
        text = (f"{header}\n\n✅ x{mult}: <b>+{fmt(result['profit'])}</b>\n"
                f"💰 Баланс: <b>{fmt(result['balance'])}</b>")
    elif mult == 1:
        text = (f"{header}\n\n🤝 Возврат ставки\n"
                f"💰 Баланс: <b>{fmt(result['balance'])}</b>")
    else:
        text = (f"{header}\n\n❌ <b>-{fmt(bet)}</b>\n"
                f"💰 Баланс: <b>{fmt(result['balance'])}</b>")
    text += levelup_note(result)
    msg = await bot.send_message(uid, text, reply_markup=post_game_kb("bowl", bet),
                                 parse_mode="HTML")
    track_game_msg(uid, msg.chat.id, msg.message_id)


# ==================== 🎯 DARTS ====================

async def play_darts(uid, bet):
    dice_msg = await bot.send_dice(uid, emoji="🎯")
    track_game_msg(uid, dice_msg.chat.id, dice_msg.message_id)
    value = dice_msg.dice.value
    await asyncio.sleep(2.5)

    if value == 6:
        mult = 4; header = "🎯💥 <b>BULLSEYE!</b> В яблочко!"
    elif value == 5:
        mult = 2; header = "🎯✅ <b>Близко к центру!</b>"
    else:
        mult = 0; header = "🎯 <b>Мимо мишени</b>"

    result = await resolve_bet(uid, bet, mult, game="darts")
    if result is None: return

    if result['won']:
        text = (f"{header}\n\n✅ x{mult}: <b>+{fmt(result['profit'])}</b>\n"
                f"💰 Баланс: <b>{fmt(result['balance'])}</b>")
    else:
        text = (f"{header}\n\n❌ <b>-{fmt(bet)}</b>\n"
                f"💰 Баланс: <b>{fmt(result['balance'])}</b>")
    text += levelup_note(result)
    msg = await bot.send_message(uid, text, reply_markup=post_game_kb("darts", bet),
                                 parse_mode="HTML")
    track_game_msg(uid, msg.chat.id, msg.message_id)


# ==================== 🚀 LUCKY JET ====================

async def play_jet(uid, bet):
    crash = generate_crash()
    game = {
        "active": True, "bet": bet, "mult": 1.0, "crash": crash,
        "cashed_at": None, "crashed_at": None, "cancelled": False,
    }
    jet_games[uid] = game

    # === ОБРАТНЫЙ ОТСЧЁТ ДО СТАРТА ===
    msg = await bot.send_message(
        uid,
        "🚀 <b>Lucky Jet</b>\n\n⏳ <b>Старт через 3...</b>",
        parse_mode="HTML")
    track_game_msg(uid, msg.chat.id, msg.message_id)

    for i in [2, 1]:
        await asyncio.sleep(0.8)
        if game.get("cancelled"):
            if jet_games.get(uid) is game:
                jet_games.pop(uid, None)
            return
        try:
            await msg.edit_text(
                f"🚀 <b>Lucky Jet</b>\n\n⏳ <b>Старт через {i}...</b>",
                parse_mode="HTML")
        except Exception:
            pass

    await asyncio.sleep(0.8)
    if game.get("cancelled"):
        if jet_games.get(uid) is game:
            jet_games.pop(uid, None)
        return
    try:
        await msg.edit_text("🚀 <b>Lucky Jet</b>\n\n🟢 <b>GO!</b>", parse_mode="HTML")
    except Exception:
        pass
    await asyncio.sleep(0.45)

    if game.get("cancelled"):
        if jet_games.get(uid) is game:
            jet_games.pop(uid, None)
        return

    # === ИГРА ===
    try:
        await msg.edit_text(jet_display(1.0, bet), reply_markup=jet_kb(1.0),
                            parse_mode="HTML")
    except Exception:
        pass

    mult = 1.0
    while True:
        if game.get("cancelled"): break
        if game.get("cashed_at") is not None: break
        if game.get("crashed_at") is not None: break
        if not game["active"]: break

        await asyncio.sleep(0.25)

        if game.get("cancelled"): break
        if game.get("cashed_at") is not None: break
        if not game["active"]: break

        new_mult = round(mult + 0.05 + mult * 0.04, 2)

        if new_mult >= crash:
            game["active"] = False
            game["crashed_at"] = crash
            break

        mult = new_mult
        game["mult"] = mult
        try:
            await msg.edit_text(jet_display(mult, bet), reply_markup=jet_kb(mult),
                                parse_mode="HTML")
        except Exception:
            pass

    if game.get("cancelled"):
        if jet_games.get(uid) is game:
            jet_games.pop(uid, None)
        return

    if game.get("cashed_at") is not None:
        mult_final = game["cashed_at"]
        result = await resolve_bet(uid, bet, mult_final, game="jet")
        if result is None:
            if jet_games.get(uid) is game: jet_games.pop(uid, None)
            return
        text = (f"🚀 <b>Lucky Jet</b>\n\n"
                f"💰 Забрал на <b>x{mult_final:.2f}</b>\n\n"
                f"✅ Выигрыш: <b>+{fmt(result['profit'])}</b>\n"
                f"💼 Баланс: <b>{fmt(result['balance'])}</b>")
    else:
        crash_final = game.get("crashed_at", 1.0)
        result = await resolve_bet(uid, bet, 0, game="jet")
        if result is None:
            if jet_games.get(uid) is game: jet_games.pop(uid, None)
            return
        text = (f"🚀 <b>Lucky Jet</b>\n\n"
                f"💥 <b>CRASH на x{crash_final:.2f}</b>\n\n"
                f"❌ <b>-{fmt(bet)}</b>\n"
                f"💼 Баланс: <b>{fmt(result['balance'])}</b>")

    text += levelup_note(result)
    try:
        await msg.edit_text(text, reply_markup=post_game_kb("jet", bet),
                            parse_mode="HTML")
    except Exception:
        pass

    if jet_games.get(uid) is game:
        jet_games.pop(uid, None)


@dp.callback_query(F.data == "jet_cashout")
async def on_jet_cashout(callback: CallbackQuery):
    uid = callback.from_user.id
    game = jet_games.get(uid)
    if not game or not game["active"] or game.get("cashed_at") is not None:
        await callback.answer("Игра уже завершена", show_alert=True)
        return
    game["active"] = False
    game["cashed_at"] = round(game["mult"], 2)
    await callback.answer(f"💰 Зафиксировано x{game['cashed_at']:.2f}")


# ==================== 🎡 ROULETTE ====================

@dp.callback_query(F.data.startswith("guess:roulette:"))
async def guess_roulette(callback: CallbackQuery):
    parts = callback.data.split(":", 3)
    _, _, bet_str, guess = parts
    bet = int(bet_str)
    user = await get_user(callback.from_user.id)
    if bet > user['balance']:
        await callback.answer("Недостаточно монет!", show_alert=True); return
    await callback.answer()
    await start_game_transition(callback)
    uid = callback.from_user.id

    final = random.randint(0, 36)
    steps_back = random.randint(10, 18)
    start = (final - steps_back) % 37

    start_strip = [(start - 2) % 37, (start - 1) % 37, start,
                   (start + 1) % 37, (start + 2) % 37]
    msg = await bot.send_message(uid, format_strip(start_strip), parse_mode="HTML")
    track_game_msg(uid, msg.chat.id, msg.message_id)

    total_frames = steps_back
    for i in range(1, total_frames + 1):
        center = (start + i) % 37
        strip = [(center - 2) % 37, (center - 1) % 37, center,
                 (center + 1) % 37, (center + 2) % 37]
        try:
            await msg.edit_text(format_strip(strip))
        except Exception:
            pass
        remaining = total_frames - i
        delay = 0.06 if remaining > 5 else 0.10 + (5 - remaining) * 0.10
        await asyncio.sleep(delay)

    color = roulette_color(final)
    won = roulette_check(guess, final)
    mult = roulette_mult(guess) if won else 0

    result = await resolve_bet(uid, bet, mult, game="roulette")
    if result is None: return

    if result['won']:
        text = (f"🎡 <b>Выпало: {color} {final}</b>\n\n✅ x{mult}: <b>+{fmt(result['profit'])}</b>\n"
                f"💰 Баланс: <b>{fmt(result['balance'])}</b>")
    else:
        text = (f"🎡 <b>Выпало: {color} {final}</b>\n\n❌ <b>-{fmt(bet)}</b>\n"
                f"💰 Баланс: <b>{fmt(result['balance'])}</b>")
    text += levelup_note(result)
    try:
        await msg.edit_text(text, reply_markup=post_game_kb("roulette", bet),
                            parse_mode="HTML")
    except Exception:
        pass


# ==================== 🃏 CARDS ====================

@dp.callback_query(F.data.startswith("guess:card:"))
async def guess_card(callback: CallbackQuery):
    _, _, bet_str, guess, first_str = callback.data.split(":")
    bet, first = int(bet_str), int(first_str)
    user = await get_user(callback.from_user.id)
    if bet > user['balance']:
        await callback.answer("Недостаточно монет!", show_alert=True); return
    await callback.answer()
    await start_game_transition(callback)
    uid = callback.from_user.id

    msg = await bot.send_message(uid, "🃏 Тянем карту...")
    track_game_msg(uid, msg.chat.id, msg.message_id)
    for _ in range(3):
        rv = random.choice(CARD_VALUES)
        rs = random.choice(SUITS)
        try:
            await msg.edit_text(f"🃏 Тянем карту...  {card_name(rv)}{rs}")
        except Exception:
            pass
        await asyncio.sleep(0.16)

    second = random.choice(CARD_VALUES)
    suit2 = random.choice(SUITS)
    won = (second > first) if guess == "higher" else (second < first)
    mult = 2 if won else 0
    result = await resolve_bet(uid, bet, mult, game="card")
    if result is None: return

    if result['won']:
        text = (f"🃏 <b>{card_name(first)} → {card_name(second)}{suit2}</b>\n\n"
                f"✅ x2: <b>+{fmt(result['profit'])}</b>\n"
                f"💰 Баланс: <b>{fmt(result['balance'])}</b>")
    else:
        text = (f"🃏 <b>{card_name(first)} → {card_name(second)}{suit2}</b>\n\n"
                f"❌ <b>-{fmt(bet)}</b>\n"
                f"💰 Баланс: <b>{fmt(result['balance'])}</b>")
    text += levelup_note(result)
    try:
        await msg.edit_text(text, reply_markup=post_game_kb("card", bet), parse_mode="HTML")
    except Exception:
        pass


# ==================== ♠️ BLACKJACK ====================

async def play_blackjack_start(uid, bet, state):
    player = [bj_card()]
    dealer = [bj_card()]
    msg = await bot.send_message(uid, "🃏 <b>Блэкджек</b>\n\nРаздача...", parse_mode="HTML")
    track_game_msg(uid, msg.chat.id, msg.message_id)
    await asyncio.sleep(0.2)

    player.append(bj_card())
    try:
        await msg.edit_text(f"🃏 <b>Блэкджек</b>\n\n"
                            f"👤 Твои: <b>{bj_str(player)}</b> = <b>{bj_value(player)}</b>\n"
                            f"🎩 Дилер: <b>❓ ❓</b>", parse_mode="HTML")
    except Exception:
        pass
    await asyncio.sleep(0.2)

    dealer.append(bj_card())
    await state.set_state(BlackjackGame.playing)
    await state.update_data(player=player, dealer=dealer, bet=bet)

    if bj_value(player) == 21:
        await state.clear()
        await finish_blackjack(msg, uid, player, dealer, bet)
        return
    try:
        await msg.edit_text(bj_table_text(player, dealer, hide_dealer=True),
                            reply_markup=bj_action_kb(), parse_mode="HTML")
    except Exception:
        pass


@dp.callback_query(F.data == "bj:hit", BlackjackGame.playing)
async def bj_hit(callback: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    player = data['player']; dealer = data['dealer']; bet = data['bet']
    player.append(bj_card())
    if bj_value(player) >= 21:
        await state.clear()
        await callback.answer()
        await finish_blackjack(callback.message, callback.from_user.id, player, dealer, bet)
        return
    await state.update_data(player=player)
    try:
        await callback.message.edit_text(bj_table_text(player, dealer, hide_dealer=True),
                                         reply_markup=bj_action_kb(), parse_mode="HTML")
    except Exception:
        pass
    await callback.answer()


@dp.callback_query(F.data == "bj:stand", BlackjackGame.playing)
async def bj_stand(callback: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    await state.clear()
    await callback.answer()
    await finish_blackjack(callback.message, callback.from_user.id,
                           data['player'], data['dealer'], data['bet'])


async def finish_blackjack(msg, uid, player, dealer, bet):
    try:
        await msg.edit_text(bj_table_text(player, dealer, hide_dealer=False), parse_mode="HTML")
    except Exception:
        pass
    await asyncio.sleep(0.2)
    while bj_value(dealer) < 17:
        dealer.append(bj_card())
        try:
            await msg.edit_text(bj_table_text(player, dealer, hide_dealer=False),
                                parse_mode="HTML")
        except Exception:
            pass
        await asyncio.sleep(0.2)

    pv = bj_value(player); dv = bj_value(dealer)
    if pv > 21: mult = 0
    elif dv > 21 or pv > dv: mult = 2
    elif pv == dv: mult = 1
    else: mult = 0

    result = await resolve_bet(uid, bet, mult, game="blackjack")
    if result is None: return

    text = bj_table_text(player, dealer, hide_dealer=False, final=True)
    text += f"\n\n💼 Баланс: <b>{fmt(result['balance'])}</b>"
    text += levelup_note(result)
    try:
        await msg.edit_text(text, reply_markup=post_game_kb("blackjack", bet),
                            parse_mode="HTML")
    except Exception:
        pass


# ==================== STARTUP ====================

async def main():
    await db_init()
    await db_migrate()
    print("🎰 Казино-бот запущено!")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
