import asyncio, re, hashlib, hmac, html, json, os, sqlite3, time
from urllib.parse import parse_qsl
from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command, CommandObject
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import (Message, CallbackQuery, InlineKeyboardMarkup,
                           InlineKeyboardButton, BufferedInputFile,
                           ReplyKeyboardMarkup, KeyboardButton)

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

BOT_TOKEN = os.environ["BOT_TOKEN"]
CHANNEL_ID = int(os.environ["CHANNEL_ID"])
PARTNER = "@Twixiwice"
CHANNEL_URL = "https://t.me/new_zvuk"
PARTNER_URL = "https://t.me/Twixiwice"
APP_LINK = os.environ.get("MINIAPP_LINK", "https://t.me/newzvuk_bot/app")

DATA_DIR = os.environ.get("DATA_DIR", ".")
os.makedirs(DATA_DIR, exist_ok=True)
db = sqlite3.connect(os.path.join(DATA_DIR, "bot.db"), check_same_thread=False)
db.execute("create table if not exists tracks(id integer primary key autoincrement, author text, title text)")
db.execute("create table if not exists votes(track_id int, user_id int, score int, primary key(track_id, user_id))")
db.execute("create table if not exists playlist(user_id int, track_id int, primary key(user_id, track_id))")
db.execute("create table if not exists artists(user_id integer primary key, name text, tg text, bio text default '', sc text default '')")
for col in ("author_id int", "file_id text", "msg_id int", "created int", "msg2 int", "cover text", "lyrics text"):
    try:
        db.execute(f"alter table tracks add column {col}")
    except sqlite3.OperationalError:
        pass
for col in ("photo text", "tgk text", "tiktok text", "ym text", "spotify text", "vk text", "ig text", "card int default 0"):
    try:
        db.execute(f"alter table artists add column {col}")
    except sqlite3.OperationalError:
        pass
for col in ("r1 real", "r2 real", "r3 real", "r4 real", "r5 real"):
    try:
        db.execute(f"alter table votes add column {col}")
    except sqlite3.OperationalError:
        pass
# чистим тех, кто не создавал карточку и не публиковал треки
db.execute("delete from artists where coalesce(card, 0)=0 and user_id not in "
           "(select author_id from tracks where author_id is not null)")
db.commit()

bot = Bot(BOT_TOKEN)
dp = Dispatcher()
pending = {}  # user_id -> трек, который ждёт обложку


def rating_kb(tid: int) -> InlineKeyboardMarkup:
    btns = [InlineKeyboardButton(text=str(n), callback_data=f"r:{tid}:{n}") for n in range(1, 11)]
    aid = (db.execute("select author_id from tracks where id=?", (tid,)).fetchone() or [0])[0] or 0
    link = lambda t, p: InlineKeyboardButton(text=t, url=f"{APP_LINK}?startapp={p}")
    return InlineKeyboardMarkup(inline_keyboard=[btns[:5], btns[5:], [
        link("👤 Музыкант", f"artist_{aid}"), link("➕ Плейлист", f"playlist_{tid}")]])


def conditions_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📢 Подписаться на «Новый звук»", url=CHANNEL_URL)],
        [InlineKeyboardButton(text="🤝 Подписаться на канал-партнёр", url=PARTNER_URL)],
        [InlineKeyboardButton(text="🔍 Проверить условия", callback_data="check")],
    ])


UPLOAD_BTN = "🎵 Загрузить трек"
CARD_BTN = "🎤 Карточка артиста"
VIDEO_BTN = "🎬 Лирик-видео"
TEXT_BTN = "📝 Текст песни"
main_kb = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text=UPLOAD_BTN), KeyboardButton(text=CARD_BTN)], [KeyboardButton(text=VIDEO_BTN), KeyboardButton(text=TEXT_BTN)]], resize_keyboard=True)

skip_kb = InlineKeyboardMarkup(inline_keyboard=[
    [InlineKeyboardButton(text="⏭ ПРОПУСТИТЬ", callback_data="skip")]])


def caption(tid: int) -> str:
    title, author = db.execute("select title, author from tracks where id=?", (tid,)).fetchone()
    avg, cnt = db.execute("select avg(score), count(*) from votes where track_id=?", (tid,)).fetchone()
    filled = round(avg) if cnt else 0
    bar = "▰" * filled + "▱" * (10 - filled)
    rating = f"{bar} {avg:.1f} ({cnt})" if cnt else f"{bar} пока нет оценок"
    return (f"<b>✦ НОВЫЙ ЗВУК ✦\n🎧 {html.escape(title)}\n🎤 {html.escape(author or '')}\n"
            f"📊 {rating}\n🔥 Оценивай в приложении ↓</b>")


