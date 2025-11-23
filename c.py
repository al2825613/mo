import os
import math
import tempfile
from pathlib import Path
from dotenv import load_dotenv
import aiohttp
from telegram import Update, InputFile
from telegram.ext import ApplicationBuilder, ContextTypes, MessageHandler, CommandHandler, filters

load_dotenv()
TOKEN = os.getenv("TELEGRAM_TOKEN") or "PUT_YOUR_TOKEN_HERE"
PART_SIZE = 250 * 1024 * 1024  # 250MB

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("أرسل ملف وسأقسمه 250MB.")

async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    doc = update.message.document
    tmp = Path(tempfile.mkdtemp())
    local = tmp / doc.file_name

    file_obj = await context.bot.get_file(doc.file_id)
    await file_obj.download_to_drive(custom_path=str(local))

    await split_file(update, context, local, tmp)

async def split_file(update, context, path, tmp_dir):
    size = path.stat().st_size
    parts = math.ceil(size / PART_SIZE)

    with open(path, "rb") as f:
        idx = 1
        while True:
            chunk = f.read(PART_SIZE)
            if not chunk:
                break
            
            fname = f"{path.name}.part{idx:03d}"
            part_path = tmp_dir / fname

            with open(part_path, "wb") as p:
                p.write(chunk)

            with open(part_path, "rb") as p:
                await context.bot.send_document(
                    chat_id=update.message.chat_id,
                    document=InputFile(p, filename=fname)
                )

            idx += 1

    await update.message.reply_text("تم التقسيم ✔")

def main():
    app = ApplicationBuilder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.Document.ALL, handle_document))
    app.run_polling()

if __name__ == "__main__":
    main()
