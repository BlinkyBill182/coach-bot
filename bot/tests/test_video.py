import asyncio
from types import SimpleNamespace as NS

import pytest

from coach import stt, video


def test_find_link_only_video_sites():
    assert video.find_link("תראה את זה https://www.instagram.com/reel/ABC123/?igsh=x.") == \
        "https://www.instagram.com/reel/ABC123/?igsh=x"
    assert video.find_link("https://vm.tiktok.com/ZMabc/") == "https://vm.tiktok.com/ZMabc/"
    assert video.find_link("(https://fb.watch/xyz)") == "https://fb.watch/xyz"
    assert video.find_link("מתכון: https://www.mako.co.il/food/123") is None
    assert video.find_link("https://instagram.com.evil.io/reel/x") is None  # a look-alike host
    assert video.find_link("http://localhost:8080/x https://youtu.be/abc") == "https://youtu.be/abc"
    assert video.find_link("") is None


def test_frame_count_bounds():
    assert video.frame_count(5) == 4 and video.frame_count(30) == 10 and video.frame_count(600) == 12


def make_clip(path, seconds=6, sound=True):
    """A real little mp4 (test pattern, and a tone when sound=True) from the bundled ffmpeg."""
    import subprocess
    args = [video.ffmpeg(), "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", f"testsrc=size=720x1280:rate=10:duration={seconds}"]
    if sound:
        args += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}", "-c:a", "aac", "-shortest"]
    subprocess.run(args + ["-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)], check=True)


def test_watch_file_frames_and_transcript(tmp_path, monkeypatch):
    clip = tmp_path / "c.mp4"
    make_clip(clip)
    seen = {}

    async def transcribe(audio, filename, mime, language, timeout):
        seen.update(filename=filename, language=language, size=len(audio))
        return "שתי כפות טחינה"
    monkeypatch.setenv("ELEVENLABS_API_KEY", "k")
    monkeypatch.setattr(stt, "transcribe", transcribe)
    r = asyncio.run(video.watch_file(clip.read_bytes()))
    assert r["ok"] and abs(r["duration"] - 6) < 0.3
    assert r["transcript"] == "שתי כפות טחינה" and r["note"] == ""
    assert seen["language"] is None and seen["filename"] == "audio.mp3" and seen["size"] > 1000  # any language
    assert len(r["frames"]) == 4 and all(b[:2] == b"\xff\xd8" for _, b in r["frames"])  # JPEGs
    assert [round(t, 2) for t, _ in r["frames"]] == [0.75, 2.25, 3.75, 5.25]


def test_watch_file_without_sound(tmp_path, monkeypatch):
    clip = tmp_path / "c.mp4"
    make_clip(clip, sound=False)

    async def transcribe(*a, **k):
        raise AssertionError("nothing to transcribe")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "k")
    monkeypatch.setattr(stt, "transcribe", transcribe)
    r = asyncio.run(video.watch_file(clip.read_bytes()))
    assert r["note"] == "אין בסרטון פס קול" and r["transcript"] == "" and len(r["frames"]) == 4


def test_block_and_its_short_copy():
    r = {"ok": True, "duration": 75.4, "transcript": "א" * 5000, "note": "", "frames": [(1, b"x")]}
    full = video.block(r, "קציצות במחבת")
    assert full.splitlines()[0] == "[סרטון מהטלפון · 1:15]" and "מה רואים: קציצות במחבת" in full
    assert full.endswith(video.END)
    short = video.block(r, "ת" * 4000, short=True)
    assert len(short) < 3800 and short.endswith(video.END)
    assert "(לא הצלחתי לתאר את התמונה)" in video.block(r, None)
    assert video.block({"ok": False, "reason": "תקלה"}, None) == "[ניסיתי לצפות בסרטון ששלחת ולא הצלחתי: תקלה]"


def test_describe_video_one_separate_look(store, monkeypatch):
    from coach import agent
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    coach = agent.Coach(store, None)
    calls = []

    async def create(**kw):
        calls.append(kw)
        return NS(stop_reason="end_turn", content=[NS(type="text", text="מתכון קציצות")], usage=None)
    monkeypatch.setattr(coach.client.beta.messages, "create", create)
    out = asyncio.run(coach.describe_video([(0.5, b"\xff\xd8a"), (65.2, b"\xff\xd8b")], "כיתוב: קציצות"))
    assert out == "מתכון קציצות"
    kw = calls[-1]
    assert kw["model"] == agent.VIDEO_MODEL and "tools" not in kw and len(kw["messages"]) == 1
    blocks = kw["messages"][0]["content"]
    assert [b["type"] for b in blocks] == ["text", "image", "text", "image", "text"]
    assert blocks[0]["text"] == "פריים 0:00" and blocks[2]["text"] == "פריים 1:05" and blocks[-1]["text"] == "כיתוב: קציצות"


@pytest.fixture
def bot(store, monkeypatch, tmp_path):
    import importlib
    monkeypatch.setenv("TELEGRAM_TOKEN", "1:x")
    monkeypatch.setenv("OWNER_ID", "42")
    monkeypatch.setenv("DB_PATH", str(tmp_path / "b.db"))
    monkeypatch.setenv("GOOGLE_TOKEN", str(tmp_path / "none.json"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    b = importlib.import_module("coach.bot")
    monkeypatch.setattr(b, "OWNER_ID", 42)
    monkeypatch.setattr(b, "store", store)
    return b


def phone(bot, monkeypatch):
    """The bot with a scripted coach: (what Claude was asked, what the user got)."""
    asked, sent = [], []

    async def respond(chat, content, history):
        asked.append((content, history))
        return "תשובה"

    async def send(ctx, text, **k):
        sent.append(text)
    monkeypatch.setattr(bot.coach, "respond", respond)
    monkeypatch.setattr(bot, "send", send)
    return asked, sent


async def quiet(*a, **k):
    pass


def test_a_social_link_is_not_opened(bot, monkeypatch):
    asked, sent = phone(bot, monkeypatch)
    msg = NS(text="כמה חלבון? https://www.tiktok.com/@a/video/1", reply_to_message=None)
    asyncio.run(bot.on_text(NS(effective_user=NS(id=42), message=msg), NS(bot=NS(send_chat_action=quiet))))
    assert asked[0][0].startswith(msg.text) and "קישור לסרטון מטיקטוק" in asked[0][0] and "כקובץ" in asked[0][0]
    assert not hasattr(video, "download") and sent == ["תשובה"]


def photo(data=b"\xff\xd8a", caption=None, group=None, doc=None):
    async def get_file():
        async def download_as_bytearray():
            return bytearray(data)
        return NS(download_as_bytearray=download_as_bytearray)
    said = []

    async def reply_text(text, **k):
        said.append(text)
    d = NS(get_file=get_file, **doc) if doc else None
    return NS(effective_user=NS(id=42), said=said, message=NS(photo=[NS(get_file=get_file)], document=d, caption=caption, media_group_id=group,
                                                              reply_to_message=None, reply_text=reply_text))


def test_an_album_is_one_question(bot, monkeypatch):
    asked, sent = phone(bot, monkeypatch)
    jobs = []
    ctx = NS(bot=NS(send_chat_action=quiet), job_queue=NS(run_once=lambda fn, when, **k: jobs.append(fn)))

    async def go():
        for i in range(3):
            await bot.on_photo(photo(caption="מה להזמין?" if i == 0 else None, group="g"), ctx)
        assert len(jobs) == 1 and not asked
        await jobs[0](ctx)
    asyncio.run(go())
    content, history = asked[0]
    assert [b["type"] for b in content] == ["image"] * 3 + ["text"] and content[-1]["text"] == "מה להזמין?"
    assert history == "[3 תמונות] מה להזמין?" and bot.albums == {} and len(sent) == 1


def test_a_photo_with_no_words_may_be_a_menu(bot, monkeypatch):
    from coach import agent
    asked, sent = phone(bot, monkeypatch)
    ctx = NS(bot=NS(send_chat_action=quiet))
    asyncio.run(bot.on_photo(photo(), ctx))
    assert asked[-1][0][-1]["text"] == agent.PHOTO_ASK and "תפריט" in agent.PHOTO_ASK and asked[-1][1] == "[תמונה]"

    async def reply_text(text, **k):
        sent.append(text)
    asyncio.run(bot.cmd_order(NS(effective_user=NS(id=42), message=NS(reply_text=reply_text)), ctx))
    assert "שלוש מנות" in sent[-1] and "[[" not in sent[-1]
    asyncio.run(bot.on_photo(photo(), ctx))  # /order, and then a plate: the question still fits both
    assert asked[-1][0][-1]["text"] == agent.PHOTO_ASK


def test_an_image_sent_as_a_file(bot, monkeypatch):
    asked, _ = phone(bot, monkeypatch)
    told = []

    async def send_message(chat, text, **k):
        told.append(text)
    ctx = NS(bot=NS(send_chat_action=quiet, send_message=send_message))
    good = {"mime_type": "image/png", "file_size": 900_000}
    asyncio.run(bot.on_photo(photo(doc=good), ctx))
    assert asked[0][0][0]["source"]["media_type"] == "image/png" and not told
    for doc in ({"mime_type": "image/heic", "file_size": 900_000}, {"mime_type": "image/png", "file_size": 9_000_000}):
        asyncio.run(bot.on_photo(photo(doc=doc), ctx))
        assert len(asked) == 1 and "תמונה רגילה" in told[-1]
    asyncio.run(bot.look([photo(doc=good), photo(doc={"mime_type": "image/heic", "file_size": 1})], ctx))  # the good one still counts
    assert len(asked) == 2 and len(asked[1][0]) == 2


def test_an_album_that_fails_is_not_silent(bot, monkeypatch):
    phone(bot, monkeypatch)
    told = []

    async def send_message(chat, text, **k):
        told.append(text)

    async def broken():
        raise RuntimeError("telegram is down")
    u = photo(group="g")
    u.message.photo[-1].get_file = broken
    bot.albums["g"] = [u]
    asyncio.run(bot.look_at_album("g", NS(bot=NS(send_chat_action=quiet, send_message=send_message))))
    assert told == ["לא הצלחתי לקבל את התמונות. אפשר לשלוח אותן שוב?"] and bot.albums == {}


def test_words_typed_right_after_an_album_belong_to_it(bot, monkeypatch):
    asked, sent = phone(bot, monkeypatch)
    jobs = []
    ctx = NS(bot=NS(send_chat_action=quiet), job_queue=NS(run_once=lambda fn, when, **k: jobs.append((fn, k))))

    async def go():
        await bot.on_photo(photo(group="g"), ctx)
        await bot.on_text(NS(effective_user=NS(id=42), message=NS(text="מה להזמין?", reply_to_message=None)), ctx)
        assert not asked and jobs[0][1]["job_kwargs"] == {"misfire_grace_time": None}
        await jobs[0][0](ctx)
    asyncio.run(go())
    assert len(asked) == 1 and asked[0][0][-1]["text"] == "מה להזמין?" and bot.typed == []


def test_one_answer_at_a_time(store, monkeypatch):
    from coach import agent
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    c, running, most = agent.Coach(store, None), [0], [0]

    async def slow(*a):
        running[0] += 1
        most[0] = max(most[0], running[0])
        await asyncio.sleep(0.01)
        running[0] -= 1
        return "x"
    monkeypatch.setattr(c, "_respond", slow)

    async def go():
        await asyncio.gather(*(c.respond(1, "a", "a") for _ in range(3)))
    asyncio.run(go())
    assert most == [1]


def test_typing_stays_on_until_the_answer(bot, monkeypatch):
    asked, sent = phone(bot, monkeypatch)
    signs = []

    async def action(*a, **k):
        signs.append(len(sent))
        if len(signs) == 2:
            raise RuntimeError("a dropped connection")

    async def slow(chat, content, history):
        await asyncio.sleep(0.05)
        return "תשובה"
    monkeypatch.setattr(bot.coach, "respond", slow)
    monkeypatch.setattr(bot, "TYPING_EVERY", 0.01)

    async def go():
        await bot.on_text(NS(effective_user=NS(id=42), message=NS(text="שלום", reply_to_message=None)), NS(bot=NS(send_chat_action=action)))
        n = len(signs)
        await asyncio.sleep(0.04)
        assert n >= 4 and len(signs) == n and sent == ["תשובה"]  # went on after an error, and stopped with the answer
    asyncio.run(go())
