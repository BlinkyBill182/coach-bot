"""Telegram bot: chat with the coach, reminders through the day, evening planning."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import datetime as dt
import logging
import os
import re
import time
from typing import Optional

import httpx
from telegram import (BotCommand, InlineKeyboardButton, InlineKeyboardMarkup, MenuButtonWebApp, Update,
                      WebAppInfo)
from telegram.constants import ChatAction
from telegram.error import InvalidToken
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler,
                          TypeHandler, filters)
from telegram.request import HTTPXRequest

from . import alarms, domain, eta, gcal, logs, menu, movement, onboarding, planner, reminders, report, stt, video, web
from .agent import BILLING_REPLY, PHOTO_ASK, Coach
from .gcal import Calendar
from .store import Store
from .tools import ToolRunner, week_summary, weekly_skip

log = logging.getLogger("coach")

TOKEN = os.environ["TELEGRAM_TOKEN"]
OWNER_ID = int(os.environ.get("OWNER_ID") or 0)
DB_PATH = os.environ.get("DB_PATH", "coach.db")
GOOGLE_TOKEN = os.environ.get("GOOGLE_TOKEN", "google_token.json")
# Service account key and the calendar shared with it (the owner's Gmail address). Either this or GOOGLE_TOKEN.
GOOGLE_SERVICE_ACCOUNT = os.environ.get("GOOGLE_SERVICE_ACCOUNT", "google_service_account.json")
GOOGLE_CALENDAR_ID = os.environ.get("GOOGLE_CALENDAR_ID", "")
WEB_URL = os.environ.get("WEB_URL", "")  # https://<host>/  (Mini App)
INSTALLED = os.environ.get("INSTALLED", "")  # the day the setup page finished; empty after an install by hand
# Google Tasks sync is off since 2026-10-21: the user works with the bot, and the tasks only duplicated its reminders.
GOOGLE_TASKS = os.environ.get("GOOGLE_TASKS") == "1"
# Planned reminders (wake, meals, leave, sets, packing, follow-ups). Set AUTO_REMINDERS=0 to switch them off;
# reminders the user asks for (alarms), snoozes, the 16:00 check and the 21:30 summary keep working.
AUTO_REMINDERS = os.environ.get("AUTO_REMINDERS", "1") != "0"

store = Store(DB_PATH)
cal = Calendar(GOOGLE_TOKEN, GOOGLE_CALENDAR_ID, GOOGLE_SERVICE_ACCOUNT)
coach = Coach(store, cal)


def is_owner(update: Update) -> bool:
    return bool(OWNER_ID) and update.effective_user is not None and update.effective_user.id == OWNER_ID


def app_button() -> list[InlineKeyboardButton]:
    return [InlineKeyboardButton("📊 לפתוח את המעקב", web_app=WebAppInfo(url=WEB_URL))] if WEB_URL else []


def keyboard(buttons: list[tuple[str, str]], with_app: bool = False) -> InlineKeyboardMarkup | None:
    rows = [[InlineKeyboardButton(domain.say(label), callback_data=data) for label, data in buttons]] if buttons else []
    if with_app and WEB_URL:
        rows.append(app_button())
    return InlineKeyboardMarkup(rows) if rows else None


def keyboard_rows(rows: list[tuple[str, str]]) -> InlineKeyboardMarkup:
    """One button a row, for longer labels."""
    return InlineKeyboardMarkup([[InlineKeyboardButton(domain.say(label), callback_data=data)] for label, data in rows])


def build_offers() -> list[tuple[str, str]]:
    """After the questionnaire: the example plan becomes theirs, each with one tap. Claude previews, they approve."""
    gym = onboarding.answers(store).get("gym")
    out = [("🍽️ תפריט מדברים שאני [[אוהב|אוהבת]]", "build:menu")]
    out.append(("🏋️ ימים ותרגילים אחרים" if gym else "🚶 תוכנית בלי חדר כושר", "build:week"))
    return out


def build_ask(what: str) -> str:
    """What the tap says to Claude, in the user's words."""
    gym = onboarding.answers(store).get("gym") or 0
    if what == "menu":
        return domain.say("תבנה לי תפריט קבוע, אחד ליום אימון ואחד ליום מנוחה, מדברים שאני [[אוכל|אוכלת]] ושיש לי בבית לפי השאלון, "
                          "ושמגיע ליעדים שלי. אם חסר לך משהו חשוב, תשאל אותי שאלה אחת לפני.")
    return domain.say(f"אני [[מתאמן|מתאמנת]] {gym} פעמים בשבוע. אני רוצה לשנות את הימים או את התרגילים. תציג לי בקצרה את השבוע הנוכחי ותשאל מה לשנות." if gym else
                      "אני לא [[מתאמן|מתאמנת]] בחדר כושר. תסדר לי שבוע בלי אימוני חדר כושר, עם משהו שאפשר לעשות בבית או הליכות.")


async def send(ctx: ContextTypes.DEFAULT_TYPE, text: str, buttons=None, with_app=False) -> None:
    text = domain.say(text)
    for i in range(0, len(text), 4000):
        last = i + 4000 >= len(text)
        await ctx.bot.send_message(OWNER_ID, text[i:i + 4000],
                                   reply_markup=keyboard(buttons or [], with_app) if last else None)


TYPING_EVERY = 4.5  # seconds: Telegram drops the sign after 5, and an answer takes about 15


async def answer(ctx: ContextTypes.DEFAULT_TYPE, content, history: str) -> str:
    """The coach's reply, with "typing" on screen until it's ready: ten silent seconds look like a bot that died."""
    async def typing() -> None:
        while True:
            try:
                await ctx.bot.send_chat_action(OWNER_ID, ChatAction.TYPING)
            except Exception as e:  # only the sign is lost
                log.debug("typing sign: %s", e)
            await asyncio.sleep(TYPING_EVERY)
    sign = asyncio.create_task(typing())
    try:
        return await coach.respond(OWNER_ID, content, history)
    finally:
        sign.cancel()


