import asyncio, logging, os, random, string, re
from aiogram import Bot, Dispatcher, Router, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import CommandStart, Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from dotenv import load_dotenv
import aiosqlite

load_dotenv()
BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_IDS = [int(x.strip()) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip()]
DB_PATH = "bot.db"

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
log = logging.getLogger(__name__)

_conn = None
async def get_conn():
    global _conn
    if _conn is None:
        _conn = await aiosqlite.connect(DB_PATH)
        _conn.row_factory = aiosqlite.Row
    return _conn

async def init_db():
    d = await get_conn()
    await d.executescript("""
    CREATE TABLE IF NOT EXISTS users(user_id INTEGER PRIMARY KEY, username TEXT, first_name TEXT, balance INTEGER DEFAULT 0, is_banned INTEGER DEFAULT 0, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
    CREATE TABLE IF NOT EXISTS services(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, category TEXT, price_per_unit INTEGER, min_qty INTEGER DEFAULT 1, max_qty INTEGER DEFAULT 2000, link_type TEXT DEFAULT 'any', is_active INTEGER DEFAULT 1);
    CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY AUTOINCREMENT, order_code TEXT UNIQUE, user_id INTEGER, service_id INTEGER, link TEXT, quantity INTEGER, total_price INTEGER, status TEXT DEFAULT 'pending', created_at TEXT DEFAULT CURRENT_TIMESTAMP);
    CREATE TABLE IF NOT EXISTS transactions(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, amount INTEGER, type TEXT, method TEXT, status TEXT DEFAULT 'pending', tracking_code TEXT, receipt_file_id TEXT, description TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
    CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
    """)
    await d.commit()
    c = await d.execute("SELECT COUNT(*) FROM services")
    if (await c.fetchone())[0] == 0:
        await d.executemany("INSERT INTO services(name,category,price_per_unit,min_qty,max_qty,link_type) VALUES (?,?,?,?,?,?)", [
            ("ری‌اکشن تلگرام", "ری‌اکشن", 500, 1, 2000, "public_post"),
            ("لایکی تلگرام", "لایکی", 1500, 1, 2000, "post"),
            ("جوین کانال", "جوین", 1000, 1, 2000, "channel"),
            ("بات استارت خالی", "بات استارت", 2000, 1, 2000, "bot"),
            ("بات استارت جوین‌دار", "بات استارت", 1000, 2, 6, "bot"),
        ])
        await d.commit()

async def gset(k, dft=""):
    d = await get_conn()
    c = await d.execute("SELECT value FROM settings WHERE key=?", (k,))
    r = await c.fetchone()
    return r["value"] if r else dft

async def sset(k, v):
    d = await get_conn()
    await d.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=?", (k, v, v))
    await d.commit()

async def get_user(uid):
    d = await get_conn()
    c = await d.execute("SELECT * FROM users WHERE user_id=?", (uid,))
    return await c.fetchone()

async def ensure_user(uid, un, fn):
    u = await get_user(uid)
    if not u:
        d = await get_conn()
        await d.execute("INSERT INTO users(user_id,username,first_name) VALUES (?,?,?)", (uid, un, fn))
        await d.commit()
        u = await get_user(uid)
    return u

async def upd_bal(uid, delta):
    d = await get_conn()
    if delta < 0:
        c = await d.execute("UPDATE users SET balance=balance+? WHERE user_id=? AND balance>=?", (delta, uid, -delta))
    else:
        c = await d.execute("UPDATE users SET balance=balance+? WHERE user_id=?", (delta, uid))
    await d.commit()
    return c.rowcount > 0

async def get_cats():
    d = await get_conn()
    c = await d.execute("SELECT DISTINCT category FROM services WHERE is_active=1")
    return [r["category"] for r in await c.fetchall()]

async def get_svcs(cat=None):
    d = await get_conn()
    if cat: c = await d.execute("SELECT * FROM services WHERE is_active=1 AND category=?", (cat,))
    else: c = await d.execute("SELECT * FROM services WHERE is_active=1")
    return await c.fetchall()

async def get_svc(sid):
    d = await get_conn()
    c = await d.execute("SELECT * FROM services WHERE id=?", (sid,))
    return await c.fetchone()

async def new_order(uid, sid, link, qty, price):
    code = "#" + "".join(random.choices(string.digits, k=6))
    d = await get_conn()
    c = await d.execute("INSERT INTO orders(order_code,user_id,service_id,link,quantity,total_price) VALUES (?,?,?,?,?,?)", (code, uid, sid, link, qty, price))
    await d.commit()
    return c.lastrowid, code

async def get_order(oid):
    d = await get_conn()
    c = await d.execute("SELECT o.*,s.name as service_name FROM orders o JOIN services s ON o.service_id=s.id WHERE o.id=?", (oid,))
    return await c.fetchone()

async def user_orders(uid):
    d = await get_conn()
    c = await d.execute("SELECT o.*,s.name as service_name FROM orders o JOIN services s ON o.service_id=s.id WHERE o.user_id=? ORDER BY o.id DESC LIMIT 20", (uid,))
    return await c.fetchall()

async def upd_order(oid, st):
    d = await get_conn()
    await d.execute("UPDATE orders SET status=? WHERE id=?", (st, oid))
    await d.commit()

async def add_tx(uid, amt, tp, m=None, st="pending", tr=None, rc=None, ds=None):
    d = await get_conn()
    c = await d.execute("INSERT INTO transactions(user_id,amount,type,method,status,tracking_code,receipt_file_id,description) VALUES (?,?,?,?,?,?,?,?)", (uid, amt, tp, m, st, tr, rc, ds))
    await d.commit()
    return c.lastrowid

