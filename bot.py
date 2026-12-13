import os
import asyncio
import tempfile
import subprocess
from pathlib import Path
from urllib.parse import urlparse, parse_qs

import yt_dlp
from telegram import Update
from telegram.ext import Application, CommandHandler, MessageHandler, ContextTypes, filters
from youtube_transcript_api import YouTubeTranscriptApi

TOKEN = os.getenv("BOT_TOKEN")
CLIP_LENGTH = 50
MAX_CLIPS = 5

def get_video_id(url):
    parsed = urlparse(url)
    if parsed.hostname in ("youtu.be", "www.youtu.be"):
        return parsed.path.strip("/")
    if "youtube.com" in (parsed.hostname or ""):
        if parsed.path == "/watch":
            return parse_qs(parsed.query).get("v", [None])[0]
        if parsed.path.startswith(("/shorts/", "/live/")):
            return parsed.path.split("/")[2]
    return None

def get_transcript(video_id):
    transcript = YouTubeTranscriptApi().fetch(video_id, languages=["ru", "en"])
    return [{"start": s.start, "duration": s.duration, "text": s.text}
            for s in transcript]

def choose_moments(items):
    if not items:
        return []
    duration = max(x["start"] + x["duration"] for x in items)
    keywords = [
        "смешно", "смешной", "прикол", "представь", "жесть",
        "капец", "никогда", "правда", "почему", "что случилось",
        "не буду", "орёт", "ха-ха", "лол", "блин", "шок",
        "funny", "crazy", "never", "what happened", "why", "wow"
    ]
    candidates = []
    for start in range(0, max(1, int(duration - CLIP_LENGTH)), 10):
        end = start + CLIP_LENGTH
        parts = [x for x in items if start <= x["start"] < end]
        text = " ".join(x["text"] for x in parts).lower()
        if len(text) < 60:
            continue
        score = sum(text.count(k) * 3 for k in keywords)
        score += text.count("!") * 2 + text.count("?")
        score += min(len(text) / 300, 3)
        candidates.append((score, start))
    candidates.sort(reverse=True)
    chosen = []
    for score, start in candidates:
        if all(abs(start - old) >= CLIP_LENGTH for old in chosen):
            chosen.append(start)
        if len(chosen) >= MAX_CLIPS:
            break
    return sorted(chosen)

def make_clips(url, starts, folder):
    source = str(Path(folder) / "source.%(ext)s")
    options = {
        "format": "best[height<=720]/best",
        "outtmpl": source,
        "merge_output_format": "mp4",
        "noplaylist": True,
        "quiet": True
    }
    with yt_dlp.YoutubeDL(options) as ydl:
        ydl.download([url])
    files = list(Path(folder).glob("source.*"))
    files = [p for p in files if p.suffix.lower() in (".mp4", ".mkv", ".webm", ".mov")]
    if not files:
        raise RuntimeError("Не удалось скачать видео")
    video = str(files[0])
    result = []
    for number, start in enumerate(starts, 1):
        output = str(Path(folder) / f"clip_{number}.mp4")
        subprocess.run([
            "ffmpeg", "-y", "-ss", str(start), "-i", video,
            "-t", str(CLIP_LENGTH), "-vf", "scale=-2:720",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "27",
            "-c:a", "aac", "-b:a", "96k",
            "-movflags", "+faststart", output
        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        result.append((output, start))
    return result

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Привет! Я Clip Finder 🎬\n"
        "Пришли ссылку на YouTube — попробую найти до 5 интересных моментов по 50 секунд."
    )

async def handle_link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    url = update.message.text.strip()
    video_id = get_video_id(url)
    if not video_id:
        await update.message.reply_text("Пришли корректную ссылку на YouTube.")
        return
    status = await update.message.reply_text("🔎 Ищу субтитры и интересные моменты...")
    try:
        transcript = await asyncio.to_thread(get_transcript, video_id)
        starts = choose_moments(transcript)
        if not starts:
            await status.edit_text("Не нашёл подходящих моментов. Возможно, у видео нет субтитров.")
            return
        await status.edit_text(f"Нашёл {len(starts)} моментов. Скачиваю видео и нарезаю...")
        with tempfile.TemporaryDirectory() as folder:
            clips = await asyncio.to_thread(make_clips, url, starts, folder)
            for number, (path, start) in enumerate(clips, 1):
                with open(path, "rb") as video:
                    await update.message.reply_video(
                        video=video,
                        caption=f"🎬 Фрагмент {number}\nТаймкод: {int(start // 60):02d}:{int(start % 60):02d}"
                    )
        await status.edit_text("✅ Готово! Все найденные фрагменты отправлены.")
    except Exception as error:
        print("ERROR:", repr(error))
        await status.edit_text(
            "Не получилось обработать видео. Возможно, нет субтитров, "
            "YouTube ограничил скачивание или возникла ошибка сервера."
        )

async def main():
    if not TOKEN:
        raise RuntimeError("Не задан BOT_TOKEN")
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_link))
    print("Clip Finder запущен!")
    await app.initialize()
    await app.start()
    await app.updater.start_polling()
    await asyncio.Event().wait()

if __name__ == "__main__":
    asyncio.run(main())
