import asyncio
import html
import logging
import math
import os
import random
import time
from datetime import datetime, timezone
from typing import Any

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    User,
)

# ============================================================
#  VIRTUAL CASINO BOT — aiogram 3, memory-only, no database
#  All balances are play-money. No deposits or cash withdrawals.
# ============================================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
log = logging.getLogger("virtual_casino")

TOKEN = (
    os.getenv("BOT_TOKEN")
    or os.getenv("TELEGRAM_BOT_TOKEN")
    or os.getenv("TOKEN")
    or ""
).strip()
ADMIN_IDS = {
    int(item.strip())
    for item in os.getenv("ADMIN_IDS", "").split(",")
    if item.strip().isdigit()
}
START_BALANCE = 1_000
BET_PRESETS = (10, 25, 50, 100, 250)

router = Router()
dp = Dispatcher()
dp.include_router(router)

# Everything below lives only in RAM. It is cleared when the process restarts.
USERS: dict[int, dict[str, Any]] = {}
PROMO_CODES: dict[str, dict[str, Any]] = {}
WAITING_FOR_PROMO: set[int] = set()
MINES_GAMES: dict[int, dict[str, Any]] = {}
BLACKJACK_GAMES: dict[int, dict[str, Any]] = {}
LUCKY_JET_GAMES: dict[int, dict[str, Any]] = {}
BUSY_USERS: set[int] = set()

RANKS = [
    (0, "🎟 Новичок"),
    (100, "🥉 Бронза"),
    (500, "🥈 Серебро"),
    (2_000, "🥇 Золото"),
    (10_000, "💎 Платина"),
    (50_000, "👑 Алмаз"),
    (150_000, "🌌 Легенда"),
]

MAIN_MENU = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="🎮 Играть"), KeyboardButton(text="👤 Профиль")],
        [KeyboardButton(text="🏆 Рейтинг"), KeyboardButton(text="🎡 Бонус дня")],
        [KeyboardButton(text="🎁 Промокод"), KeyboardButton(text="❔ Помощь")],
    ],
    resize_keyboard=True,
    input_field_placeholder="Выбери раздел казино…",
)

GAMES = {
    "dice": ("🎲 Кости", "Бросок кубика Telegram"),
    "darts": ("🎯 Дартс", "Попади в мишень"),
    "bowling": ("🎳 Боулинг", "Сбей кегли"),
    "football": ("⚽ Футбол", "Попробуй забить гол"),
    "basketball": ("🏀 Баскетбол", "Бросок в корзину"),
    "slots": ("🎰 Слоты", "Крутящийся слот Telegram"),
    "coin": ("🪙 Монетка", "Угадай сторону монеты"),
    "roulette": ("🎡 Рулетка", "Выбери цвет и крути колесо"),
    "blackjack": ("🃏 Блэкджек", "Набери 21, не перебрав"),
    "mines": ("💣 Мины", "Открывай клетки и забирай выигрыш"),
    "luckyjet": ("🚀 Lucky Jet", "Забирай выигрыш до того, как ракета исчезнет"),
}

DICE_GAMES = {
    "dice": {
        "emoji": "🎲",
        "title": "Кости",
        "multiplier": lambda value: 4.8 if value == 6 else 1.0 if value == 5 else 0.0,
        "hint": "6 = x4.8 · 5 = возврат x1 · остальные значения — проигрыш",
    },
    "darts": {
        "emoji": "🎯",
        "title": "Дартс",
        "multiplier": lambda value: 4.8 if value == 6 else 1.0 if value == 5 else 0.0,
        "hint": "6 = x4.8 · 5 = возврат x1 · остальные значения — проигрыш",
    },
    "bowling": {
        "emoji": "🎳",
        "title": "Боулинг",
        "multiplier": lambda value: 4.5 if value == 6 else 1.2 if value == 5 else 0.0,
        "hint": "Страйк = x4.5 · спэр = x1.2 · иначе ставка проигрывает",
    },
    "football": {
        "emoji": "⚽",
        "title": "Футбол",
        "multiplier": lambda value: 3.5 if value == 5 else 1.25 if value == 4 else 0.0,
        "hint": "Гол = x3.5 · опасный момент = x1.25 · иначе проигрыш",
    },
    "basketball": {
        "emoji": "🏀",
        "title": "Баскетбол",
        "multiplier": lambda value: 3.5 if value == 5 else 1.25 if value == 4 else 0.0,
        "hint": "Попадание = x3.5 · близкий бросок = x1.25 · иначе проигрыш",
    },
    "slots": {
        "emoji": "🎰",
        "title": "Слоты",
        "multiplier": lambda value: (
            12.0 if value == 64 else 5.0 if value >= 60 else
            2.5 if value >= 52 else 1.25 if value >= 45 else 0.0
        ),
        "hint": "Комбинации: x1.25 / x2.5 / x5 · джекпот x12",
    },
}


# Outcome betting is offered for every Telegram dice game except slots.
# Payout multipliers are gross returns (stake included), calibrated to roughly
# 90% theoretical return under uniform outcome assumptions.
OUTCOME_OPTIONS: dict[str, tuple[tuple[str, str, tuple[int, ...], float], ...]] = {
    "dice": tuple(
        [(f"n{i}", f"Выпадет {i}", (i,), 5.40) for i in range(1, 7)]
        + [
            ("low", "Малое · 1–3", (1, 2, 3), 1.80),
            ("high", "Большое · 4–6", (4, 5, 6), 1.80),
            ("even", "Чётное", (2, 4, 6), 1.80),
            ("odd", "Нечётное", (1, 3, 5), 1.80),
        ]
    ),
    "darts": tuple(
        [(f"n{i}", f"Выпадет {i}", (i,), 5.40) for i in range(1, 7)]
        + [
            ("low", "Малое · 1–3", (1, 2, 3), 1.80),
            ("high", "Большое · 4–6", (4, 5, 6), 1.80),
            ("even", "Чётное", (2, 4, 6), 1.80),
            ("odd", "Нечётное", (1, 3, 5), 1.80),
        ]
    ),
    "bowling": tuple(
        [(f"n{i}", f"Выпадет {i}", (i,), 5.40) for i in range(1, 7)]
        + [
            ("low", "Малое · 1–3", (1, 2, 3), 1.80),
            ("high", "Большое · 4–6", (4, 5, 6), 1.80),
            ("even", "Чётное", (2, 4, 6), 1.80),
            ("odd", "Нечётное", (1, 3, 5), 1.80),
        ]
    ),
    "football": tuple(
        [(f"n{i}", f"Выпадет {i}", (i,), 4.50) for i in range(1, 6)]
        + [
            ("first", "Диапазон 1–2", (1, 2), 2.25),
            ("middle", "Диапазон 3–4", (3, 4), 2.25),
            ("even", "Чётное · 2, 4", (2, 4), 2.25),
            ("odd", "Нечётное · 1, 3, 5", (1, 3, 5), 1.50),
        ]
    ),
    "basketball": tuple(
        [(f"n{i}", f"Выпадет {i}", (i,), 4.50) for i in range(1, 6)]
        + [
            ("first", "Диапазон 1–2", (1, 2), 2.25),
            ("middle", "Диапазон 3–4", (3, 4), 2.25),
            ("even", "Чётное · 2, 4", (2, 4), 2.25),
            ("odd", "Нечётное · 1, 3, 5", (1, 3, 5), 1.50),
        ]
    ),
}

LUCKY_JET_GROWTH = 0.14  # exponential multiplier growth per second
LUCKY_JET_TICK = 1.0     # Telegram message refresh interval

MINES_MULTIPLIERS = (1.43, 2.28, 3.99, 7.98, 19.95, 79.80)


def utc_today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def money(value: int | float) -> str:
    return f"{int(value):,}".replace(",", " ")


