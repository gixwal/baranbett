"""\
BARANBET CASINO — Telegram-бот с игровой валютой на aiogram 3.

ВНИМАНИЕ: в боте используются только виртуальные монеты без денежной стоимости.
Нет платежей, пополнений, переводов или вывода денег.

Развёртывание на Bothost:
    1. Загрузите main.py и requirements.txt в корень репозитория/архива.
    2. Укажите главный файл: main.py.
    3. В переменных окружения задайте BOT_TOKEN и ADMIN_IDS.
    4. Данные сохраняются в JSON-файл в постоянной папке /app/data.

Локальный запуск:
    pip install -r requirements.txt
    BOT_TOKEN="ТОКЕН_ОТ_BOTFATHER" python main.py

Создать промокод (только администратор):
    /promo_create CODE 500 100
    где 500 — награда, 100 — количество активаций.

Файл данных casino.json создаётся автоматически.
"""

from __future__ import annotations

import asyncio
import logging
import json
from pathlib import Path
import os
import random
import re
from datetime import datetime, timezone
from typing import Any

from aiogram import Bot, Dispatcher, F, Router, html
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    BotCommand,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
)


# -----------------------------------------------------------------------------
# НАСТРОЙКИ
# -----------------------------------------------------------------------------

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
# Хранилище JSON на стандартной библиотеке Python — отдельная БД не нужна.
# Укажи DATA_PATH=/app/data/casino.json в панели Bothost.
DATA_PATH = os.getenv("DATA_PATH", "/app/data/casino.json").strip()
START_BALANCE = 1_000
MIN_BET = 10
MAX_BET = 100_000

try:
    ADMIN_IDS = {
        int(item.strip())
        for item in os.getenv("ADMIN_IDS", "").split(",")
        if item.strip()
    }
except ValueError:
    ADMIN_IDS = set()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("baran_casino")

router = Router()
db_lock = asyncio.Lock()
_store: dict[str, Any] = {"users": {}, "promos": {}, "promo_uses": []}
user_locks: dict[int, asyncio.Lock] = {}


# -----------------------------------------------------------------------------
# ИГРОВЫЕ ДАННЫЕ
# -----------------------------------------------------------------------------

GAMES: dict[str, dict[str, str]] = {
    "dice": {"name": "🎲 Кости", "description": "Бросок кубика. Выпадет 6 — крупный выигрыш."},
    "darts": {"name": "🎯 Дартс", "description": "Попади в центр мишени."},
    "basket": {"name": "🏀 Баскетбол", "description": "Забрось мяч в кольцо."},
    "football": {"name": "⚽ Футбол", "description": "Забей гол."},
    "bowling": {"name": "🎳 Боулинг", "description": "Попробуй выбить страйк."},
    "slots": {"name": "🎰 Слоты", "description": "Собери одинаковые символы."},
    "coin": {"name": "🪙 Монетка", "description": "Угадай: орёл или решка."},
    "roulette": {"name": "🎡 Рулетка", "description": "Выбери цвет и дождись результата."},
    "guess": {"name": "🔢 Угадай число", "description": "Угадай число от 1 до 3."},
    "blackjack": {"name": "🃏 Блэкджек", "description": "Сравни свои карты с картами дилера."},
    "rps": {"name": "✊ Камень-ножницы-бумага", "description": "Сыграй против бота."},
}

CHOICE_GAMES = {"coin", "roulette", "guess", "rps"}

RANKS: list[tuple[int, str]] = [
    (0, "🌱 Новичок"),
    (500, "🎮 Игрок"),
    (2_500, "⚡ Любитель"),
    (10_000, "💎 Профи"),
    (50_000, "🔥 Хайроллер"),
    (200_000, "👑 Легенда"),
    (1_000_000, "🐐 Император казино"),
]

SLOT_SYMBOLS = ["🍒", "🍋", "🍇", "⭐", "💎", "7️⃣"]
SLOT_WEIGHTS = [30, 25, 20, 14, 8, 3]

WHEEL_PRIZES = [50, 100, 150, 250, 500, 1_000, 2_500]
WHEEL_WEIGHTS = [25, 22, 18, 15, 10, 8, 2]


class GameStates(StatesGroup):
    waiting_bet = State()
    waiting_choice = State()
    waiting_promo = State()


# -----------------------------------------------------------------------------
# КЛАВИАТУРЫ
# -----------------------------------------------------------------------------

main_keyboard = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="🎮 Игры"), KeyboardButton(text="👤 Профиль")],
        [KeyboardButton(text="🏆 Топ игроков"), KeyboardButton(text="🎡 Колесо фортуны")],
        [KeyboardButton(text="🎟 Промокод"), KeyboardButton(text="ℹ️ Помощь")],
    ],
    resize_keyboard=True,
    input_field_placeholder="Выбери действие",
)