async def missing_subs(user_id: int) -> list:
    missing = []
    for chat, name in ((CHANNEL_ID, "«Новый звук»"), (PARTNER, "канал-партнёр")):
        try:
            member = await bot.get_chat_member(chat, user_id)
            ok = member.status in ("member", "administrator", "creator")
        except Exception as e:
            print("Ошибка проверки подписки:", chat, e)
            ok = False
        if not ok:
            missing.append(name)
    return missing


START_TEXT = (
    "🎧 <b>Привет! Добро пожаловать в «Новый звук».</b>\n\n"
    "🎤 Пишешь музыку? Отправь мне трек, и слушатели оценят его от 1 до 10.\n"
    "📎 Файлы (трек и видео) не больше <b>20 МБ</b>.\n\n"
    "⚠️ <b>Что нужно сделать перед отправкой:</b>\n\n"
    "1️⃣ Подписаться на <b>«Новый звук»</b>\n"
    "2️⃣ Подписаться на <b>канал-партнёр</b>\n\n"
    "После этого нажми <b>«Проверить условия»</b> 👇"
)


@dp.message(CommandStart())
async def start(m: Message):
    await m.answer(START_TEXT, parse_mode="HTML", reply_markup=conditions_kb())
    await m.answer("Когда будешь готов, жми кнопку «Загрузить трек» внизу 👇", reply_markup=main_kb)


@dp.callback_query(F.data == "check")
async def on_check(cb: CallbackQuery):
    missing = await missing_subs(cb.from_user.id)
    if missing:
        await cb.answer("❌ Ты ещё не подписан на: " + ", ".join(missing), show_alert=True)
    else:
        await cb.answer("Всё в порядке!")
        await cb.message.answer(
            "🎉 <b>Условия выполнены!</b>\n\n🎵 Теперь отправь мне свой трек аудиофайлом (до 20 МБ).",
            parse_mode="HTML", reply_markup=main_kb,
        )


@dp.message(F.text == UPLOAD_BTN)
async def on_upload(m: Message):
    missing = await missing_subs(m.from_user.id)
    if missing:
        await m.answer(
            "🔒 Сначала подпишись на: <b>" + ", ".join(missing) + "</b>\nПотом нажми «Проверить условия» 👇",
            parse_mode="HTML", reply_markup=conditions_kb(),
        )
    else:
        await m.answer("🎧 <b>Отправь мне свой трек аудиофайлом</b>\n📎 Максимальный размер: 20 МБ.", parse_mode="HTML", reply_markup=main_kb)


@dp.message(F.audio)
async def on_audio(m: Message):
    missing = await missing_subs(m.from_user.id)
    if missing:
        await m.answer(
            "🔒 <b>Трек не опубликован.</b>\n\nСначала подпишись на: <b>" + ", ".join(missing) + "</b>\n"
            "Потом нажми «Проверить условия» и отправь трек ещё раз 👇",
            parse_mode="HTML", reply_markup=conditions_kb(),
        )
        return
    a = m.audio
    if (a.file_size or 0) > 20 * 1024 * 1024:
        await m.answer("⚠️ <b>Файл слишком большой.</b>\nМаксимальный размер трека: <b>20 МБ</b>.\n"
                       "Сожми mp3 (например, до 192 кбит/с) и отправь снова.", parse_mode="HTML")
        return
    pending[m.from_user.id] = {
        "file_id": a.file_id,
        "filename": a.file_name or "track.mp3",
        "title": a.title or a.file_name or "Без названия",
        "performer": a.performer,
        "raw_title": a.title,
    }
    pending[m.from_user.id]["step"] = "title"
    await m.answer("✍️ <b>Как назвать трек?</b>\nНапиши название сообщением, и я пришлю mp3 с новым названием.",
                   parse_mode="HTML", reply_markup=keep_kb)


keep_kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Оставить как есть", callback_data="tkeep")]])


async def ask_cover(msg):
    await msg.answer(
        "🖼 <b>Добавь обложку к треку</b>\n\nОтправь картинку сообщением (как фото).\n"
        "Если обложки нет, нажми кнопку снизу 👇",
        parse_mode="HTML", reply_markup=skip_kb,
    )