def safe_name(user: User) -> str:
    return html.escape(user.full_name or user.username or f"Игрок {user.id}")


def get_player(user: User) -> dict[str, Any]:
    player = USERS.get(user.id)
    if player is None:
        player = {
            "id": user.id,
            "name": user.full_name or user.username or f"Игрок {user.id}",
            "username": user.username,
            "coins": START_BALANCE,
            "wagered": 0,
            "wins": 0,
            "draws": 0,
            "losses": 0,
            "games": 0,
            "last_wheel": None,
            "claimed_promos": set(),
        }
        USERS[user.id] = player
    else:
        player["name"] = user.full_name or user.username or player["name"]
        player["username"] = user.username
    return player


def get_rank(wagered: int) -> tuple[int, str, int | None, str | None]:
    current_index = 0
    for index, (threshold, _name) in enumerate(RANKS):
        if wagered >= threshold:
            current_index = index
    current_threshold, current_name = RANKS[current_index]
    if current_index + 1 < len(RANKS):
        next_threshold, next_name = RANKS[current_index + 1]
        return current_index, current_name, next_threshold, next_name
    return current_index, current_name, None, None


def bet_keyboard(slug: str, balance: int, outcome: str | None = None) -> InlineKeyboardMarkup:
    rows = []
    available = [amount for amount in BET_PRESETS if amount <= balance]
    if balance >= 500:
        available.append(500)
    if balance >= 1_000:
        available.append(1_000)
    available = sorted(set(available))
    row = []
    outcome_key = outcome or "-"
    for amount in available:
        row.append(InlineKeyboardButton(
            text=f"{money(amount)} 🪙",
            callback_data=f"bet:{slug}:{outcome_key}:{amount}",
        ))
        if len(row) == 3:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    if not rows:
        rows = [[InlineKeyboardButton(text="Нет доступной ставки", callback_data="noop")]]
    rows.append([InlineKeyboardButton(text="‹ К списку игр", callback_data="nav:games")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def games_keyboard() -> InlineKeyboardMarkup:
    rows = []
    items = list(GAMES.items())
    for i in range(0, len(items), 2):
        row = []
        for slug, (title, _desc) in items[i:i + 2]:
            row.append(InlineKeyboardButton(text=title, callback_data=f"game:{slug}"))
        rows.append(row)
    rows.append([
        InlineKeyboardButton(text="👤 Профиль", callback_data="nav:profile"),
        InlineKeyboardButton(text="🏠 Меню", callback_data="nav:menu"),
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def pick_keyboard(kind: str) -> InlineKeyboardMarkup:
    if kind == "coin":
        rows = [[
            InlineKeyboardButton(text="🌕 Орёл", callback_data="pick:coin:heads"),
            InlineKeyboardButton(text="🌑 Решка", callback_data="pick:coin:tails"),
        ]]
    else:
        rows = [
            [
                InlineKeyboardButton(text="🔴 Красное", callback_data="pick:roulette:red"),
                InlineKeyboardButton(text="⚫ Чёрное", callback_data="pick:roulette:black"),
            ],
            [
                InlineKeyboardButton(text="🟢 Зеро", callback_data="pick:roulette:green"),
                InlineKeyboardButton(text="⚖️ Чётное", callback_data="pick:roulette:even"),
                InlineKeyboardButton(text="⚖️ Нечётное", callback_data="pick:roulette:odd"),
            ],
            [
                InlineKeyboardButton(text="1–18", callback_data="pick:roulette:low"),
                InlineKeyboardButton(text="19–36", callback_data="pick:roulette:high"),
            ],
            [
                InlineKeyboardButton(text="1-я дюжина", callback_data="pick:roulette:d1"),
                InlineKeyboardButton(text="2-я дюжина", callback_data="pick:roulette:d2"),
                InlineKeyboardButton(text="3-я дюжина", callback_data="pick:roulette:d3"),
            ],
            [
                InlineKeyboardButton(text="Колонка 1", callback_data="pick:roulette:c1"),
                InlineKeyboardButton(text="Колонка 2", callback_data="pick:roulette:c2"),
                InlineKeyboardButton(text="Колонка 3", callback_data="pick:roulette:c3"),
            ],
            [InlineKeyboardButton(text="🎯 Поставить на число 0–36", callback_data="pick:roulette:numbers")],
        ]
    rows.append([InlineKeyboardButton(text="‹ К списку игр", callback_data="nav:games")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def outcome_keyboard(slug: str) -> InlineKeyboardMarkup:
    options = OUTCOME_OPTIONS[slug]
    rows: list[list[InlineKeyboardButton]] = []
    for index in range(0, len(options), 2):
        pair = options[index:index + 2]
        rows.append([
            InlineKeyboardButton(
                text=f"{label} · x{multiplier:g}",
                callback_data=f"outcome:{slug}:{key}",
            )
            for key, label, _values, multiplier in pair
        ])
    rows.append([InlineKeyboardButton(text="‹ К списку игр", callback_data="nav:games")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def roulette_number_keyboard() -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    numbers = list(range(37))
    for index in range(0, len(numbers), 4):
        row = []
        for number in numbers[index:index + 4]:
            color = "🟢" if number == 0 else "🔴" if roulette_color(number) == "red" else "⚫"
            row.append(InlineKeyboardButton(text=f"{color} {number}", callback_data=f"rnum:{number}"))
        rows.append(row)
    rows.append([InlineKeyboardButton(text="‹ Назад к ставкам", callback_data="pick:roulette:back")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def roulette_choice_label(choice: str) -> str:
    labels = {
        "red": "🔴 Красное", "black": "⚫ Чёрное", "green": "🟢 Зеро",
        "even": "⚖️ Чётное", "odd": "⚖️ Нечётное", "low": "1–18",
        "high": "19–36", "d1": "1-я дюжина", "d2": "2-я дюжина",
        "d3": "3-я дюжина", "c1": "Колонка 1", "c2": "Колонка 2",
        "c3": "Колонка 3",
    }
    if choice.startswith("n") and choice[1:].isdigit():
        return f"🎯 Число {choice[1:]}"
    return labels.get(choice, choice)


def roulette_multiplier(choice: str, number: int) -> float:
    color = roulette_color(number)
    won = False
    if choice in ("red", "black", "green"):
        won = color == choice
    elif choice == "even":
        won = number != 0 and number % 2 == 0
    elif choice == "odd":
        won = number % 2 == 1
    elif choice == "low":
        won = 1 <= number <= 18
    elif choice == "high":
        won = 19 <= number <= 36
    elif choice in ("d1", "d2", "d3"):
        dozen = int(choice[1])
        won = (dozen - 1) * 12 < number <= dozen * 12
    elif choice in ("c1", "c2", "c3"):
        column = int(choice[1])
        won = number != 0 and number % 3 == column % 3
    elif choice.startswith("n") and choice[1:].isdigit():
        won = number == int(choice[1:])
    if not won:
        return 0.0
    if choice in ("green",) or choice.startswith("n"):
        return 36.0
    if choice.startswith("d") or choice.startswith("c"):
        return 3.0
    return 2.0


def post_game_keyboard(slug: str) -> InlineKeyboardMarkup:
    if slug.startswith("coin_"):
        replay_slug = "coin"
    elif slug.startswith("roulette_"):
        replay_slug = "roulette"
    else:
        replay_slug = slug
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔁 Сыграть ещё", callback_data=f"replay:{replay_slug}")],
        [
            InlineKeyboardButton(text="🎮 Все игры", callback_data="nav:games"),
            InlineKeyboardButton(text="👤 Профиль", callback_data="nav:profile"),
        ],
    ])


async def clear_inline_keyboard(message: Message) -> None:
    try:
        await message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass


def player_has_active_game(user_id: int) -> bool:
    return (
        user_id in MINES_GAMES
        or user_id in BLACKJACK_GAMES
        or user_id in LUCKY_JET_GAMES
        or user_id in BUSY_USERS
    )


async def send_profile(message: Message, user: User) -> None:
    player = get_player(user)
    _idx, rank_name, next_threshold, next_name = get_rank(player["wagered"])
    if next_threshold is None:
        progress = "🏆 Максимальное звание открыто!"
    else:
        remaining = max(0, next_threshold - player["wagered"])
        current_threshold = RANKS[_idx][0]
        span = max(1, next_threshold - current_threshold)
        fraction = min(1.0, max(0.0, (player["wagered"] - current_threshold) / span))
        filled = int(fraction * 10)
        progress_bar = "▰" * filled + "▱" * (10 - filled)
        progress = (
            f"{progress_bar} <b>{fraction * 100:.0f}%</b>\n"
            f"До звания {next_name}: ещё <b>{money(remaining)} 🪙</b> ставок"
        )
    total_games = player["games"]
    win_rate = (player["wins"] / total_games * 100) if total_games else 0
    text = (
        "👤 <b>ТВОЙ ПРОФИЛЬ</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"Игрок: <b>{safe_name(user)}</b>\n"
        f"🪙 Баланс: <b>{money(player['coins'])}</b>\n"
        f"🏅 Звание: <b>{rank_name}</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"🎯 Всего ставок: <b>{money(player['wagered'])} 🪙</b>\n"
        f"🎮 Сыграно: <b>{total_games}</b>\n"
        f"✅ Побед: <b>{player['wins']}</b>  ·  🤝 Ничьих: <b>{player.get('draws', 0)}</b>\n"
        f"❌ Поражений: <b>{player['losses']}</b>\n"
        f"📈 Доля побед: <b>{win_rate:.1f}%</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"{progress}\n\n"
        "<i>Звание растёт вместе с общей суммой ставок.</i>"
    )
    await message.answer(text, reply_markup=MAIN_MENU)


async def send_top(message: Message) -> None:
    if not USERS:
        await message.answer("🏆 <b>РЕЙТИНГ ИГРОКОВ</b>\n\nПока игроков нет. Стань первым!", reply_markup=MAIN_MENU)
        return
    top = sorted(USERS.values(), key=lambda item: (item["coins"], item["wagered"]), reverse=True)[:10]
    lines = ["🏆 <b>РЕЙТИНГ ИГРОКОВ</b>", "━━━━━━━━━━━━━━━━━━", "<i>Сортировка по балансу</i>", ""]
    medals = ("🥇", "🥈", "🥉")
    for position, player in enumerate(top, start=1):
        marker = medals[position - 1] if position <= 3 else f"<b>{position:02d}.</b>"
        name = html.escape(player["name"])
        _idx, rank_name, _next, _next_name = get_rank(player["wagered"])
        lines.append(f"{marker} {name}  ·  <b>{money(player['coins'])} 🪙</b>")
        lines.append(f"     <i>{rank_name}</i>")
    await message.answer("\n".join(lines), reply_markup=MAIN_MENU)


async def ask_game(message: Message, user: User, slug: str) -> None:
    player = get_player(user)
    if player_has_active_game(user.id):
        await message.answer("⏳ Сначала заверши текущую игру.", reply_markup=MAIN_MENU)
        return
    if slug == "coin":
        await message.answer(
            "🪙 <b>МОНЕТКА</b>\n━━━━━━━━━━━━━━━━━━\n"
            "Выбери сторону монеты, затем размер ставки.\n"
            "Угадал — получаешь возврат <b>x1.9</b>.",
            reply_markup=pick_keyboard("coin"),
        )
        return
    if slug == "roulette":
        await message.answer(
            "🎡 <b>ЕВРОПЕЙСКАЯ РУЛЕТКА</b>\n━━━━━━━━━━━━━━━━━━\n"
            "🔴 Красное / ⚫ чёрное / чёт / нечёт / 1–18 / 19–36 — <b>x2</b>.\n"
            "1-я, 2-я или 3-я дюжина и колонки — <b>x3</b>.\n"
            "🟢 Зеро или точное число 0–36 — <b>x36</b>.\n\n"
            "Выбери тип ставки:",
            reply_markup=pick_keyboard("roulette"),
        )
        return
    if slug == "luckyjet":
        await message.answer(
            "🚀 <b>LUCKY JET</b>\n━━━━━━━━━━━━━━━━━━\n"
            "Ракета стартует с <b>x1.00</b>, а множитель растёт каждую секунду.\n"
            "Нажми «Забрать» в любой момент, чтобы зафиксировать текущий возврат.\n"
            "💥 Если ракета исчезнет раньше — ставка сгорит. После раунда покажу, на каком x произошёл краш.\n\n"
            f"🪙 Доступно: <b>{money(player['coins'])}</b>\nВыбери размер ставки:",
            reply_markup=bet_keyboard(slug, player["coins"]),
        )
        return
    if slug in OUTCOME_OPTIONS:
        await message.answer(
            f"{GAMES[slug][0]}\n━━━━━━━━━━━━━━━━━━\n"
            "Сначала выбери вариант исхода. После этого укажи размер ставки.\n"
            "Коэффициент указан как общий возврат вместе со ставкой.",
            reply_markup=outcome_keyboard(slug),
        )
        return
    title, description = GAMES[slug]
    hint = DICE_GAMES[slug]["hint"] if slug in DICE_GAMES else description
    text = (
        f"{title}\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"{description}.\n"
        f"📌 {hint}\n\n"
        f"🪙 Доступно: <b>{money(player['coins'])}</b>\n"
        "Выбери размер ставки:"
    )
    await message.answer(text, reply_markup=bet_keyboard(slug, player["coins"]))


async def animate(message: Message, frames: list[str], delay: float = 0.45) -> Message:
    animation_message = await message.answer(frames[0])
    for frame in frames[1:]:
        await asyncio.sleep(delay)
        try:
            await animation_message.edit_text(frame)
        except Exception:
            # Telegram may reject an identical frame; continue the game.
            pass
    return animation_message


def settle(player: dict[str, Any], bet: int, payout: int) -> None:
    player["games"] += 1
    if payout > 0:
        player["coins"] += payout
    if payout > bet:
        player["wins"] += 1
    elif payout == bet and payout > 0:
        player["draws"] = player.get("draws", 0) + 1
    else:
        player["losses"] += 1


def roulette_color(number: int) -> str:
    if number == 0:
        return "green"
    # European roulette red numbers.
    red_numbers = {
        1, 3, 5, 7, 9, 12, 14, 16, 18,
        19, 21, 23, 25, 27, 30, 32, 34, 36,
    }
    return "red" if number in red_numbers else "black"


async def start_bet(callback: CallbackQuery, slug: str, bet: int, outcome: str | None = None) -> None:
    user = callback.from_user
    player = get_player(user)
    if player_has_active_game(user.id):
        await callback.answer("Сначала заверши текущую игру.", show_alert=True)
        return
    if bet <= 0 or bet > player["coins"]:
        await callback.answer("Недостаточно монет для этой ставки.", show_alert=True)
        return
    if slug in OUTCOME_OPTIONS:
        valid_outcomes = {item[0] for item in OUTCOME_OPTIONS[slug]}
        if outcome not in valid_outcomes:
            await callback.answer("Сначала выбери вариант исхода.", show_alert=True)
            return
    elif outcome is not None:
        await callback.answer("Для этой игры такой вариант ставки недоступен.", show_alert=True)
        return

    # Reserve the player before the first await to prevent double taps from
    # starting two rounds and deducting the balance twice.
    BUSY_USERS.add(user.id)
    try:
        await callback.answer()
    except Exception:
        BUSY_USERS.discard(user.id)
        raise
    await clear_inline_keyboard(callback.message)
    player["coins"] -= bet
    player["wagered"] += bet
    settled = False
    try:
        chat_id = callback.message.chat.id
        if slug in DICE_GAMES:
            game = DICE_GAMES[slug]
            await callback.message.answer(f"{game['title']} · ставка {money(bet)} 🪙")
            dice_message = await callback.bot.send_dice(chat_id=chat_id, emoji=game["emoji"])
            value = dice_message.dice.value if dice_message.dice else 0
            if slug in OUTCOME_OPTIONS:
                selected = next(
                    (item for item in OUTCOME_OPTIONS[slug] if item[0] == outcome),
                    None,
                )
                multiplier = selected[3] if selected and value in selected[2] else 0.0
                choice_label = selected[1] if selected else "неизвестный исход"
            else:
                # Slots intentionally keep their original one-button game flow.
                selected = None
                multiplier = game["multiplier"](value)
                choice_label = "комбинация слотов"
            payout = int(bet * multiplier)
            settle(player, bet, payout)
            settled = True
            if payout > bet:
                result = (
                    f"🎉 Выпало <b>{value}</b> — ставка сыграла!\n"
                    f"Выбор: <b>{choice_label}</b> · коэффициент x{multiplier:g}\n"
                    f"Чистый выигрыш: <b>+{money(payout - bet)} 🪙</b>"
                )
            else:
                result = (
                    f"😕 Выпало <b>{value}</b>. Вариант «{choice_label}» не сыграл.\n"
                    f"Ставка {money(bet)} 🪙 проиграна."
                )
            await callback.message.answer(
                f"🎮 <b>{game['title'].upper()} — РЕЗУЛЬТАТ</b>\n━━━━━━━━━━━━━━━━━━\n"
                f"{result}\n🪙 Баланс: <b>{money(player['coins'])}</b>",
                reply_markup=post_game_keyboard(slug),
            )
            return

        if slug == "coin_heads" or slug == "coin_tails":
            chosen = "heads" if slug.endswith("heads") else "tails"
            frames = ["🪙 Подбрасываем монету…", "🪙   ⬆️", "🪙       ⬆️", "🌕  /  🌑"]
            animation_message = await animate(callback.message, frames, 0.35)
            result_side = random.choice(("heads", "tails"))
            won = result_side == chosen
            payout = int(bet * 1.9) if won else 0
            settle(player, bet, payout)
            settled = True
            side_name = "Орёл 🌕" if result_side == "heads" else "Решка 🌑"
            coin_result = (
                f"🎉 Ты угадал! Чистый выигрыш: +{money(payout - bet)} 🪙 (возврат x1.9)"
                if won else "😕 Не угадал. Ставка проиграна."
            )
            await animation_message.edit_text(
                f"🪙 Выпало: <b>{side_name}</b>\n"
                f"{coin_result}\n"
                f"Баланс: <b>{money(player['coins'])} 🪙</b>",
                reply_markup=post_game_keyboard(slug),
            )
            return

        if slug.startswith("roulette_"):
            chosen = slug.split("_", 1)[1]
            frames = [
                "🎡 <b>РУЛЕТКА ЗАПУСКАЕТСЯ…</b>\n⚪ 🔴 ⚫ 🟢 ⚫ 🔴",
                "🎡 <b>КОЛЕСО ВРАЩАЕТСЯ…</b>\n🔴 ⚫ 🟢 ⚫ 🔴 ⚫",
                "🎡 <b>КОЛЕСО ЗАМЕДЛЯЕТСЯ…</b>\n⚫ 🟢 ⚫ 🔴 ⚫ 🔴",
                "🎡 <b>СТОП!</b>\n🔴 ⚫ 🟢 ⚫ 🔴 ⚫",
            ]
            animation_message = await animate(callback.message, frames, 0.40)
            number = random.randint(0, 36)
            actual_color = roulette_color(number)
            multiplier = roulette_multiplier(chosen, number)
            payout = int(bet * multiplier)
            settle(player, bet, payout)
            settled = True
            color_label = {"red": "🔴 Красное", "black": "⚫ Чёрное", "green": "🟢 Зеро"}[actual_color]
            if payout > bet:
                result_line = (
                    f"🎉 Ставка сыграла! Коэффициент x{multiplier:g}.\n"
                    f"Возврат: <b>{money(payout)} 🪙</b> · чистый выигрыш +{money(payout - bet)} 🪙"
                )
            else:
                result_line = "😕 Ставка не сыграла. Монеты проиграны."
            await animation_message.edit_text(
                f"🎡 <b>РЕЗУЛЬТАТ РУЛЕТКИ</b>\n━━━━━━━━━━━━━━━━━━\n"
                f"Выпало: <b>{number}</b> — {color_label}\n"
                f"Твоя ставка: <b>{roulette_choice_label(chosen)}</b>\n"
                f"{result_line}\n🪙 Баланс: <b>{money(player['coins'])}</b>",
                reply_markup=post_game_keyboard(slug),
            )
            return

        if slug == "luckyjet":
            crash_at = max(1.0, math.floor((0.99 / max(random.random(), 1e-12)) * 100) / 100)
            crash_at = min(crash_at, 1000.0)
            game_message = await callback.message.answer(
                "🚀 <b>LUCKY JET</b>\n━━━━━━━━━━━━━━━━━━\n"
                f"Ставка: <b>{money(bet)} 🪙</b>\n"
                "Ракета стартовала: <b>x1.00</b>\n\n"
                "Коэффициент растёт в реальном времени. Нажми «Забрать», чтобы зафиксировать возврат.\n"
                "⚠️ Ракета может исчезнуть на любом множителе — тогда ставка сгорит.",
                reply_markup=lucky_jet_keyboard(1.00),
            )
            state = {
                "bet": bet,
                "crash_at": crash_at,
                "started_at": time.monotonic(),
                "chat_id": chat_id,
                "message_id": game_message.message_id,
                "lock": asyncio.Lock(),
                "task": None,
                "status": "running",
            }
            LUCKY_JET_GAMES[user.id] = state
            state["task"] = asyncio.create_task(run_lucky_jet(callback.bot, user.id))
            return

        if slug == "mines":
            bombs = set(random.sample(range(9), 3))
            MINES_GAMES[user.id] = {
                "bet": bet,
                "bombs": bombs,
                "safe": set(),
                "message_id": None,
            }
            keyboard = mines_keyboard(set())
            game_message = await callback.message.answer(
                f"💣 <b>МИНЫ</b>\n━━━━━━━━━━━━━━━━━━\n"
                f"Ставка: <b>{money(bet)} 🪙</b>\n"
                "На поле 6 💎 и 3 💣. Открывай безопасные клетки, чтобы повышать множитель.\n"
                "Забирай выигрыш в любой момент — риск растёт с каждым ходом.",
                reply_markup=keyboard,
            )
            MINES_GAMES[user.id]["message_id"] = game_message.message_id
            return

        if slug == "blackjack":
            deck = make_deck()
            random.shuffle(deck)
            game_state = {
                "bet": bet,
                "deck": deck,
                "player": [deck.pop(), deck.pop()],
                "dealer": [deck.pop(), deck.pop()],
            }
            BLACKJACK_GAMES[user.id] = game_state
            await show_blackjack(callback.message, user.id, first=True)
            return

        # Unknown slug: refund below.
        raise ValueError(f"Unknown game: {slug}")
    except Exception:
        log.exception("Game failed for user %s", user.id)
        MINES_GAMES.pop(user.id, None)
        BLACKJACK_GAMES.pop(user.id, None)
        jet_state = LUCKY_JET_GAMES.pop(user.id, None)
        if jet_state and jet_state.get("task"):
            jet_state["task"].cancel()
        if not settled:
            player["coins"] += bet
            player["wagered"] = max(0, player["wagered"] - bet)
            error_text = "⚠️ Не получилось запустить игру. Ставка возвращена, попробуй ещё раз."
        else:
            error_text = "⚠️ Игра была рассчитана, но не удалось отправить результат. Проверь баланс в профиле."
        try:
            await callback.message.answer(error_text, reply_markup=MAIN_MENU)
        except Exception:
            pass
    finally:
        BUSY_USERS.discard(user.id)


def lucky_jet_multiplier(started_at: float) -> float:
    elapsed = max(0.0, time.monotonic() - started_at)
    return round(math.exp(LUCKY_JET_GROWTH * elapsed), 2)


def lucky_jet_keyboard(multiplier: float) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text=f"💸 Забрать x{multiplier:.2f}",
            callback_data="jet:cash",
        )
    ]])


async def run_lucky_jet(bot: Bot, user_id: int) -> None:
    """Refresh the live multiplier and settle the round when the rocket crashes."""
    while True:
        await asyncio.sleep(LUCKY_JET_TICK)
        state = LUCKY_JET_GAMES.get(user_id)
        if not state:
            return
        async with state["lock"]:
            if state.get("status") != "running" or LUCKY_JET_GAMES.get(user_id) is not state:
                return
            multiplier = lucky_jet_multiplier(state["started_at"])
            if multiplier >= state["crash_at"]:
                state["status"] = "crashed"
                LUCKY_JET_GAMES.pop(user_id, None)
                player = USERS[user_id]
                settle(player, state["bet"], 0)
                text = (
                    "💥 <b>РАКЕТА ИСЧЕЗЛА!</b>\n"
                    "━━━━━━━━━━━━━━━━━━\n"
                    f"Краш на: <b>x{state['crash_at']:.2f}</b>\n"
                    f"Ставка <b>{money(state['bet'])} 🪙</b> сгорела.\n"
                    f"Максимум этого раунда: <b>x{state['crash_at']:.2f}</b>\n"
                    f"Баланс: <b>{money(player['coins'])} 🪙</b>"
                )
                try:
                    await bot.edit_message_text(
                        text,
                        chat_id=state["chat_id"],
                        message_id=state["message_id"],
                        reply_markup=post_game_keyboard("luckyjet"),
                    )
                except Exception:
                    log.exception("Could not publish Lucky Jet crash result for user %s", user_id)
                return

            try:
                await bot.edit_message_text(
                    "🚀 <b>LUCKY JET</b>\n"
                    "━━━━━━━━━━━━━━━━━━\n"
                    f"Текущий множитель: <b>x{multiplier:.2f}</b>\n"
                    f"Твой потенциальный возврат: <b>{money(state['bet'] * multiplier)} 🪙</b>\n\n"
                    "Нажми кнопку ниже в любой момент, чтобы забрать выигрыш.\n"
                    "⚠️ Если ракета исчезнет раньше — ставка сгорит.",
                    chat_id=state["chat_id"],
                    message_id=state["message_id"],
                    reply_markup=lucky_jet_keyboard(multiplier),
                )
            except Exception:
                # A temporary Telegram edit error should not change the game outcome.
                log.warning("Lucky Jet live update failed for user %s", user_id, exc_info=True)


@router.callback_query(F.data == "jet:cash")
async def lucky_jet_cashout(callback: CallbackQuery) -> None:
    user_id = callback.from_user.id
    state = LUCKY_JET_GAMES.get(user_id)
    if not state:
        await callback.answer("Этот раунд уже завершён.", show_alert=True)
        return

    async with state["lock"]:
        if state.get("status") != "running" or LUCKY_JET_GAMES.get(user_id) is not state:
            await callback.answer("Этот раунд уже завершён.", show_alert=True)
            return

        current_multiplier = lucky_jet_multiplier(state["started_at"])
        player = USERS[user_id]
        if current_multiplier >= state["crash_at"]:
            state["status"] = "crashed"
            LUCKY_JET_GAMES.pop(user_id, None)
            settle(player, state["bet"], 0)
            result_text = (
                "💥 <b>НЕ УСПЕЛ!</b> Ракета исчезла до фиксации выигрыша.\n"
                f"Краш на: <b>x{state['crash_at']:.2f}</b>. Ставка сгорела.\n"
                f"Максимум этого раунда: <b>x{state['crash_at']:.2f}</b>\n"
                f"Баланс: <b>{money(player['coins'])} 🪙</b>"
            )
            lost = True
        else:
            state["status"] = "cashed_out"
            LUCKY_JET_GAMES.pop(user_id, None)
            payout = int(state["bet"] * current_multiplier)
            settle(player, state["bet"], payout)
            result_text = (
                "🛬 <b>ВЫИГРЫШ ЗАФИКСИРОВАН!</b>\n"
                "━━━━━━━━━━━━━━━━━━\n"
                f"Ты забрал на: <b>x{current_multiplier:.2f}</b>\n"
                f"Возврат: <b>{money(payout)} 🪙</b>\n"
                f"Чистый выигрыш: <b>+{money(payout - state['bet'])} 🪙</b>\n"
                f"Ракета в итоге могла подняться до: <b>x{state['crash_at']:.2f}</b>\n"
                f"Баланс: <b>{money(player['coins'])} 🪙</b>"
            )
            lost = False

    await callback.answer("Ставка сгорела." if lost else f"Выигрыш зафиксирован на x{current_multiplier:.2f}!")
    task = state.get("task")
    if task and not task.done():
        task.cancel()
    try:
        await callback.message.edit_text(
            result_text,
            reply_markup=post_game_keyboard("luckyjet"),
        )
    except Exception:
        log.exception("Could not publish Lucky Jet cashout for user %s", user_id)


def mines_keyboard(safe_cells: set[int]) -> InlineKeyboardMarkup:
    rows = []
    for row_start in (0, 3, 6):
        row = []
        for cell in range(row_start, row_start + 3):
            label = "💎" if cell in safe_cells else "⬜"
            row.append(InlineKeyboardButton(text=label, callback_data=f"mine:{cell}"))
        rows.append(row)
    rows.append([InlineKeyboardButton(text="💰 Забрать выигрыш", callback_data="mine:cash")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def finish_mines(callback: CallbackQuery, user_id: int, payout: int, text: str) -> None:
    state = MINES_GAMES.pop(user_id, None)
    if not state:
        await callback.answer("Эта игра уже завершена.", show_alert=True)
        return
    player = USERS[user_id]
    settle(player, state["bet"], payout)
    await callback.answer()
    try:
        await callback.message.edit_text(
            f"{text}\n🪙 Баланс: <b>{money(player['coins'])}</b>",
            reply_markup=None,
        )
    except Exception:
        pass
    await callback.message.answer(
        "Что сыграем дальше?",
        reply_markup=post_game_keyboard("mines"),
    )


@router.callback_query(F.data.startswith("mine:"))
async def mines_callback(callback: CallbackQuery) -> None:
    user_id = callback.from_user.id
    state = MINES_GAMES.get(user_id)
    if not state:
        await callback.answer("Активной игры нет.", show_alert=True)
        return
    action = callback.data.split(":", 1)[1]
    if action == "cash":
        count = len(state["safe"])
        if count == 0:
            await callback.answer("Сначала открой хотя бы одну клетку.", show_alert=True)
            return
        multiplier = MINES_MULTIPLIERS[count - 1]
        payout = int(state["bet"] * multiplier)
        await finish_mines(
            callback,
            user_id,
            payout,
            f"💰 Ты забрал выигрыш! Открыто безопасных клеток: <b>{count}</b>\n"
            f"Множитель: <b>x{multiplier:.2f}</b> · Возврат: <b>{money(payout)} 🪙</b>\n"
            f"Чистый выигрыш: <b>+{money(payout - state['bet'])} 🪙</b>",
        )
        return

    try:
        cell = int(action)
    except ValueError:
        await callback.answer("Некорректная клетка.", show_alert=True)
        return
    if cell < 0 or cell > 8 or cell in state["safe"]:
        await callback.answer("Эта клетка уже открыта.", show_alert=True)
        return
    if cell in state["bombs"]:
        player = USERS[user_id]
        bet = state["bet"]
        await callback.answer("Бум! Ты попал на мину.", show_alert=True)
        MINES_GAMES.pop(user_id, None)
        settle(player, bet, 0)
        revealed = []
        for i in range(9):
            if i in state["bombs"]:
                label = "💣"
            elif i in state["safe"]:
                label = "💎"
            else:
                label = "⬜"
            revealed.append(InlineKeyboardButton(text=label, callback_data="noop"))
        rows = [revealed[:3], revealed[3:6], revealed[6:9]]
        try:
            await callback.message.edit_text(
                f"💥 <b>МИНА!</b> Ставка {money(bet)} 🪙 проиграна.\n"
                f"🪙 Баланс: <b>{money(player['coins'])}</b>",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
            )
        except Exception:
            pass
        await callback.message.answer("Раунд завершён. Выбирай следующий шаг:", reply_markup=post_game_keyboard("mines"))
        return

    state["safe"].add(cell)
    await callback.answer("Безопасно! 💎")
    count = len(state["safe"])
    if count >= 6:
        multiplier = MINES_MULTIPLIERS[count - 1]
        payout = int(state["bet"] * multiplier)
        await finish_mines(
            callback,
            user_id,
            payout,
            f"🏆 Все безопасные клетки найдены! Множитель x{multiplier:.2f}.\n"
            f"Возврат: <b>{money(payout)} 🪙</b>",
        )
        return
    multiplier = MINES_MULTIPLIERS[count - 1]
    await clear_inline_keyboard(callback.message)
    await callback.message.answer(
        f"💣 <b>МИНЫ · ХОД {count}</b>\n━━━━━━━━━━━━━━━━━━\n"
        f"Открыто безопасных клеток: <b>{count}/6</b>\n"
        f"Текущий возврат: <b>x{multiplier:.2f}</b>\n"
        f"Забрать сейчас: <b>{money(int(state['bet'] * multiplier))} 🪙</b>\n\n"
        "Поле ниже — выбери следующую клетку или забери выигрыш.",
        reply_markup=mines_keyboard(state["safe"]),
    )


# ---------------------------- Blackjack ----------------------------

SUITS = ("♠️", "♥️", "♦️", "♣️")
RANKS_CARDS = ("2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A")


def make_deck() -> list[tuple[str, str]]:
    return [(rank, suit) for suit in SUITS for rank in RANKS_CARDS]


def hand_value(hand: list[tuple[str, str]]) -> int:
    total = 0
    aces = 0
    for rank, _suit in hand:
        if rank in ("J", "Q", "K"):
            total += 10
        elif rank == "A":
            total += 11
            aces += 1
        else:
            total += int(rank)
    while total > 21 and aces:
        total -= 10
        aces -= 1
    return total


def format_hand(hand: list[tuple[str, str]]) -> str:
    return "  ".join(f"{rank}{suit}" for rank, suit in hand)


def blackjack_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="➕ Ещё карту", callback_data="bj:hit"),
        InlineKeyboardButton(text="🛑 Хватит", callback_data="bj:stand"),
    ]])


async def show_blackjack(message: Message, user_id: int, first: bool = False) -> None:
    state = BLACKJACK_GAMES.get(user_id)
    if not state:
        return
    p_total = hand_value(state["player"])
    d_total = hand_value(state["dealer"])
    text = (
        f"🃏 <b>БЛЭКДЖЕК</b>  ·  ставка <b>{money(state['bet'])} 🪙</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"🙋 Твои карты: <b>{format_hand(state['player'])}</b>  ·  <b>{p_total}</b>\n"
        f"🎩 Дилер: <b>{state['dealer'][0][0]}{state['dealer'][0][1]}  ❔</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "Выбери действие ниже."
    )
    await message.answer(text, reply_markup=blackjack_keyboard())


async def settle_blackjack(callback: CallbackQuery, user_id: int, result: str, multiplier: float) -> None:
    state = BLACKJACK_GAMES.pop(user_id, None)
    if not state:
        await callback.answer("Эта игра уже завершена.", show_alert=True)
        return
    player = USERS[user_id]
    payout = int(state["bet"] * multiplier)
    settle(player, state["bet"], payout)
    await callback.answer()
    p_hand = format_hand(state["player"])
    d_hand = format_hand(state["dealer"])
    p_total = hand_value(state["player"])
    d_total = hand_value(state["dealer"])
    await callback.message.edit_text(
        f"🃏 <b>БЛЭКДЖЕК · РЕЗУЛЬТАТ</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"🙋 Ты: {p_hand} = <b>{p_total}</b>\n"
        f"🎩 Дилер: {d_hand} = <b>{d_total}</b>\n\n"
        f"{result}\n"
        f"{'Возврат: ' + money(payout) + ' 🪙' if payout else 'Ставка проиграна.'}\n"
        f"🪙 Баланс: <b>{money(player['coins'])}</b>",
        reply_markup=None,
    )
    await callback.message.answer("Раунд завершён. Что дальше?", reply_markup=post_game_keyboard("blackjack"))


@router.callback_query(F.data.startswith("bj:"))
async def blackjack_callback(callback: CallbackQuery) -> None:
    user_id = callback.from_user.id
    state = BLACKJACK_GAMES.get(user_id)
    if not state:
        await callback.answer("Активной игры нет.", show_alert=True)
        return
    action = callback.data.split(":", 1)[1]
    if action == "hit":
        state["player"].append(state["deck"].pop())
        total = hand_value(state["player"])
        if total > 21:
            await settle_blackjack(callback, user_id, "💥 Перебор! Ты проиграл.", 0)
        elif total == 21:
            await blackjack_stand(callback)
        else:
            await callback.answer("Карта получена.")
            await clear_inline_keyboard(callback.message)
            await show_blackjack(callback.message, user_id, first=False)
    elif action == "stand":
        await blackjack_stand(callback)
    else:
        await callback.answer("Неизвестное действие.")


async def blackjack_stand(callback: CallbackQuery) -> None:
    user_id = callback.from_user.id
    state = BLACKJACK_GAMES.get(user_id)
    if not state:
        await callback.answer("Игра уже завершена.", show_alert=True)
        return
    while hand_value(state["dealer"]) < 17:
        state["dealer"].append(state["deck"].pop())
    player_total = hand_value(state["player"])
    dealer_total = hand_value(state["dealer"])
    player_natural = len(state["player"]) == 2 and player_total == 21
    dealer_natural = len(state["dealer"]) == 2 and dealer_total == 21
    if player_total > 21:
        result, multiplier = "💥 Перебор! Ты проиграл.", 0
    elif dealer_total > 21 or player_total > dealer_total:
        result, multiplier = "🎉 Ты победил!", 2.5 if player_natural else 2.0
    elif player_total == dealer_total:
        result, multiplier = "🤝 Ничья. Ставка возвращена.", 1.0
    else:
        result, multiplier = "😕 Дилер победил.", 0
    await settle_blackjack(callback, user_id, result, multiplier)


# ---------------------------- Wheel & promo ----------------------------

async def daily_wheel(message: Message, user: User) -> None:
    player = get_player(user)
    today = utc_today()
    if player["last_wheel"] == today:
        await message.answer(
            "🎡 <b>БОНУС ДНЯ УЖЕ ПОЛУЧЕН</b>\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "Следующее бесплатное вращение — после 00:00 UTC.",
            reply_markup=MAIN_MENU,
        )
        return
    player["last_wheel"] = today
    prizes = [50, 75, 100, 150, 250, 500, 1_000, 2_500]
    weights = [25, 22, 18, 14, 10, 7, 3, 1]
    prize = random.choices(prizes, weights=weights, k=1)[0]
    frames = [
        "🎡 <b>Колесо фортуны</b>\n⬜⬜⬜⬜⬜⬜⬜",
        "🎡 <b>Колесо крутится…</b>\n🟨⬜⬜⬜⬜⬜⬜",
        "🎡 <b>Колесо крутится…</b>\n⬜🟨⬜⬜⬜⬜⬜",
        "🎡 <b>Колесо замедляется…</b>\n⬜⬜🟨⬜⬜⬜⬜",
        "🎡 <b>Останавливаем…</b>\n⬜⬜⬜🟨⬜⬜⬜",
        "🎡 <b>Почти!</b>\n⬜⬜⬜⬜🟨⬜⬜",
    ]
    animation_message = await animate(message, frames, 0.38)
    player["coins"] += prize
    await animation_message.edit_text(
        f"🎉 <b>ТВОЙ ПРИЗ: {money(prize)} 🪙</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"Новый баланс: <b>{money(player['coins'])} 🪙</b>\n"
        "Следующее вращение — после 00:00 UTC.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🎮 Перейти к играм", callback_data="nav:games")
        ]]),
    )