def games_keyboard() -> InlineKeyboardMarkup:
    buttons = [
        InlineKeyboardButton(text=GAMES[key]["name"], callback_data=f"game:{key}")
        for key in GAMES
    ]
    rows = [buttons[i : i + 2] for i in range(0, len(buttons), 2)]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def cancel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="✖️ Отмена", callback_data="flow:cancel")]]
    )


def choice_keyboard(game: str) -> InlineKeyboardMarkup:
    if game == "coin":
        items = [("🦅 Орёл", "heads"), ("🌙 Решка", "tails")]
    elif game == "roulette":
        items = [("🔴 Красное", "red"), ("⚫ Чёрное", "black"), ("🟢 Зеро", "green")]
    elif game == "guess":
        items = [("1️⃣", "1"), ("2️⃣", "2"), ("3️⃣", "3")]
    else:
        items = [("✊ Камень", "rock"), ("✌️ Ножницы", "scissors"), ("✋ Бумага", "paper")]

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=label, callback_data=f"choice:{game}:{value}") for label, value in items],
            [InlineKeyboardButton(text="✖️ Отмена", callback_data="flow:cancel")],
        ]
    )


# -----------------------------------------------------------------------------
# ХРАНИЛИЩЕ JSON (только стандартная библиотека Python)
# -----------------------------------------------------------------------------

async def save_store() -> None:
    """Атомарно сохраняет игровые данные в JSON-файл."""
    path = Path(DATA_PATH).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_suffix(path.suffix + ".tmp")
    temp_path.write_text(json.dumps(_store, ensure_ascii=False, indent=2), encoding="utf-8")
    temp_path.replace(path)


async def init_db() -> None:
    """Загружает JSON-хранилище или создаёт новое."""
    global _store
    path = Path(DATA_PATH).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    async with db_lock:
        if path.exists():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    _store = {
                        "users": loaded.get("users", {}),
                        "promos": loaded.get("promos", {}),
                        "promo_uses": loaded.get("promo_uses", []),
                    }
            except (json.JSONDecodeError, OSError):
                logger.exception("Не удалось прочитать файл данных; создаётся новое хранилище")
        await save_store()


async def ensure_user(user_id: int, username: str | None, full_name: str) -> None:
    async with db_lock:
        key = str(user_id)
        if key not in _store["users"]:
            _store["users"][key] = {
                "user_id": user_id, "username": username, "full_name": full_name,
                "balance": START_BALANCE, "total_bet": 0, "wins": 0, "losses": 0,
                "last_wheel": None, "created_at": datetime.now(timezone.utc).isoformat(),
            }
        else:
            _store["users"][key]["username"] = username
            _store["users"][key]["full_name"] = full_name
        await save_store()


async def get_user(user_id: int) -> dict[str, Any] | None:
    async with db_lock:
        row = _store["users"].get(str(user_id))
        return dict(row) if row else None


async def place_bet(user_id: int, amount: int) -> tuple[bool, int]:
    async with db_lock:
        row = _store["users"].get(str(user_id))
        if row is None or int(row["balance"]) < amount:
            return False, int(row["balance"]) if row else 0
        row["balance"] -= amount
        row["total_bet"] += amount
        await save_store()
        return True, int(row["balance"])


async def finish_game(user_id: int, payout: int, result: str) -> int:
    async with db_lock:
        row = _store["users"].get(str(user_id))
        if row is None:
            return 0
        if result == "win":
            row["balance"] += payout
            row["wins"] += 1
        elif result == "loss":
            row["losses"] += 1
        else:
            row["balance"] += payout
        await save_store()
        return int(row["balance"])


async def get_top_users(limit: int = 10) -> list[dict[str, Any]]:
    async with db_lock:
        rows = [dict(row) for row in _store["users"].values()]
        rows.sort(key=lambda row: (int(row.get("balance", 0)), int(row.get("total_bet", 0))), reverse=True)
        return rows[:limit]


async def claim_wheel(user_id: int) -> tuple[bool, int, str | None]:
    today = datetime.now(timezone.utc).date().isoformat()
    prize = random.choices(WHEEL_PRIZES, weights=WHEEL_WEIGHTS, k=1)[0]
    async with db_lock:
        row = _store["users"].get(str(user_id))
        if row is None:
            return False, 0, None
        if row.get("last_wheel") == today:
            return False, 0, today
        row["balance"] += prize
        row["last_wheel"] = today
        await save_store()
        return True, prize, today