@dp.message(F.text, lambda m: m.from_user.id in pending and pending[m.from_user.id].get("step") == "title"
            and m.text not in (UPLOAD_BTN, CARD_BTN, VIDEO_BTN, TEXT_BTN))
async def on_title(m: Message):
    p = pending[m.from_user.id]
    p["title"] = p["raw_title"] = m.text.strip()[:100]
    p["renamed"], p["step"] = True, "cover"
    await ask_cover(m)


@dp.callback_query(F.data == "tkeep")
async def on_keep(cb: CallbackQuery):
    await cb.answer()
    p = pending.get(cb.from_user.id)
    if not p:
        await cb.message.answer("Отправь трек заново 🎵")
        return
    p["step"] = "cover"
    try:
        await cb.message.edit_reply_markup(reply_markup=None)
    except TelegramBadRequest:
        pass
    await ask_cover(cb.message)


async def publish(user, msg: Message, photo=None):
    p = pending.pop(user.id, None)
    if not p:
        await msg.answer("Сначала отправь трек 🎵")
        return
    author = f"@{user.username}" if user.username else user.full_name
    tid = db.execute("insert into tracks(author, title, author_id, file_id, created, cover) values(?, ?, ?, ?, ?, ?)",
                     (author, p["title"], user.id, p["file_id"], int(time.time()),
                      photo[-1].file_id if photo else None)).lastrowid
    db.execute("insert or ignore into artists(user_id, name, tg) values(?, ?, ?)",
               (user.id, user.full_name, user.username or ""))
    db.commit()

    audio_in = p["file_id"]
    if p.get("renamed"):
        try:
            audio_in = BufferedInputFile((await bot.download(p["file_id"])).read(), filename=p["title"] + ".mp3")
        except Exception as e:
            print("Не удалось переименовать mp3:", repr(e))
    perf = p["performer"] or author
    if photo:
        post = await bot.send_photo(CHANNEL_ID, photo[-1].file_id,
                                    caption=caption(tid), parse_mode="HTML", reply_markup=rating_kb(tid))
        second = await bot.send_audio(CHANNEL_ID, audio_in, title=p["title"], performer=perf,
                                      reply_to_message_id=post.message_id)
        mid, mid2 = post.message_id, second.message_id
        fid = second.audio.file_id if second.audio else p["file_id"]
    else:
        sent = await bot.send_audio(CHANNEL_ID, audio_in, title=p["title"], performer=perf,
                                    caption=caption(tid), parse_mode="HTML", reply_markup=rating_kb(tid))
        mid, mid2 = sent.message_id, None
        fid = sent.audio.file_id if sent.audio else p["file_id"]
    db.execute("update tracks set msg_id=?, msg2=?, file_id=? where id=?", (mid, mid2, fid, tid))
    db.commit()
    await msg.answer(
        "✅ <b>Готово! Твой трек опубликован</b>\n\n"
        f"🎵 <b>{html.escape(p['title'])}</b>\n"
        "⭐ Слушатели уже могут поставить ему оценку от 1 до 10\n\n"
        "🎧 Смотри в канале: t.me/new_zvuk\n"
        "🔥 Хочешь выложить ещё? Жми «Загрузить трек» внизу 👇",
        parse_mode="HTML", reply_markup=main_kb,
    )


@dp.message(F.photo)
async def on_photo(m: Message):
    if m.from_user.id in card_state:
        if CARD_STEPS[card_state[m.from_user.id]["i"]][0] == "photo":
            await card_next(m, m.from_user, m.photo[-1].file_id)
        return
    await publish(m.from_user, m, m.photo)


@dp.callback_query(F.data == "skip")
async def on_skip(cb: CallbackQuery):
    await cb.answer()
    try:
        await cb.message.edit_reply_markup(reply_markup=None)
    except TelegramBadRequest:
        pass
    await publish(cb.from_user, cb.message, None)


@dp.callback_query(F.data.startswith("r:"))
async def on_rate(cb: CallbackQuery):
    _, tid, score = cb.data.split(":")
    tid, score = int(tid), int(score)
    if not db.execute("select 1 from tracks where id=?", (tid,)).fetchone():
        await cb.answer("Этот пост устарел: трек не найден в базе бота.", show_alert=True)
        return
    db.execute("insert or replace into votes(track_id, user_id, score) values(?, ?, ?)", (tid, cb.from_user.id, score))
    db.commit()
    try:
        await cb.message.edit_caption(caption=caption(tid), parse_mode="HTML", reply_markup=rating_kb(tid))
    except Exception:
        pass
    await cb.answer(f"Твоя оценка: {score}")


