#!/usr/bin/env python3
"""
split_bot.py
Telegram bot that accepts a file (document) or a direct download URL,
downloads (if URL), splits the file into 250MB parts and sends each part back.
"""

import os
import math
import tempfile
import logging
from pathlib import Path
from dotenv import load_dotenv
import aiohttp
import asyncio

from telegram import Update, InputFile
from telegram.ext import (
    ApplicationBuilder,
    ContextTypes,
    CommandHandler,
    MessageHandler,
    filters,
)

# ------------- Config -------------
load_dotenv()
TOKEN = os.getenv("TELEGRAM_TOKEN") or "PUT_YOUR_TOKEN_HERE"
PART_SIZE = 250 * 1024 * 1024  # 250 MiB
DOWNLOAD_CHUNK = 1024 * 64  # 64 KB
# ----------------------------------

# Setup logging
logging.basicConfig(
    format="%(asctime)s - %(levelname)s - %(message)s", level=logging.INFO
)
logger = logging.getLogger(__name__)


# ---------- Handlers ----------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "أهلاً — أرسل ملف أو رابط تنزيل مباشر (http/https). سأحمله (لو رابط) وأقسّمه لأجزاء 250MB."
    )


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "أرسل ملف أو رابط مباشر. الأجزاء ستكون كل 250MB.\nملاحظة: Telegram bots لا تستقبل ملفات >2GB مباشرة."
    )


async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    doc = msg.document
    if not doc:
        await msg.reply_text("لم أجد ملف في الرسالة.")
        return

    await msg.reply_text(f"استلمت الملف: {doc.file_name} — جاري التنزيل من Telegram...")
    tmp_dir = Path(tempfile.mkdtemp(prefix="tg_split_"))
    local = tmp_dir / doc.file_name

    try:
        file_obj = await context.bot.get_file(doc.file_id)
        await file_obj.download_to_drive(custom_path=str(local))
    except Exception as e:
        logger.exception("Failed to download document from Telegram")
        await msg.reply_text(f"فشل تنزيل الملف من Telegram: {e}")
        _safe_cleanup(tmp_dir)
        return

    await split_and_send(update, context, local, tmp_dir)


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    if text.startswith("/"):
        return  # ignore commands
    # Simple URL check
    if not (text.lower().startswith("http://") or text.lower().startswith("https://")):
        await update.message.reply_text("أرسل رابط تحميل يبدأ بـ http:// أو https://")
        return

    await update.message.reply_text("تم استلام الرابط — جاري تحميل الملف من الرابط...")
    tmp_dir = Path(tempfile.mkdtemp(prefix="tg_split_dl_"))
    local = tmp_dir / "downloaded_file"

    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None)) as session:
            async with session.get(text) as resp:
                if resp.status != 200:
                    await update.message.reply_text(f"فشل التحميل، حالة الاستجابة: {resp.status}")
                    _safe_cleanup(tmp_dir)
                    return

                # احاول الحصول على اسم الملف من headers
                cd = resp.headers.get("content-disposition", "")
                if "filename=" in cd:
                    fname = cd.split("filename=")[-1].strip(' "')
                    local = tmp_dir / fname
                # تنزيل بالكتل
                with open(local, "wb") as f:
                    downloaded = 0
                    async for chunk in resp.content.iter_chunked(DOWNLOAD_CHUNK):
                        f.write(chunk)
                        downloaded += len(chunk)
        await update.message.reply_text(f"انتهى التحميل — حجم الملف: {local.stat().st_size} بايت. سأبدأ التقسيم.")
        await split_and_send(update, context, local, tmp_dir)
    except Exception as e:
        logger.exception("Failed to download from URL")
        await update.message.reply_text(f"حدث خطأ أثناء تحميل الرابط: {e}")
        _safe_cleanup(tmp_dir)


# ---------- Split & send logic ----------
async def split_and_send(update: Update, context: ContextTypes.DEFAULT_TYPE, src_path: Path, tmp_dir: Path):
    chat_id = update.message.chat_id
    try:
        size = src_path.stat().st_size
    except Exception as e:
        await update.message.reply_text(f"الملف غير متوفر: {e}")
        _safe_cleanup(tmp_dir)
        return

    parts = math.ceil(size / PART_SIZE)
    await update.message.reply_text(f"حجم الملف {size} بايت — سيتم تقسيمه إلى {parts} جزء.")

    try:
        part_index = 1
        with open(src_path, "rb") as src_file:
            while True:
                # create part file path
                part_name = f"{src_path.name}.part{part_index:03d}"
                part_path = tmp_dir / part_name

                # write up to PART_SIZE to part file in small chunks
                written = 0
                with open(part_path, "wb") as pf:
                    while written < PART_SIZE:
                        chunk = src_file.read(min(DOWNLOAD_CHUNK, PART_SIZE - written))
                        if not chunk:
                            break
                        pf.write(chunk)
                        written += len(chunk)
                if part_path.stat().st_size == 0:
                    # no more data
                    if part_path.exists():
                        part_path.unlink()
                    break

                await update.message.reply_text(f"إرسال الجزء {part_index}/{parts} ...")
                # send the part
                try:
                    with open(part_path, "rb") as to_send:
                        await context.bot.send_document(chat_id=chat_id, document=InputFile(to_send, filename=part_name))
                except Exception as send_err:
                    logger.exception("Failed to send part %s", part_name)
                    await update.message.reply_text(f"فشل إرسال الجزء {part_index}: {send_err}\nالملف محفوظ محلياً: {part_path}")
                part_index += 1

        await update.message.reply_text("انتهى التقسيم والإرسال ✅")
    except Exception as e:
        logger.exception("split_and_send error")
        await update.message.reply_text(f"حدث خطأ أثناء التقسيم/الإرسال: {e}")
    finally:
        _safe_cleanup(tmp_dir)


def _safe_cleanup(tmp_dir: Path):
    try:
        if tmp_dir.exists() and tmp_dir.is_dir():
            for p in tmp_dir.iterdir():
                try:
                    p.unlink()
                except Exception:
                    pass
            try:
                tmp_dir.rmdir()
            except Exception:
                pass
    except Exception:
        pass


# ---------- Main ----------
def main():
    if TOKEN == "PUT_YOUR_TOKEN_HERE" or not TOKEN:
        print("ERROR: ضع قيمة TELEGRAM_TOKEN في ملف .env أو في متغير البيئة.")
        return

    app = ApplicationBuilder().token(TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(MessageHandler(filters.Document.ALL, handle_document))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))

    logger.info("Bot started...")
    # run_polling is blocking
    app.run_polling()

if __name__ == "__main__":
    main()