async def get_tx(tid):
    d = await get_conn()
    c = await d.execute("SELECT * FROM transactions WHERE id=?", (tid,))
    return await c.fetchone()

async def upd_tx(tid, st):
    d = await get_conn()
    await d.execute("UPDATE transactions SET status=? WHERE id=?", (st, tid))
    await d.commit()

async def user_txs(uid):
    d = await get_conn()
    c = await d.execute("SELECT * FROM transactions WHERE user_id=? ORDER BY id DESC LIMIT 15", (uid,))
    return await c.fetchall()

async def all_users():
    d = await get_conn()
    c = await d.execute("SELECT user_id FROM users WHERE is_banned=0")
    return [r["user_id"] for r in await c.fetchall()]

async def ban_user(uid, b):
    d = await get_conn()
    await d.execute("UPDATE users SET is_banned=? WHERE user_id=?", (b, uid))
    await d.commit()

async def stats():
    d = await get_conn()
    u = (await (await d.execute("SELECT COUNT(*) FROM users")).fetchone())[0]
    o = (await (await d.execute("SELECT COUNT(*) FROM orders")).fetchone())[0]
    s = (await (await d.execute("SELECT COALESCE(SUM(total_price),0) FROM orders WHERE status!='rejected'")).fetchone())[0]
    return {"u": u, "o": o, "s": s}

async def set_price(sid, p):
    d = await get_conn()
    await d.execute("UPDATE services SET price_per_unit=? WHERE id=?", (p, sid))
    await d.commit()

async def toggle_svc(sid):
    d = await get_conn()
    c = await d.execute("SELECT is_active FROM services WHERE id=?", (sid,))
    r = await c.fetchone()
    if r:
        n = 0 if r["is_active"] else 1
        await d.execute("UPDATE services SET is_active=? WHERE id=?", (n, sid))
        await d.commit()
        return n

def is_private(l): return "+" in l or "joinchat" in l
def is_post(l): return bool(re.match(r"^https?://t\.me/[a-zA-Z0-9_]+/(?:posts/)?\d+", l))
def is_chan(l): return bool(re.match(r"^https?://t\.me/(\+|joinchat/)?[a-zA-Z0-9_+-]+", l))
def is_bot_l(l):
    m = re.match(r"^https?://t\.me/([a-zA-Z0-9_]+)(\?.*)?$", l.strip())
    return bool(m) and m.group(1).lower().endswith("bot")

def validate_link(link, lt):
    link = link.strip()
    if lt == "public_post":
        if is_private(link): return False, "⛔ لینک خصوصی قبول نیست!\n✅ لینک پست عمومی بفرست: https://t.me/channel/123"
        if not is_post(link): return False, "⛔ لینک پست عمومی بفرست:\nhttps://t.me/channel/123"
        return True, ""
    if lt == "post":
        if not is_post(link): return False, "⛔ لینک پست بفرست:\nhttps://t.me/channel/123"
        return True, ""
    if lt == "channel":
        if not is_chan(link): return False, "⛔ لینک کانال نامعتبر!"
        return True, ""
    if lt == "bot":
        if not is_bot_l(link): return False, "⛔ لینک ربات بفرست:\nhttps://t.me/your_bot"
        return True, ""
    return True, ""

def kb_main():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🛍 ثبت سفارش جدید", callback_data="new_order")],
        [InlineKeyboardButton(text="👤 حساب کاربری", callback_data="account"), InlineKeyboardButton(text="💰 شارژ کیف پول", callback_data="charge")],
        [InlineKeyboardButton(text="📦 سفارش‌های من", callback_data="my_orders"), InlineKeyboardButton(text="📜 تاریخچه", callback_data="history")],
        [InlineKeyboardButton(text="📞 پشتیبانی", callback_data="support")],
    ])

def kb_back(t="main"):
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 بازگشت", callback_data=f"back:{t}")]])

def kb_cats(cats):
    ic = {"ری‌اکشن": "🔥", "لایکی": "💖", "جوین": "📢", "بات استارت": "🤖"}
    rows = [[InlineKeyboardButton(text=f"{ic.get(c,'📁')} {c}", callback_data=f"cat:{c}")] for c in cats]
    rows.append([InlineKeyboardButton(text="🔙 بازگشت", callback_data="back:main")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def kb_svcs(svcs):
    rows = [[InlineKeyboardButton(text=f"✨ {s['name']} | {s['price_per_unit']:,} ت", callback_data=f"svc:{s['id']}")] for s in svcs]
    rows.append([InlineKeyboardButton(text="🔙 بازگشت", callback_data="new_order")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def kb_charge():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💳 کارت به کارت", callback_data="ch:toman")],
        [InlineKeyboardButton(text="💎 TON", callback_data="ch:ton"), InlineKeyboardButton(text="🐶 DOGS", callback_data="ch:dogs")],
        [InlineKeyboardButton(text="🔙 بازگشت", callback_data="back:main")],
    ])

def kb_order_admin(oid, st):
    rows = []
    if st == "pending":
        rows.append([InlineKeyboardButton(text="✅ تأیید", callback_data=f"ao:ap:{oid}"), InlineKeyboardButton(text="❌ رد", callback_data=f"ao:rj:{oid}")])
    elif st == "approved":
        rows.append([InlineKeyboardButton(text="🔄 در حال انجام", callback_data=f"ao:pr:{oid}")])
    elif st == "in_progress":
        rows.append([InlineKeyboardButton(text="🏁 تکمیل", callback_data=f"ao:cp:{oid}")])
    if st in ("pending", "approved", "in_progress"):
        rows.append([InlineKeyboardButton(text="❌ لغو + برگشت وجه", callback_data=f"ao:cn:{oid}")])
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None

def kb_tx_admin(tid):
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✅ تأیید", callback_data=f"at:ok:{tid}"), InlineKeyboardButton(text="❌ رد", callback_data=f"at:no:{tid}")]])

def kb_admin():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📦 سفارش‌ها", callback_data="ap:orders"), InlineKeyboardButton(text="💰 شارژها", callback_data="ap:charges")],
        [InlineKeyboardButton(text="💵 قیمت‌ها", callback_data="ap:prices"), InlineKeyboardButton(text="📈 گزارشات", callback_data="ap:stats")],
        [InlineKeyboardButton(text="⚙️ تنظیمات ربات", callback_data="ap:settings")],
        [InlineKeyboardButton(text="✉️ پیام همگانی", callback_data="ap:bc"), InlineKeyboardButton(text="👥 کاربران", callback_data="ap:users")],
        [InlineKeyboardButton(text="🔙 خروج", callback_data="back:main")],
    ])

