import os
import threading
import requests
import telebot
from flask import Flask

app = Flask(__name__)

@app.route('/')
def home():
    return "Ботът работи!"

BOT_TOKEN = os.environ.get('TELEGRAM_BOT_TOKEN')
BGGPT_API_KEY = os.environ.get('BGGPT_API_KEY')
BGGPT_BASE_URL = os.environ.get('BGGPT_BASE_URL', 'https://api.bggpt.ai/v1')
# Модели (ID-тата са чувствителни към малки/главни букви):
#   BgGPT-4-Q3.8-27B   - универсален, силен в логика, знания и код (по подразбиране)
#   BgGPT-4-G4-31B     - силен в анализ и редактиране на български текст
#   bggpt-gemma-3-27b-fp8 - предишното поколение
# Моделите "-long" имат по-строг лимит (10 заявки/мин), затова не са за този бот.
BGGPT_MODEL = os.environ.get('BGGPT_MODEL', 'BgGPT-4-Q3.8-27B')
# BgGPT 4 "мисли" преди отговор. "none" го изключва - по-бързо и без празни отговори.
# Остави променливата празна в Render, за да се ползва разсъждението по подразбиране.
BGGPT_REASONING = os.environ.get('BGGPT_REASONING', 'none').strip()
BGGPT_TEMPERATURE = float(os.environ.get('BGGPT_TEMPERATURE', '0.6'))

SYSTEM_PROMPT = (
    "Ти си интелигентен, любезен и полезен ИИ асистент. "
    "Отговаряш винаги на перфектен, граматически правилен, чист и напълно естествен български език. "
    "Отговаряш директно и точно на въпроса на потребителя, без излишни монолози, развалени фрази, диалекти или русизми."
)


class RateLimited(Exception):
    pass


def ask_bggpt(messages):
    """BgGPT е съвместим с OpenAI, затова го викаме директно през requests."""
    is_v4 = BGGPT_MODEL.lower().startswith("bggpt-4")
    payload = {
        "model": BGGPT_MODEL,
        "messages": messages,
        "temperature": BGGPT_TEMPERATURE if is_v4 else 0.3,
        # Разсъжденията се броят в max_tokens, затова при включено мислене даваме повече място
        "max_tokens": 2048 if (not is_v4 or BGGPT_REASONING == "none") else 8192,
    }
    if is_v4 and BGGPT_REASONING:
        payload["reasoning_effort"] = BGGPT_REASONING

    r = requests.post(
        f"{BGGPT_BASE_URL}/chat/completions",
        headers={"Authorization": f"Bearer {BGGPT_API_KEY}", "Content-Type": "application/json"},
        json=payload,
        timeout=120,
    )
    if r.status_code == 429:
        raise RateLimited("BgGPT: лимит на заявките")
    r.raise_for_status()
    return (r.json()["choices"][0]["message"]["content"] or "").strip()


def create_bot(token, ask_fn=ask_bggpt):
    bot = telebot.TeleBot(token)
    conversations = {}

    def reset(chat_id):
        conversations[chat_id] = [{"role": "system", "content": SYSTEM_PROMPT}]

    @bot.message_handler(commands=['start'])
    def start(message):
        bot.reply_to(message, "Здравей! Аз съм BgGPT бот. Пиши ми въпрос.\n\n"
                              "/clear - нов разговор\n/model - кой модел отговаря")

    @bot.message_handler(commands=['clear'])
    def clear(message):
        reset(message.chat.id)
        bot.reply_to(message, "Разговорът е изчистен ✨")

    @bot.message_handler(commands=['model'])
    def model(message):
        thinking = BGGPT_REASONING or "по подразбиране"
        bot.reply_to(message, f"Модел: {BGGPT_MODEL}\nРазсъждение: {thinking}")

    @bot.message_handler(content_types=['text'])
    def reply_to_message(message):
        chat_id = message.chat.id
        if chat_id not in conversations:
            reset(chat_id)

        conversations[chat_id].append({"role": "user", "content": message.text})

        # Системната инструкция + последните 10 съобщения
        if len(conversations[chat_id]) > 11:
            conversations[chat_id] = [conversations[chat_id][0]] + conversations[chat_id][-10:]

        try:
            response = ask_fn(conversations[chat_id])

            if not response:
                conversations[chat_id].pop()
                bot.reply_to(message, "Получих празен отговор, опитай пак.")
                return

            conversations[chat_id].append({"role": "assistant", "content": response})

            # Telegram приема най-много 4096 символа в съобщение
            chunks = [response[i:i + 4000] for i in range(0, len(response), 4000)]
            bot.reply_to(message, chunks[0])
            for chunk in chunks[1:]:
                bot.send_message(chat_id, chunk)

        except Exception as e:
            if conversations[chat_id] and conversations[chat_id][-1]["role"] == "user":
                conversations[chat_id].pop()
            print(f"Грешка при заявка: {e}")
            err = str(e).lower()
            if isinstance(e, RateLimited) or "429" in err:
                bot.reply_to(message, "⏳ Твърде много заявки. Опитай пак след малко.")
            else:
                bot.reply_to(message, "Опа, възникна грешка. Опитай пак след малко.")

    return bot


def run_polling(bot):
    print("Стартиране на Telegram инстанцията...")
    try:
        bot.infinity_polling(timeout=10, long_polling_timeout=5)
    except Exception as e:
        print(f"Полингът спря: {e}")


if __name__ == "__main__":
    if not BOT_TOKEN or not BGGPT_API_KEY:
        raise SystemExit("Липсват TELEGRAM_BOT_TOKEN и/или BGGPT_API_KEY в Environment на Render.")

    print(f"Модел: {BGGPT_MODEL}")
    threading.Thread(target=run_polling, args=(create_bot(BOT_TOKEN),), daemon=True).start()

    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