@dp.message(Command("bio", "sc"))
async def profile_cmd(m: Message, command: CommandObject):
    if not command.args:
        await m.answer(f"Напиши так: /{command.command} твой текст")
        return
    db.execute("insert or ignore into artists(user_id, name, tg) values(?, ?, ?)",
               (m.from_user.id, m.from_user.full_name, m.from_user.username or ""))
    col = "bio" if command.command == "bio" else "sc"
    db.execute(f"update artists set {col}=? where user_id=?", (command.args[:300], m.from_user.id))
    db.commit()
    await m.answer("Сохранено ✅")


# ---------- Карточка артиста: диалог в боте ----------
CARD_STEPS = [
    ("name", "💎 <b>Как тебя называть?</b>\nИмя артиста или название проекта."),
    ("photo", "📷 <b>Пришли фото для карточки.</b>\nНеобязательно твоё, главное чтобы была."),
    ("bio", "🤪 <b>О себе:</b> пара предложений."),
    ("tgk", "📲 <b>Ссылка на твой тгк.</b>\nБесплатная реклама, если выложишь пост про «Новый звук»."),
    ("sc", "🌟 <b>Ссылка на SoundCloud.</b>\nБесплатная реклама, если подпишешься: https://on.soundcloud.com/1AncI07y5ufod0bxp6"),
    ("tiktok", "1️⃣ <b>Ссылка на TikTok.</b>\nБесплатная реклама, если подписан: http://tiktok.com/@youngage11111"),
    ("ym", "🎼 <b>Яндекс Музыка:</b> ссылка, если есть."),
    ("spotify", "🎧 <b>Spotify:</b> ссылка, если есть."),
    ("vk", "💜 <b>VK:</b> ссылка, если есть."),
    ("ig", "🌐 <b>Instagram:</b> ссылка, если есть."),
]
LINKS = {"tgk", "sc", "tiktok", "ym", "spotify", "vk", "ig"}
db.execute("create table if not exists vids(id integer primary key autoincrement, track_id int, author_id int, file_id text, created int)")
db.execute("create table if not exists vvotes(vid int, user_id int, score int, primary key(vid, user_id))")
db.execute("create table if not exists vstate(user_id integer primary key, track_id int)")
db.execute("create table if not exists reacts(track_id int, user_id int, kind text, primary key(track_id, user_id))")
db.execute("create table if not exists lstate(user_id integer primary key, track_id int)")
db.execute("create table if not exists cstate(user_id integer primary key, i int, d text)")
db.commit()


class CardState:
    """Шаги диалога хранятся в базе, чтобы переживать перезапуск бота."""
    def __contains__(self, uid):
        return db.execute("select 1 from cstate where user_id=?", (uid,)).fetchone() is not None

    def __getitem__(self, uid):
        i, d = db.execute("select i, d from cstate where user_id=?", (uid,)).fetchone()
        return {"i": i, "d": json.loads(d)}

    def __setitem__(self, uid, st):
        db.execute("insert or replace into cstate values(?, ?, ?)", (uid, st["i"], json.dumps(st["d"])))
        db.commit()

    def pop(self, uid):
        st = self[uid]
        db.execute("delete from cstate where user_id=?", (uid,))
        db.commit()
        return st


card_state = CardState()
skip_card_kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⏭ Пропустить", callback_data="cskip")]])


async def card_ask(msg, uid):
    text = re.sub(r"<.*?>", "", CARD_STEPS[card_state[uid]["i"]][1])
    await msg.answer(text, reply_markup=skip_card_kb)