def kb_settings():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💳 شماره کارت", callback_data="st:card")],
        [InlineKeyboardButton(text="💎 ولت TON", callback_data="st:ton"), InlineKeyboardButton(text="🐶 ولت DOGS", callback_data="st:dogs")],
        [InlineKeyboardButton(text="📢 کانال گزارش", callback_data="st:rch")],
        [InlineKeyboardButton(text="📞 پشتیبانی", callback_data="st:sup")],
        [InlineKeyboardButton(text="🔒 عضویت اجباری", callback_data="st:fj")],
        [InlineKeyboardButton(text="🔙 بازگشت", callback_data="back:admin")],
    ])

def kb_prices(svcs):
    rows = [[InlineKeyboardButton(text=f"{'🟢' if s['is_active'] else '🔴'} {s['name']} - {s['price_per_unit']:,} ت", callback_data=f"prc:{s['id']}")] for s in svcs]
    rows.append([InlineKeyboardButton(text="🔙 بازگشت", callback_data="back:admin")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

class OrderFlow(StatesGroup):
    link = State(); qty = State()
class ChargeFlow(StatesGroup):
    amount = State(); receipt = State(); ton_tx = State(); dogs_tx = State()
class AdminFlow(StatesGroup):
    bc = State(); card = State(); ton = State(); dogs = State(); rch = State(); sup = State(); fj = State(); price = State(); ban = State()

router = Router()
def is_admin(u): return u in ADMIN_IDS

async def notif(bot, text, kb=None):
    for aid in ADMIN_IDS:
        try: await bot.send_message(aid, text, reply_markup=kb)
        except Exception: pass
    ch = await gset("report_channel", "")
    if ch:
        try: await bot.send_message(ch, text)
        except Exception: pass

async def check_fj(bot, uid):
    if is_admin(uid): return True, []
    fj = await gset("force_join", "")
    if not fj: return True, []
    chans = [x.strip() for x in fj.split(",") if x.strip()]
    missing = []
    for ch in chans:
        try:
            m = await bot.get_chat_member(ch, uid)
            if m.status in ("left", "kicked"): missing.append(ch)
        except Exception: pass
    return len(missing) == 0, missing

@router.message(CommandStart())
async def cmd_start(m: Message, bot: Bot):
    u = await ensure_user(m.from_user.id, m.from_user.username or "", m.from_user.first_name or "کاربر")
    if u["is_banned"]: return await m.answer("⛔ شما مسدود شده‌اید.")
    ok, miss = await check_fj(bot, m.from_user.id)
    if not ok:
        btns = [[InlineKeyboardButton(text=f"📢 {c}", url=f"https://t.me/{c.lstrip('@')}")] for c in miss]
        btns.append([InlineKeyboardButton(text="✅ عضو شدم", callback_data="chkjoin")])
        return await m.answer("🔒 ابتدا در کانال‌های زیر عضو شوید:", reply_markup=InlineKeyboardMarkup(inline_keyboard=btns))
    await m.answer(
        f"╭━━━━━━━━━━━━━━━━━━━━━━━━━━━╮\n"
        f"   🌟 به ربات فروش خدمات خوش آمدی 🌟\n"
        f"╰━━━━━━━━━━━━━━━━━━━━━━━━━━━╯\n\n"
        f"سلام <b>{u['first_name']}</b> عزیز 👋\n\n"
        f"┌─────────────────────────┐\n"
        f"│ 💳 موجودی: <b>{u['balance']:,} تومان</b>\n"
        f"└─────────────────────────┘\n\n"
        f"👇 از منوی زیر انتخاب کن:",
        reply_markup=kb_main(), parse_mode=ParseMode.HTML
    )

@router.callback_query(F.data == "chkjoin")
async def chkjoin(cb: CallbackQuery, bot: Bot):
    ok, _ = await check_fj(bot, cb.from_user.id)
    if not ok: return await cb.answer("هنوز عضو نشدی!", show_alert=True)
    u = await get_user(cb.from_user.id)
    await cb.message.edit_text(f"👋 خوش آمدی <b>{u['first_name']}</b>!\n💰 موجودی: <b>{u['balance']:,} تومان</b>", reply_markup=kb_main(), parse_mode=ParseMode.HTML)
    await cb.answer()

@router.callback_query(F.data == "back:main")
async def back_main(cb: CallbackQuery):
    u = await get_user(cb.from_user.id)
    await cb.message.edit_text(f"╭━━━━━━━━━━━━━━━━━━━━━━━━━━━╮\n   🌟 منوی اصلی 🌟\n╰━━━━━━━━━━━━━━━━━━━━━━━━━━━╯\n\nسلام <b>{u['first_name']}</b>!\n💰 موجودی: <b>{u['balance']:,} تومان</b>\n\n👇 انتخاب کن:", reply_markup=kb_main(), parse_mode=ParseMode.HTML)
    await cb.answer()

@router.callback_query(F.data == "back:admin")
async def back_admin(cb: CallbackQuery):
    if not is_admin(cb.from_user.id): return await cb.answer("⛔", show_alert=True)
    await cb.message.edit_text("🛠 پنل مدیریت:", reply_markup=kb_admin())
    await cb.answer()

@router.callback_query(F.data == "account")
async def account(cb: CallbackQuery):
    u = await get_user(cb.from_user.id)
    orders = await user_orders(cb.from_user.id)
    await cb.message.edit_text(
        f"👤 <b>حساب کاربری</b>\n\n"
        f"🆔 آیدی: <code>{u['user_id']}</code>\n"
        f"👤 نام: {u['first_name']}\n"
        f"🔗 یوزرنیم: @{u['username'] or '-'}\n"
        f"💰 موجودی: <b>{u['balance']:,} تومان</b>\n"
        f"📦 تعداد سفارش: {len(orders)}",
        reply_markup=kb_back(), parse_mode=ParseMode.HTML
    )
    await cb.answer()

@router.callback_query(F.data == "support")
async def support(cb: CallbackQuery):
    sup = await gset("support_username", "@support")
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="💬 ارتباط با پشتیبانی", url=f"https://t.me/{sup.lstrip('@')}")], [InlineKeyboardButton(text="🔙 بازگشت", callback_data="back:main")]])
    await cb.message.edit_text("📞 <b>پشتیبانی</b>\n\n⏰ پاسخگویی 24 ساعته\nبرای ارتباط روی دکمه زیر کلیک کن:", reply_markup=kb, parse_mode=ParseMode.HTML)
    await cb.answer()

