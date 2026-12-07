import asyncio
import html
import logging
import os
import random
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
        [KeyboardButton(text="🎮 Игры"), KeyboardButton(text="👤 Профиль")],
        [KeyboardButton(text="🏆 Топ игроков"), KeyboardButton(text="🎡 Колесо дня")],
        [KeyboardButton(text="🎁 Промокод"), KeyboardButton(text="ℹ️ Помощь")],
    ],
    resize_keyboard=True,
    input_field_placeholder="Выберите действие…",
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
}

DICE_GAMES = {
    "dice": {
        "emoji": "🎲",
        "title": "Кости",
        "multiplier": lambda value: 5.0 if value == 6 else 2.0 if value == 5 else 0.0,
        "hint": "6 = x5 · 5 = x2 · остальные значения — проигрыш",
    },
    "darts": {
        "emoji": "🎯",
        "title": "Дартс",
        "multiplier": lambda value: 5.0 if value == 6 else 2.0 if value == 5 else 0.0,
        "hint": "6 = x5 · 5 = x2 · остальные значения — проигрыш",
    },
    "bowling": {
        "emoji": "🎳",
        "title": "Боулинг",
        "multiplier": lambda value: 3.0 if value == 6 else 1.5 if value == 5 else 0.0,
        "hint": "6 = x3 · 5 = x1.5 · остальные значения — проигрыш",
    },
    "football": {
        "emoji": "⚽",
        "title": "Футбол",
        "multiplier": lambda value: 3.0 if value == 5 else 1.5 if value == 4 else 0.0,
        "hint": "5 = x3 · 4 = x1.5 · остальные значения — проигрыш",
    },
    "basketball": {
        "emoji": "🏀",
        "title": "Баскетбол",
        "multiplier": lambda value: 3.0 if value == 5 else 1.5 if value == 4 else 0.0,
        "hint": "5 = x3 · 4 = x1.5 · остальные значения — проигрыш",
    },
    "slots": {
        "emoji": "🎰",
        "title": "Слоты",
        "multiplier": lambda value: (
            10.0 if value == 64 else 4.0 if value >= 60 else
            2.0 if value >= 52 else 1.25 if value >= 45 else 0.0
        ),
        "hint": "Коэффициент рассчитывается по значению броска Telegram",
    },
}

MINES_MULTIPLIERS = (1.20, 1.50, 1.90, 2.50, 3.30, 4.50)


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


def bet_keyboard(slug: str, balance: int) -> InlineKeyboardMarkup:
    rows = []
    available = [amount for amount in BET_PRESETS if amount <= balance]
    if balance >= 500:
        available.append(500)
    if balance >= 1_000:
        available.append(1_000)
    available = sorted(set(available))
    row = []
    for amount in available:
        row.append(InlineKeyboardButton(
            text=f"{money(amount)} 🪙",
            callback_data=f"bet:{slug}:{amount}",
        ))
        if len(row) == 3:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    if not rows:
        rows = [[InlineKeyboardButton(text="Недостаточно монет", callback_data="noop")]]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def games_keyboard() -> InlineKeyboardMarkup:
    rows = []
    items = list(GAMES.items())
    for i in range(0, len(items), 2):
        row = []
        for slug, (title, _desc) in items[i:i + 2]:
            row.append(InlineKeyboardButton(text=title, callback_data=f"game:{slug}"))
        rows.append(row)
    return InlineKeyboardMarkup(inline_keyboard=rows)


def pick_keyboard(kind: str) -> InlineKeyboardMarkup:
    if kind == "coin":
        options = [
            ("🌕 Орёл", "pick:coin:heads"),
            ("🌑 Решка", "pick:coin:tails"),
        ]
    else:
        options = [
            ("🔴 Красное", "pick:roulette:red"),
            ("⚫ Чёрное", "pick:roulette:black"),
            ("🟢 Зеро", "pick:roulette:green"),
        ]
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=label, callback_data=data)
        for label, data in options
    ]])


def player_has_active_game(user_id: int) -> bool:
    return user_id in MINES_GAMES or user_id in BLACKJACK_GAMES or user_id in BUSY_USERS