async def card_next(msg, user, value=None):
    st = card_state[user.id]
    key = CARD_STEPS[st["i"]][0]
    if value:
        if key in LINKS:
            value = value.strip()[:300]
            if value.startswith("@") and key == "tgk":
                value = "https://t.me/" + value[1:]
            elif not value.startswith(("http://", "https://")):
                value = "https://" + value
        st["d"][key] = value[:300] if key != "photo" else value
    st["i"] += 1
    card_state[user.id] = st
    if st["i"] < len(CARD_STEPS):
        await card_ask(msg, user.id)
        return
    d = card_state.pop(user.id)["d"]
    db.execute("insert or ignore into artists(user_id, name, tg) values(?, ?, ?)",
               (user.id, user.full_name, user.username or ""))
    db.execute("""update artists set name=?, tg=?, bio=?, tgk=?, sc=?, tiktok=?, ym=?, spotify=?, vk=?, ig=?, card=1
                  where user_id=?""", (d.get("name") or user.full_name, user.username or "", d.get("bio", ""),
                                       d.get("tgk", ""), d.get("sc", ""), d.get("tiktok", ""), d.get("ym", ""),
                                       d.get("spotify", ""), d.get("vk", ""), d.get("ig", ""), user.id))
    if d.get("photo"):
        db.execute("update artists set photo=? where user_id=?", (d["photo"], user.id))
    db.commit()
    await msg.answer("✅ <b>Карточка готова!</b> Она появилась в приложении «Новый звук».\n"
                     "Твои треки подтянутся сами: все, что ты публикуешь через бота.",
                     parse_mode="HTML", reply_markup=main_kb)


last_alert = 0


@dp.errors()
async def on_error(event):
    """Ошибки пишем в логи и в личку админам канала (не чаще раза в минуту), в каналы и чаты не отправляем."""
    global last_alert
    err = repr(event.exception)
    print("Ошибка в обработчике:", err)
    if "RetryAfter" in err or time.time() - last_alert < 60:
        return True
    last_alert = time.time()
    try:
        for a in await bot.get_chat_administrators(CHANNEL_ID):
            if not a.user.is_bot:
                try:
                    await bot.send_message(a.user.id, "⚠️ Ошибка бота: " + err[:300])
                except Exception:
                    pass
    except Exception as e:
        print("Не удалось отправить ошибку админам:", repr(e))
    return True


@dp.message(F.text == CARD_BTN)
async def card_start(m: Message):
    card_state[m.from_user.id] = {"i": 0, "d": {}}
    await m.answer("Создаём карточку музыканта. Любой шаг можно пропустить 👇")
    await card_ask(m, m.from_user.id)


@dp.message(F.text, lambda m: m.from_user.id in card_state)
async def card_text(m: Message):
    if CARD_STEPS[card_state[m.from_user.id]["i"]][0] == "photo":
        await m.answer("Пришли именно картинку или нажми «Пропустить».")
        return
    await card_next(m, m.from_user, m.text)


@dp.callback_query(F.data == "cskip")
async def card_skip(cb: CallbackQuery):
    if cb.from_user.id not in card_state:
        await cb.answer("Сессия сбросилась. Нажми «🎤 Карточка артиста» и начни заново.", show_alert=True)
        return
    await cb.answer()
    try:
        await cb.message.edit_reply_markup(reply_markup=None)
    except TelegramBadRequest:
        pass
    await card_next(cb.message, cb.from_user, None)


@dp.message(F.text == VIDEO_BTN)
async def video_start(m: Message):
    rows = db.execute("select id, title from tracks where file_id is not null order by id desc limit 12").fetchall()
    if not rows:
        await m.answer("Пока нет треков, к которым можно добавить видео.")
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=t[:40], callback_data=f"vt:{i}")] for i, t in rows])
    await m.answer("🎬 <b>К какому треку лирик-видео?</b>\nВыбери из последних 12 👇", parse_mode="HTML", reply_markup=kb)


@dp.callback_query(F.data.startswith("vt:"))
async def video_pick(cb: CallbackQuery):
    db.execute("insert or replace into vstate values(?, ?)", (cb.from_user.id, int(cb.data[3:])))
    db.commit()
    await cb.answer()
    await cb.message.answer("📹 Теперь отправь видео. ⚠️ Максимальный размер: 20 МБ (вертикальное смотрится лучше всего).")


@dp.message(F.video | F.document.mime_type.startswith("video/"))
async def video_in(m: Message):
    r = db.execute("select track_id from vstate where user_id=?", (m.from_user.id,)).fetchone()
    if not r:
        await m.answer("Сначала нажми «🎬 Лирик-видео» и выбери трек.")
        return
    f = m.video or m.document
    if (f.file_size or 0) > 20 * 1024 * 1024:
        await m.answer("⚠️ Видео больше 20 МБ. Сожми его и отправь снова.")
        return
    db.execute("insert or ignore into artists(user_id, name, tg) values(?, ?, ?)",
               (m.from_user.id, m.from_user.full_name, m.from_user.username or ""))
    db.execute("insert into vids(track_id, author_id, file_id, created) values(?, ?, ?, ?)",
               (r[0], m.from_user.id, f.file_id, int(time.time())))
    db.execute("delete from vstate where user_id=?", (m.from_user.id,))
    db.commit()
    await m.answer("✅ <b>Видео добавлено!</b> Его смогут смотреть и оценивать во вкладке «Видео» в приложении.",
                   parse_mode="HTML", reply_markup=main_kb)