@router.callback_query(F.data == "new_order")
async def new_order_h(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    cats = await get_cats()
    if not cats: return await cb.answer("هیچ خدمت فعالی نیست", show_alert=True)
    await cb.message.edit_text("📂 <b>دسته‌بندی خدمات</b>\n\nیکی رو انتخاب کن:", reply_markup=kb_cats(cats), parse_mode=ParseMode.HTML)
    await cb.answer()

@router.callback_query(F.data.startswith("cat:"))
async def cat_sel(cb: CallbackQuery):
    cat = cb.data.split(":", 1)[1]
    svcs = await get_svcs(cat)
    await cb.message.edit_text(f"📁 <b>{cat}</b>\n\nخدمت مورد نظر رو انتخاب کن:", reply_markup=kb_svcs(svcs), parse_mode=ParseMode.HTML)
    await cb.answer()

@router.callback_query(F.data.startswith("svc:"))
async def svc_sel(cb: CallbackQuery, state: FSMContext):
    sid = int(cb.data.split(":")[1])
    svc = await get_svc(sid)
    if not svc or not svc["is_active"]: return await cb.answer("غیرفعال", show_alert=True)
    await state.update_data(sid=sid, lt=svc["link_type"])
    await state.set_state(OrderFlow.link)
    hints = {"public_post": "🔗 لینک پست عمومی:\n❌ لینک خصوصی قبول نیست", "post": "🔗 لینک پست:", "channel": "🔗 لینک کانال:", "bot": "🔗 لینک ربات:"}
    hint = "🔗 لینک ربات (تعداد چنل 2 تا 6):" if "جوین‌دار" in svc["name"] else hints.get(svc["link_type"], "🔗 لینک:")
    await cb.message.edit_text(
        f"✨ <b>{svc['name']}</b>\n\n"
        f"💰 قیمت: <b>{svc['price_per_unit']:,} تومان/عدد</b>\n"
        f"📊 محدوده: {svc['min_qty']} تا {svc['max_qty']}\n\n"
        f"{hint}",
        parse_mode=ParseMode.HTML
    )
    await cb.answer()

@router.message(OrderFlow.link)
async def got_link(m: Message, state: FSMContext):
    if not m.text: return await m.answer("❌ لطفاً متن لینک بفرست.")
    link = m.text.strip()
    data = await state.get_data()
    ok, err = validate_link(link, data.get("lt", "any"))
    if not ok: return await m.answer(err)
    await state.update_data(link=link)
    await state.set_state(OrderFlow.qty)
    svc = await get_svc(data["sid"])
    if "جوین‌دار" in svc["name"]: await m.answer("🔢 تعداد چنل‌ها را وارد کن (2 تا 6):")
    else: await m.answer(f"🔢 تعداد را وارد کن ({svc['min_qty']} تا {svc['max_qty']}):")

@router.message(OrderFlow.qty)
async def got_qty(m: Message, state: FSMContext, bot: Bot):
    try: qty = int(m.text.strip())
    except Exception: return await m.answer("❌ عدد صحیح بفرست.")
    data = await state.get_data()
    svc = await get_svc(data["sid"])
    if qty < svc["min_qty"] or qty > svc["max_qty"]: return await m.answer(f"❌ تعداد بین {svc['min_qty']} تا {svc['max_qty']} باشد.")
    total = qty * svc["price_per_unit"]
    u = await get_user(m.from_user.id)
    if u["balance"] < total:
        await state.clear()
        return await m.answer(f"⛔ <b>موجودی کم!</b>\n\n💰 نیاز: <b>{total:,} تومان</b>\n💵 داری: <b>{u['balance']:,} تومان</b>\n\n💡 از منو شارژ کن.", parse_mode=ParseMode.HTML)
    if not await upd_bal(m.from_user.id, -total):
        await state.clear()
        return await m.answer("❌ خطا در کسر موجودی.")
    oid, code = await new_order(m.from_user.id, data["sid"], data["link"], qty, total)
    await add_tx(m.from_user.id, -total, "order", "wallet", "completed", ds=f"سفارش {code}")
    await state.clear()
    await m.answer(
        f"╭━━━━━━━━━━━━━━━━━━━━━━━━━━━╮\n"
        f"   🎉 سفارش با موفقیت ثبت شد\n"
        f"╰━━━━━━━━━━━━━━━━━━━━━━━━━━━╯\n\n"
        f"┌─────────────────────────┐\n"
        f"│ 🆔 کد: <code>{code}</code>\n"
        f"│ 📦 خدمت: {svc['name']}\n"
        f"│ 🔗 لینک: {data['link']}\n"
        f"│ 🔢 تعداد: {qty}\n"
        f"│ 💰 مبلغ: {total:,} تومان\n"
        f"│ ⏳ وضعیت: در انتظار\n"
        f"└─────────────────────────┘\n\n"
        f"✅ ثبت و به مدیر ارسال شد.",
        parse_mode=ParseMode.HTML
    )
    await notif(bot, f"╭━━━━━━━━━━━━━━━━━━━━━━━━━━━╮\n   📥 سفارش جدید ثبت شد\n╰━━━━━━━━━━━━━━━━━━━━━━━━━━━╯\n\n🆔 کد: <code>{code}</code>\n👤 کاربر: {u['first_name']}\n🆔 آیدی: <code>{u['user_id']}</code>\n📦 خدمت: {svc['name']}\n🔢 تعداد: {qty}\n💰 مبلغ: <b>{total:,} تومان</b>\n🔗 لینک: {data['link']}", kb_order_admin(oid, "pending"))

@router.callback_query(F.data == "my_orders")
async def my_orders_h(cb: CallbackQuery):
    orders = await user_orders(cb.from_user.id)
    if not orders: text = "📦 هیچ سفارشی نداری."
    else:
        smap = {"pending": "🕓 در انتظار", "approved": "✅ تأیید", "in_progress": "🔄 در حال انجام", "completed": "🏁 تکمیل", "rejected": "❌ رد", "cancelled": "❌ لغو"}
        text = "📦 <b>سفارش‌های من</b>\n\n" + "\n\n".join(
            f"🆔 <code>{o['order_code']}</code> | {smap.get(o['status'], o['status'])}\n"
            f"📦 {o['service_name']} | 🔢 {o['quantity']} | 💰 {o['total_price']:,}\n"
            f"🔗 {o['link'][:40]}"
            for o in orders
        )
    await cb.message.edit_text(text, reply_markup=kb_back(), parse_mode=ParseMode.HTML)
    await cb.answer()

@router.callback_query(F.data == "history")
async def history_h(cb: CallbackQuery):
    txs = await user_txs(cb.from_user.id)
    if not txs: text = "📜 هیچ تراکنشی نداری."
    else:
        text = "📜 <b>تاریخچه تراکنش‌ها</b>\n\n" + "\n".join(
            f"{'➕' if t['amount']>0 else '➖'} <b>{abs(t['amount']):,} تومان</b> | {t['description'] or t['type']} | {t['status']}"
            for t in txs
        )
    await cb.message.edit_text(text, reply_markup=kb_back(), parse_mode=ParseMode.HTML)
    await cb.answer()

@router.callback_query(F.data == "charge")
async def charge_h(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await cb.message.edit_text("💰 <b>روش شارژ کیف پول</b>\n\nیکی رو انتخاب کن:", reply_markup=kb_charge(), parse_mode=ParseMode.HTML)
    await cb.answer()

@router.callback_query(F.data.startswith("ch:"))
async def ch_sel(cb: CallbackQuery, state: FSMContext):
    m = cb.data.split(":")[1]
    await state.update_data(method=m)
    await state.set_state(ChargeFlow.amount)
    unit = {"toman": "تومان", "ton": "TON", "dogs": "DOGS"}.get(m, "")
    await cb.message.edit_text(f"💰 مبلغ ({unit}) را وارد کن:")
    await cb.answer()

@router.message(ChargeFlow.amount)
async def ch_amt(m: Message, state: FSMContext):
    try: amt = int(m.text.strip()); assert amt > 0
    except Exception: return await m.answer("❌ عدد معتبر بفرست.")
    data = await state.get_data(); meth = data["method"]
    await state.update_data(amount=amt)
    if meth == "toman":
        card = await gset("card_number", "تنظیم نشده")
        await state.set_state(ChargeFlow.receipt)
        await m.answer(f"💳 <b>مبلغ: {amt:,} تومان</b>\n\n💳 به کارت:\n<code>{card}</code>\n\n📸 عکس رسید را بفرست:", parse_mode=ParseMode.HTML)
    elif meth == "ton":
        w = await gset("ton_wallet", "تنظیم نشده")
        await state.set_state(ChargeFlow.ton_tx)
        await m.answer(f"💎 <b>{amt} TON</b>\n\nبه آدرس:\n<code>{w}</code>\n\n🔗 هش تراکنش را بفرست:", parse_mode=ParseMode.HTML)
    else:
        w = await gset("dogs_wallet", "تنظیم نشده")
        await state.set_state(ChargeFlow.dogs_tx)
        await m.answer(f"🐶 <b>{amt} DOGS</b>\n\nبه آدرس:\n<code>{w}</code>\n\n🔗 هش تراکنش را بفرست:", parse_mode=ParseMode.HTML)

@router.message(ChargeFlow.receipt, F.photo)
async def ch_rcpt(m: Message, state: FSMContext, bot: Bot):
    data = await state.get_data()
    tid = await add_tx(m.from_user.id, data["amount"], "charge", "toman", "pending", rc=m.photo[-1].file_id, ds=f"شارژ {data['amount']:,}")
    await state.clear()
    await m.answer(f"✅ درخواست ثبت شد!\n🔖 شماره: #{tid}\n\n📞 منتظر تأیید مدیر باش.")
    for aid in ADMIN_IDS:
        try: await bot.send_photo(aid, m.photo[-1].file_id, caption=f"💰 <b>درخواست شارژ تومانی</b>\n\n👤 {m.from_user.first_name}\n🆔 <code>{m.from_user.id}</code>\n💵 <b>{data['amount']:,} تومان</b>\n🔖 #{tid}", reply_markup=kb_tx_admin(tid), parse_mode=ParseMode.HTML)
        except Exception: pass

@router.message(ChargeFlow.ton_tx)
async def ch_ton(m: Message, state: FSMContext, bot: Bot):
    data = await state.get_data()
    tid = await add_tx(m.from_user.id, data["amount"], "charge", "ton", "pending", tr=m.text.strip(), ds=f"TON {data['amount']}")
    await state.clear()
    await m.answer(f"✅ ثبت شد!\n🔖 #{tid}")
    for aid in ADMIN_IDS:
        try: await bot.send_message(aid, f"💎 <b>شارژ TON</b>\n\n👤 <code>{m.from_user.id}</code>\n💰 <b>{data['amount']} TON</b>\n🔗 <code>{m.text.strip()}</code>\n🔖 #{tid}", reply_markup=kb_tx_admin(tid), parse_mode=ParseMode.HTML)
        except Exception: pass

@router.message(ChargeFlow.dogs_tx)
async def ch_dogs(m: Message, state: FSMContext, bot: Bot):
    data = await state.get_data()
    tid = await add_tx(m.from_user.id, data["amount"], "charge", "dogs", "pending", tr=m.text.strip(), ds=f"DOGS {data['amount']}")
    await state.clear()
    await m.answer(f"✅ ثبت شد!\n🔖 #{tid}")
    for aid in ADMIN_IDS:
        try: await bot.send_message(aid, f"🐶 <b>شارژ DOGS</b>\n\n👤 <code>{m.from_user.id}</code>\n💰 <b>{data['amount']} DOGS</b>\n🔗 <code>{m.text.strip()}</code>\n🔖 #{tid}", reply_markup=kb_tx_admin(tid), parse_mode=ParseMode.HTML)
        except Exception: pass

@router.message(Command("admin"))
async def admin_cmd(m: Message):
    if is_admin(m.from_user.id): await m.answer("🛠 <b>پنل مدیریت</b>\n\n👇 گزینه مورد نظر:", reply_markup=kb_admin(), parse_mode=ParseMode.HTML)

@router.callback_query(F.data == "ap:orders")
async def ap_orders(cb: CallbackQuery):
    if not is_admin(cb.from_user.id): return await cb.answer("⛔", show_alert=True)
    d = await get_conn()
    c = await d.execute("SELECT o.*,s.name as service_name FROM orders o JOIN services s ON o.service_id=s.id WHERE o.status IN ('pending','approved','in_progress') ORDER BY o.id DESC LIMIT 10")
    orders = await c.fetchall()
    await cb.answer()
    if not orders: return await cb.message.edit_text("📭 سفارشی نیست.", reply_markup=kb_back("admin"))
    for o in orders:
        await cb.bot.send_message(cb.from_user.id, f"📦 <b>سفارش</b>\n\n🆔 <code>{o['order_code']}</code>\n👤 <code>{o['user_id']}</code>\n📦 {o['service_name']} | 🔢 {o['quantity']}\n💰 {o['total_price']:,} تومان\n🔗 {o['link']}\n📊 وضعیت: {o['status']}", reply_markup=kb_order_admin(o["id"], o["status"]), parse_mode=ParseMode.HTML)

@router.callback_query(F.data == "ap:charges")
async def ap_charges(cb: CallbackQuery):
    if not is_admin(cb.from_user.id): return await cb.answer("⛔", show_alert=True)
    d = await get_conn()
    c = await d.execute("SELECT * FROM transactions WHERE type='charge' AND status='pending' ORDER BY id DESC LIMIT 10")
    txs = await c.fetchall()
    await cb.answer()
    if not txs: return await cb.message.edit_text("💰 شارژی در انتظار نیست.", reply_markup=kb_back("admin"))
    for t in txs:
        cap = f"💰 <b>درخواست شارژ</b>\n\n👤 <code>{t['user_id']}</code>\n💵 <b>{t['amount']:,}</b>\n🔖 #{t['id']}\n🔗 {t['tracking_code'] or '-'}"
        if t["receipt_file_id"]: await cb.bot.send_photo(cb.from_user.id, t["receipt_file_id"], caption=cap, reply_markup=kb_tx_admin(t["id"]), parse_mode=ParseMode.HTML)
        else: await cb.bot.send_message(cb.from_user.id, cap, reply_markup=kb_tx_admin(t["id"]), parse_mode=ParseMode.HTML)

@router.callback_query(F.data.startswith("at:"))
async def admin_tx(cb: CallbackQuery, bot: Bot):
    if not is_admin(cb.from_user.id): return await cb.answer("⛔", show_alert=True)
    _, act, tid = cb.data.split(":"); tid = int(tid)
    t = await get_tx(tid)
    if not t or t["status"] != "pending": return await cb.answer("قبلاً بررسی شده", show_alert=True)
    if act == "ok":
        await upd_tx(tid, "approved"); await upd_bal(t["user_id"], t["amount"])
        try: await bot.send_message(t["user_id"], f"✅ <b>شارژ {t['amount']:,} تومان تأیید شد!</b>\n\n💰 موجودی افزایش یافت.", reply_markup=kb_main(), parse_mode=ParseMode.HTML)
        except Exception: pass
        await cb.answer("✅ تأیید شد")
    else:
        await upd_tx(tid, "rejected")
        try: await bot.send_message(t["user_id"], f"❌ درخواست شارژ {t['amount']:,} تومان رد شد.")
        except Exception: pass
        await cb.answer("❌ رد شد")

@router.callback_query(F.data.startswith("ao:"))
async def admin_order(cb: CallbackQuery, bot: Bot):
    if not is_admin(cb.from_user.id): return await cb.answer("⛔", show_alert=True)
    _, act, oid = cb.data.split(":"); oid = int(oid)
    o = await get_order(oid)
    if not o: return await cb.answer("سفارش نیست", show_alert=True)
    smap = {"ap": "approved", "rj": "rejected", "pr": "in_progress", "cp": "completed", "cn": "cancelled"}
    new_st = smap.get(act)
    if not new_st: return
    await upd_order(oid, new_st)
    if new_st in ("rejected", "cancelled") and o["status"] not in ("completed", "rejected", "cancelled"):
        await upd_bal(o["user_id"], o["total_price"])
        await add_tx(o["user_id"], o["total_price"], "refund", "wallet", "completed", ds=f"برگشت {o['order_code']}")
    fa = {"approved": "✅ تأیید شد", "rejected": "❌ رد شد", "in_progress": "🔄 در حال انجام", "completed": "🏁 تکمیل شد", "cancelled": "❌ لغو شد"}
    try: await bot.send_message(o["user_id"], f"📦 <b>بروزرسانی سفارش</b>\n\n🆔 <code>{o['order_code']}</code>\n📊 وضعیت: <b>{fa[new_st]}</b>", parse_mode=ParseMode.HTML)
    except Exception: pass
    await cb.answer(f"✅ {fa[new_st]}")

@router.callback_query(F.data == "ap:prices")
async def ap_prices(cb: CallbackQuery):
    if not is_admin(cb.from_user.id): return await cb.answer("⛔", show_alert=True)
    d = await get_conn()
    c = await d.execute("SELECT * FROM services ORDER BY id")
    svcs = await c.fetchall()
    await cb.message.edit_text("💵 <b>قیمت‌ها</b>\n\n🟢 فعال | 🔴 غیرفعال\n\nروی هر خدمت بزن تا تغییر بدی:", reply_markup=kb_prices(svcs), parse_mode=ParseMode.HTML)
    await cb.answer()

@router.callback_query(F.data.startswith("prc:"))
async def prc_sel(cb: CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id): return await cb.answer("⛔", show_alert=True)
    sid = int(cb.data.split(":")[1])
    svc = await get_svc(sid)
    await state.update_data(sid=sid); await state.set_state(AdminFlow.price)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔕 غیرفعال/فعال کن", callback_data=f"tgl:{sid}")], [InlineKeyboardButton(text="🔙 بازگشت", callback_data="ap:prices")]])
    await cb.message.edit_text(f"💵 <b>{svc['name']}</b>\n\n💰 قیمت فعلی: <b>{svc['price_per_unit']:,} تومان</b>\n\n💬 قیمت جدید را بفرست:", reply_markup=kb, parse_mode=ParseMode.HTML)
    await cb.answer()

@router.message(AdminFlow.price)
async def set_price_h(m: Message, state: FSMContext):
    if not is_admin(m.from_user.id): return
    try: p = int(m.text.strip()); assert p > 0
    except Exception: return await m.answer("❌ عدد معتبر بفرست.")
    data = await state.get_data()
    await set_price(data["sid"], p); await state.clear()
    await m.answer(f"✅ قیمت به <b>{p:,} تومان</b> تغییر کرد.", parse_mode=ParseMode.HTML)

@router.callback_query(F.data.startswith("tgl:"))
async def tgl_svc(cb: CallbackQuery):
    if not is_admin(cb.from_user.id): return await cb.answer("⛔", show_alert=True)
    n = await toggle_svc(int(cb.data.split(":")[1]))
    await cb.answer("🟢 فعال شد" if n else "🔴 غیرفعال شد", show_alert=True)

@router.callback_query(F.data == "ap:stats")
async def ap_stats(cb: CallbackQuery):
    if not is_admin(cb.from_user.id): return await cb.answer("⛔", show_alert=True)
    st = await stats()
    await cb.message.edit_text(f"📈 <b>گزارشات</b>\n\n👥 کاربران: <b>{st['u']:,}</b>\n📦 سفارشات: <b>{st['o']:,}</b>\n💰 فروش کل: <b>{st['s']:,} تومان</b>", reply_markup=kb_back("admin"), parse_mode=ParseMode.HTML)
    await cb.answer()

@router.callback_query(F.data == "ap:bc")
async def ap_bc(cb: CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id): return await cb.answer("⛔", show_alert=True)
    await state.set_state(AdminFlow.bc)
    await cb.message.edit_text("✉️ <b>پیام همگانی</b>\n\nمتن یا عکس را بفرست:", parse_mode=ParseMode.HTML)
    await cb.answer()

@router.message(AdminFlow.bc)
async def do_bc(m: Message, state: FSMContext, bot: Bot):
    if not is_admin(m.from_user.id): return
    users = await all_users(); await state.clear()
    ok = fail = 0
    for uid in users:
        try:
            if m.photo: await bot.send_photo(uid, m.photo[-1].file_id, caption=m.caption or "")
            else: await bot.send_message(uid, m.text or "")
            ok += 1
        except Exception: fail += 1
        await asyncio.sleep(0.05)
    await m.answer(f"✅ ارسال شد!\n✅ موفق: {ok}\n❌ ناموفق: {fail}")

@router.callback_query(F.data == "ap:users")
async def ap_users(cb: CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id): return await cb.answer("⛔", show_alert=True)
    d = await get_conn()
    c = await d.execute("SELECT user_id, first_name, balance, is_banned FROM users ORDER BY user_id DESC LIMIT 15")
    users = await c.fetchall()
    lines = [f"{'🔴' if u['is_banned'] else '🟢'} <code>{u['user_id']}</code> | {u['first_name']} | {u['balance']:,}" for u in users]
    await cb.message.edit_text("👥 <b>کاربران اخیر</b>\n\n" + "\n".join(lines) + "\n\n💬 آیدی عددی کاربر را بفرست تا مسدود/آزاد شود:", reply_markup=kb_back("admin"), parse_mode=ParseMode.HTML)
    await state.set_state(AdminFlow.ban); await cb.answer()

@router.message(AdminFlow.ban)
async def do_ban(m: Message, state: FSMContext):
    if not is_admin(m.from_user.id): return
    try: uid = int(m.text.strip())
    except Exception: return await m.answer("❌ آیدی عددی بفرست.")
    u = await get_user(uid)
    if not u: return await m.answer("❌ کاربر پیدا نشد.")
    await ban_user(uid, 0 if u["is_banned"] else 1); await state.clear()
    await m.answer(f"✅ کاربر <code>{uid}</code> {'آزاد' if u['is_banned'] else 'مسدود'} شد.", parse_mode=ParseMode.HTML)

@router.callback_query(F.data == "ap:settings")
async def ap_settings(cb: CallbackQuery):
    if not is_admin(cb.from_user.id): return await cb.answer("⛔", show_alert=True)
    card = await gset("card_number", "تنظیم نشده")
    ton = await gset("ton_wallet", "تنظیم نشده")
    dogs = await gset("dogs_wallet", "تنظیم نشده")
    rch = await gset("report_channel", "تنظیم نشده")
    sup = await gset("support_username", "تنظیم نشده")
    fj = await gset("force_join", "غیرفعال")
    await cb.message.edit_text(
        f"⚙️ <b>تنظیمات ربات</b>\n\n"
        f"┌─────────────────────────┐\n"
        f"│ 💳 کارت: <code>{card}</code>\n"
        f"│ 💎 TON: <code>{ton}</code>\n"
        f"│ 🐶 DOGS: <code>{dogs}</code>\n"
        f"│ 📢 کانال: <code>{rch}</code>\n"
        f"│ 📞 پشتیبانی: <code>{sup}</code>\n"
        f"│ 🔒 اجباری: <code>{fj}</code>\n"
        f"└─────────────────────────┘\n\n"
        f"👇 برای تغییر انتخاب کن:",
        reply_markup=kb_settings(), parse_mode=ParseMode.HTML
    )
    await cb.answer()

@router.callback_query(F.data.startswith("st:"))
async def st_edit(cb: CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id): return await cb.answer("⛔", show_alert=True)
    key = cb.data.split(":")[1]
    prompts = {
        "card": "💳 شماره کارت جدید را بفرست:",
        "ton": "💎 آدرس ولت TON جدید را بفرست:",
        "dogs": "🐶 آدرس ولت DOGS جدید را بفرست:",
        "rch": "📢 آیدی کانال گزارش (@ch) را بفرست:\n⚠️ ربات باید ادمین کانال باشد:",
        "sup": "📞 یوزرنیم پشتیبانی (@sup) را بفرست:",
        "fj": "🔒 کانال‌های عضویت اجباری را بفرست:\nمثال: @ch1,@ch2\nبرای غیرفعال کردن: none"
    }
    states = {"card": AdminFlow.card, "ton": AdminFlow.ton, "dogs": AdminFlow.dogs, "rch": AdminFlow.rch, "sup": AdminFlow.sup, "fj": AdminFlow.fj}
    await state.set_state(states[key])
    await cb.message.edit_text(prompts[key], parse_mode=ParseMode.HTML)
    await cb.answer()

async def _save(m, state, key):
    if not is_admin(m.from_user.id): return
    v = m.text.strip()
    if key == "force_join" and v.lower() == "none": v = ""
    await sset(key, v); await state.clear()
    await m.answer("✅ ذخیره شد.")

@router.message(AdminFlow.card)
async def st_card(m: Message, state: FSMContext): await _save(m, state, "card_number")
@router.message(AdminFlow.ton)
async def st_ton(m: Message, state: FSMContext): await _save(m, state, "ton_wallet")
@router.message(AdminFlow.dogs)
async def st_dogs(m: Message, state: FSMContext): await _save(m, state, "dogs_wallet")
@router.message(AdminFlow.rch)
async def st_rch(m: Message, state: FSMContext): await _save(m, state, "report_channel")
@router.message(AdminFlow.sup)
async def st_sup(m: Message, state: FSMContext): await _save(m, state, "support_username")
@router.message(AdminFlow.fj)
async def st_fj(m: Message, state: FSMContext): await _save(m, state, "force_join")

async def main():
    await init_db()
    bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)
    log.info("🚀 Bot started")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())