async def redeem_promo(user_id: int, raw_code: str) -> tuple[str, int]:
    code = raw_code.strip().upper()
    async with db_lock:
        promo = _store["promos"].get(code)
        if promo is None:
            return "not_found", 0
        if int(promo["uses_left"]) <= 0:
            return "empty", 0
        use_key = f"{user_id}:{code}"
        if use_key in _store["promo_uses"]:
            return "already_used", 0
        user = _store["users"].get(str(user_id))
        if user is None:
            return "not_found", 0
        promo["uses_left"] -= 1
        _store["promo_uses"].append(use_key)
        reward = int(promo["reward"])
        user["balance"] += reward
        await save_store()
        return "ok", reward


async def create_promo(code: str, reward: int, uses: int, admin_id: int) -> bool:
    code = code.strip().upper()
    async with db_lock:
        if code in _store["promos"]:
            return False
        _store["promos"][code] = {
            "reward": reward, "uses_left": uses, "created_by": admin_id,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        await save_store()
        return True


# -----------------------------------------------------------------------------
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
# -----------------------------------------------------------------------------


def get_user_lock(user_id: int) -> asyncio.Lock:
    if user_id not in user_locks:
        user_locks[user_id] = asyncio.Lock()
    return user_locks[user_id]


def get_rank(total_bet: int) -> tuple[str, int | None, int | None]:
    current_index = 0
    for index, (threshold, _title) in enumerate(RANKS):
        if total_bet >= threshold:
            current_index = index
        else:
            break
    title = RANKS[current_index][1]
    if current_index == len(RANKS) - 1:
        return title, None, None
    current_threshold = RANKS[current_index][0]
    next_threshold = RANKS[current_index + 1][0]
    return title, current_threshold, next_threshold


def money(value: int) -> str:
    return f"{value:,}".replace(",", " ")


def display_name(user: dict[str, Any]) -> str:
    if user.get("username"):
        return "@" + html.quote(str(user["username"]))
    return html.quote(str(user.get("full_name") or "Игрок"))


def card_value(cards: list[str]) -> int:
    total = 0
    aces = 0
    for card in cards:
        rank = card[:-1]
        if rank == "A":
            total += 11
            aces += 1
        elif rank in {"K", "Q", "J"}:
            total += 10
        else:
            total += int(rank)
    while total > 21 and aces:
        total -= 10
        aces -= 1
    return total


def draw_card() -> str:
    rank = random.choice(["2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A"])
    suit = random.choice(["♠️", "♥️", "♦️", "♣️"])
    return f"{rank}{suit}"


async def animate_text(message: Message, frames: list[str], delay: float = 0.35) -> None:
    for frame in frames:
        try:
            await message.edit_text(frame)
        except Exception:
            # Если Telegram не принял слишком частое изменение, анимация продолжится.
            pass
        await asyncio.sleep(delay)


async def finish_and_report(
    message: Message,
    user_id: int,
    bet: int,
    payout: int,
    result: str,
    description: str,
) -> None:
    balance = await finish_game(user_id, payout, result)
    if result == "win":
        outcome = f"✅ <b>Выигрыш!</b> Возврат: <b>{money(payout)}</b> монет."
    elif result == "push":
        outcome = f"🤝 <b>Ничья!</b> Ставка <b>{money(bet)}</b> возвращена."
    else:
        outcome = f"❌ <b>Не повезло.</b> Ставка <b>{money(bet)}</b> потеряна."
    await message.answer(
        f"{description}\n\n{outcome}\n"
        f"💰 Баланс: <b>{money(balance)}</b> монет.",
        reply_markup=main_keyboard,
    )


async def start_game(message: Message, state: FSMContext, game: str) -> None:
    if game not in GAMES:
        return
    await state.clear()
    await state.set_state(GameStates.waiting_bet)
    await state.update_data(game=game)
    await message.answer(
        f"{GAMES[game]['name']}\n{GAMES[game]['description']}\n\n"
        f"Введи ставку от <b>{MIN_BET}</b> до <b>{money(MAX_BET)}</b> монет.",
        reply_markup=cancel_keyboard(),
    )


async def run_telegram_dice(message: Message, user_id: int, game: str, bet: int) -> None:
    config = {
        "dice": ("🎲", {6: (4, "Кубик показал 6!" )}),
        "darts": ("🎯", {6: (5, "Попадание точно в центр!"), 5: (2, "Отличный бросок!" )}),
        "basket": ("🏀", {5: (3, "Мяч в кольце!"), 4: (1, "Почти! Ставка возвращена." )}),
        "football": ("⚽", {5: (3, "ГОЛ! Отличный удар!"), 4: (1, "Удар в створ. Ставка возвращена." )}),
        "bowling": ("🎳", {6: (4, "СТРАЙК! Все кегли сбиты!"), 5: (2, "Хороший бросок!" )}),
    }
    emoji, payouts = config[game]
    async with get_user_lock(user_id):
        success, balance_after_bet = await place_bet(user_id, bet)
        if not success:
            await message.answer("❌ Недостаточно монет для этой ставки.", reply_markup=main_keyboard)
            return
        intro = await message.answer(f"{GAMES[game]['name']}\n🎯 Ставка: {money(bet)} монет. Бросаем...")
        try:
            dice_message = await message.answer_dice(emoji=emoji)
            await asyncio.sleep(2.2)
            value = dice_message.dice.value if dice_message.dice else 0
            if value in payouts:
                multiplier, description = payouts[value]
                payout = bet * multiplier
                result = "push" if payout == bet else "win"
            else:
                payout = 0
                result = "loss"
                description = f"Выпало значение {value}. В этот раз без выигрыша."
            try:
                await intro.delete()
            except Exception:
                pass
            await finish_and_report(message, user_id, bet, payout, result, description)
        except Exception:
            # Если отправить анимацию не удалось, возвращаем поставленные монеты.
            await finish_game(user_id, bet, "push")
            logger.exception("Ошибка игры с Telegram Dice")
            await message.answer("Не удалось запустить анимацию. Ставка возвращена.", reply_markup=main_keyboard)


async def run_slots(message: Message, user_id: int, bet: int) -> None:
    async with get_user_lock(user_id):
        success, _ = await place_bet(user_id, bet)
        if not success:
            await message.answer("❌ Недостаточно монет для этой ставки.", reply_markup=main_keyboard)
            return
        spin = await message.answer("🎰 Запускаем барабаны...\n[ ❔ | ❔ | ❔ ]")
        for _ in range(5):
            reels = [random.choice(SLOT_SYMBOLS) for _ in range(3)]
            try:
                await spin.edit_text(f"🎰 Барабаны крутятся...\n[ {' | '.join(reels)} ]")
            except Exception:
                pass
            await asyncio.sleep(0.45)

        reels = random.choices(SLOT_SYMBOLS, weights=SLOT_WEIGHTS, k=3)
        if reels == ["7️⃣", "7️⃣", "7️⃣"]:
            multiplier, description = 20, "🎉 ДЖЕКПОТ! Три семёрки!"
        elif reels == ["💎", "💎", "💎"]:
            multiplier, description = 10, "💎 Три бриллианта!"
        elif reels[0] == reels[1] == reels[2]:
            multiplier, description = 6, "🔥 Три одинаковых символа!"
        elif len(set(reels)) == 2:
            multiplier, description = 2, "✨ Два символа совпали!"
        else:
            multiplier, description = 0, "В этот раз комбинация не совпала."
        try:
            await spin.edit_text(f"🎰 Результат:\n[ {' | '.join(reels)} ]")
        except Exception:
            pass
        payout = bet * multiplier
        result = "win" if payout > bet else ("push" if payout == bet else "loss")
        await finish_and_report(message, user_id, bet, payout, result, description)


async def run_blackjack(message: Message, user_id: int, bet: int) -> None:
    async with get_user_lock(user_id):
        success, _ = await place_bet(user_id, bet)
        if not success:
            await message.answer("❌ Недостаточно монет для этой ставки.", reply_markup=main_keyboard)
            return
        table = await message.answer("🃏 Блэкджек\nРаздаём карты...")
        await asyncio.sleep(0.6)
        player_cards = [draw_card(), draw_card()]
        dealer_cards = [draw_card(), draw_card()]
        player_total = card_value(player_cards)
        dealer_total = card_value(dealer_cards)
        while dealer_total < 17:
            dealer_cards.append(draw_card())
            dealer_total = card_value(dealer_cards)
        await asyncio.sleep(0.7)
        if player_total > 21:
            payout, result, description = 0, "loss", "Перебор! У тебя больше 21."
        elif dealer_total > 21 or player_total > dealer_total:
            multiplier = 3 if player_total == 21 and len(player_cards) == 2 else 2
            payout, result = bet * multiplier, "win"
            description = "Ты победил дилера!"
        elif player_total == dealer_total:
            payout, result, description = bet, "push", "Ничья с дилером."
        else:
            payout, result, description = 0, "loss", "Дилер набрал больше очков."
        try:
            await table.edit_text(
                "🃏 <b>Блэкджек — результат</b>\n\n"
                f"Твои карты: {' '.join(player_cards)} = <b>{player_total}</b>\n"
                f"Карты дилера: {' '.join(dealer_cards)} = <b>{dealer_total}</b>"
            )
        except Exception:
            pass
        await finish_and_report(message, user_id, bet, payout, result, description)


async def run_choice_game(
    message: Message, user_id: int, game: str, choice: str, bet: int
) -> None:
    async with get_user_lock(user_id):
        success, _ = await place_bet(user_id, bet)
        if not success:
            await message.answer("❌ На балансе недостаточно монет.", reply_markup=main_keyboard)
            return

        if game == "coin":
            flip = await message.answer("🪙 Подбрасываем монету...")
            for frame in ["🪙", "🔄", "🪙", "🔄", "🪙"]:
                try:
                    await flip.edit_text(f"Монета в воздухе {frame}")
                except Exception:
                    pass
                await asyncio.sleep(0.3)
            outcome = random.choice(["heads", "tails"])
            label = "орёл 🦅" if outcome == "heads" else "решка 🌙"
            won = choice == outcome
            description = f"Монета показала: {label}."
            payout = bet * 2 if won else 0

        elif game == "roulette":
            spin = await message.answer("🎡 Рулетка вращается...")
            for frame in ["🔴 ⚫ 🟢 ⚫ 🔴", "⚫ 🟢 🔴 ⚫ 🟢", "🟢 🔴 ⚫ 🟢 🔴", "🔴 ⚫ 🟢 🔴 ⚫"]:
                try:
                    await spin.edit_text(f"🎡 {frame}")
                except Exception:
                    pass
                await asyncio.sleep(0.35)
            number = random.randint(0, 36)
            if number == 0:
                color = "green"
                color_label = "🟢 ЗЕРО"
            elif number in {1, 3, 5, 7, 9, 12, 14, 16, 18, 19, 21, 23, 25, 27, 30, 32, 34, 36}:
                color = "red"
                color_label = "🔴 КРАСНОЕ"
            else:
                color = "black"
                color_label = "⚫ ЧЁРНОЕ"
            won = choice == color
            payout = bet * (14 if color == "green" else 2) if won else 0
            description = f"Выпало <b>{number}</b> — {color_label}."

        elif game == "guess":
            draw = await message.answer("🔢 Выбираем число...")
            for frame in ["1️⃣   2️⃣   3️⃣", "🔢   🔢   🔢", "❔   ❔   ❔"]:
                try:
                    await draw.edit_text(frame)
                except Exception:
                    pass
                await asyncio.sleep(0.3)
            outcome = str(random.randint(1, 3))
            won = choice == outcome
            payout = bet * 3 if won else 0
            description = f"Загаданное число: <b>{outcome}</b>. Твой выбор: {choice}."

        else:  # rock-paper-scissors
            bot_choice = random.choice(["rock", "scissors", "paper"])
            icons = {"rock": "✊ Камень", "scissors": "✌️ Ножницы", "paper": "✋ Бумага"}
            beats = {"rock": "scissors", "scissors": "paper", "paper": "rock"}
            if choice == bot_choice:
                payout, result = bet, "push"
                description = f"Ты: {icons[choice]}. Бот: {icons[bot_choice]}. Ничья!"
            elif beats[choice] == bot_choice:
                payout, result = bet * 2, "win"
                description = f"Ты: {icons[choice]}. Бот: {icons[bot_choice]}. Ты победил!"
            else:
                payout, result = 0, "loss"
                description = f"Ты: {icons[choice]}. Бот: {icons[bot_choice]}. Победил бот."
            await finish_and_report(message, user_id, bet, payout, result, description)
            return

        result = "win" if payout > bet else ("push" if payout == bet else "loss")
        await finish_and_report(message, user_id, bet, payout, result, description)


# -----------------------------------------------------------------------------
# ОСНОВНЫЕ КОМАНДЫ
# -----------------------------------------------------------------------------

@router.message(CommandStart())
async def command_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    user = message.from_user
    await ensure_user(user.id, user.username, user.full_name)
    row = await get_user(user.id)
    balance = int(row["balance"]) if row else START_BALANCE
    await message.answer(
        "🎰 <b>Добро пожаловать в BARANBET CASINO!</b>\n\n"
        "Здесь тебя ждут мини-игры, таблица лидеров, звания и ежедневное колесо.\n"
        "На старте ты получаешь виртуальные монеты. Они не имеют денежной стоимости.\n\n"
        f"💰 Твой баланс: <b>{money(balance)}</b> монет.\n\n"
        "Нажми «🎮 Игры», чтобы выбрать игру.",
        reply_markup=main_keyboard,
    )


@router.message(Command("help"))
@router.message(F.text == "ℹ️ Помощь")
async def command_help(message: Message) -> None:
    await message.answer(
        "<b>Как играть</b>\n\n"
        "🎮 Игры — выбрать игру и сделать ставку.\n"
        "👤 Профиль — баланс, статистика и звание.\n"
        "🏆 Топ игроков — рейтинг по балансу.\n"
        "🎡 Колесо фортуны — бесплатный ежедневный приз.\n"
        "🎟 Промокод — активировать код и получить монеты.\n\n"
        f"Минимальная ставка: {MIN_BET}. Максимальная: {money(MAX_BET)} монет.\n"
        "Звания повышаются за общий объём ставок.\n\n"
        "Это развлекательная игра на виртуальную валюту: реальные деньги не используются.",
        reply_markup=main_keyboard,
    )


@router.message(Command("games"))
@router.message(F.text == "🎮 Игры")
async def command_games(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("🎮 <b>Выбери игру:</b>", reply_markup=games_keyboard())


@router.callback_query(F.data.startswith("game:"))
async def callback_game(call: CallbackQuery, state: FSMContext) -> None:
    if not call.message:
        await call.answer()
        return
    game = call.data.split(":", 1)[1]
    await call.answer()
    await start_game(call.message, state, game)


@router.message(StateFilter(GameStates.waiting_bet))
async def process_bet(message: Message, state: FSMContext) -> None:
    raw_text = (message.text or "").strip()
    if raw_text.lower() == "/cancel":
        await state.clear()
        await message.answer("Ввод ставки отменён.", reply_markup=main_keyboard)
        return
    if raw_text in {"👤 Профиль", "🏆 Топ игроков", "🎡 Колесо фортуны", "🎟 Промокод", "ℹ️ Помощь"}:
        await state.clear()
        await message.answer("Ввод ставки отменён. Нажми нужную кнопку ещё раз.", reply_markup=main_keyboard)
        return
    text = raw_text.replace(" ", "")
    if not text.isdigit():
        await message.answer("Введи ставку целым числом, например: <b>100</b>.", reply_markup=cancel_keyboard())
        return
    bet = int(text)
    if bet < MIN_BET or bet > MAX_BET:
        await message.answer(
            f"Ставка должна быть от {MIN_BET} до {money(MAX_BET)} монет.",
            reply_markup=cancel_keyboard(),
        )
        return
    data = await state.get_data()
    game = data.get("game")
    user_row = await get_user(message.from_user.id)
    if not user_row or int(user_row["balance"]) < bet:
        balance = int(user_row["balance"]) if user_row else 0
        await message.answer(f"Недостаточно монет. Твой баланс: <b>{money(balance)}</b>.", reply_markup=main_keyboard)
        await state.clear()
        return

    if game in CHOICE_GAMES:
        await state.update_data(bet=bet)
        await state.set_state(GameStates.waiting_choice)
        await message.answer(
            f"Ставка: <b>{money(bet)}</b> монет. Теперь сделай выбор:",
            reply_markup=choice_keyboard(game),
        )
        return

    await state.clear()
    if game == "slots":
        await run_slots(message, message.from_user.id, bet)
    elif game == "blackjack":
        await run_blackjack(message, message.from_user.id, bet)
    elif game in {"dice", "darts", "basket", "football", "bowling"}:
        await run_telegram_dice(message, message.from_user.id, game, bet)
    else:
        await message.answer("Эта игра временно недоступна.", reply_markup=main_keyboard)


@router.callback_query(F.data.startswith("choice:"), StateFilter(GameStates.waiting_choice))
async def callback_choice(call: CallbackQuery, state: FSMContext) -> None:
    if not call.message:
        await call.answer()
        return
    _prefix, game, choice = call.data.split(":", 2)
    data = await state.get_data()
    saved_game = data.get("game")
    bet = int(data.get("bet", 0))
    if game != saved_game or bet < MIN_BET:
        await call.answer("Игра уже завершена. Начни заново.", show_alert=True)
        await state.clear()
        return
    await call.answer()
    await state.clear()
    await run_choice_game(call.message, call.from_user.id, game, choice, bet)


@router.callback_query(F.data == "flow:cancel")
async def callback_cancel(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await call.answer("Действие отменено")
    if call.message:
        await call.message.answer("Окей, возвращаемся в меню.", reply_markup=main_keyboard)


# -----------------------------------------------------------------------------
# ПРОФИЛЬ И РЕЙТИНГ
# -----------------------------------------------------------------------------

@router.message(Command("profile"))
@router.message(F.text == "👤 Профиль")
async def command_profile(message: Message) -> None:
    row = await get_user(message.from_user.id)
    if not row:
        await ensure_user(message.from_user.id, message.from_user.username, message.from_user.full_name)
        row = await get_user(message.from_user.id)
    if not row:
        await message.answer("Не удалось загрузить профиль.")
        return
    total_bet = int(row["total_bet"])
    rank, current_threshold, next_threshold = get_rank(total_bet)
    if next_threshold is None:
        progress = "Максимальное звание достигнуто!"
    else:
        left = max(0, next_threshold - total_bet)
        progress = f"До следующего звания: <b>{money(left)}</b> ставок."
    await message.answer(
        "👤 <b>ТВОЙ ПРОФИЛЬ</b>\n\n"
        f"Игрок: {display_name(row)}\n"
        f"🆔 ID: <code>{message.from_user.id}</code>\n"
        f"💰 Баланс: <b>{money(int(row['balance']))}</b> монет\n"
        f"🏅 Звание: <b>{rank}</b>\n"
        f"📊 Всего поставлено: <b>{money(total_bet)}</b>\n"
        f"✅ Побед: <b>{int(row['wins'])}</b>\n"
        f"❌ Поражений: <b>{int(row['losses'])}</b>\n\n"
        f"{progress}",
        reply_markup=main_keyboard,
    )


@router.message(Command("top"))
@router.message(F.text == "🏆 Топ игроков")
async def command_top(message: Message) -> None:
    users = await get_top_users(10)
    if not users:
        await message.answer("Пока в рейтинге никого нет.")
        return
    medals = ["🥇", "🥈", "🥉"]
    lines = ["🏆 <b>ТОП-10 ИГРОКОВ ПО БАЛАНСУ</b>", ""]
    for index, user in enumerate(users, start=1):
        medal = medals[index - 1] if index <= 3 else f"{index}."
        rank, _, _ = get_rank(int(user["total_bet"]))
        lines.append(
            f"{medal} {display_name(user)} — <b>{money(int(user['balance']))}</b> монет\n"
            f"   <i>{rank}</i>"
        )
    lines.append("\nРейтинг обновляется после каждой игры и награды.")
    await message.answer("\n".join(lines), reply_markup=main_keyboard)


# -----------------------------------------------------------------------------
# ЕЖЕДНЕВНОЕ КОЛЕСО ФОРТУНЫ
# -----------------------------------------------------------------------------

@router.message(Command("wheel"))
@router.message(F.text == "🎡 Колесо фортуны")
async def command_wheel(message: Message) -> None:
    user = message.from_user
    await ensure_user(user.id, user.username, user.full_name)
    today = datetime.now(timezone.utc).date().isoformat()
    row = await get_user(user.id)
    if row and row.get("last_wheel") == today:
        await message.answer("🎡 Ты уже крутил колесо сегодня. Возвращайся после 00:00 UTC.", reply_markup=main_keyboard)
        return

    animation = await message.answer("🎡 <b>Колесо фортуны запускается...</b>")
    preview = [50, 250, 100, 500, 150, 1_000, 2_500]
    for i in range(6):
        prize = preview[i % len(preview)]
        try:
            await animation.edit_text(f"🎡 Колесо вращается...\n\n✨ На кону: <b>{money(prize)}</b> монет")
        except Exception:
            pass
        await asyncio.sleep(0.35)

    claimed, prize, _ = await claim_wheel(user.id)
    if not claimed:
        try:
            await animation.edit_text("🎡 Сегодняшняя попытка уже использована. Возвращайся завтра!")
        except Exception:
            await message.answer("Ты уже использовал ежедневное колесо сегодня.")
        return
    try:
        await animation.edit_text(
            f"🎉 <b>Колесо остановилось!</b>\n\n"
            f"Выпало: <b>{money(prize)}</b> монет.\n"
            "Награда зачислена на баланс!"
        )
    except Exception:
        await message.answer(f"🎉 Ты выиграл {money(prize)} монет на колесе!")
    current = await get_user(user.id)
    if current:
        await message.answer(f"💰 Текущий баланс: <b>{money(int(current['balance']))}</b> монет.", reply_markup=main_keyboard)


# -----------------------------------------------------------------------------
# ПРОМОКОДЫ
# -----------------------------------------------------------------------------

@router.message(Command("promo"))
async def command_promo(message: Message, state: FSMContext) -> None:
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) == 2:
        await activate_promo(message, parts[1])
        return
    await state.set_state(GameStates.waiting_promo)
    await message.answer("🎟 Введи промокод одним сообщением:", reply_markup=cancel_keyboard())


@router.message(F.text == "🎟 Промокод")
async def button_promo(message: Message, state: FSMContext) -> None:
    await state.set_state(GameStates.waiting_promo)
    await message.answer("🎟 Введи промокод одним сообщением:", reply_markup=cancel_keyboard())


@router.message(StateFilter(GameStates.waiting_promo))
async def process_promo(message: Message, state: FSMContext) -> None:
    code = (message.text or "").strip()
    if code.lower() == "/cancel":
        await state.clear()
        await message.answer("Ввод промокода отменён.", reply_markup=main_keyboard)
        return
    if code in {"👤 Профиль", "🏆 Топ игроков", "🎡 Колесо фортуны", "🎮 Игры", "ℹ️ Помощь"}:
        await state.clear()
        await message.answer("Ввод промокода отменён. Нажми нужную кнопку ещё раз.", reply_markup=main_keyboard)
        return
    await state.clear()
    if not re.fullmatch(r"[A-Za-z0-9_-]{3,32}", code):
        await message.answer("Промокод должен содержать от 3 до 32 символов: латинские буквы, цифры, дефис или подчёркивание.", reply_markup=main_keyboard)
        return
    await activate_promo(message, code)


async def activate_promo(message: Message, code: str) -> None:
    await ensure_user(message.from_user.id, message.from_user.username, message.from_user.full_name)
    status, reward = await redeem_promo(message.from_user.id, code)
    messages = {
        "not_found": "❌ Такого промокода нет.",
        "empty": "❌ Все активации этого промокода уже использованы.",
        "already_used": "⚠️ Ты уже активировал этот промокод.",
        "ok": f"🎉 Промокод активирован! На баланс начислено <b>{money(reward)}</b> монет.",
    }
    await message.answer(messages[status], reply_markup=main_keyboard)


@router.message(Command("promo_create"))
async def command_create_promo(message: Message) -> None:
    if message.from_user.id not in ADMIN_IDS:
        await message.answer("⛔ Эта команда доступна только администраторам.")
        return
    parts = (message.text or "").split()
    if len(parts) != 4:
        await message.answer("Формат: <code>/promo_create CODE REWARD USES</code>\nПример: <code>/promo_create BARAN500 500 100</code>")
        return
    _, raw_code, raw_reward, raw_uses = parts
    code = raw_code.upper()
    if not re.fullmatch(r"[A-Z0-9_-]{3,32}", code):
        await message.answer("Код: от 3 до 32 символов — латинские буквы, цифры, дефис или подчёркивание.")
        return
    if not raw_reward.isdigit() or not raw_uses.isdigit():
        await message.answer("Награда и количество активаций должны быть целыми числами.")
        return
    reward, uses = int(raw_reward), int(raw_uses)
    if not (1 <= reward <= 1_000_000 and 1 <= uses <= 1_000_000):
        await message.answer("Награда и количество активаций должны быть от 1 до 1 000 000.")
        return
    created = await create_promo(code, reward, uses, message.from_user.id)
    if not created:
        await message.answer("Промокод с таким названием уже существует.")
        return
    await message.answer(
        f"✅ Промокод <code>{html.quote(code)}</code> создан.\n"
        f"Награда: <b>{money(reward)}</b> монет.\nАктиваций: <b>{money(uses)}</b>."
    )


# -----------------------------------------------------------------------------
# БАЛАНС И ПРОЧИЕ КОМАНДЫ
# -----------------------------------------------------------------------------

@router.message(Command("balance"))
async def command_balance(message: Message) -> None:
    row = await get_user(message.from_user.id)
    if not row:
        await ensure_user(message.from_user.id, message.from_user.username, message.from_user.full_name)
        row = await get_user(message.from_user.id)
    balance = int(row["balance"]) if row else 0
    await message.answer(f"💰 Твой баланс: <b>{money(balance)}</b> виртуальных монет.", reply_markup=main_keyboard)


@router.message(Command("cancel"))
async def command_cancel(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("Действие отменено.", reply_markup=main_keyboard)


@router.message()
async def fallback(message: Message) -> None:
    await message.answer("Не понял команду. Используй кнопки меню или /help.", reply_markup=main_keyboard)


# -----------------------------------------------------------------------------
# ЗАПУСК
# -----------------------------------------------------------------------------

async def main() -> None:
    if not BOT_TOKEN:
        raise RuntimeError(
            "Не задан BOT_TOKEN. Добавь переменную BOT_TOKEN в настройках Bothost."
        )

    logger.info("Инициализация BARANBET CASINO; файл данных: %s", DATA_PATH)
    await init_db()
    bot = Bot(
        token=BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)

    await bot.set_my_commands(
        [
            BotCommand(command="start", description="Запустить бота"),
            BotCommand(command="games", description="Список игр"),
            BotCommand(command="profile", description="Мой профиль"),
            BotCommand(command="top", description="Топ игроков"),
            BotCommand(command="wheel", description="Ежедневное колесо"),
            BotCommand(command="promo", description="Активировать промокод"),
            BotCommand(command="balance", description="Мой баланс"),
            BotCommand(command="help", description="Помощь"),
            BotCommand(command="cancel", description="Отменить действие"),
        ]
    )

    logger.info("BARANBET CASINO запущен; режим long polling")
    try:
        # Polling подходит для стандартного запуска Telegram-бота на Bothost.
        # start_polling автоматически снимает ранее установленный webhook.
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Бот остановлен")
