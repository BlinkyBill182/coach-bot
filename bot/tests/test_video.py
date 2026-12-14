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


def test_why_failed_in_words():
    assert "יוטיוב" in video.why_failed("ERROR: Sign in to confirm you're not a bot", "יוטיוב")
    assert video.why_failed("ERROR: Instagram sent an empty media response", "אינסטגרם") == \
        "הרשת לא נותנת להוריד אותו בלי התחברות"
    assert video.why_failed("[download] x does not pass filter (duration<=?600), skipping") == "הסרטון ארוך מ-10 דקות"
    assert video.why_failed("ERROR: There is no video in this post") == "לא מצאתי סרטון בלינק"
    assert video.why_failed("ERROR: something new") == "ההורדה נכשלה"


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


def test_watch_link_download_failure(monkeypatch):
    async def run(args, timeout):
        assert "-generic" in args[args.index("--use-extractors") + 1]  # never the catch-all page reader
        return 1, "", "ERROR: [youtube] x: Sign in to confirm you're not a bot"
    monkeypatch.setattr(video, "_run", run)
    r = asyncio.run(video.watch_link("https://www.youtube.com/shorts/x"))
    assert r == {"ok": False, "site": "יוטיוב", "reason": "יוטיוב חוסם הורדות מהשרת של הבוט"}
    assert video.block(r, None) == "[ניסיתי לצפות בסרטון מיוטיוב ולא הצלחתי: יוטיוב חוסם הורדות מהשרת של הבוט]"


def test_block_and_its_short_copy():
    r = {"ok": True, "site": "אינסטגרם", "author": "chef", "duration": 75.4, "caption": "Video by chef",
         "transcript": "א" * 5000, "note": "", "frames": [(1, b"x")]}
    full = video.block({**r, "caption": video._caption({"title": "Video by chef", "description": "קציצות עוף"})}, "קציצות במחבת")
    assert full.splitlines()[0] == "[סרטון מאינסטגרם · chef · 1:15]"
    assert "כיתוב: קציצות עוף" in full and "Video by" not in full and "מה רואים: קציצות במחבת" in full
    assert full.endswith(video.END)
    short = video.block(r, "ת" * 4000, short=True)
    assert len(short) < 3800 and short.endswith(video.END)
    assert "(לא הצלחתי לתאר את התמונה)" in video.block(r, None)
    assert video.block({"ok": False, "site": "", "reason": "תקלה"}, None) == "[ניסיתי לצפות בסרטון ששלחת ולא הצלחתי: תקלה]"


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


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setenv("VIDEO_ENABLED", "1")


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


def test_link_in_a_message_is_watched_first(bot, monkeypatch):
    sent, asked, deleted = [], [], []

    async def watch_link(url):
        return {"ok": True, "site": "טיקטוק", "author": "a", "duration": 30, "caption": "חביתה",
                "transcript": "שלוש ביצים", "note": "", "frames": [(1.5, b"j")]}

    async def describe(frames, about):
        assert "שלוש ביצים" in about and "המשתמש כתב: כמה חלבון? https://www.tiktok.com/@a/video/1" in about
        return "מחבת עם חביתה"

    async def respond(chat, content, history):
        asked.append((content, history))
        return "כ-18 גרם חלבון."

    async def reply_text(text, **k):
        async def delete():
            deleted.append(text)
        return NS(delete=delete)

    async def action(*a, **k):
        pass

    async def send(ctx, text, **k):
        sent.append(text)
    monkeypatch.setattr(bot.video, "watch_link", watch_link)
    monkeypatch.setattr(bot.coach, "describe_video", describe)
    monkeypatch.setattr(bot.coach, "respond", respond)
    monkeypatch.setattr(bot, "send", send)
    msg = NS(text="כמה חלבון? https://www.tiktok.com/@a/video/1", reply_to_message=None, reply_text=reply_text)
    upd = NS(effective_user=NS(id=42), message=msg)
    ctx = NS(bot=NS(send_chat_action=action))
    asyncio.run(bot.on_text(upd, ctx))
    content, history = asked[0]
    assert content.startswith(msg.text) and "תמלול: שלוש ביצים" in content and "מה רואים: מחבת עם חביתה" in content
    assert "[סרטון מטיקטוק · a · 0:30]" in history
    assert deleted == ["🎬 צופה בסרטון…"] and sent == ["כ-18 גרם חלבון."]


def test_author_skips_facebook_ids(tmp_path, monkeypatch):
    async def download(url, folder):
        (folder / "v.mp4").write_bytes(b"x")
        return folder / "v.mp4", {"channel": "pfbid05CSc486JUGbvs7egRaVbEPGKMJsHRDPkN5TR1r2WzQh794q",
                                  "uploader": "Asif Nawab Butt", "description": "x"}, ""

    async def analyze(path, folder):
        return {"duration": 3.0, "frames": [], "transcript": "", "note": ""}
    monkeypatch.setattr(video, "download", download)
    monkeypatch.setattr(video, "analyze", analyze)
    assert asyncio.run(video.watch_link("https://www.facebook.com/watch/?v=1"))["author"] == "Asif Nawab Butt"