def redeem_promo(user: User, code: str) -> tuple[bool, str]:
    player = get_player(user)
    normalized = code.strip().upper()
    promo = PROMO_CODES.get(normalized)
    if not promo:
        return False, "❌ Такого промокода нет или он уже отключён."
    if normalized in player["claimed_promos"]:
        return False, "❌ Ты уже активировал этот промокод."
    if promo["uses_left"] <= 0:
        return False, "❌ Лимит активаций промокода исчерпан."
    promo["uses_left"] -= 1
    player["claimed_promos"].add(normalized)
    player["coins"] += promo["reward"]
    return True, f"🎁 Промокод активирован! Начислено <b>{money(promo['reward'])} 🪙</b>.\nБаланс: <b>{money(player['coins'])} 🪙</b>"


# ---------------------------- Commands & messages ----------------------------

@router.message(CommandStart())
async def cmd_start(message: Message) -> None:
    player = get_player(message.from_user)
    await message.answer(
        "✨ <b>ДОБРО ПОЖАЛОВАТЬ В LUCKY CLUB</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"Твой стартовый баланс: <b>{money(player['coins'])} 🪙</b>\n\n"
        "🎮 11 игр на выбор\n"
        "🏅 Звания за активность\n"
        "🎡 Ежедневный бонус\n"
        "🏆 Рейтинг игроков\n\n"
        "Выбирай раздел в меню и начинай игру.\n"
        "<i>Все монеты виртуальные, без денежных ставок и вывода средств.</i>",
        reply_markup=MAIN_MENU,
    )