async def notify(ctx: ContextTypes.DEFAULT_TYPE, text: str, buttons=None, with_app=False) -> None:
    """A message the bot sends on its own (reminders, the traffic check, 21:30). Kept in the chat history once
    sent, so when the user asks about it Claude sees what it said."""
    await send(ctx, text, buttons, with_app)
    store.add_chat(OWNER_ID, "assistant", text)


# ---------- commands and messages ----------

async def log_update(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    u = update.effective_user
    msg = update.effective_message
    kind = "callback" if update.callback_query else ("location" if msg and msg.location else
                                                     "command" if update.message and (update.message.text or "").startswith("/") else "message")
    log.info("update %s from user %s (owner=%s)", kind, u.id if u else None, is_owner(update))


async def on_error(update: object, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    log.error("handler error", exc_info=ctx.error)
    report.fail(store, "handler")
    if isinstance(update, Update) and is_owner(update) and update.effective_chat:
        await ctx.bot.send_message(update.effective_chat.id, "משהו נכשל אצלי. כדאי לנסות שוב בעוד דקה.")

async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_owner(update):
        await update.message.reply_text(f"מספר המשתמש שלך: {update.effective_user.id}")
        return
    if onboarding.fresh_install(store):
        await send_onboarding(update)
        return
    await update.message.reply_text(
        "אני המאמן שלך. אפשר לכתוב לי מה אכלת, כמה שקלת ומה הרמת, או לשלוח תמונה של הצלחת.\n"
        "/today מצב היום · /plan התוכנית למחר · /app המעקב",
        reply_markup=InlineKeyboardMarkup([app_button()]) if WEB_URL else None)


async def send_onboarding(update: Update) -> None:
    await offer_onboarding(update.message.reply_text)


async def offer_onboarding(say) -> None:
    """The questionnaire is a page inside Telegram, like the tracker. say: sends one message to the owner."""
    if not WEB_URL:
        await say("השאלון הוא דף בתוך טלגרם, וצריך להגדיר WEB_URL כדי לפתוח אותו.")
        return
    url = WEB_URL.rstrip("/") + "/onboarding"
    await say("שאלון הפתיחה: כמה שאלות קצרות, שמהן אני בונה את הבסיס שלי עליך.",
              reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("📝 לפתוח את השאלון", web_app=WebAppInfo(url=url))]]))