@dp.message(F.text == TEXT_BTN)
async def text_start(m: Message):
    rows = db.execute("select id, title from tracks where author_id=? order by id desc limit 12", (m.from_user.id,)).fetchall()
    if not rows:
        await m.answer("У тебя пока нет опубликованных треков.")
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=t[:40], callback_data=f"lt:{i}")] for i, t in rows])
    await m.answer("📝 <b>К какому треку добавить текст?</b>", parse_mode="HTML", reply_markup=kb)


@dp.callback_query(F.data.startswith("lt:"))
async def text_pick(cb: CallbackQuery):
    db.execute("insert or replace into lstate values(?, ?)", (cb.from_user.id, int(cb.data[3:])))
    db.commit()
    await cb.answer()
    await cb.message.answer("✍️ Пришли текст песни одним сообщением. Он появится на странице трека в приложении.")


@dp.message(F.text, lambda m: db.execute("select 1 from lstate where user_id=?", (m.from_user.id,)).fetchone() is not None)
async def text_in(m: Message):
    tid = db.execute("select track_id from lstate where user_id=?", (m.from_user.id,)).fetchone()[0]
    db.execute("update tracks set lyrics=? where id=? and author_id=?", (m.text[:5000], tid, m.from_user.id))
    db.execute("delete from lstate where user_id=?", (m.from_user.id,))
    db.commit()
    await m.answer("✅ <b>Текст сохранён!</b>", parse_mode="HTML", reply_markup=main_kb)


async def media(req):
    kind, mid = req.match_info["kind"], int(req.match_info["id"])
    q = {"audio": "select file_id from tracks where id=?", "video": "select file_id from vids where id=?",
         "cover": "select cover from tracks where id=?"}
    if kind not in q:
        return web.Response(status=404)
    r = db.execute(q[kind], (mid,)).fetchone()
    if not r or not r[0]:
        return web.Response(status=404)
    path = os.path.join(DATA_DIR, "cache", f"{kind}{mid}." + {"audio": "mp3", "video": "mp4", "cover": "jpg"}[kind])
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            await bot.download(r[0], destination=path + ".part")
            os.replace(path + ".part", path)
        except Exception as e:
            print("Не удалось загрузить файл:", repr(e))
            return web.Response(status=404)
    return web.FileResponse(path, headers={"Cache-Control": "public, max-age=86400"})


async def api_vrate(req):
    u = user_from_init(req.headers.get("X-Init-Data", ""))
    if not u:
        return err("Открой приложение из Telegram", 401)
    b = await req.json()
    vid, score = int(b.get("vid", 0)), int(b.get("score", 0))
    row = db.execute("select author_id from vids where id=?", (vid,)).fetchone()
    if not row:
        return err("Видео не найдено", 404)
    if row[0] == u["id"]:
        return err("Свои видео оценивать нельзя", 403)
    if not 1 <= score <= 10:
        return err("Оценка должна быть от 1 до 10", 400)
    db.execute("insert or replace into vvotes values(?, ?, ?)", (vid, u["id"], score))
    db.commit()
    avg, n = db.execute("select avg(score), count(*) from vvotes where vid=?", (vid,)).fetchone()
    return web.json_response({"avg": round(avg, 2), "n": n})


async def photo_route(req):
    r = db.execute("select photo from artists where user_id=? and card=1", (int(req.match_info["uid"]),)).fetchone()
    if not r or not r[0]:
        return web.Response(status=404)
    buf = await bot.download(r[0])
    return web.Response(body=buf.read(), content_type="image/jpeg", headers={"Cache-Control": "public, max-age=3600"})


# ---------- Mini App: сервер и API ----------
def user_from_init(data: str):
    d = dict(parse_qsl(data, keep_blank_values=True))
    h = d.pop("hash", "")
    check = "\n".join(f"{k}={v}" for k, v in sorted(d.items()))
    key = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    if not h or not hmac.compare_digest(hmac.new(key, check.encode(), hashlib.sha256).hexdigest(), h):
        return None
    if time.time() - int(d.get("auth_date", 0)) > 86400 or "user" not in d:
        return None
    return json.loads(d["user"])