@router.message(Command("help"))
@router.message(F.text.in_({"❔ Помощь", "ℹ️ Помощь"}))
async def cmd_help(message: Message) -> None:
    await message.answer(
        "❔ <b>ЦЕНТР ПОМОЩИ</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "🎮 <b>Игры</b> — выбери одну из 11 игр и установи ставку.\n"
        "👤 <b>Профиль</b> — баланс, статистика, победы и звание.\n"
        "🏆 <b>Рейтинг</b> — игроки с наибольшим балансом.\n"
        "🎡 <b>Бонус дня</b> — бесплатное вращение раз в сутки (UTC).\n"
        "🎁 <b>Промокод</b> — введи действующий код, чтобы получить монеты.\n\n"
        "Каждый новый игрок получает <b>1 000 🪙</b>. Звания открываются за общую сумму ставок.\n\n"
        "⚠️ Монеты игровые: пополнение и вывод реальных денег не предусмотрены.",
        reply_markup=MAIN_MENU,
    )


@router.message(Command("promo"))
async def cmd_create_promo(message: Message) -> None:
    if message.from_user.id not in ADMIN_IDS:
        await message.answer("⛔ Эта команда доступна только администраторам.", reply_markup=MAIN_MENU)
        return
    parts = (message.text or "").split()
    if len(parts) != 4:
        await message.answer("Формат: <code>/promo КОД НАГРАДА ЛИМИТ</code>\nПример: <code>/promo START2026 500 100</code>")
        return
    code = parts[1].strip().upper()
    if not code.isalnum() or len(code) < 3 or len(code) > 24:
        await message.answer("Код должен быть из 3–24 латинских букв или цифр.")
        return
    try:
        reward, uses = int(parts[2]), int(parts[3])
    except ValueError:
        await message.answer("Награда и лимит должны быть целыми числами.")
        return
    if reward < 1 or reward > 1_000_000 or uses < 1 or uses > 100_000:
        await message.answer("Награда: 1–1 000 000, лимит: 1–100 000.")
        return
    PROMO_CODES[code] = {"reward": reward, "uses_left": uses}
    await message.answer(f"✅ Промокод <code>{code}</code> создан. Награда: {money(reward)} 🪙 · Активаций: {uses}.")


