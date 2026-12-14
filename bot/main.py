"""Minimalist Telegram bot for Kazakh textbook audio & transcripts."""

from __future__ import annotations

import asyncio
import html
import logging
import os
from pathlib import Path

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup, Message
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
    return "📄 По страницам" if mode == "page" else "📚 По урокам"


def clamp_offset(mode: str, offset: int) -> int:
    total = len(catalog.pages) if mode == "page" else len(catalog.lessons)
    step = PAGES_PER_VIEW if mode == "page" else LESSONS_PER_VIEW
    if total == 0:
        return 0
    max_offset = ((total - 1) // step) * step
    return max(0, min(offset, max_offset))


def build_main_keyboard(user_id: int, offset: int | None = None) -> InlineKeyboardMarkup:
    mode = prefs.get_mode(user_id)
    if offset is None:
        offset = prefs.get_offset(user_id)
    offset = clamp_offset(mode, offset)

    rows: list[list[InlineKeyboardButton]] = []
    if mode == "page":
        step = PAGES_PER_VIEW
        total = len(catalog.pages)
        slice_pages = catalog.pages[offset : offset + step]
        for i in range(0, len(slice_pages), 3):
            rows.append(
                [InlineKeyboardButton(text=f"Стр. {p}", callback_data=f"page:{p}") for p in slice_pages[i : i + 3]]
            )
    else:
        step = LESSONS_PER_VIEW
        total = len(catalog.lessons)
        slice_lessons = catalog.lessons[offset : offset + step]
        for idx, lesson_name in enumerate(slice_lessons, start=offset):
            short = lesson_name if len(lesson_name) <= 44 else lesson_name[:41] + "..."
            rows.append([InlineKeyboardButton(text=short, callback_data=f"lesson:{idx}")])

    cur_pg = (offset // step) + 1
    total_pgs = max(1, (total + step - 1) // step)
    nav: list[InlineKeyboardButton] = []
    if offset > 0:
        nav.append(InlineKeyboardButton(text="⬅️", callback_data=f"menu:{max(0, offset - step)}"))
    if total_pgs > 1:
        nav.append(InlineKeyboardButton(text=f"{cur_pg} / {total_pgs}", callback_data="noop"))
    if offset + step < total:
        nav.append(InlineKeyboardButton(text="➡️", callback_data=f"menu:{offset + step}"))
    if nav:
        rows.append(nav)

    switch_text = "📚 По урокам" if mode == "page" else "📄 По страницам"
    rows.append([InlineKeyboardButton(text=f"🔀 {switch_text}", callback_data="toggle_mode")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_task_list_keyboard(items: list[dict], user_id: int) -> InlineKeyboardMarkup:
    mode = prefs.get_mode(user_id)
    saved_offset = prefs.get_offset(user_id)
    rows: list[list[InlineKeyboardButton]] = []
    for item in items:
        if mode == "page":
            label = f"{item['task']} · {item.get('short_lesson', item['lesson'])[:30]}"
        else:
            label = f"{item['task']} · стр. {item.get('printed_page', '?')}"
        rows.append([InlineKeyboardButton(text=label[:60], callback_data=f"item:{item['id']}")])
    rows.append([InlineKeyboardButton(text="⬅️ Назад", callback_data=f"menu:{saved_offset}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_item_keyboard(item_id: int, user_id: int) -> InlineKeyboardMarkup:
    saved_offset = prefs.get_offset(user_id)
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🎧 Скачать аудио", callback_data=f"audio:{item_id}")],
            [InlineKeyboardButton(text="⬅️ Назад", callback_data=f"menu:{saved_offset}")],
        ]
    )


def format_item_text(item: dict) -> str:
    page = item.get("printed_page") or item.get("pdf_page")
    lesson = html.escape(str(item.get("short_lesson") or item.get("lesson", "")))
    task = html.escape(str(item.get("task", "")))
    text = html.escape(str(item.get("final_text") or ""))

    return (
        f"<b>Стр. {page} · {task}</b>\n"
        f"{lesson}\n\n"
        f"<blockquote>{text}</blockquote>"
    )


async def safe_edit(message: Message, text: str, reply_markup: InlineKeyboardMarkup | None = None) -> None:
    if len(text) > 4050:
        text = text[:4040] + "…"
    try:
        await message.edit_text(text, reply_markup=reply_markup, disable_web_page_preview=True)
    except TelegramBadRequest as e:
        if "message is not modified" not in str(e).lower():
            await message.answer(text, reply_markup=reply_markup, disable_web_page_preview=True)


@dp.message(CommandStart())
async def cmd_start(message: Message) -> None:
    uid = message.from_user.id
    mode = prefs.get_mode(uid)
    offset = prefs.get_offset(uid)
    await message.answer(
        f"🎧 <b>Аудио-тексты учебника</b>\n"
        f"{mode_label(mode)} · или просто напиши номер страницы (напр. <code>144</code>)",
        reply_markup=build_main_keyboard(uid, offset),
    )


@dp.message(Command("mode"))
async def cmd_mode(message: Message) -> None:
    uid = message.from_user.id
    new_mode = prefs.toggle_mode(uid)
    await message.answer(
        f"🎧 <b>Аудио-тексты учебника</b>\n{mode_label(new_mode)}",
        reply_markup=build_main_keyboard(uid, 0),
    )


@dp.callback_query(F.data == "noop")
async def cb_noop(cb: CallbackQuery) -> None:
    await cb.answer()


@dp.callback_query(F.data == "toggle_mode")
async def cb_toggle_mode(cb: CallbackQuery) -> None:
    uid = cb.from_user.id
    new_mode = prefs.toggle_mode(uid)
    await cb.answer(mode_label(new_mode))
    await safe_edit(
        cb.message,
        f"🎧 <b>Аудио-тексты учебника</b>\n{mode_label(new_mode)}",
        reply_markup=build_main_keyboard(uid, 0),
    )


@dp.callback_query(F.data.startswith("menu:"))
async def cb_menu(cb: CallbackQuery) -> None:
    uid = cb.from_user.id
    offset = int(cb.data.split(":")[1])
    mode = prefs.get_mode(uid)
    offset = clamp_offset(mode, offset)
    prefs.set_offset(uid, offset)
    await safe_edit(
        cb.message,
        f"🎧 <b>Аудио-тексты учебника</b>\n{mode_label(mode)}",
        reply_markup=build_main_keyboard(uid, offset),
    )
    await cb.answer()


@dp.callback_query(F.data.startswith("page:"))
async def cb_page(cb: CallbackQuery) -> None:
    uid = cb.from_user.id
    page_num = int(cb.data.split(":")[1])
    items = catalog.by_page.get(page_num, [])
    if not items:
        await cb.answer("Нет аудио на этой странице", show_alert=True)
        return
    if len(items) == 1:
        await safe_edit(cb.message, format_item_text(items[0]), reply_markup=build_item_keyboard(items[0]["id"], uid))
    else:
        await safe_edit(
            cb.message,
            f"<b>Стр. {page_num}</b>",
            reply_markup=build_task_list_keyboard(items, uid),
        )
    await cb.answer()


@dp.callback_query(F.data.startswith("lesson:"))
async def cb_lesson(cb: CallbackQuery) -> None:
    uid = cb.from_user.id
    lesson_idx = int(cb.data.split(":")[1])
    if lesson_idx < 0 or lesson_idx >= len(catalog.lessons):
        await cb.answer("Урок не найден", show_alert=True)
        return
    lesson_name = catalog.lessons[lesson_idx]
    items = catalog.by_lesson.get(lesson_name, [])
    if len(items) == 1:
        await safe_edit(cb.message, format_item_text(items[0]), reply_markup=build_item_keyboard(items[0]["id"], uid))
    else:
        await safe_edit(
            cb.message,
            f"<b>{html.escape(lesson_name)}</b>",
            reply_markup=build_task_list_keyboard(items, uid),
        )
    await cb.answer()


@dp.callback_query(F.data.startswith("item:"))
async def cb_item(cb: CallbackQuery) -> None:
    uid = cb.from_user.id
    tid = int(cb.data.split(":")[1])
    item = catalog.by_id.get(tid)
    if not item:
        await cb.answer("Не найдено", show_alert=True)
        return
    await safe_edit(cb.message, format_item_text(item), reply_markup=build_item_keyboard(tid, uid))
    await cb.answer()


@dp.callback_query(F.data.startswith("audio:"))
async def cb_audio(cb: CallbackQuery) -> None:
    tid = int(cb.data.split(":")[1])
    item = catalog.by_id.get(tid)
    if not item:
        await cb.answer("Аудио не найдено", show_alert=True)
        return

    page = item.get("printed_page") or item.get("pdf_page")
    task = item.get("task", "")
    title = f"Стр. {page} · {task}"
    performer = item.get("short_lesson") or "Қазақ тілі"

    cached_id = prefs.get_audio_file_id(tid)
    if cached_id:
        await cb.answer("Отправляю аудио...")
        await cb.message.answer_audio(audio=cached_id, title=title, performer=performer)
        return

    audio_path = Path(item.get("resolved_audio_path") or "")
    if not audio_path.exists():
        await cb.answer("Аудиофайл не найден на сервере", show_alert=True)
        return

    await cb.answer("Загружаю аудио...")
    sent = await cb.message.answer_audio(
        audio=FSInputFile(audio_path, filename=f"str_{page}_{audio_path.name}"),
        title=title,
        performer=performer,
    )
    if sent.audio and sent.audio.file_id:
        prefs.set_audio_file_id(tid, sent.audio.file_id)


@dp.message(F.text)
async def handle_text_query(message: Message) -> None:
    uid = message.from_user.id
    query = (message.text or "").strip()

    if query.isdigit():
        page_num = int(query)
        items = catalog.by_page.get(page_num, [])
        if not items:
            await message.answer(f"На странице {page_num} аудио нет.")
            return
        if len(items) == 1:
            await message.answer(
                format_item_text(items[0]),
                reply_markup=build_item_keyboard(items[0]["id"], uid),
                disable_web_page_preview=True,
            )
        else:
            await message.answer(
                f"<b>Стр. {page_num}</b>",
                reply_markup=build_task_list_keyboard(items, uid),
            )
        return

    q_low = query.lower()
    matches = [
        it
        for it in catalog.items
        if q_low in str(it.get("lesson", "")).lower()
        or q_low in str(it.get("task", "")).lower()
        or q_low in str(it.get("final_text", "")).lower()
    ]
    if not matches:
        await message.answer("Ничего не найдено. Введи номер страницы (напр. <code>144</code>).")
        return

    await message.answer(
        f"Найдено: <b>{len(matches)}</b>",
        reply_markup=build_task_list_keyboard(matches[:10], uid),
    )


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
