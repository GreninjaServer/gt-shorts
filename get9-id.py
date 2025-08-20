import telebot
from telebot import types
import re

API_TOKEN = '7533216738:AAEYlxqp8OHBRMnIiyZgkgdsCRSGH4zaDbA'  # Replace with your actual token
bot = telebot.TeleBot(API_TOKEN, parse_mode='Markdown')

# Start command
@bot.message_handler(commands=['start'])
def send_welcome(message):
    markup = types.InlineKeyboardMarkup()
    add_button = types.InlineKeyboardButton("➕ Add me to a Group", url=f"https://t.me/{bot.get_me().username}?startgroup=true")
    markup.add(add_button)

    bot.reply_to(message,
                 "👋 Hi! I'm here to show Telegram IDs.\n\n"
                 "📌 Use /showme in a group or channel where I'm added.\n"
                 "📎 Mention any @bot or t.me/username to get their ID.",
                 reply_markup=markup)

# /showme command
@bot.message_handler(commands=['showme'])
def show_info(message):
    chat = message.chat
    from_user = message.from_user

    markup = types.InlineKeyboardMarkup()
    try_again = types.InlineKeyboardButton("🔁 Try Again", callback_data="try_again")
    add_me = types.InlineKeyboardButton("➕ Add me", url=f"https://t.me/{bot.get_me().username}?startgroup=true")
    markup.add(add_me, try_again)

    try:
        reply = (
            f"👤 *User ID:* `{from_user.id}`\n"
            f"🤖 *Bot ID:* `{bot.get_me().id}`\n"
        )

        if chat.type == "private":
            reply += f"📨 *Chat Type:* Private"
        elif chat.type in ["group", "supergroup"]:
            reply += f"👥 *Group ID:* `{chat.id}`"
        elif chat.type == "channel":
            reply += f"📢 *Channel ID:* `{chat.id}`"
        else:
            reply += "⚠️ *Unknown chat type.*"

        bot.reply_to(message, reply)
    except Exception as e:
        bot.reply_to(message, f"❌ Error fetching info.\nMake sure I've been added properly.\n\n`{e}`", reply_markup=markup)

# Inline button handler
@bot.callback_query_handler(func=lambda call: call.data == "try_again")
def retry_callback(call):
    bot.answer_callback_query(call.id, "🔁 Now send /showme again!")
    bot.edit_message_text("ℹ️ Please try sending /showme again.", chat_id=call.message.chat.id, message_id=call.message.message_id)

# Handle all messages — powerful @ or t.me mention detector
@bot.message_handler(func=lambda m: True)
def handle_mentions(message):
    text = message.text or ""
    usernames = re.findall(r'(?:@|t\.me/)([a-zA-Z0-9_]{5,})', text)

    if not usernames:
        return  # No usernames detected

    for username in usernames:
        try:
            user_info = bot.get_chat(f"@{username}")

            if user_info.type == "bot" or getattr(user_info, 'is_bot', False):
                bot.reply_to(message,
                             f"🤖 *Bot Username:* `@{username}`\n"
                             f"🆔 *Bot ID:* `{user_info.id}`")
            else:
                bot.reply_to(message,
                             f"👤 *User/Channel:* `@{username}`\n"
                             f"🆔 *ID:* `{user_info.id}`\n"
                             f"📌 *Type:* `{user_info.type}`")
        except Exception as e:
            bot.reply_to(message, f"❌ Couldn’t get `@{username}`.\n_Error:_ `{e}`")

# Start polling
print("✅ Bot is up and running!")
bot.infinity_polling()