@router.message(Command("give"))
async def cmd_give(message: Message) -> None:
    if message.from_user.id not in ADMIN_IDS:
        await message.answer("⛔ Эта команда доступна только администраторам.")
        return
    parts = (message.text or "").split()
    if len(parts) != 3:
        await message.answer("Формат: <code>/give ID СУММА</code>")
        return
    try:
        user_id, amount = int(parts[1]), int(parts[2])
    except ValueError:
        await message.answer("ID и сумма должны быть числами.")
        return
    if amount <= 0 or amount > 1_000_000:
        await message.answer("Сумма должна быть от 1 до 1 000 000.")
        return
    player = USERS.get(user_id)
    if not player:
        await message.answer("Игрок ещё не запускал бота — начислить монеты нельзя.")
        return
    player["coins"] += amount
    await message.answer(f"✅ Начислено {money(amount)} 🪙 игроку {user_id}. Баланс: {money(player['coins'])}.")


@router.message(F.text.in_({"🎮 Играть", "🎮 Игры"}))
async def menu_games(message: Message) -> None:
    get_player(message.from_user)
    await message.answer(
        "🎮 <b>ВЫБЕРИ ИГРУ</b>\n━━━━━━━━━━━━━━━━━━\n"
        "Выбери режим. После каждого раунда кнопки действий появятся под итогом игры.",
        reply_markup=games_keyboard(),
    )