async def cmd_onboarding(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if is_owner(update):
        await send_onboarding(update)


async def cmd_today(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_owner(update):
        return
    d = store.day(domain.today().isoformat())
    t, rem = domain.totals(d), domain.remaining(d)
    lines = [f"{domain.day_label(domain.today())}: {t['k']:,.0f} קק״ל, {t['p']:.0f} ג׳ חלבון.",
             f"נשאר: {max(0, rem['k']):,.0f} קק״ל, {max(0, rem['p']):.0f} ג׳ חלבון, {max(0, rem['c']):.0f} ג׳ פחמימה."]
    lines += [f"{'✓' if c['ok'] else '•'} {c['label']}: {c['det']}" for c in domain.checklist(d)]
    await update.message.reply_text("\n".join(lines), reply_markup=InlineKeyboardMarkup([app_button()]) if WEB_URL else None)


async def cmd_plan(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_owner(update):
        return
    tom = domain.today() + dt.timedelta(days=1)
    day = store.day(tom.isoformat())
    plan = domain.day_plan(store.schedule(), day)
    items, plans = store.library()
    cd = day["cycleDay"] or domain.planned_cycle(tom)
    lines = [f"מחר, {domain.day_label(tom)}: יום {cd}, {domain.CYCLE[cd]}."]
    for x in plan:
        lines.append(f"{x['t']} {x['n']}" + (f" · {x['d']}" if x.get("d") else ""))
        if x["kind"] == "train" and day["type"] == "train":
            lines += ["   " + s for s in domain.workout_lines(store.days(), items, plans, cd, tom.isoformat())]
    await update.message.reply_text("\n".join(lines))


async def cmd_app(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if is_owner(update) and WEB_URL:
        await update.message.reply_text("המעקב:", reply_markup=InlineKeyboardMarkup([app_button()]))


def with_quote(msg, text: str) -> str:
    """The user's message with the one they replied to: reminders aren't in the chat history, so "מה הכוונה" needs it."""
    q = getattr(msg, "reply_to_message", None)
    quoted = (q.text or q.caption or "") if q else ""
    return f"[בתגובה להודעה: «{quoted[:600]}»]\n{text}" if quoted else text


async def watched(update: Update, ctx: ContextTypes.DEFAULT_TYPE, question: str, data: bytes, suffix: str = ".mp4") -> tuple[str, str]:
    """Watch a video file: (the block Claude reads now, the shorter copy kept in the chat)."""
    status = await update.message.reply_text("🎬 צופה בסרטון…")
    try:
        r = await video.watch_file(data, suffix)
        seen = None
        if r.get("frames"):
            await ctx.bot.send_chat_action(OWNER_ID, ChatAction.TYPING)
            about = video.block({**r, "frames": []}, None).replace(video.END, "").strip()
            seen = await coach.describe_video(r["frames"], f"{about}\nהמשתמש כתב: {question or '(כלום)'}")
    except Exception:
        log.exception("watching a video failed")
        r, seen = {"ok": False, "reason": "תקלה אצלי בעיבוד"}, None
    finally:
        try:
            await status.delete()
        except Exception:
            pass
    return video.block(r, seen), video.block(r, seen, short=True)


async def on_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_owner(update):
        return
    if albums:  # "מה להזמין?" typed right after the photos belongs to them
        typed.append(update.message.text)
        return
    await ctx.bot.send_chat_action(OWNER_ID, ChatAction.TYPING)
    text = with_quote(update.message, update.message.text)
    link = video.find_link(update.message.text)
    if link:
        text += f"\n\n[קישור לסרטון מ{video.site(link)}. הבוט לא פותח קישורים כאלה: צריך לבקש את הסרטון עצמו כקובץ]"
    await send(ctx, await answer(ctx, text, text))


async def on_video(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    """A video file or a round video note: the same watch as a link, without the download."""
    if not is_owner(update):
        return
    media = update.message.video or update.message.video_note or update.message.document
    if (media.file_size or 0) > 20 * 1024 * 1024:  # the most a bot may download from Telegram
        await update.message.reply_text("הסרטון גדול מ-20MB, וטלגרם לא נותן לבוט להוריד אותו. אפשר לשלוח קטע קצר יותר.")
        return
    await ctx.bot.send_chat_action(OWNER_ID, ChatAction.TYPING)
    f = await media.get_file()
    data = bytes(await f.download_as_bytearray())
    caption = update.message.caption or ""
    suffix = os.path.splitext(getattr(media, "file_name", None) or "")[1] or ".mp4"
    full, short = await watched(update, ctx, caption, data=data, suffix=suffix)
    asked = with_quote(update.message, caption or "שלחתי סרטון.")
    await ctx.bot.send_chat_action(OWNER_ID, ChatAction.TYPING)
    reply = await answer(ctx, f"{asked}\n\n{full}", f"[סרטון] {asked}\n\n{short}")
    await send(ctx, reply)


IMAGE_TYPES, MAX_IMAGE = ("image/jpeg", "image/png", "image/webp"), 3_700_000  # what Claude takes: 5 MB after encoding
ALBUM_WAIT = 1.5  # seconds: photos sent together arrive as separate messages
albums: dict[str, list[Update]] = {}
typed: list[str] = []  # what they wrote right after an album, while its photos were still arriving


async def on_photo(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    """A photo, an image sent as a file (full quality, for small print), or several together: one question for all of them."""
    if not is_owner(update):
        return
    group = update.message.media_group_id
    if not group:
        await look([update], ctx)
        return
    albums.setdefault(group, []).append(update)
    if len(albums[group]) == 1:  # updates are handled one by one, so waiting here would hold back the rest of the album
        ctx.job_queue.run_once(lambda c: look_at_album(group, c), ALBUM_WAIT, job_kwargs={"misfire_grace_time": None})  # late is fine, skipped isn't


async def look_at_album(group: str, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    """Runs as a job, where an error reaches no one: the user hears about it here."""
    updates, words = albums.pop(group), "\n".join(typed)
    typed.clear()
    try:
        await look(updates, ctx, words)
    except Exception:
        log.exception("an album failed")
        await ctx.bot.send_message(OWNER_ID, "לא הצלחתי לקבל את התמונות. אפשר לשלוח אותן שוב?")


async def look(updates: list[Update], ctx: ContextTypes.DEFAULT_TYPE, words: str = "") -> None:
    await ctx.bot.send_chat_action(OWNER_ID, ChatAction.TYPING)
    blocks, skipped = [], 0
    for u in updates:
        doc = u.message.document
        if doc and (doc.mime_type not in IMAGE_TYPES or (doc.file_size or 0) > MAX_IMAGE):
            skipped += 1
            continue
        f = await (doc or u.message.photo[-1]).get_file()
        data = bytes(await f.download_as_bytearray())
        blocks.append({"type": "image", "source": {"type": "base64", "media_type": doc.mime_type if doc else "image/jpeg",
                                                   "data": base64.standard_b64encode(data).decode()}})
    if skipped:
        await ctx.bot.send_message(OWNER_ID, ("את הקובץ הזה" if skipped == 1 else f"{skipped} מהקבצים") + " אני לא מצליח לפתוח. אפשר לשלוח כתמונה רגילה, "
                                   "ואם הכתב קטן, כמה תמונות מקרוב.")
    if not blocks:
        return
    said = words or next((u.message.caption for u in updates if u.message.caption), None)
    caption = with_quote(updates[0].message, said or PHOTO_ASK)
    tag = "[תמונה]" if len(blocks) == 1 else f"[{len(blocks)} תמונות]"
    await send(ctx, await answer(ctx, [*blocks, {"type": "text", "text": caption}], f"{tag} {said or ''}".strip()))


async def cmd_order(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_owner(update):
        return
    await update.message.reply_text(domain.say(
        "[[שלח|שלחי]] לי את התפריט, ואציע שלוש מנות לפי מה שנשאר לך היום.\n\n"
        "• במסעדה: תמונה של התפריט.\n"
        "• באפליקציית משלוחים: צילום מסך של המנות.\n\n"
        "אפשר כמה תמונות ביחד."))


async def cmd_usage(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_owner(update):
        return
    await update.message.reply_text(report.summary(store))


async def on_voice(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_owner(update):
        return
    if not stt.enabled():
        await update.message.reply_text("הודעות קוליות עוד לא מחוברות. בינתיים אפשר לכתוב לי.")
        return
    await ctx.bot.send_chat_action(OWNER_ID, ChatAction.TYPING)
    media = update.message.voice or update.message.audio
    f = await media.get_file()
    data = bytes(await f.download_as_bytearray())
    try:
        text = await stt.transcribe(data, mime=media.mime_type or "audio/ogg")
    except Exception as e:  # network or API error
        log.error("transcription failed: %s", e)
        await update.message.reply_text("לא הצלחתי לתמלל את ההקלטה. אפשר לנסות שוב, או לכתוב.")
        return
    if not text:
        await update.message.reply_text("לא שמעתי כלום בהקלטה. אפשר לנסות שוב.")
        return
    asked = with_quote(update.message, text)
    reply = await answer(ctx, asked, f"[קולית] {asked}")
    await send(ctx, f"🎤 שמעתי: {text}\n\n{reply}")


async def on_location(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    """The user's location (live sharing arrives as edited messages) goes to the drive-time service, not to Claude."""
    if not is_owner(update):
        return
    msg = update.effective_message
    loc = msg.location
    when = msg.edit_date or msg.date
    store.set_meta("last_location", json.dumps({"lat": loc.latitude, "lon": loc.longitude, "ts": when.timestamp()}))
    # An active live location carries live_period; an edit without it means the sharing ended.
    movement.record(store, loc.latitude, loc.longitude, when.timestamp(), loc.horizontal_accuracy,
                    msg.date.timestamp() + loc.live_period if loc.live_period else None,
                    ended=bool(update.edited_message and not loc.live_period))
    saved = await eta.post_location(loc.latitude, loc.longitude, msg.edit_date or msg.date,
                                    accuracy=loc.horizontal_accuracy)
    if update.edited_message:
        return  # a live update: no reply
    if not eta.enabled():
        text = "זמני נסיעה מ-Waze עוד לא מחוברים, אז המיקום לא נשמר."
    elif not saved:
        text = "לא הצלחתי לשמור את המיקום. אפשר לנסות שוב בעוד רגע."
    elif loc.live_period:
        text = ("📍 מיקום חי מחובר. זמני הנסיעה יחושבו מהמקום שלך.\n"
                "כדי שאדע אם זזת היום, השיתוף צריך להתחיל עד 11:00 ולהימשך עד 17:00.")
    else:
        text = "📍 קיבלתי את המיקום."
    await msg.reply_text(text)


# ---------- logging a planned meal (button or checked-off task) ----------

def log_planned_meal(ds: str, i: int) -> dict | None:
    """Log plan entry i of day ds as eaten. Returns what's left, or None if it isn't a meal."""
    day = store.day(ds)
    plan = domain.day_plan(store.schedule(), day)
    if not 0 <= i < len(plan) or "p" not in plan[i]:
        return None
    x = plan[i]
    item = {"n": x["n"] + (f": {x['d']}" if x.get("d") else ""), "p": x["p"], "f": x["f"], "c": x["c"]}
    if "k" in x:
        item["k"] = x["k"]
    day["items"].append(item)
    if "קריאטין" in (x.get("d") or ""):
        day["cr"][0] = True
    day["water"] = (day.get("water") or 0) + domain.meal_water(x)  # water mixed into a shake counts
    store.save_day(day)
    ToolRunner(store, cal).rebalance(ds)
    return domain.remaining(store.day(ds))


# ---------- buttons ----------

def set_at_home_text(ds: str) -> str:
    """The user pressed "I'm home": today's on-the-go meals go back to their home versions."""
    d = store.day(ds)
    d["atHome"] = True
    plan = d.get("plan") or [dict(x) for x in domain.day_plan(store.schedule(), d)]
    domain.reconcile_away(plan, [], 0, domain.meal_template(store.schedule(), d["type"], ds), ds)
    d["plan"] = plan
    store.save_day(d)
    ToolRunner(store, cal).rebalance(ds)
    now_min = domain.now().hour * 60 + domain.now().minute
    plan = domain.day_plan(store.schedule(), store.day(ds))
    left = [f"{x['t']} {x['n']}: {x['d']}" for x in plan if x["kind"] == "meal" and "p" in x and (domain.minutes(x["t"]) or 0) > now_min]
    return "\n".join(["הבנתי, היום בבית. התוכנית חזרה לגרסה של הבית:", *left]) if left else "הבנתי, היום בבית."


async def on_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not is_owner(update):
        await q.answer()
        return
    parts = (q.data or "").split(":")
    kind = parts[0]
    if kind == "meal" and len(parts) == 3:
        ds, i = parts[1], int(parts[2])
        name = (domain.day_plan(store.schedule(), store.day(ds))[i:i + 1] or [{"n": ""}])[0]["n"]
        if name in domain.logged_plan_names(store.day(ds)):
            await q.answer("כבר נרשם")
            return
        rem = log_planned_meal(ds, i)
        if rem is None:
            await q.answer("לא מצאתי את הארוחה")
            return
        await q.answer("נרשם ✓")
        await q.edit_message_text(f"{q.message.text}\n\n✓ נרשם. נשאר היום {max(0, rem['k']):,.0f} קק״ל, {max(0, rem['p']):.0f} ג׳ חלבון.")
    elif kind == "build" and len(parts) == 2:
        await q.answer("רגע…")
        ask = build_ask(parts[1])
        await ctx.bot.send_chat_action(OWNER_ID, ChatAction.TYPING)
        await send(ctx, await answer(ctx, ask, ask))
    elif kind == "still" and len(parts) == 3:
        await q.answer()
        await q.edit_message_reply_markup(None)
        text = await still_choice(parts[1], parts[2])
        store.add_chat(OWNER_ID, "user", f"[כפתור בבדיקת התנועה: {parts[1]}]")
        store.add_chat(OWNER_ID, "assistant", text)
        await send(ctx, text)
    elif kind == "noworkout" and len(parts) == 2:
        await q.answer()
        await q.edit_message_reply_markup(None)
        text = await no_workout(parts[1])
        store.add_chat(OWNER_ID, "user", "[כפתור: לא התאמנתי]")
        store.add_chat(OWNER_ID, "assistant", text)
        await send(ctx, text)
    elif kind == "home" and len(parts) == 2:
        await q.answer("עדכנתי")
        store.add_chat(OWNER_ID, "user", "[כפתור: אני בבית]")
        await notify(ctx, set_at_home_text(parts[1]))
    elif kind == "water" and len(parts) == 3:
        ds, ml = parts[1], int(parts[2])
        day = store.day(ds)
        day["water"] = max(0, (day.get("water") or 0) + ml)
        store.save_day(day)
        got = day["water"]
        await q.answer(f"נרשם ✓ עכשיו {got:,} מ״ל" if ml > 0 else f"הורדתי {-ml} ✓ עכשיו {got:,} מ״ל")
        done = f"✓ נרשמו {ml} מ״ל." if ml > 0 else f"↩️ הורדתי {-ml} מ״ל."
        await q.edit_message_text(f"{done}\n{reminders.water_text(day)}", reply_markup=keyboard(reminders.water_buttons(ds)))
    elif kind == "cr" and len(parts) == 3:
        ds = parts[1]
        day = store.day(ds)
        day["cr"] = [True, False]
        store.save_day(day)
        await q.answer("נרשם ✓")
        await q.edit_message_text(f"{q.message.text}\n\n✓ קריאטין נרשם (5 ג׳).")
    elif kind == "snooze":
        key = ":".join(parts[1:])
        store.add_snooze(key + f":{time.time():.0f}", time.time() + 15 * 60,
                         {"text": q.message.text, "buttons": [[b.text, b.callback_data] for row in (q.message.reply_markup.inline_keyboard if q.message.reply_markup else []) for b in row if b.callback_data and not b.callback_data.startswith("snooze")]})
        await q.answer("אזכיר בעוד 15 דקות")
        await q.edit_message_reply_markup(None)
    elif kind == "asplan" and len(parts) == 2:
        ds = parts[1]
        runner = ToolRunner(store, cal)
        await runner.run("load_workout_plan", {"date": ds, "with_reps": True})
        d = store.day(ds)
        d["workout"]["fromPlan"] = True  # not counted as a workout until the user confirms it
        store.save_day(d)
        await runner.run("set_workout_done", {"date": ds, "done": True})
        day = store.day(ds)
        n = sum(len(domain.done_sets(e)) for e in day["workout"]["exercises"])
        if not n:  # the first time with these exercises: there are no earlier weights to fill in
            await q.answer()
            await q.edit_message_reply_markup(None)
            await notify(ctx, "באימון הראשון אין לי עדיין משקלים קודמים. [[תכתוב|תכתבי]] לי מה הרמת, למשל: לחיצת חזה, 30 ק״ג, 10 חזרות, 3 סטים. בפעם הבאה אמלא לבד.")
            return
        await q.answer("נרשם ✓")
        await q.edit_message_text(domain.say(f"{q.message.text}\n\n✓ רשמתי את האימון לפי התוכנית ({n} סטים). אם משהו היה שונה, [[תכתוב|תכתבי]] לי."))
    elif kind == "late" and len(parts) == 2:
        await q.answer()
        await q.edit_message_reply_markup(None)
        store.add_chat(OWNER_ID, "user", "[כפתור: לסדר מחדש את שאר היום]")
        if parts[1] != domain.today().isoformat():
            await notify(ctx, "זה כבר לא היום. אם היום התחיל מאוחר, [[תכתוב|תכתבי]] לי ואסדר אותו.")
            return
        plan = domain.day_plan(store.schedule(), store.day(parts[1]))
        if any(x.get("late") for x in plan):
            await notify(ctx, "כבר סידרתי את היום מחדש. /today מראה את מה שנשאר.")
            return
        await notify(ctx, reminders.late_text(ToolRunner(store, cal).late_day(parts[1])), with_app=True)
    elif kind == "sleep" and len(parts) == 3:
        ds, h = parts[1], int(parts[2])
        d = store.day(ds)
        d["sleep"] = h
        store.save_day(d)
        await q.answer(f"נרשם: {'4 או פחות' if h <= 4 else h} שעות ✓")
        await q.edit_message_reply_markup(None)
        now = domain.now()
        day = store.day(ds)
        text, buttons = reminders.sleep_reply(day, domain.day_plan(store.schedule(), day), now.hour * 60 + now.minute,
                                              ds == now.date().isoformat())
        if text:
            store.add_chat(OWNER_ID, "user", f"[כפתור: ישנתי {h} שעות]")
            await notify(ctx, text, buttons)
    elif kind == "lateno" and len(parts) == 2:
        await q.answer("סבבה")
        await q.edit_message_reply_markup(None)
    elif kind == "wk" and len(parts) == 3:
        await q.answer()
        await q.edit_message_reply_markup(None)
        store.add_chat(OWNER_ID, "user", f"[כפתור בסיכום השבועי: {'כן' if parts[1] == 'yes' else 'לא עכשיו'}]")
        await notify(ctx, weekly_answer(parts[1] == "yes", parts[2]))
    else:
        await q.answer()


# ---------- a day without moving ----------

async def still_choice(choice: str, ds: str) -> str:
    """The user's answer to the movement check. Nothing changed until now."""
    runner = ToolRunner(store, cal)
    if choice == "walk":
        at = runner.plan_walk(ds)
        return f"סגור. {movement.WALK_MIN} דקות הליכה, והאוכל נשאר כמו שהוא." + (f" אזכיר לך ב-{at}." if at else "")
    if choice == "cut":
        out, err = await runner.run("still_day", {"date": ds, "confirm": True})
        body = json.loads(out)
        if err or not body.get("applied"):
            log.warning("still_day not applied: %s", out)
            return "לא שיניתי כלום: ההצעה כבר לא בתוקף. [[תכתוב|תכתבי]] לי אם זה עדיין רלוונטי."
        meal = f" ב{body['meal']}" if body.get("meal") else ""
        return (f"עדכנתי ליום אחד: {body['carbs']} ג׳ פחמימות פחות{meal}. היעד היום {body['after']:,.0f} קק״ל, "
                "החלבון והשומן לא זזו. מחר חוזרים ליעד הרגיל.")
    return "בסדר, בלי שינוי."


async def no_workout(ds: str) -> str:
    """They said there was no workout: the same two steps as when they say it in the chat."""
    runner = ToolRunner(store, cal)
    await runner.run("skip_workout", {"date": ds, "reason": "לא היה אימון (כפתור)"})
    try:
        _, err = await runner.run("set_day_program", {"date": ds, "type": "rest"})
    except Exception:  # the calendar failed; the log is already right
        log.exception("set_day_program failed")
        err = True
    if err:
        return "רשמתי שלא היה אימון. לא הצלחתי לעדכן את התוכנית של היום, אז היעד אולי לא התעדכן."
    g = domain.day_target(store.day(ds))
    return f"רשמתי שלא היה אימון, והפכתי את היום ליום מנוחה. היעד: {g['k']:,.0f} קק״ל ו-{g['p']:g} ג׳ חלבון."


async def movement_check(ctx: ContextTypes.DEFAULT_TYPE, ds: str) -> None:
    """Rest days at 17:00: if live location shows they stayed put, offer a walk or fewer carbs. Unknown says nothing."""
    s = movement.state(store)
    st = movement.status(s, time.time())
    log.info("movement check %s: %s", ds, st)
    if st != "still":
        return
    out, err = await ToolRunner(store, cal).run("still_day", {"date": ds, "confirm": False})
    body = json.loads(out)
    if err or "preview" not in body:
        log.warning("still_day preview failed: %s", out)
        return
    text = movement.proposal_text(s, body["preview"], week_summary(store).get("change"), onboarding.answers(store).get("goal"))
    await notify(ctx, text, [("🚶 הליכה", f"still:walk:{ds}"), ("🍚 פחות פחמימות", f"still:cut:{ds}"), ("בלי שינוי", f"still:no:{ds}")])


# ---------- scheduled jobs ----------

async def tick(ctx: ContextTypes.DEFAULT_TYPE) -> None:
    """Every minute: send the day's due reminders, snoozes and the evening check-in."""
    if not OWNER_ID:
        return
    now = domain.now()
    store.program()  # live targets and week from config/program
    movement.roll_over(store, now.date())  # yesterday's coordinates go at midnight
    for a in alarms.take_due(store, now):  # reminders the user asked for; each is marked before it is sent
        try:
            await notify(ctx, f"⏰ {a['text']}")
            log.info("reminder %s sent (due %s)", a["id"], a["time"])
        except Exception:
            log.exception("reminder %s failed to send", a["id"])
    ds = now.date().isoformat()
    now_min = now.hour * 60 + now.minute
    day = store.day(ds)
    if not day["closed"]:
        plan = domain.day_plan(store.schedule(), day)
        items, plans = store.library()
        cd = day["cycleDay"] or domain.planned_cycle(now.date())
        lines = domain.workout_lines(store.days(), items, plans, cd, ds) if day["type"] == "train" else []
        all_days = store.days()
        mission = domain.key_lift(all_days, items, plans, cd, ds) if day["type"] == "train" else None
        streak = domain.streak_line(domain.streaks(all_days, now.date()))
        planned = reminders.day_reminders(day, plan, lines, mission, streak) + reminders.follow_ups(day, plan) if AUTO_REMINDERS else []
        # Nothing goes out on a stale plan: read the calendar first (and every 15 minutes, for new events).
        check_due = reminders.CHECK_AT <= now_min < reminders.CHECK_AT + 30 and not store.was_sent(f"{ds}:check16")
        fresh = {"has_gym": None}
        if AUTO_REMINDERS and (check_due or now.minute % 15 == 0
                               or any(not store.was_sent(r.key) for r in reminders.due(planned, now_min))):
            fresh = await planner.refresh_today(store, cal, now.date(), now_min)
            if fresh.get("gym_moved"):
                await notify(ctx, f"ראיתי ביומן שהאימון זז ל-{fresh['gym_moved']}. עדכנתי את התוכנית של היום.")
            if fresh.get("clash"):
                await notify(ctx, reminders.clash_text(fresh["clash"]))
            if fresh.get("gym_moved") or fresh.get("changes") or (fresh.get("clash") or {}).get("moved_to"):
                ToolRunner(store, cal).rebalance(ds)
                log.info("plan refreshed from the calendar: %s", fresh.get("changes") or fresh.get("gym_moved"))
                day = store.day(ds)
                plan = domain.day_plan(store.schedule(), day)
                planned = reminders.day_reminders(day, plan, lines, mission, streak) + reminders.follow_ups(day, plan)
        for r in reminders.due(planned, now_min):
            if r.key.endswith(":leave") and fresh.get("has_gym") is False:
                continue  # the gym event is gone from the calendar
            if r.key.endswith(":sets") and any(domain.done_sets(e) for e in day["workout"]["exercises"]):
                continue
            if r.key.endswith(":wake") and day["weight"] is not None:
                continue
            if ":meal:" in r.key:
                i = int(r.key.rsplit(":", 1)[1])
                if i < len(plan) and not domain.meal_still_needed(day, plan[i]):
                    continue  # the day is already (almost) on target
                if i < len(plan) and plan[i]["n"] in domain.logged_plan_names(day):
                    continue  # already logged
            if store.mark_sent(r.key):
                await notify(ctx, r.text, r.buttons)
        for at in reminders.WATER_CHECKS:  # a nudge only when the day trails an even pace by half a litre
            if AUTO_REMINDERS and at <= now_min < at + 30 and not store.was_sent(f"{ds}:water:{at}"):
                wake = next((domain.minutes(x["t"]) for x in plan if x["kind"] == "wake"), 8 * 60) or 8 * 60
                if domain.water_behind(day, now_min, wake) >= reminders.WATER_BEHIND and store.mark_sent(f"{ds}:water:{at}"):
                    await notify(ctx, reminders.water_text(day), reminders.water_buttons(ds))
        if reminders.CHECK_AT <= now_min < reminders.CHECK_AT + 30 and store.mark_sent(f"{ds}:check16"):
            gap = domain.behind(day, plan, now_min)
            if gap["logged"] == 0 or gap["k"] > reminders.BEHIND_K or gap["p"] > reminders.BEHIND_P:
                changes = ToolRunner(store, cal).rebalance(ds)
                now_day = store.day(ds)
                now_plan = domain.day_plan(store.schedule(), now_day)
                late = domain.missed_meals(now_day, now_plan, now_min) >= 2 and not any(x.get("late") for x in now_plan)
                await notify(ctx, reminders.afternoon_text(gap, changes, domain.remaining(now_day), late),
                             reminders.late_buttons(ds) if late else None, with_app=True)
    if (AUTO_REMINDERS and day["type"] == "rest" and not day["closed"]
            and movement.CHECK_AT <= now_min < movement.CHECK_AT + 30 and store.mark_sent(f"{ds}:move")):
        await movement_check(ctx, ds)
    if AUTO_REMINDERS:
        await traffic_check(ctx, now)
    if 3 * 60 + 30 <= now_min < 4 * 60 and store.mark_sent(f"{ds}:backup"):
        await asyncio.to_thread(daily_backup, now.date())
        store.prune_toollog()
    if now.minute % 5 == 0:
        await sync_tasks(ctx, now)
        await retry_pending(ctx)
    # Keep the prompt cache warm from the day's first Claude call until midnight (see Coach.keep_warm).
    if coach.last_call and now.hour >= 7 and time.time() - coach.last_call >= KEEP_WARM_S \
            and dt.datetime.fromtimestamp(coach.last_call, domain.TZ).date() == now.date():
        await coach.keep_warm(OWNER_ID)
    for s in store.due_snoozes(time.time()):
        await notify(ctx, s["text"], [tuple(b) for b in s.get("buttons") or []])
    if reminders.EVENING <= now_min < reminders.EVENING + 60 and store.mark_sent(f"{ds}:evening"):
        await evening(ctx, now)
    await trial_notice(ctx, now)


async def trial_notice(ctx: ContextTypes.DEFAULT_TYPE, now: dt.datetime) -> None:
    """Railway stops the bot when its trial month ends, and a stopped bot can't say why. So it says it a few days before, and pins it.
    Marked only once it went out: late is fine, lost is not."""
    if not (INSTALLED and os.environ.get("RAILWAY_PROJECT_ID")) or now.hour < 10 or store.was_sent("trial_ends"):
        return
    ends = dt.date.fromisoformat(INSTALLED) + dt.timedelta(days=30)
    if now.date() >= ends - dt.timedelta(days=6):
        msg = await ctx.bot.send_message(OWNER_ID, reminders.trial_ends(ends))
        store.mark_sent("trial_ends")
        await ctx.bot.pin_chat_message(OWNER_ID, msg.message_id)


async def traffic_check(ctx: ContextTypes.DEFAULT_TYPE, now: dt.datetime) -> None:
    """An hour before leaving for an away event: ask Waze again, and move the leave time if traffic changed."""
    try:
        moved = await planner.traffic_check(store, cal, now.date(), now.hour * 60 + now.minute)
    except Exception:
        log.exception("traffic check failed")
        return
    for old, new in moved:
        head = "🚗 עומסים" if new < old else "🚗 הכביש פנוי יותר"
        await notify(ctx, f"{head}: לצאת ב-{new} במקום {old}")


KEEP_WARM_S = 55 * 60  # under the 1-hour cache lifetime
BACKUP_DIR = os.path.join(os.path.dirname(os.path.abspath(DB_PATH)), "backups")
BACKUP_KEEP = 14


def daily_backup(d: dt.date) -> None:
    """03:30: a copy of the database next to it (data/backups), the last 14 days kept.
    For a copy off the server use scripts/export.py, and keep it private: it holds your health data."""
    try:
        os.makedirs(BACKUP_DIR, exist_ok=True)
        store.backup_to(os.path.join(BACKUP_DIR, f"coach-{d.isoformat()}.db"))
        old = sorted(f for f in os.listdir(BACKUP_DIR) if f.startswith("coach-") and f.endswith(".db"))[:-BACKUP_KEEP]
        for f in old:
            os.remove(os.path.join(BACKUP_DIR, f))
        log.info("backup written: coach-%s.db (%d removed)", d.isoformat(), len(old))
    except Exception:
        log.exception("daily backup failed")


async def retry_pending(ctx: ContextTypes.DEFAULT_TYPE) -> None:
    """Messages saved while the API had no credit: handle them in order once it works again."""
    for _ in range(5):
        q = store.pending()
        if not q:
            return
        item = q[0]
        reply = await coach.respond(item["chat_id"], item["content"], item["history"], queue=False)
        if reply == BILLING_REPLY:
            return  # still no credit; try again in 5 minutes
        store.set_pending(store.pending()[1:])
        await send(ctx, f"על ההודעה ששלחת כשהקרדיט נגמר (\"{item['history'][:60]}\"):\n\n{reply}")


async def sync_tasks(ctx: ContextTypes.DEFAULT_TYPE, now: dt.datetime) -> None:
    """Google Tasks: log checked-off meals, and rewrite a day's tasks when its plan changed."""
    if not GOOGLE_TASKS or not cal.tasks_enabled:
        return
    ds = now.date().isoformat()
    try:
        for task_id, idx in await asyncio.to_thread(cal.completed_tasks, ds):
            if not store.mark_sent(f"{ds}:task:{task_id}"):
                continue
            day = store.day(ds)
            plan = domain.day_plan(store.schedule(), day)
            if idx < len(plan) and "p" in plan[idx] and plan[idx]["n"] not in domain.logged_plan_names(day):
                rem = log_planned_meal(ds, idx)
                if rem is not None:
                    await send(ctx, f"✓ {plan[idx]['n']} נרשם מ-Google Tasks. נשאר היום {max(0, rem['k']):,.0f} קק״ל, {max(0, rem['p']):.0f} ג׳ חלבון.")
        tom = now.date() + dt.timedelta(days=1)
        days = [now.date()] + ([tom] if store.day(tom.isoformat()).get("plan") else [])
        items, plans = store.library()
        for d in days:
            day = store.day(d.isoformat())
            plan = domain.day_plan(store.schedule(), day)
            cd = day["cycleDay"] or domain.planned_cycle(d)
            lines = domain.workout_lines(store.days(), items, plans, cd, d.isoformat()) if day["type"] == "train" else []
            tasks = gcal.task_items(plan, lines, domain.PREP.get(d.weekday()) if menu.is_example(store) else None)
            sig = hashlib.sha1(json.dumps(tasks, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
            if store.get_meta(f"tasks:{d.isoformat()}") != sig:
                n = await asyncio.to_thread(cal.sync_day_tasks, d.isoformat(), tasks)
                store.set_meta(f"tasks:{d.isoformat()}", sig)
                log.info("google tasks for %s synced (%d created)", d, n)
    except Exception:
        log.exception("google tasks sync failed")


async def evening(ctx: ContextTypes.DEFAULT_TYPE, now: dt.datetime) -> None:
    ds = now.date().isoformat()
    day = store.day(ds)
    unreported = day["type"] == "train" and not day["workout"]["exercises"] and not day["closed"] and not day["workout"].get("skipped")
    # Nobody's workout is logged from the plan by itself: the bot asks, one tap answers.
    ask_gym = unreported
    stayed = ask_gym and movement.status(movement.state(store), now.timestamp()) == "still"
    tom = now.date() + dt.timedelta(days=1)
    try:
        result = await planner.plan_day(store, cal, tom)
    except Exception:
        log.exception("planning tomorrow failed")
        result = None
    await sync_tasks(ctx, now)
    week = week_summary(store) if now.weekday() == 6 else None
    all_days = store.days()
    extras = {"shopping": menu.shopping(store), "prs": domain.prs_on(all_days, ds), "streak": domain.streak_line(domain.streaks(all_days, now.date())),
              "progress": domain.progress_since_start(all_days) if week else []}
    await notify(ctx, reminders.evening_text(day, result, tom, False, week, extras), with_app=True)
    if week:
        await weekly(ctx, now.date())
    if ask_gym:
        question = ("לפי המיקום החי לא יצאת היום. " if stayed else "") + "עוד לא נרשם אימון היום. היה אימון?"
        await notify(ctx, question, [("✓ התאמנתי לפי התוכנית", f"asplan:{ds}"), ("לא התאמנתי", f"noworkout:{ds}")])


# ---------- the weekly review (Sundays at 21:30) ----------

async def weekly(ctx: ContextTypes.DEFAULT_TYPE, d: dt.date) -> None:
    items, plans = store.library()
    review = domain.weekly_review(store.days(), d, items, plans, weekly_skip(store, d), onboarding.calorie_floor(store))
    store.set_meta(f"weekly:{d.isoformat()}", json.dumps({"proposal": review["proposal"], "answer": None}, ensure_ascii=False))
    text, buttons = reminders.weekly_text(review)
    await notify(ctx, text, buttons)


def weekly_answer(yes: bool, ds: str) -> str:
    """The tap on the weekly proposal. Each proposal is answered once, within three days."""
    key = f"weekly:{ds}"
    rec = json.loads(store.get_meta(key) or "{}")
    p = rec.get("proposal")
    if not p or rec.get("answer"):
        return "כבר ענית על ההצעה הזאת."
    if (domain.today() - domain.parse_date(ds)).days > 3:
        return "ההצעה הזאת כבר ישנה. ביום ראשון יגיע סיכום חדש."
    rec["answer"] = "yes" if yes else "no"
    if not yes:
        store.set_meta(key, json.dumps(rec, ensure_ascii=False))
        return "בסדר, נשאר כמו שהוא. לא אציע את זה שוב בשבועיים הקרובים."
    text = ToolRunner(store, cal).weekly_apply(p)
    store.set_meta(key, json.dumps(rec, ensure_ascii=False))
    return text


async def post_init(app: Application) -> None:
    report.started(store)
    await app.bot.set_my_commands([BotCommand("today", "מצב היום"), BotCommand("plan", "התוכנית למחר"),
                                   BotCommand("order", "מה להזמין? לפי תפריט שמצלמים"),
                                   BotCommand("app", "המעקב"), BotCommand("onboarding", "שאלון פתיחה"),
                                   BotCommand("usage", "סיכום שימוש, רק מספרים")])
    if WEB_URL and OWNER_ID:
        await app.bot.set_chat_menu_button(OWNER_ID, MenuButtonWebApp("מעקב", WebAppInfo(url=WEB_URL)))
    await web.start(store, TOKEN, OWNER_ID, describe=coach.describe_build,
                    notify=lambda text: app.bot.send_message(OWNER_ID, text, reply_markup=keyboard_rows(build_offers())))
    if store.data("config/program"):  # installs from before the menu followed the targets and what they don't eat
        learned = onboarding.learn_avoid(store)
        if learned:
            log.info("foods the questionnaire's answer also rules out: %s", len(learned))
        menu.refit(store)
        cleared = menu.clear_avoided(store)
        if cleared:
            log.info("planned meals that held a food they avoid, changed: %s", len(cleared))
    if INSTALLED and not store.was_sent("onboarding"):  # the setup page took their /start
        await offer_onboarding(lambda text, **kw: app.bot.send_message(OWNER_ID, text, **kw))
        store.mark_sent("onboarding")
    if cal.enabled:
        log.info("%s", await asyncio.to_thread(cal.check))
    else:
        log.info("calendar: %s", cal.status())


def telegram_request() -> HTTPXRequest:
    """Tries again when the connection to Telegram can't be opened. A one-second drop lost the questionnaire's summary and its
    buttons (14.12.2026), and would lose a reminder. Only opening the connection is retried, so nothing is sent twice."""
    return HTTPXRequest(connection_pool_size=256, httpx_kwargs={
        "transport": httpx.AsyncHTTPTransport(retries=5, limits=httpx.Limits(max_connections=256, max_keepalive_connections=256))})


def main() -> None:
    logs.start()
    loaded = store.load_starter(os.path.join(os.path.dirname(__file__), "..", "starter"))
    if loaded:
        log.info("new install: loaded the starter plan %s", loaded)
    app = Application.builder().token(TOKEN).request(telegram_request()).post_init(post_init).build()
    app.add_handler(TypeHandler(Update, log_update), group=-1)
    app.add_error_handler(on_error)
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("today", cmd_today))
    app.add_handler(CommandHandler("plan", cmd_plan))
    app.add_handler(CommandHandler("app", cmd_app))
    app.add_handler(CommandHandler("order", cmd_order))
    app.add_handler(CommandHandler("usage", cmd_usage))
    app.add_handler(CommandHandler("onboarding", cmd_onboarding))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_handler(MessageHandler(filters.LOCATION & (filters.UpdateType.MESSAGE | filters.UpdateType.EDITED_MESSAGE),
                                   on_location))
    app.add_handler(MessageHandler(filters.PHOTO | filters.Document.IMAGE, on_photo))
    app.add_handler(MessageHandler(filters.VOICE | filters.AUDIO, on_voice))
    app.add_handler(MessageHandler(filters.VIDEO | filters.VIDEO_NOTE | filters.Document.VIDEO, on_video))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.job_queue.run_repeating(tick, interval=60, first=5)
    try:
        log.info("connecting to Telegram. Nothing after this line? Telegram is out of reach, and the bot keeps trying")
        # not exiting: Railway gives up on a bot that exited 10 times
        app.run_polling(allowed_updates=Update.ALL_TYPES, bootstrap_retries=-1)
    except InvalidToken:
        log.error("Telegram rejected the bot's token: it was revoked or replaced in BotFather. Put the new one in the server's settings.")
        time.sleep(60)  # Docker restarts the bot; not in a tight loop
        raise SystemExit(1)


if __name__ == "__main__":
    main()