async def send_profile(message: Message, user: User) -> None:
    player = get_player(user)
    _idx, rank_name, next_threshold, next_name = get_rank(player["wagered"])
    if next_threshold is None:
        progress = "Максимальное звание достигнуто!"
    else:
        remaining = max(0, next_threshold - player["wagered"])
        progress = f"До звания {next_name}: ещё <b>{money(remaining)}</b> ставок"
    total_games = player["games"]
    win_rate = (player["wins"] / total_games * 100) if total_games else 0
    text = (
        f"👤 <b>Профиль игрока</b>\n\n"
        f"Имя: <b>{safe_name(user)}</b>\n"
        f"ID: <code>{user.id}</code>\n"
        f"Баланс: <b>{money(player['coins'])} 🪙</b>\n"
        f"Звание: <b>{rank_name}</b>\n"
        f"Всего поставлено: <b>{money(player['wagered'])}</b>\n"
        f"Игр: <b>{total_games}</b> · Побед: <b>{player['wins']}</b> · Поражений: <b>{player['losses']}</b>\n"
        f"Винрейт: <b>{win_rate:.1f}%</b>\n\n"
        f"{progress}\n\n"
        f"<i>Звания повышаются за общую сумму ставок.</i>"
    )
    await message.answer(text, reply_markup=MAIN_MENU)


async def send_top(message: Message) -> None:
    if not USERS:
        await message.answer("🏆 Пока игроков нет. Стань первым!", reply_markup=MAIN_MENU)
        return
    top = sorted(USERS.values(), key=lambda item: (item["coins"], item["wagered"]), reverse=True)[:10]
    lines = ["🏆 <b>Топ-10 игроков по балансу</b>", ""]
    medals = ("🥇", "🥈", "🥉")
    for position, player in enumerate(top, start=1):
        marker = medals[position - 1] if position <= 3 else f"{position}."
        name = html.escape(player["name"])
        _idx, rank_name, _next, _next_name = get_rank(player["wagered"])
        lines.append(f"{marker} <b>{name}</b> — {money(player['coins'])} 🪙 · {rank_name}")
    await message.answer("\n".join(lines), reply_markup=MAIN_MENU)


async def ask_game(message: Message, user: User, slug: str) -> None:
    player = get_player(user)
    if player_has_active_game(user.id):
        await message.answer("Сначала заверши текущую игру.", reply_markup=MAIN_MENU)
        return
    if slug == "coin":
        await message.answer("🪙 <b>Монетка</b>\nВыбери сторону, затем размер ставки:", reply_markup=pick_keyboard("coin"))
        return
    if slug == "roulette":
        await message.answer("🎡 <b>Рулетка</b>\nВыбери цвет. Зеро выпадает редко, но даёт x36:", reply_markup=pick_keyboard("roulette"))
        return
    title, description = GAMES[slug]
    hint = DICE_GAMES[slug]["hint"] if slug in DICE_GAMES else description
    await message.answer(
        f"{title} <b>{description}</b>\n{hint}\n\n"
        f"Твой баланс: <b>{money(player['coins'])} 🪙</b>\nВыбери ставку:",
        reply_markup=bet_keyboard(slug, player["coins"]),
    )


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
        player["wins"] += 1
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