@router.message(F.text == "👤 Профиль")
async def menu_profile(message: Message) -> None:
    await send_profile(message, message.from_user)


@router.message(F.text.in_({"🏆 Рейтинг", "🏆 Топ игроков"}))
async def menu_top(message: Message) -> None:
    get_player(message.from_user)
    await send_top(message)


@router.message(F.text.in_({"🎡 Бонус дня", "🎡 Колесо дня"}))
async def menu_wheel(message: Message) -> None:
    await daily_wheel(message, message.from_user)


@router.message(F.text == "🎁 Промокод")
async def menu_promo(message: Message) -> None:
    WAITING_FOR_PROMO.add(message.from_user.id)
    await message.answer(
        "🎁 <b>АКТИВАЦИЯ ПРОМОКОДА</b>\n━━━━━━━━━━━━━━━━━━\n"
        "Отправь код следующим сообщением.\nДля отмены напиши «отмена».",
        reply_markup=MAIN_MENU,
    )


@router.callback_query(F.data == "nav:games")
async def nav_games_callback(callback: CallbackQuery) -> None:
    if player_has_active_game(callback.from_user.id):
        await callback.answer("Сначала заверши текущую игру.", show_alert=True)
        return
    await callback.answer()
    await callback.message.answer(
        "🎮 <b>ВЫБЕРИ ИГРУ</b>\n━━━━━━━━━━━━━━━━━━\nВыбери режим для нового раунда.",
        reply_markup=games_keyboard(),
    )


