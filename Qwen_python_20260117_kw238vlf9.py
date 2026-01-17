import json
import os
import logging
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, LabeledPrice
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    ContextTypes,
    MessageHandler,
    PreCheckoutQueryHandler,
    filters
)
from flask import Flask, request

# === Настройки из переменных окружения ===
BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_CHAT_ID = int(os.getenv("ADMIN_CHAT_ID", "0"))
RUB_TO_XTR_RATE = 100
WEBHOOK_URL = os.getenv("WEBHOOK_URL")

# === Логирование ===
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO
)
logger = logging.getLogger(__name__)

# === Корзина (в памяти) ===
user_carts = {}

# === Товары ===
with open("products.json", "r", encoding="utf-8") as f:
    PRODUCTS = json.load(f)

# === Flask для вебхука ===
app_flask = Flask(__name__)

@app_flask.route(f"/{BOT_TOKEN}", methods=["POST"])
def telegram_webhook():
    update = Update.de_json(request.get_json(force=True), bot_app.bot)
    bot_app.update_queue.put_nowait(update)
    return "OK"

# === Обработчики Telegram ===
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "✨ Добро пожаловать в магазин!\nВыберите товар для покупки за ⭐ Telegram Stars:",
        reply_markup=main_menu_keyboard()
    )

def main_menu_keyboard():
    buttons = [
        [InlineKeyboardButton(p["name"], callback_data=f"view_{p['id']}")]
        for p in PRODUCTS
    ]
    buttons.append([InlineKeyboardButton("🛒 Корзина", callback_data="cart")])
    return InlineKeyboardMarkup(buttons)

def back_kb():
    return InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Назад", callback_data="back")]])

async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data
    user_id = update.effective_user.id

    if data.startswith("view_"):
        prod_id = int(data.split("_")[1])
        product = next((p for p in PRODUCTS if p["id"] == prod_id), None)
        if product:
            keyboard = [
                [InlineKeyboardButton("➕ В корзину", callback_data=f"add_{prod_id}")],
                [InlineKeyboardButton("⬅️ Назад", callback_data="back")]
            ]
            await query.edit_message_text(
                f"**{product['name']}**\n\n{product['description']}\n\n"
                f"Цена: {product['price_rub']} ₽ (~{max(1, product['price_rub'] // RUB_TO_XTR_RATE)} ⭐)",
                parse_mode="Markdown",
                reply_markup=InlineKeyboardMarkup(keyboard)
            )

    elif data.startswith("add_"):
        prod_id = int(data.split("_")[1])
        if user_id not in user_carts:
            user_carts[user_id] = []
        user_carts[user_id].append(prod_id)
        await query.answer("✅ Добавлено!")
        await query.edit_message_text("Товар добавлен в корзину!", reply_markup=back_kb())

    elif data == "cart":
        cart = user_carts.get(user_id, [])
        if not cart:
            await query.edit_message_text("Ваша корзина пуста.", reply_markup=back_kb())
        else:
            total_rub = 0
            items = {}
            for pid in cart:
                p = next(p for p in PRODUCTS if p["id"] == pid)
                items[p["name"]] = items.get(p["name"], 0) + 1
                total_rub += p["price_rub"]

            total_xtr = max(1, total_rub // RUB_TO_XTR_RATE)

            text = "🛒 **Ваша корзина:**\n\n"
            for name, qty in items.items():
                text += f"- {name} × {qty}\n"
            text += f"\nИтого: {total_rub} ₽ (~{total_xtr} ⭐)"

            kb = [
                [InlineKeyboardButton("⭐ Оплатить Stars", callback_data="pay_stars")],
                [InlineKeyboardButton("⬅️ Назад", callback_data="back")]
            ]
            await query.edit_message_text(text, parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(kb))

    elif data == "pay_stars":
        await send_stars_invoice(update, context)

    elif data == "back":
        await query.edit_message_text(
            "Выберите товар:", reply_markup=main_menu_keyboard()
        )

async def send_stars_invoice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    cart = user_carts.get(user_id, [])
    if not cart:
        await update.callback_query.edit_message_text("Корзина пуста.")
        return

    total_rub = sum(next(p["price_rub"] for p in PRODUCTS if p["id"] == pid) for pid in cart)
    total_xtr = max(1, total_rub // RUB_TO_XTR_RATE)

    title = "Ваш заказ"
    description = "Оплата через Telegram Stars (⭐)"
    payload = f"order_{user_id}"
    currency = "XTR"
    prices = [LabeledPrice("Общая сумма", total_xtr)]

    await context.bot.send_invoice(
        chat_id=update.effective_chat.id,
        title=title,
        description=description,
        payload=payload,
        provider_token="",  # Обязательно пустой для XTR!
        currency=currency,
        prices=prices,
        need_name=False,
        need_email=False,
        need_phone_number=False,
        need_shipping_address=False,
    )

async def precheckout_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.pre_checkout_query.answer(ok=True)

async def successful_payment_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    payment = update.message.successful_payment
    user_id = user.id

    if user_id in user_carts:
        del user_carts[user_id]

    await context.bot.send_message(
        chat_id=ADMIN_CHAT_ID,
        text=(
            f"✅ **Новый платёж!**\n"
            f"Пользователь: @{user.username} (ID: {user_id})\n"
            f"Сумма: {payment.total_amount} {payment.currency}\n"
            f"Payload: {payment.invoice_payload}"
        ),
        parse_mode="Markdown"
    )

    await update.message.reply_text(
        "🎉 Спасибо за покупку! Ваш цифровой товар уже отправлен."
    )

# === Инициализация бота ===
def create_bot_app():
    global bot_app
    bot_app = Application.builder().token(BOT_TOKEN).build()

    bot_app.add_handler(CommandHandler("start", start))
    bot_app.add_handler(CallbackQueryHandler(button_handler))
    bot_app.add_handler(PreCheckoutQueryHandler(precheckout_handler))
    bot_app.add_handler(MessageHandler(filters.SUCCESSFUL_PAYMENT, successful_payment_handler))

    return bot_app

# === Запуск ===
if __name__ == "__main__":
    bot_app = create_bot_app()

    if WEBHOOK_URL:
        logger.info(f"Setting webhook to {WEBHOOK_URL}/{BOT_TOKEN}")
        bot_app.bot.set_webhook(url=f"{WEBHOOK_URL}/{BOT_TOKEN}")
    else:
        logger.error("WEBHOOK_URL is not set!")

    port = int(os.environ.get("PORT", 10000))
    app_flask.run(host="0.0.0.0", port=port)