import os, json, time, sqlite3, urllib.request, urllib.parse

TOKEN = os.environ["BOT_TOKEN"]
API = f"https://api.telegram.org/bot{TOKEN}/"
WINDOW = 15 * 60
db = sqlite3.connect(os.environ.get("DB_PATH", "market.db"), check_same_thread=False)
db.executescript("""
create table if not exists listings(id integer primary key, seller_id int, seller_name text, kind text, price text, status text default 'open', created real);
create table if not exists deals(id integer primary key, listing_id int, buyer_id int, buyer_name text, seller_id int, received_at real, result text);
create table if not exists state(uid int primary key, step text, data text);
""")

def call(method, **p):
    req = urllib.request.Request(API + method, urllib.parse.urlencode(p).encode())
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)

def say(chat, text):
    call("sendMessage", chat_id=chat, text=text)

def name(u):
    return "@" + u["username"] if u.get("username") else u.get("first_name", str(u["id"]))

HELP = ("أهلاً! ده سوق بين البايع والمشتري. البوت مش بيمسك فلوس ولا بيانات كروت.\n"
        "/sell - انزل إعلان\n/list - شوف الإعلانات\n/buy رقم - اطلب إعلان\n"
        "/received رقم - لما تستلم الكارت (يبدأ عداد ١٥ دقيقة)\n"
        "بعد الاستلام اكتب: تمام  أو  مشكلة <التفاصيل>\n/rating @بائع - تقييم البائع\n"
        "تنبيه: متبعتش فلوس أو بيانات كروت هنا، والتعامل على مسؤوليتك.")

def seller_stats(sid):
    ok = db.execute("select count(*) from deals where seller_id=? and result='ok'", (sid,)).fetchone()[0]
    bad = db.execute("select count(*) from deals where seller_id=? and result='problem'", (sid,)).fetchone()[0]
    return ok, bad

def handle(m):
    u, chat, text = m["from"], m["chat"]["id"], (m.get("text") or "").strip()
    uid = u["id"]
    if not text:
        return
    cmd, _, arg = text.partition(" ")
    cmd = cmd.split("@")[0].lower()
    st = db.execute("select step,data from state where uid=?", (uid,)).fetchone()
    if cmd in ("/start", "/help"):
        return say(chat, HELP)
    if cmd == "/sell":
        db.execute("replace into state values(?,?,?)", (uid, "kind", ""))
        db.commit()
        return say(chat, "نوع الكارت إيه؟ (مثلاً: Visa 50$)")
    if st and not text.startswith("/"):
        step, data = st
        if step == "kind":
            db.execute("replace into state values(?,?,?)", (uid, "price", text[:100]))
            db.commit()
            return say(chat, "السعر كام؟")
        if step == "price":
            db.execute("insert into listings(seller_id,seller_name,kind,price,created) values(?,?,?,?,?)",
                       (uid, name(u), data, text[:50], time.time()))
            db.execute("delete from state where uid=?", (uid,))
            db.commit()
            return say(chat, "تم نزول الإعلان. /list")
    if cmd == "/list":
        rows = db.execute("select id,kind,price,seller_name,seller_id from listings where status='open' order by id desc limit 20").fetchall()
        if not rows:
            return say(chat, "مفيش إعلانات دلوقتي.")
        out = []
        for i, k, p, sn, sid in rows:
            ok, bad = seller_stats(sid)
            out.append(f"#{i} | {k} | {p} | {sn} (تمام {ok} / مشاكل {bad})")
        return say(chat, "\n".join(out) + "\nللطلب: /buy رقم")
    if cmd == "/buy" and arg.strip().isdigit():
        l = db.execute("select id,seller_id,seller_name,kind,price from listings where id=? and status='open'", (int(arg),)).fetchone()
        if not l:
            return say(chat, "الإعلان مش موجود.")
        if l[1] == uid:
            return say(chat, "ده إعلانك.")
        db.execute("insert into deals(listing_id,buyer_id,buyer_name,seller_id) values(?,?,?,?)", (l[0], uid, name(u), l[1]))
        db.commit()
        try:
            say(l[1], f"{name(u)} عايز إعلان #{l[0]} ({l[3]} - {l[4]}). كلمه بنفسك.")
        except Exception:
            pass
        return say(chat, f"كلم البائع {l[2]} واتفقوا بنفسكم. البوت مش بيمسك فلوس. لما تستلم الكارت اكتب /received {l[0]}")
    if cmd == "/received" and arg.strip().isdigit():
        d = db.execute("select id from deals where listing_id=? and buyer_id=? and received_at is null order by id desc", (int(arg), uid)).fetchone()
        if not d:
            return say(chat, "مفيش طلب ليك على الإعلان ده.")
        db.execute("update deals set received_at=? where id=?", (time.time(), d[0]))
        db.commit()
        return say(chat, "بدأ عداد ١٥ دقيقة. جرب الكارت واكتب: تمام  أو  مشكلة <التفاصيل>")
    low = text.lower()
    if low.startswith("تمام") or low.startswith("مشكلة") or low.startswith("مشكله"):
        d = db.execute("select id,received_at,seller_id from deals where buyer_id=? and received_at is not null and result is null order by id desc", (uid,)).fetchone()
        if not d:
            return say(chat, "مفيش صفقة مفتوحة. استخدم /received رقم الأول.")
        if time.time() - d[1] > WINDOW:
            db.execute("update deals set result='expired' where id=?", (d[0],))
            db.commit()
            return say(chat, "انتهى الوقت")
        res = "ok" if low.startswith("تمام") else "problem"
        db.execute("update deals set result=? where id=?", (res, d[0]))
        db.commit()
        return say(chat, "تم التسجيل." if res == "ok" else "تم تسجيل البلاغ وهيأثر على تقييم البائع.")
    if cmd == "/rating":
        row = db.execute("select seller_id from listings where seller_name=? limit 1", (arg.strip(),)).fetchone()
        if not row:
            return say(chat, "مش لاقي البائع.")
        ok, bad = seller_stats(row[0])
        return say(chat, f"تمام: {ok} | مشاكل: {bad}")
    say(chat, "اكتب /help")

import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SECRET = hashlib.sha256(TOKEN.encode()).hexdigest()[:32]
lock = __import__("threading").Lock()

class H(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"ok")
    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(n)
        if self.path != "/" + SECRET:
            self.send_response(403); self.end_headers(); return
        self.send_response(200); self.end_headers()
        try:
            up = json.loads(body)
            if "message" in up:
                with lock:
                    handle(up["message"])
        except Exception as e:
            print("err", e, flush=True)
    def log_message(self, *a):
        pass

def main():
    base = os.environ.get("RENDER_EXTERNAL_URL")
    if base:
        call("setWebhook", url=f"{base}/{SECRET}")
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "10000"))), H).serve_forever()

if __name__ == "__main__":
    main()