@router.callback_query(F.data == "nav:profile")
async def nav_profile_callback(callback: CallbackQuery) -> None:
    await callback.answer()
    await send_profile(callback.message, callback.from_user)


@router.callback_query(F.data == "nav:menu")
async def nav_menu_callback(callback: CallbackQuery) -> None:
    await callback.answer()
    await callback.message.answer("🏠 Главное меню", reply_markup=MAIN_MENU)


@router.callback_query(F.data.startswith("replay:"))
async def replay_callback(callback: CallbackQuery) -> None:
    slug = callback.data.split(":", 1)[1]
    if slug not in GAMES:
        await callback.answer("Игра не найдена.", show_alert=True)
        return
    if player_has_active_game(callback.from_user.id):
        await callback.answer("Сначала заверши текущую игру.", show_alert=True)
        return
    await callback.answer()
    await clear_inline_keyboard(callback.message)
    await ask_game(callback.message, callback.from_user, slug)


@router.callback_query(F.data == "noop")
async def noop_callback(callback: CallbackQuery) -> None:
    await callback.answer()


@router.callback_query(F.data.startswith("game:"))
async def choose_game_callback(callback: CallbackQuery) -> None:
    slug = callback.data.split(":", 1)[1]
    if slug not in GAMES:
        await callback.answer("Игра не найдена.", show_alert=True)
        return
    await callback.answer()
    await clear_inline_keyboard(callback.message)
    await ask_game(callback.message, callback.from_user, slug)