def err(msg, status):
    return web.json_response({"error": msg}, status=status)


LIKE_SQL = ("select user_id, track_id from votes where score>=8 "
            "union select user_id, track_id from reacts where kind='fire'")


async def is_admin(uid):
    try:
        return (await bot.get_chat_member(CHANNEL_ID, uid)).status in ("administrator", "creator")
    except Exception:
        return False


async def api_bootstrap(req):
    u = user_from_init(req.headers.get("X-Init-Data", ""))
    if not u:
        return err("Открой приложение из Telegram", 401)
    uid = u["id"]
    tracks = [{"id": r[0], "title": r[1], "aid": r[2], "d": r[3] or 0, "avg": round(r[4] or 0, 2), "n": r[5],
               "has": bool(r[6]), "cov": bool(r[7]), "ly": r[8] or ""}
              for r in db.execute("""select t.id, t.title, t.author_id, t.created,
                (select avg(score) from votes where track_id=t.id), (select count(*) from votes where track_id=t.id),
                t.file_id is not null, t.cover is not null, t.lyrics
                from tracks t join artists a on a.user_id=t.author_id order by t.id desc limit 300""")]
    keys = ("id", "name", "tg", "bio", "tgk", "sc", "tiktok", "ym", "spotify", "vk", "ig")
    artists = [{**{k: (v or "") for k, v in zip(keys, r)}, "ph": bool(r[11]), "card": bool(r[12])}
               for r in db.execute("select user_id, name, tg, bio, tgk, sc, tiktok, ym, spotify, vk, ig, photo, card from artists")]
    pl = [r[0] for r in db.execute("select track_id from playlist where user_id=?", (uid,))]
    votes, rv = {}, {}
    for tid, score, *r in db.execute("select track_id, score, r1, r2, r3, r4, r5 from votes where user_id=?", (uid,)):
        votes[str(tid)], rv[str(tid)] = score, r
    rc = {str(a): b for a, b in db.execute("select track_id, kind from reacts where user_id=?", (uid,))}
    liked = [r[0] for r in db.execute(f"select track_id from ({LIKE_SQL}) where user_id=?", (uid,))]
    liked_me = {r[0] for r in db.execute(
        f"select user_id from ({LIKE_SQL}) where track_id in (select id from tracks where author_id=?) and user_id!=?", (uid, uid))}
    i_liked = {r[0] for r in db.execute(
        f"select author_id from tracks where id in (select track_id from ({LIKE_SQL}) where user_id=?)", (uid,))}
    videos = [{"id": r[0], "tid": r[1], "aid": r[2], "avg": round(r[3] or 0, 2), "n": r[4]}
              for r in db.execute("""select v.id, v.track_id, v.author_id, (select avg(score) from vvotes where vid=v.id),
                (select count(*) from vvotes where vid=v.id) from vids v order by v.id desc limit 100""")]
    vv = {str(a): b for a, b in db.execute("select vid, score from vvotes where user_id=?", (uid,))}
    return web.json_response({"me": {"aid": uid, "admin": await is_admin(uid)}, "tracks": tracks, "artists": artists, "playlist": pl, "votes": votes,
                              "rv": rv, "rc": rc, "liked": liked, "matches": sorted(liked_me & i_liked),
                              "videos": videos, "vv": vv})