async def start_bet(callback: CallbackQuery, slug: str, bet: int) -> None:
    user = callback.from_user
    player = get_player(user)
    if player_has_active_game(user.id):
        await callback.answer("Сначала заверши текущую игру.", show_alert=True)
        return
    if bet <= 0 or bet > player["coins"]:
        await callback.answer("Недостаточно монет для этой ставки.", show_alert=True)
        return

    await callback.answer()
    player["coins"] -= bet
    player["wagered"] += bet
    BUSY_USERS.add(user.id)
    settled = False
    try:
        chat_id = callback.message.chat.id
        if slug in DICE_GAMES:
            game = DICE_GAMES[slug]
            await callback.message.answer(f"{game['title']} · ставка {money(bet)} 🪙")
            dice_message = await callback.bot.send_dice(chat_id=chat_id, emoji=game["emoji"])
            value = dice_message.dice.value if dice_message.dice else 0
            multiplier = game["multiplier"](value)
            payout = int(bet * multiplier)
            settle(player, bet, payout)
            settled = True
            if payout:
                result = f"🎉 Выпало <b>{value}</b>!\nВыигрыш: <b>+{money(payout - bet)} 🪙</b> (возврат {money(payout)})"
            else:
                result = f"😕 Выпало <b>{value}</b>. Ставка {money(bet)} 🪙 проиграна."
            await callback.message.answer(
                f"<b>{game['title']}</b>\n{result}\nБаланс: <b>{money(player['coins'])} 🪙</b>",
                reply_markup=MAIN_MENU,
            )
            return

        if slug == "coin_heads" or slug == "coin_tails":
            chosen = "heads" if slug.endswith("heads") else "tails"
            frames = ["🪙 Подбрасываем монету…", "🪙   ⬆️", "🪙       ⬆️", "🌕  /  🌑"]
            animation_message = await animate(callback.message, frames, 0.35)
            result_side = random.choice(("heads", "tails"))
            won = result_side == chosen
            payout = bet * 2 if won else 0
            settle(player, bet, payout)
            settled = True
            side_name = "Орёл 🌕" if result_side == "heads" else "Решка 🌑"
            coin_result = (
                f"🎉 Ты угадал! Выигрыш: +{money(payout - bet)} 🪙"
                if won else "😕 Не угадал. Ставка проиграна."
            )
            await animation_message.edit_text(
                f"🪙 Выпало: <b>{side_name}</b>\n"
                f"{coin_result}\n"
                f"Баланс: <b>{money(player['coins'])} 🪙</b>"
            )
            return

        if slug.startswith("roulette_"):
            chosen = slug.split("_", 1)[1]
            frames = [
                "🎡 <b>Рулетка запускается…</b>\n⚪ 🔴 ⚫ 🟢 ⚫ 🔴",
                "🎡 <b>Колесо вращается…</b>\n🔴 ⚫ 🟢 ⚫ 🔴 ⚫",
                "🎡 <b>Почти остановилось…</b>\n⚫ 🟢 ⚫ 🔴 ⚫ 🔴",
                "🎡 <b>Стоп!</b>\n🔴 ⚫ 🟢 ⚫ 🔴 ⚫",
            ]
            animation_message = await animate(callback.message, frames, 0.40)
            number = random.randint(0, 36)
            actual_color = roulette_color(number)
            multiplier = 36.0 if chosen == "green" and actual_color == "green" else 2.0 if chosen == actual_color else 0.0
            payout = int(bet * multiplier)
            settle(player, bet, payout)
            settled = True
            color_label = {"red": "🔴 Красное", "black": "⚫ Чёрное", "green": "🟢 Зеро"}[actual_color]
            result_line = (
                f"🎉 Совпадение! Возврат: <b>{money(payout)} 🪙</b> (чистый выигрыш +{money(payout - bet)})"
                if payout else "😕 Не совпало. Ставка проиграна."
            )
            await animation_message.edit_text(
                f"🎡 Выпало: <b>{number}</b> — {color_label}\n"
                f"Твой выбор: { {'red': '🔴 Красное', 'black': '⚫ Чёрное', 'green': '🟢 Зеро'}[chosen] }\n"
                f"{result_line}\nБаланс: <b>{money(player['coins'])} 🪙</b>"
            )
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
                f"💣 <b>Мины</b>\nСтавка: {money(bet)} 🪙\n"
                "На поле 3 мины и 6 безопасных клеток. Открывай клетки и забирай выигрыш кнопкой «Забрать».\n"
                "Чем больше безопасных клеток открыто, тем выше множитель.",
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
            f"{text}\nБаланс: <b>{money(player['coins'])} 🪙</b>",
            reply_markup=None,
        )
    except Exception:
        await callback.message.answer(text)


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
                f"💥 <b>Мина!</b> Ставка {money(bet)} 🪙 проиграна.\n"
                f"Баланс: <b>{money(player['coins'])} 🪙</b>",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
            )
        except Exception:
            pass
        return

    state["safe"].add(cell)
    await callback.answer("Безопасно! 💎")
    count = len(state["safe"])
    if count >= 6:
        multiplier = 8.0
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
    try:
        await callback.message.edit_text(
            f"💣 <b>Мины</b>\nОткрыто безопасных клеток: <b>{count}</b>\n"
            f"Текущий множитель: <b>x{multiplier:.2f}</b>\n"
            f"Забрать сейчас: <b>{money(int(state['bet'] * multiplier))} 🪙</b>\n"
            "Продолжить или забрать выигрыш?",
            reply_markup=mines_keyboard(state["safe"]),
        )
    except Exception:
        pass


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
    if first:
        text = (
            f"🃏 <b>Блэкджек</b> · ставка {money(state['bet'])} 🪙\n\n"
            f"Твои карты: {format_hand(state['player'])} = <b>{p_total}</b>\n"
            f"Карты дилера: {state['dealer'][0][0]}{state['dealer'][0][1]}  ❔\n\n"
            "Выбирай: взять ещё карту или остановиться."
        )
    else:
        text = (
            f"🃏 <b>Блэкджек</b>\n\n"
            f"Твои карты: {format_hand(state['player'])} = <b>{p_total}</b>\n"
            f"Карты дилера: {state['dealer'][0][0]}{state['dealer'][0][1]}  ❔\n\n"
            "Твой ход."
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
        f"🃏 <b>Блэкджек — результат</b>\n\n"
        f"Ты: {p_hand} = <b>{p_total}</b>\n"
        f"Дилер: {d_hand} = <b>{d_total}</b>\n\n"
        f"{result}\n"
        f"{'Возврат: ' + money(payout) + ' 🪙' if payout else 'Ставка проиграна.'}\n"
        f"Баланс: <b>{money(player['coins'])} 🪙</b>",
        reply_markup=None,
    )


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
            await callback.message.edit_text(
                f"🃏 <b>Блэкджек</b>\n\n"
                f"Твои карты: {format_hand(state['player'])} = <b>{total}</b>\n"
                f"Карты дилера: {state['dealer'][0][0]}{state['dealer'][0][1]}  ❔\n\n"
                "Твой ход.",
                reply_markup=blackjack_keyboard(),
            )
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
        await message.answer("🎡 Ты уже крутил колесо сегодня. Возвращайся после 00:00 UTC.", reply_markup=MAIN_MENU)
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
        f"🎉 <b>Твой приз: {money(prize)} 🪙!</b>\n"
        f"Новый баланс: <b>{money(player['coins'])} 🪙</b>\n"
        "Следующее бесплатное вращение — после 00:00 UTC.",
        reply_markup=None,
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
        f"🎰 <b>Добро пожаловать в виртуальное казино!</b>\n\n"
        f"Стартовый баланс: <b>{money(player['coins'])} 🪙</b>\n"
        "Играй, поднимайся в рейтинге, открывай звания и забирай ежедневный приз.\n\n"
        "Все монеты виртуальные: пополнения и вывода реальных денег нет.",
        reply_markup=MAIN_MENU,
    )