@router.callback_query(F.data.startswith("outcome:"))
async def outcome_callback(callback: CallbackQuery) -> None:
    try:
        _prefix, slug, outcome = callback.data.split(":", 2)
    except ValueError:
        await callback.answer("Некорректный вариант.", show_alert=True)
        return
    if slug not in OUTCOME_OPTIONS or outcome not in {item[0] for item in OUTCOME_OPTIONS[slug]}:
        await callback.answer("Такого варианта исхода нет.", show_alert=True)
        return
    if player_has_active_game(callback.from_user.id):
        await callback.answer("Сначала заверши текущую игру.", show_alert=True)
        return
    player = get_player(callback.from_user)
    option = next(item for item in OUTCOME_OPTIONS[slug] if item[0] == outcome)
    await callback.answer()
    await clear_inline_keyboard(callback.message)
    await callback.message.answer(
        f"🎯 Выбрано: <b>{option[1]}</b> · коэффициент <b>x{option[3]:g}</b>\n"
        f"🪙 Доступно: <b>{money(player['coins'])}</b>\nВыбери размер ставки:",
        reply_markup=bet_keyboard(slug, player["coins"], outcome),
    )


@router.callback_query(F.data.startswith("pick:"))
async def pick_game_option(callback: CallbackQuery) -> None:
    try:
        _prefix, game, choice = callback.data.split(":", 2)
    except ValueError:
        await callback.answer("Некорректный выбор.", show_alert=True)
        return
    if player_has_active_game(callback.from_user.id):
        await callback.answer("Сначала заверши текущую игру.", show_alert=True)
        return
    if game == "roulette" and choice == "numbers":
        await callback.answer()
        await clear_inline_keyboard(callback.message)
        await callback.message.answer(
            "🎯 <b>ВЫБЕРИ ЧИСЛО ОТ 0 ДО 36</b>\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "Точное попадание возвращает ставку с коэффициентом <b>x36</b>.",
            reply_markup=roulette_number_keyboard(),
        )
        return
    if game == "roulette" and choice == "back":
        await callback.answer()
        await clear_inline_keyboard(callback.message)
        await callback.message.answer(
            "🎡 <b>ЕВРОПЕЙСКАЯ РУЛЕТКА</b>\nВыбери вариант ставки:",
            reply_markup=pick_keyboard("roulette"),
        )
        return
    player = get_player(callback.from_user)
    if game == "coin":
        if choice not in ("heads", "tails"):
            await callback.answer("Неизвестная сторона монеты.", show_alert=True)
            return
        choice_label = "Орёл 🌕" if choice == "heads" else "Решка 🌑"
        text = f"🪙 Твой выбор: <b>{choice_label}</b>. Выбери размер ставки:"
        slug = f"coin_{choice}"
    elif game == "roulette":
        valid_choices = {"red", "black", "green", "even", "odd", "low", "high", "d1", "d2", "d3", "c1", "c2", "c3"}
        if choice not in valid_choices:
            await callback.answer("Неизвестный вариант рулетки.", show_alert=True)
            return
        text = f"🎡 Твоя ставка: <b>{roulette_choice_label(choice)}</b>. Выбери размер ставки:"
        slug = f"roulette_{choice}"
    else:
        await callback.answer("Неизвестная игра.", show_alert=True)
        return
    await callback.answer()
    await clear_inline_keyboard(callback.message)
    await callback.message.answer(text, reply_markup=bet_keyboard(slug, player["coins"]))


@router.callback_query(F.data.startswith("rnum:"))
async def roulette_number_callback(callback: CallbackQuery) -> None:
    if player_has_active_game(callback.from_user.id):
        await callback.answer("Сначала заверши текущую игру.", show_alert=True)
        return
    try:
        number = int(callback.data.split(":", 1)[1])
    except (ValueError, TypeError):
        await callback.answer("Некорректное число.", show_alert=True)
        return
    if not 0 <= number <= 36:
        await callback.answer("Число должно быть от 0 до 36.", show_alert=True)
        return
    player = get_player(callback.from_user)
    await callback.answer()
    await clear_inline_keyboard(callback.message)
    await callback.message.answer(
        f"🎯 Ставка на число <b>{number}</b> · коэффициент <b>x36</b>.\n"
        f"🪙 Доступно: <b>{money(player['coins'])}</b>\nВыбери размер ставки:",
        reply_markup=bet_keyboard(f"roulette_n{number}", player["coins"]),
    )


@router.callback_query(F.data.startswith("bet:"))
async def bet_callback(callback: CallbackQuery) -> None:
    try:
        parts = callback.data.split(":")
        if len(parts) == 4:
            _prefix, slug, outcome_key, bet_text = parts
            outcome = None if outcome_key == "-" else outcome_key
        elif len(parts) == 3:  # compatibility with old inline keyboards
            _prefix, slug, bet_text = parts
            outcome = None
        else:
            raise ValueError("bad callback payload")
        bet = int(bet_text)
    except (ValueError, TypeError):
        await callback.answer("Некорректная ставка.", show_alert=True)
        return
    await start_bet(callback, slug, bet, outcome)


@router.message(F.text)
async def text_router(message: Message) -> None:
    user_id = message.from_user.id
    text = (message.text or "").strip()
    if user_id in WAITING_FOR_PROMO:
        WAITING_FOR_PROMO.discard(user_id)
        if text.lower() == "отмена":
            await message.answer("Активация промокода отменена.", reply_markup=MAIN_MENU)
            return
        success, response = redeem_promo(message.from_user, text)
        await message.answer(response, reply_markup=MAIN_MENU)
        return
    # Friendly response to unrecognized text instead of silently ignoring it.
    if not text.startswith("/"):
        await message.answer("Не понял команду. Используй кнопки меню или /help.", reply_markup=MAIN_MENU)


async def main() -> None:
    if not TOKEN:
        raise RuntimeError(
            "Не задан BOT_TOKEN. Добавь токен бота в переменные окружения Bothost как BOT_TOKEN."
        )
    bot = Bot(
        token=TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    log.info("Starting virtual casino bot with aiogram polling")
    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
