"""Minimalist Telegram bot for Kazakh textbook (Part 1 + Part 2) with native Telegram button styles."""

from __future__ import annotations

import asyncio
import html
import logging
import os
import time
from pathlib import Path

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from aiogram.filters import CommandStart
from aiogram.types import CallbackQuery, ErrorEvent, FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup, Message
from dotenv import load_dotenv

from storage import MultiPartCatalog, UserPrefs

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

BOT_TOKEN = os.environ["BOT_TOKEN"]
PAGES_PER_VIEW = 15
LESSONS_PER_VIEW = 8

prefs = UserPrefs()
catalog = MultiPartCatalog()
dp = Dispatcher()
_audio_cooldown: dict[int, float] = {}


def mode_label(mode: str) -> str:
    return "По страницам" if mode == "page" else "По урокам"


def part_label(part: int) -> str:
    return "1-я часть (бөлім 1–6)" if part == 1 else "2-я часть (бөлім 7–13)"


def clamp_offset(part: int, mode: str, offset: int) -> int:
    pc = catalog.get(part)
    total = len(pc.pages) if mode == "page" else len(pc.lessons)
    step = PAGES_PER_VIEW if mode == "page" else LESSONS_PER_VIEW
    if total == 0:
        return 0
    max_offset = ((total - 1) // step) * step
    return max(0, min(offset, max_offset))


def build_main_keyboard(user_id: int, offset: int | None = None) -> InlineKeyboardMarkup:
    part, mode, saved_offset = prefs.get_state(user_id)
    if offset is None:
        offset = saved_offset
    offset = clamp_offset(part, mode, offset)
    pc = catalog.get(part)

    rows: list[list[InlineKeyboardButton]] = []
    if mode == "page":
        step = PAGES_PER_VIEW
        total = len(pc.pages)
        slice_pages = pc.pages[offset : offset + step]
        for i in range(0, len(slice_pages), 3):
            rows.append(
                [InlineKeyboardButton(text=f"Стр. {p}", callback_data=f"page:{part}:{p}") for p in slice_pages[i : i + 3]]
            )
    else:
        step = LESSONS_PER_VIEW
        total = len(pc.lessons)
        slice_lessons = pc.lessons[offset : offset + step]
        for idx, lesson_name in enumerate(slice_lessons, start=offset):
            short = lesson_name if len(lesson_name) <= 44 else lesson_name[:41] + "…"
            rows.append([InlineKeyboardButton(text=short, callback_data=f"lesson:{part}:{idx}")])

    cur_pg = (offset // step) + 1
    total_pgs = max(1, (total + step - 1) // step)
    nav: list[InlineKeyboardButton] = []
    if offset > 0:
        nav.append(InlineKeyboardButton(text="‹ Назад", callback_data=f"menu:{max(0, offset - step)}"))
    if total_pgs > 1:
        nav.append(InlineKeyboardButton(text=f"{cur_pg} / {total_pgs}", callback_data="noop"))
    if offset + step < total:
        nav.append(InlineKeyboardButton(text="Далее ›", callback_data=f"menu:{offset + step}"))
    if nav:
        rows.append(nav)

    # Native colored active part button (primary = blue, default = neutral)
    rows.append(
        [
            InlineKeyboardButton(
                text="1-я часть",
                callback_data="part:1",
                style="primary" if part == 1 else None,
            ),
            InlineKeyboardButton(
                text="2-я часть",
                callback_data="part:2",
                style="primary" if part == 2 else None,
            ),
        ]
    )

    # Native green toggle button for view mode
    switch_text = "Переключить: По урокам" if mode == "page" else "Переключить: По страницам"
    rows.append([InlineKeyboardButton(text=switch_text, callback_data="toggle_mode", style="success")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_task_list_keyboard(items: list[dict], user_id: int, show_part_tag: bool = False) -> InlineKeyboardMarkup:
    _, mode, saved_offset = prefs.get_state(user_id)
    rows: list[list[InlineKeyboardButton]] = []
    for item in items:
        p = item["part"]
        prefix = f"[{p}-я ч.] " if show_part_tag else ""
        if mode == "page":
            label = f"{prefix}{item['task']} · {item.get('short_lesson', item['lesson'])[:28]}"
        else:
            label = f"{prefix}{item['task']} · стр. {item.get('printed_page', '?')}"
        rows.append([InlineKeyboardButton(text=label[:60], callback_data=f"item:{p}:{item['id']}")])
    rows.append([InlineKeyboardButton(text="‹ К списку", callback_data=f"menu:{saved_offset}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_item_keyboard(part: int, item_id: int, user_id: int) -> InlineKeyboardMarkup:
    saved_offset = prefs.get_offset(user_id)
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Скачать аудио", callback_data=f"audio:{part}:{item_id}", style="primary")],
            [InlineKeyboardButton(text="‹ К списку", callback_data=f"menu:{saved_offset}")],
        ]
    )


def format_item_text(item: dict) -> str:
    part = item.get("part", 1)
    page = item.get("printed_page") or item.get("pdf_page")
    lesson = html.escape(str(item.get("short_lesson") or item.get("lesson", "")))
    task = html.escape(str(item.get("task", "")))
    text = html.escape(str(item.get("final_text") or ""))

    return (
        f"<b>{part}-я часть · Стр. {page} · {task}</b>\n"
        f"{lesson}\n\n"
        f"<blockquote>{text}</blockquote>"
    )


def menu_header(part: int, mode: str) -> str:
    return f"<b>Аудио-тексты</b> · {part_label(part)}\n{mode_label(mode)}"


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
    part, mode, offset = prefs.get_state(uid)
    await message.answer(
        f"{menu_header(part, mode)}\nНапиши номер страницы (напр. <code>144</code>) или выбери ниже:",
        reply_markup=build_main_keyboard(uid, offset),
    )


@dp.callback_query(F.data == "noop")
async def cb_noop(cb: CallbackQuery) -> None:
    await cb.answer()


@dp.callback_query(F.data.startswith("part:"))
async def cb_part(cb: CallbackQuery) -> None:
    uid = cb.from_user.id
    new_part = int(cb.data.split(":")[1])
    prefs.set_part(uid, new_part)
    mode = prefs.get_mode(uid)
    await cb.answer(part_label(new_part))
    await safe_edit(cb.message, menu_header(new_part, mode), reply_markup=build_main_keyboard(uid, 0))


@dp.callback_query(F.data == "toggle_mode")
async def cb_toggle_mode(cb: CallbackQuery) -> None:
    uid = cb.from_user.id
    new_mode = prefs.toggle_mode(uid)
    part = prefs.get_part(uid)
    await cb.answer(mode_label(new_mode))
    await safe_edit(cb.message, menu_header(part, new_mode), reply_markup=build_main_keyboard(uid, 0))


@dp.callback_query(F.data.startswith("menu:"))
async def cb_menu(cb: CallbackQuery) -> None:
    uid = cb.from_user.id
    part, mode, _ = prefs.get_state(uid)
    offset = clamp_offset(part, mode, int(cb.data.split(":")[1]))
    prefs.set_offset(uid, offset)
    await safe_edit(cb.message, menu_header(part, mode), reply_markup=build_main_keyboard(uid, offset))
    await cb.answer()


@dp.callback_query(F.data.startswith("page:"))
async def cb_page(cb: CallbackQuery) -> None:
    uid = cb.from_user.id
    _, p_str, pg_str = cb.data.split(":")
    part, page_num = int(p_str), int(pg_str)
    items = catalog.get(part).by_page.get(page_num, [])
    if not items:
        await cb.answer("Нет аудио на этой странице", show_alert=True)
        return
    if len(items) == 1:
        await safe_edit(cb.message, format_item_text(items[0]), reply_markup=build_item_keyboard(part, items[0]["id"], uid))
    else:
        await safe_edit(cb.message, f"<b>{part}-я часть · Стр. {page_num}</b>", reply_markup=build_task_list_keyboard(items, uid))
    await cb.answer()


@dp.callback_query(F.data.startswith("lesson:"))
async def cb_lesson(cb: CallbackQuery) -> None:
    uid = cb.from_user.id
    _, p_str, idx_str = cb.data.split(":")
    part, lesson_idx = int(p_str), int(idx_str)
    pc = catalog.get(part)
    if lesson_idx < 0 or lesson_idx >= len(pc.lessons):
        await cb.answer("Урок не найден", show_alert=True)
        return
    lesson_name = pc.lessons[lesson_idx]
    items = pc.by_lesson.get(lesson_name, [])
    if len(items) == 1:
        await safe_edit(cb.message, format_item_text(items[0]), reply_markup=build_item_keyboard(part, items[0]["id"], uid))
    else:
        await safe_edit(cb.message, f"<b>{html.escape(lesson_name)}</b>", reply_markup=build_task_list_keyboard(items, uid))
    await cb.answer()


@dp.callback_query(F.data.startswith("item:"))
async def cb_item(cb: CallbackQuery) -> None:
    uid = cb.from_user.id
    _, p_str, tid_str = cb.data.split(":")
    part, tid = int(p_str), int(tid_str)
    item = catalog.get_item(part, tid)
    if not item:
        await cb.answer("Не найдено", show_alert=True)
        return
    await safe_edit(cb.message, format_item_text(item), reply_markup=build_item_keyboard(part, tid, uid))
    await cb.answer()


@dp.callback_query(F.data.startswith("audio:"))
async def cb_audio(cb: CallbackQuery) -> None:
    uid = cb.from_user.id
    now = time.monotonic()
    if now - _audio_cooldown.get(uid, 0.0) < 2.0:
        await cb.answer("Подожди секунду...")
        return
    _audio_cooldown[uid] = now

    _, p_str, tid_str = cb.data.split(":")
    part, tid = int(p_str), int(tid_str)
    item = catalog.get_item(part, tid)
    if not item:
        await cb.answer("Аудио не найдено", show_alert=True)
        return

    page = item.get("printed_page") or item.get("pdf_page")
    task = item.get("task", "")
    title = f"{part}-я ч. · Стр. {page} · {task}"
    performer = item.get("short_lesson") or "Қазақ тілі"

    cached_id = prefs.get_audio_file_id(part, tid)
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
        audio=FSInputFile(audio_path, filename=f"p{part}_str{page}_{audio_path.name}"),
        title=title,
        performer=performer,
    )
    if sent.audio and sent.audio.file_id:
        prefs.set_audio_file_id(part, tid, sent.audio.file_id)


@dp.message(F.text)
async def handle_text_query(message: Message) -> None:
    uid = message.from_user.id
    cur_part = prefs.get_part(uid)
    query = (message.text or "").strip()

    if query.isdigit():
        page_num = int(query)
        in_cur = catalog.get(cur_part).by_page.get(page_num, [])
        other_part = 2 if cur_part == 1 else 1
        in_other = catalog.get(other_part).by_page.get(page_num, [])
        combined = in_cur + in_other

        if not combined:
            await message.answer(f"На странице {page_num} аудио нет.")
            return
        if len(combined) == 1:
            it = combined[0]
            await message.answer(
                format_item_text(it),
                reply_markup=build_item_keyboard(it["part"], it["id"], uid),
                disable_web_page_preview=True,
            )
        else:
            await message.answer(
                f"<b>Стр. {page_num}</b>",
                reply_markup=build_task_list_keyboard(combined, uid, show_part_tag=bool(in_cur and in_other)),
            )
        return

    q_low = query.lower()
    matches: list[dict] = []
    for p in (cur_part, 2 if cur_part == 1 else 1):
        for it in catalog.get(p).items:
            if (
                q_low in str(it.get("lesson", "")).lower()
                or q_low in str(it.get("task", "")).lower()
                or q_low in str(it.get("final_text", "")).lower()
            ):
                matches.append(it)

    if not matches:
        await message.answer("Ничего не найдено. Введи номер страницы (напр. <code>144</code>).")
        return

    await message.answer(
        f"Найдено: <b>{len(matches)}</b>",
        reply_markup=build_task_list_keyboard(matches[:10], uid, show_part_tag=True),
    )


@dp.errors()
async def on_error(event: ErrorEvent) -> bool:
    exc = event.exception
    if isinstance(exc, TelegramRetryAfter):
        logging.warning("Telegram flood limit: retry after %ss", exc.retry_after)
        await asyncio.sleep(min(exc.retry_after, 5))
        return True
    if isinstance(exc, TelegramBadRequest) and "query is too old" in str(exc).lower():
        return True
    logging.exception("Unhandled bot error: %s", exc)
    return True


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    await dp.start_polling(bot, drop_pending_updates=True)


if __name__ == "__main__":
    asyncio.run(main())