@router.message(Command("help"))
@router.message(F.text == "ℹ️ Помощь")
async def cmd_help(message: Message) -> None:
    await message.answer(
        "ℹ️ <b>Помощь</b>\n\n"
        "🎮 <b>Игры:</b> кости, дартс, боулинг, футбол, баскетбол, слоты, монетка, рулетка, блэкджек и мины.\n"
        "🎡 <b>Колесо дня:</b> бесплатный приз раз в день (UTC).\n"
        "👤 <b>Профиль:</b> баланс, статистика и звание.\n"
        "🏆 <b>Топ:</b> рейтинг по количеству виртуальных монет.\n"
        "🎁 <b>Промокод:</b> нажми кнопку и отправь код отдельным сообщением.\n\n"
        "Звания растут от общей суммы ставок. Каждый новый игрок получает 1 000 🪙.\n"
        "Команды администратора: <code>/promo КОД НАГРАДА ЛИМИТ</code>, <code>/give ID СУММА</code>.\n\n"
        "⚠️ Это развлекательная игра на виртуальные монеты без реальных платежей и вывода средств.",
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


@router.message(F.text == "🎮 Игры")
async def menu_games(message: Message) -> None:
    get_player(message.from_user)
    await message.answer("🎮 <b>Выбери игру:</b>", reply_markup=games_keyboard())


@router.message(F.text == "👤 Профиль")
async def menu_profile(message: Message) -> None:
    await send_profile(message, message.from_user)


@router.message(F.text == "🏆 Топ игроков")
async def menu_top(message: Message) -> None:
    get_player(message.from_user)
    await send_top(message)


@router.message(F.text == "🎡 Колесо дня")
async def menu_wheel(message: Message) -> None:
    await daily_wheel(message, message.from_user)


@router.message(F.text == "🎁 Промокод")
async def menu_promo(message: Message) -> None:
    WAITING_FOR_PROMO.add(message.from_user.id)
    await message.answer("🎁 Отправь промокод следующим сообщением. Для отмены напиши «отмена».")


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
    await ask_game(callback.message, callback.from_user, slug)


@router.callback_query(F.data.startswith("pick:"))
async def pick_game_option(callback: CallbackQuery) -> None:
    _prefix, game, choice = callback.data.split(":", 2)
    if player_has_active_game(callback.from_user.id):
        await callback.answer("Сначала заверши текущую игру.", show_alert=True)
        return
    player = get_player(callback.from_user)
    slug = f"{game}_{choice}"
    if game == "coin":
        choice_label = "Орёл 🌕" if choice == "heads" else "Решка 🌑"
        text = f"🪙 Твой выбор: <b>{choice_label}</b>. Выбери размер ставки:"
    else:
        labels = {"red": "🔴 Красное", "black": "⚫ Чёрное", "green": "🟢 Зеро"}
        text = f"🎡 Твой выбор: <b>{labels[choice]}</b>. Выбери размер ставки:"
    await callback.answer()
    await callback.message.answer(text, reply_markup=bet_keyboard(slug, player["coins"]))


@router.callback_query(F.data.startswith("bet:"))
async def bet_callback(callback: CallbackQuery) -> None:
    try:
        _prefix, slug, bet_text = callback.data.split(":", 2)
        bet = int(bet_text)
    except (ValueError, TypeError):
        await callback.answer("Некорректная ставка.", show_alert=True)
        return
    await start_bet(callback, slug, bet)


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