async def notify_author(author_id, tid):
    try:
        await bot.send_message(
            author_id,
            "🎧 <b>Ваш трек оценили!</b>\n\n✨ Кто-то только что послушал вашу музыку и поставил оценку.\n"
            "<i>Зайдите в приложение, чтобы узнать результат.</i>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="📊 Узнать результат", url=f"{APP_LINK}?startapp=rate_{tid}")]]))
    except Exception as e:
        print("Уведомление не доставлено:", repr(e))


async def api_rate(req):
    u = user_from_init(req.headers.get("X-Init-Data", ""))
    if not u:
        return err("Открой приложение из Telegram", 401)
    b = await req.json()
    tid = int(b.get("track", 0))
    r = [min(10.0, max(1.0, float(x))) for x in b.get("r", [])]
    row = db.execute("select author_id, msg_id from tracks where id=?", (tid,)).fetchone()
    if not row:
        return err("Трек не найден", 404)
    if row[0] == u["id"]:
        return err("Свои треки оценивать нельзя", 403)
    if len(r) != 5:
        return err("Оцени все пять критериев", 400)
    score = round(sum(r) / 5, 1)
    db.execute("insert or replace into votes(track_id, user_id, score, r1, r2, r3, r4, r5) values(?, ?, ?, ?, ?, ?, ?, ?)",
               (tid, u["id"], score, *r))
    db.commit()
    avg, n = db.execute("select avg(score), count(*) from votes where track_id=?", (tid,)).fetchone()
    if row[1]:
        try:
            await bot.edit_message_caption(chat_id=CHANNEL_ID, message_id=row[1], caption=caption(tid),
                                           parse_mode="HTML", reply_markup=rating_kb(tid))
        except Exception as e:
            print("Не обновилась подпись:", e)
    await notify_author(row[0], tid)
    return web.json_response({"avg": round(avg, 2), "n": n, "score": score})


async def api_react(req):
    u = user_from_init(req.headers.get("X-Init-Data", ""))
    if not u:
        return err("Открой приложение из Telegram", 401)
    b = await req.json()
    tid, kind = int(b.get("track", 0)), b.get("kind")
    if not db.execute("select 1 from tracks where id=?", (tid,)).fetchone():
        return err("Трек не найден", 404)
    if kind in ("fire", "dis"):
        db.execute("insert or replace into reacts values(?, ?, ?)", (tid, u["id"], kind))
    else:
        db.execute("delete from reacts where track_id=? and user_id=?", (tid, u["id"]))
    db.commit()
    return web.json_response({"ok": True})


async def api_playlist(req):
    u = user_from_init(req.headers.get("X-Init-Data", ""))
    if not u:
        return err("Открой приложение из Telegram", 401)
    b = await req.json()
    tid = int(b.get("track", 0))
    if not db.execute("select 1 from tracks where id=?", (tid,)).fetchone():
        return err("Трек не найден", 404)
    if b.get("on"):
        db.execute("insert or ignore into playlist values(?, ?)", (u["id"], tid))
    else:
        db.execute("delete from playlist where user_id=? and track_id=?", (u["id"], tid))
    db.commit()
    return web.json_response({"ok": True})


async def api_delete(req):
    u = user_from_init(req.headers.get("X-Init-Data", ""))
    if not u:
        return err("Открой приложение из Telegram", 401)
    tid = int((await req.json()).get("track", 0))
    row = db.execute("select author_id, msg_id, msg2 from tracks where id=?", (tid,)).fetchone()
    if not row:
        return err("Трек не найден", 404)
    if row[0] != u["id"] and not await is_admin(u["id"]):
        return err("Удалять можно только свои треки", 403)
    channel_ok = True
    for mid in (row[1], row[2]):
        if mid:
            try:
                await bot.delete_message(CHANNEL_ID, mid)
            except Exception as e:
                channel_ok = False
                print("Не удалось удалить пост в канале:", repr(e))
    vids = [r[0] for r in db.execute("select id from vids where track_id=?", (tid,))]
    for v in vids:
        db.execute("delete from vvotes where vid=?", (v,))
    for q in ("delete from vids where track_id=?", "delete from votes where track_id=?",
              "delete from playlist where track_id=?", "delete from tracks where id=?"):
        db.execute(q, (tid,))
    db.commit()
    for name in [f"audio{tid}.mp3"] + [f"video{v}.mp4" for v in vids]:
        try:
            os.remove(os.path.join(DATA_DIR, "cache", name))
        except OSError:
            pass
    return web.json_response({"ok": True, "channel": channel_ok})


async def index(req):
    return web.FileResponse(os.path.join(os.path.dirname(os.path.abspath(__file__)), "miniapp", "index.html"),
                            headers={"Cache-Control": "no-store"})


async def main():
    app = web.Application()
    app.add_routes([web.get("/", index), web.get("/photo/{uid}", photo_route), web.get("/media/{kind}/{id}", media), web.post("/api/vrate", api_vrate), web.post("/api/react", api_react), web.post("/api/delete", api_delete), web.get("/api/bootstrap", api_bootstrap),
                    web.post("/api/rate", api_rate), web.post("/api/playlist", api_playlist)])
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(os.environ.get("PORT", 3000))).start()
    await asyncio.sleep(10)  # даём старой копии бота завершиться при обновлении
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
