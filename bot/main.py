"""Telegram bot for Kazakh textbook SoundCloud audio transcriptions."""

from __future__ import annotations

import asyncio
import html
import logging
import os
from pathlib import Path

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from dotenv import load_dotenv

from storage import TranscriptCatalog, UserPrefs

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

BOT_TOKEN = os.environ["BOT_TOKEN"]
PAGES_PER_VIEW = 15
LESSONS_PER_VIEW = 8

prefs = UserPrefs()
catalog = TranscriptCatalog()
dp = Dispatcher()


def mode_label(mode: str) -> str:
    return "📄 По страницам" if mode == "page" else "📚 По урокам и тапсырма"


def build_main_keyboard(user_id: int, offset: int = 0) -> InlineKeyboardMarkup:
    mode = prefs.get_mode(user_id)
    rows: list[list[InlineKeyboardButton]] = []

    if not catalog.items:
        rows.append([InlineKeyboardButton(text="🔄 Проверить базу (transcripts_db.json)", callback_data="reload")])
        return InlineKeyboardMarkup(inline_keyboard=rows)

    if mode == "page":
        slice_pages = catalog.pages[offset : offset + PAGES_PER_VIEW]
        # 3 page buttons per row
        for i in range(0, len(slice_pages), 3):
            row = [
                InlineKeyboardButton(text=f"Стр. {p}", callback_data=f"page:{p}")
                for p in slice_pages[i : i + 3]
            ]
            rows.append(row)

        nav: list[InlineKeyboardButton] = []
        if offset > 0:
            nav.append(InlineKeyboardButton(text="⬅️ Назад", callback_data=f"menu:{max(0, offset - PAGES_PER_VIEW)}"))
        if offset + PAGES_PER_VIEW < len(catalog.pages):
            nav.append(InlineKeyboardButton(text="Вперёд ➡️", callback_data=f"menu:{offset + PAGES_PER_VIEW}"))
        if nav:
            rows.append(nav)
    else:
        slice_lessons = catalog.lessons[offset : offset + LESSONS_PER_VIEW]
        for idx, lesson_name in enumerate(slice_lessons, start=offset):
            short = lesson_name if len(lesson_name) <= 42 else lesson_name[:39] + "..."
            rows.append([InlineKeyboardButton(text=f"📖 {short}", callback_data=f"lesson:{idx}")])

        nav = []
        if offset > 0:
            nav.append(InlineKeyboardButton(text="⬅️ Назад", callback_data=f"menu:{max(0, offset - LESSONS_PER_VIEW)}"))
        if offset + LESSONS_PER_VIEW < len(catalog.lessons):
            nav.append(InlineKeyboardButton(text="Вперёд ➡️", callback_data=f"menu:{offset + LESSONS_PER_VIEW}"))
        if nav:
            rows.append(nav)

    other_label = "📚 Переключить на: Уроки и тапсырма" if mode == "page" else "📄 Переключить на: Страницы"
    rows.append([InlineKeyboardButton(text=other_label, callback_data="toggle_mode")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_task_list_keyboard(items: list[dict], mode: str) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for item in items:
        if mode == "page":
            label = f"📝 {item['task']} ({item['lesson'][:24]})"
        else:
            label = f"📝 {item['task']} (стр. {item.get('printed_page', '?')})"
        rows.append([InlineKeyboardButton(text=label[:60], callback_data=f"item:{item['id']}")])
    rows.append([InlineKeyboardButton(text="⬅️ В главное меню", callback_data="menu:0")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def format_item_text(item: dict) -> str:
    page = item.get("printed_page") or item.get("pdf_page")
    lesson = html.escape(str(item.get("lesson", "")))
    task = html.escape(str(item.get("task", "")))
    url = html.escape(str(item.get("url", "")))
    text = html.escape(str(item.get("final_text") or "Текст не расшифрован."))

    return (
        f"📄 <b>Стр. {page}</b> | 📚 <b>{lesson}</b>\n"
        f"📝 <b>{task}</b>\n"
        f"🔗 <a href=\"{url}\">Оригинал на SoundCloud</a>\n\n"
        f"<blockquote>{text}</blockquote>"
    )


async def send_long_html(target: Message, text: str, reply_markup: InlineKeyboardMarkup | None = None) -> None:
    if len(text) <= 3900:
        await target.answer(text, reply_markup=reply_markup, disable_web_page_preview=True)
        return
    parts = [text[i : i + 3800] for i in range(0, len(text), 3800)]
    for i, part in enumerate(parts):
        rm = reply_markup if i == len(parts) - 1 else None
        await target.answer(part, reply_markup=rm, disable_web_page_preview=True)


@dp.message(CommandStart())
async def cmd_start(message: Message) -> None:
    uid = message.from_user.id
    mode = prefs.get_mode(uid)
    if not catalog.items:
        await message.answer(
            "👋 Привет! База расшифровок пока пуста.\n"
            "Запусти Colab-ноутбук, скачай <code>transcripts_db.json</code> и положи его в <code>data/transcripts_db.json</code>, затем нажми кнопку ниже.",
            reply_markup=build_main_keyboard(uid),
        )
        return

    await message.answer(
        f"👋 Привет! Здесь все аудио-тексты из учебника казахского языка.\n"
        f"Текущий классификатор: <b>{mode_label(mode)}</b>\n\n"
        f"💡 Можно просто написать номер страницы (например <code>144</code>) или слово для поиска.",
        reply_markup=build_main_keyboard(uid),
    )


@dp.message(Command("mode"))
async def cmd_mode(message: Message) -> None:
    new_mode = prefs.toggle_mode(message.from_user.id)
    await message.answer(
        f"🔀 Классификатор переключён: <b>{mode_label(new_mode)}</b>",
        reply_markup=build_main_keyboard(message.from_user.id),
    )


@dp.message(Command("reload"))
async def cmd_reload(message: Message) -> None:
    cnt = catalog.reload()
    await message.answer(
        f"🔄 База обновлена: загружено <b>{cnt}</b> аудио-заданий.",
        reply_markup=build_main_keyboard(message.from_user.id),
    )


@dp.callback_query(F.data == "reload")
async def cb_reload(cb: CallbackQuery) -> None:
    cnt = catalog.reload()
    await cb.answer(f"Загружено {cnt} записей", show_alert=True)
    await cb.message.edit_text(
        f"🔄 База: <b>{cnt}</b> аудио-заданий.\nРежим: <b>{mode_label(prefs.get_mode(cb.from_user.id))}</b>",
        reply_markup=build_main_keyboard(cb.from_user.id),
    )


@dp.callback_query(F.data == "toggle_mode")
async def cb_toggle_mode(cb: CallbackQuery) -> None:
    new_mode = prefs.toggle_mode(cb.from_user.id)
    await cb.answer(f"Режим: {mode_label(new_mode)}")
    await cb.message.edit_text(
        f"📚 Выбери задание ({mode_label(new_mode)}):",
        reply_markup=build_main_keyboard(cb.from_user.id, 0),
    )


@dp.callback_query(F.data.startswith("menu:"))
async def cb_menu(cb: CallbackQuery) -> None:
    offset = int(cb.data.split(":")[1])
    mode = prefs.get_mode(cb.from_user.id)
    await cb.message.edit_text(
        f"📚 Выбери задание ({mode_label(mode)}):",
        reply_markup=build_main_keyboard(cb.from_user.id, offset),
    )
    await cb.answer()


@dp.callback_query(F.data.startswith("page:"))
async def cb_page(cb: CallbackQuery) -> None:
    page_num = int(cb.data.split(":")[1])
    items = catalog.by_page.get(page_num, [])
    if not items:
        await cb.answer("На этой странице нет аудио", show_alert=True)
        return
    if len(items) == 1:
        await show_item_card(cb.message, items[0])
    else:
        await cb.message.edit_text(
            f"📄 <b>Страница {page_num}</b> — выбери задание:",
            reply_markup=build_task_list_keyboard(items, "page"),
        )
    await cb.answer()


@dp.callback_query(F.data.startswith("lesson:"))
async def cb_lesson(cb: CallbackQuery) -> None:
    lesson_idx = int(cb.data.split(":")[1])
    if lesson_idx < 0 or lesson_idx >= len(catalog.lessons):
        await cb.answer("Урок не найден", show_alert=True)
        return
    lesson_name = catalog.lessons[lesson_idx]
    items = catalog.by_lesson.get(lesson_name, [])
    if len(items) == 1:
        await show_item_card(cb.message, items[0])
    else:
        await cb.message.edit_text(
            f"📖 <b>{html.escape(lesson_name)}</b>\nВыбери тапсырма:",
            reply_markup=build_task_list_keyboard(items, "lesson"),
        )
    await cb.answer()


@dp.callback_query(F.data.startswith("item:"))
async def cb_item(cb: CallbackQuery) -> None:
    tid = int(cb.data.split(":")[1])
    item = catalog.by_id.get(tid)
    if not item:
        await cb.answer("Задание не найдено", show_alert=True)
        return
    await show_item_card(cb.message, item)
    await cb.answer()


@dp.callback_query(F.data.startswith("drafts:"))
async def cb_drafts(cb: CallbackQuery) -> None:
    tid = int(cb.data.split(":")[1])
    item = catalog.by_id.get(tid)
    if not item or not item.get("agents"):
        await cb.answer("Черновиков нет", show_alert=True)
        return
    lines = ["🤖 <b>Черновики агентов:</b>\n"]
    for name, txt in item["agents"].items():
        lines.append(f"<b>{html.escape(name)}:</b>\n{html.escape(str(txt)[:600])}\n")
    await send_long_html(cb.message, "\n".join(lines))
    await cb.answer()


async def show_item_card(target: Message, item: dict) -> None:
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🤖 Черновики агентов", callback_data=f"drafts:{item['id']}")],
            [InlineKeyboardButton(text="⬅️ В главное меню", callback_data="menu:0")],
        ]
    )
    await send_long_html(target, format_item_text(item), reply_markup=kb)


@dp.message(F.text)
async def handle_text_query(message: Message) -> None:
    query = (message.text or "").strip()
    if not catalog.items:
        await message.answer("База ещё не загружена. Положи <code>data/transcripts_db.json</code> и нажми /reload.")
        return

    # Direct page lookup if user types a number like "144"
    if query.isdigit():
        page_num = int(query)
        items = catalog.by_page.get(page_num, [])
        if not items:
            await message.answer(f"На странице {page_num} аудио-заданий не найдено.")
            return
        if len(items) == 1:
            await show_item_card(message, items[0])
        else:
            await message.answer(
                f"📄 <b>Страница {page_num}</b> — выбери задание:",
                reply_markup=build_task_list_keyboard(items, prefs.get_mode(message.from_user.id)),
            )
        return

    # Keyword search across lesson, task, and transcript text
    q_low = query.lower()
    matches = [
        it
        for it in catalog.items
        if q_low in str(it.get("lesson", "")).lower()
        or q_low in str(it.get("task", "")).lower()
        or q_low in str(it.get("final_text", "")).lower()
    ]
    if not matches:
        await message.answer("Ничего не нашёл. Попробуй ввести номер страницы (например <code>144</code>) или другое слово.")
        return

    await message.answer(
        f"🔎 Найдено совпадений: <b>{len(matches)}</b>",
        reply_markup=build_task_list_keyboard(matches[:10], prefs.get_mode(message.from_user.id)),
    )


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
