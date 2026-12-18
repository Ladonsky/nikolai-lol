import hashlib, hmac, json, os, re, secrets, sqlite3, time, uuid
from contextlib import contextmanager
from http import cookies
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse, parse_qs

_script_path = globals().get("__file__")
ROOT = Path(_script_path).resolve().parent if _script_path else Path.cwd()
if not (ROOT / "static").is_dir() and (Path.cwd() / "static").is_dir():
    ROOT = Path.cwd()
DB_PATH = os.environ.get("DATABASE_PATH", str(ROOT / "data" / "nikolai.sqlite3"))
# A process-local fallback lets the app start in iOS editors that execute code
# without defining __file__. Set APP_SECRET explicitly for stable sessions.
SECRET = os.environ.get("APP_SECRET") or secrets.token_urlsafe(48)
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
PORT = int(os.environ.get("PORT", "8080"))
MAX_BODY = 16_384
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "0") == "1"

@contextmanager
def db():
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    try:
        yield conn
    finally:
        conn.close()

def init_db():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS jokes (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          author TEXT NOT NULL CHECK(length(author) BETWEEN 1 AND 80),
          body TEXT NOT NULL CHECK(length(body) BETWEEN 5 AND 1500),
          created_at INTEGER NOT NULL,
          deleted_at INTEGER
        );
        CREATE TABLE IF NOT EXISTS users (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          email TEXT NOT NULL COLLATE NOCASE UNIQUE,
          username TEXT NOT NULL CHECK(length(username) BETWEEN 2 AND 40),
          password_hash TEXT NOT NULL,
          created_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS votes (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          joke_id INTEGER NOT NULL REFERENCES jokes(id) ON DELETE CASCADE,
          voter_hash TEXT NOT NULL,
          score INTEGER NOT NULL CHECK(score BETWEEN 1 AND 10),
          created_at INTEGER NOT NULL,
          UNIQUE(joke_id, voter_hash)
        );
        CREATE INDEX IF NOT EXISTS votes_joke_id ON votes(joke_id);
        CREATE INDEX IF NOT EXISTS jokes_created_id ON jokes(created_at DESC, id DESC);
        CREATE TABLE IF NOT EXISTS comments (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          joke_id INTEGER NOT NULL REFERENCES jokes(id) ON DELETE CASCADE,
          body TEXT NOT NULL CHECK(length(body) BETWEEN 1 AND 300),
          created_at INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS comments_joke_id ON comments(joke_id, id);
        """)
        if c.execute("SELECT COUNT(*) FROM jokes").fetchone()[0] == 0:
            examples = [
              ("Николай", "Я настолько экономный, что когда мне говорят «держи себя в руках», я отвечаю: руки платные?"),
              ("Николай", "У меня отличная память. Просто она работает по подписке, а я забыл оплатить."),
              ("Николай", "Вчера решил заняться спортом. Открыл холодильник и сделал выпад."),
              ("Николай", "Мой будильник такой настойчивый, что я уже считаю его бывшим.")
            ]
            c.executemany("INSERT INTO jokes(author,body,created_at) VALUES(?,?,?)",
                           [(a,b,int(time.time())) for a,b in examples])

def sign(value):
    return hmac.new(SECRET.encode(), value.encode(), hashlib.sha256).hexdigest()

def token_cookie(value, max_age):
    return f"{value}.{sign(value)}"

def verify_cookie(raw):
    if not raw or "." not in raw: return None
    value, sig = raw.rsplit(".", 1)
    return value if hmac.compare_digest(sign(value), sig) else None

def voter_hash(visitor_id):
    return hmac.new((SECRET + ":voter").encode(), visitor_id.encode(), hashlib.sha256).hexdigest()

def joke_dto(c, row, voter=None):
    jid = row["id"]
    stats = c.execute("SELECT COUNT(*) n, AVG(score) avg FROM votes WHERE joke_id=?", (jid,)).fetchone()
    comments = c.execute("SELECT id,body,created_at FROM comments WHERE joke_id=? ORDER BY id DESC LIMIT 20", (jid,)).fetchall()
    voted = False
    if voter:
        voted = c.execute("SELECT 1 FROM votes WHERE joke_id=? AND voter_hash=?", (jid,voter)).fetchone() is not None
    avg = stats["avg"]
    return {"id":jid,"author":row["author"],"text":row["body"],"createdAt":row["created_at"],
            "average":round(avg,2) if avg is not None else None,"votes":stats["n"],"voted":voted,
            "comments":[{"id":x["id"],"text":x["body"],"createdAt":x["created_at"]} for x in comments]}

class App(BaseHTTPRequestHandler):
    server_version = "NikolaiLOL/1.0"
    def log_message(self, fmt, *args):
        print(json.dumps({"event":"http","client":self.client_address[0],"message":fmt%args}), flush=True)

    def send_headers(self, status=200, content_type="application/json; charset=utf-8", extra=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'")
        self.send_header("Cache-Control", "no-store")
        if extra:
            for k,v in extra: self.send_header(k,v)
        self.end_headers()

    def send_json(self, obj, status=200, extra=None):
        raw=json.dumps(obj,ensure_ascii=False,separators=(",",":")).encode()
        self.send_headers(status, extra=extra); self.wfile.write(raw)

    def body_json(self):
        length=int(self.headers_in.get("Content-Length","0"))
        if length < 1 or length > MAX_BODY: raise ValueError("invalid_body_size")
        raw=self.rfile.read(length)
        data=json.loads(raw)
        if not isinstance(data,dict): raise ValueError("invalid_json_object")
        return data

    @property
    def headers_in(self): return self.headers

    def get_cookie(self, name):
        jar=cookies.SimpleCookie()
        try: jar.load(self.headers.get("Cookie",""))
        except cookies.CookieError: return None
        return jar[name].value if name in jar else None

    def visitor(self):
        raw=self.get_cookie("nik_visitor")
        value=verify_cookie(raw)
        if value and re.fullmatch(r"[0-9a-f-]{36}",value): return value, None
        value=str(uuid.uuid4())
        return value, ("Set-Cookie",f"nik_visitor={token_cookie(value,31536000)}; Path=/; Max-Age=31536000; HttpOnly; SameSite=Lax"+("; Secure" if COOKIE_SECURE else ""))

    def user(self):
        value=verify_cookie(self.get_cookie("nik_user"))
        if not value: return None
        try: uid,expiry=value.split(":",1); uid=int(uid); expiry=int(expiry)
        except (ValueError, TypeError): return None
        if expiry <= int(time.time()): return None
        with db() as c:
            row=c.execute("SELECT id,email,username FROM users WHERE id=?",(uid,)).fetchone()
        return dict(row) if row else None

    def user_cookie(self, uid):
        value=f"{uid}:{int(time.time())+30*86400}"
        return ("Set-Cookie",f"nik_user={token_cookie(value,2592000)}; Path=/; Max-Age=2592000; HttpOnly; SameSite=Lax"+("; Secure" if COOKIE_SECURE else ""))

    def admin(self):
        value=verify_cookie(self.get_cookie("nik_admin"))
        if not value: return False
        try: expiry=int(value.split(":",1)[0])
        except ValueError: return False
        return expiry > int(time.time())

    def check_origin(self):
        origin=self.headers.get("Origin")
        if not origin: return
        expected=f"{'https' if COOKIE_SECURE else 'http'}://{self.headers.get('Host','')}"
        if origin.rstrip("/") != expected.rstrip("/"):
            raise PermissionError("origin_not_allowed")

    def do_GET(self):
        path=urlparse(self.path).path
        if path=="/api/health":
            return self.send_json({"ok":True})
        if path=="/api/me":
            user=self.user()
            return self.send_json({"user":user})
        if path.startswith("/api/"):
            user=self.user()
            vid,cookie=self.visitor()
            voter=voter_hash(f"user:{user['id']}") if user else voter_hash(vid)
            with db() as c:
                if path=="/api/jokes":
                    q=parse_qs(urlparse(self.path).query)
                    try: limit=min(max(int(q.get("limit",["30"])[0]),1),50)
                    except ValueError: limit=30
                    cursor=q.get("before",[""])[0]
                    if cursor.isdigit():
                        rows=c.execute("SELECT * FROM jokes WHERE deleted_at IS NULL AND id<? ORDER BY id DESC LIMIT ?",(int(cursor),limit)).fetchall()
                    else:
                        rows=c.execute("SELECT * FROM jokes WHERE deleted_at IS NULL ORDER BY id DESC LIMIT ?",(limit,)).fetchall()
                    items=[joke_dto(c,r,voter) for r in rows]
                    extra=[cookie] if cookie else None
                    return self.send_json({"items":items,"nextBefore":items[-1]["id"] if len(items)==limit else None},extra=extra)
                if path=="/api/stats":
                    total=c.execute("SELECT COUNT(*) FROM jokes WHERE deleted_at IS NULL").fetchone()[0]
                    votes=c.execute("SELECT COUNT(*) FROM votes v JOIN jokes j ON j.id=v.joke_id WHERE j.deleted_at IS NULL").fetchone()[0]
                    avg=c.execute("SELECT AVG(v.score) FROM votes v JOIN jokes j ON j.id=v.joke_id WHERE j.deleted_at IS NULL").fetchone()[0]
                    best=c.execute("SELECT j.*,AVG(v.score) a,COUNT(v.id) n FROM jokes j JOIN votes v ON v.joke_id=j.id WHERE j.deleted_at IS NULL GROUP BY j.id HAVING n>0 ORDER BY a DESC,n DESC,j.id ASC LIMIT 1").fetchone()
                    worst=c.execute("SELECT j.*,AVG(v.score) a,COUNT(v.id) n FROM jokes j JOIN votes v ON v.joke_id=j.id WHERE j.deleted_at IS NULL GROUP BY j.id HAVING n>0 ORDER BY a ASC,n DESC,j.id ASC LIMIT 1").fetchone()
                    def compact(r): return {"id":r["id"],"text":r["body"],"average":round(r["a"],2),"votes":r["n"]} if r else None
                    extra=[cookie] if cookie else None
                    return self.send_json({"jokes":total,"votes":votes,"average":round(avg,2) if avg is not None else None,"best":compact(best),"worst":compact(worst)},extra=extra)
            return self.send_json({"error":"not_found"},404)
        if path=="/" or path=="/index.html":
            return self.serve(ROOT/"static"/"index.html","text/html; charset=utf-8")
        if path=="/app.js": return self.serve(ROOT/"static"/"app.js","text/javascript; charset=utf-8")
        if path=="/style.css": return self.serve(ROOT/"static"/"style.css","text/css; charset=utf-8")
        return self.send_json({"error":"not_found"},404)

    def serve(self,path,ctype):
        try: raw=path.read_bytes()
        except OSError: return self.send_json({"error":"not_found"},404)
        self.send_headers(200,ctype);self.wfile.write(raw)

    def do_POST(self):
        path=urlparse(self.path).path
        try:
            self.check_origin()
            data=self.body_json()
            user=self.user()
            if path=="/api/register":
                email=data.get("email"); username=data.get("username"); password=data.get("password")
                if not all(isinstance(x,str) for x in (email,username,password)):
                    return self.send_json({"error":"invalid_fields"},400)
                email=email.strip().lower(); username=username.strip()
                if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+",email) or len(email)>254:
                    return self.send_json({"error":"invalid_email"},422)
                if not 2<=len(username)<=40 or len(password)<10 or len(password)>256:
                    return self.send_json({"error":"username_2_to_40_password_min_10"},422)
                salt=secrets.token_bytes(16)
                digest=hashlib.pbkdf2_hmac("sha256",password.encode(),salt,310000)
                encoded=salt.hex()+":"+digest.hex()
                try:
                    with db() as c:
                        cur=c.execute("INSERT INTO users(email,username,password_hash,created_at) VALUES(?,?,?,?)",(email,username,encoded,int(time.time())))
                except sqlite3.IntegrityError:
                    return self.send_json({"error":"email_already_registered"},409)
                return self.send_json({"user":{"id":cur.lastrowid,"email":email,"username":username}},201,extra=[self.user_cookie(cur.lastrowid)])
            if path=="/api/login":
                email=data.get("email"); password=data.get("password")
                if not isinstance(email,str) or not isinstance(password,str) or len(password)>256:
                    return self.send_json({"error":"invalid_credentials"},401)
                with db() as c:
                    row=c.execute("SELECT * FROM users WHERE email=? COLLATE NOCASE",(email.strip(),)).fetchone()
                valid=False
                if row:
                    try:
                        salt_hex,digest_hex=row["password_hash"].split(":",1)
                        actual=hashlib.pbkdf2_hmac("sha256",password.encode(),bytes.fromhex(salt_hex),310000).hex()
                        valid=hmac.compare_digest(actual,digest_hex)
                    except (ValueError, TypeError): pass
                if not valid: return self.send_json({"error":"invalid_credentials"},401)
                return self.send_json({"user":{"id":row["id"],"email":row["email"],"username":row["username"]}},extra=[self.user_cookie(row["id"])])
            if path=="/api/logout":
                return self.send_json({"ok":True},extra=[("Set-Cookie","nik_user=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax")])
            if path=="/api/admin/login":
                if not ADMIN_PASSWORD: return self.send_json({"error":"admin_not_configured"},503)
                supplied=data.get("password")
                if not isinstance(supplied,str) or len(supplied)>256 or not hmac.compare_digest(supplied,ADMIN_PASSWORD):
                    return self.send_json({"error":"invalid_credentials"},401)
                value=f"{int(time.time())+8*3600}:{secrets.token_urlsafe(24)}"
                return self.send_json({"ok":True},extra=[("Set-Cookie",f"nik_admin={token_cookie(value,28800)}; Path=/; Max-Age=28800; HttpOnly; SameSite=Strict"+("; Secure" if COOKIE_SECURE else ""))])
            if path=="/api/admin/logout":
                return self.send_json({"ok":True},extra=[("Set-Cookie","nik_admin=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict")])
            if path=="/api/jokes":
                author=data.get("author",user["username"] if user else "Николай"); body=data.get("text")
                if user: author=user["username"]
                if not isinstance(author,str) or not isinstance(body,str): return self.send_json({"error":"invalid_fields"},400)
                author=author.strip();body=body.strip()
                if not 1<=len(author)<=80 or not 5<=len(body)<=1500: return self.send_json({"error":"validation_failed"},422)
                with db() as c:
                    cur=c.execute("INSERT INTO jokes(author,body,created_at) VALUES(?,?,?)",(author,body,int(time.time())))
                    row=c.execute("SELECT * FROM jokes WHERE id=?",(cur.lastrowid,)).fetchone()
                    dto=joke_dto(c,row)
                vid,cookie=self.visitor()
                return self.send_json(dto,201,extra=[cookie] if cookie else None)
            if path.startswith("/api/jokes/") and path.endswith("/vote"):
                parts=path.strip("/").split("/")
                if len(parts)!=4 or not parts[2].isdigit(): return self.send_json({"error":"not_found"},404)
                jid=int(parts[2]);score=data.get("score")
                if type(score) is not int or not 1<=score<=10:return self.send_json({"error":"score_must_be_integer_1_to_10"},422)
                vid,cookie=self.visitor(); vh=voter_hash(f"user:{user['id']}") if user else voter_hash(vid)
                with db() as c:
                    c.execute("BEGIN IMMEDIATE")
                    try:
                        exists=c.execute("SELECT 1 FROM jokes WHERE id=? AND deleted_at IS NULL",(jid,)).fetchone()
                        if not exists:
                            c.rollback();return self.send_json({"error":"joke_not_found"},404)
                        cur=c.execute("INSERT OR IGNORE INTO votes(joke_id,voter_hash,score,created_at) VALUES(?,?,?,?)",(jid,vh,score,int(time.time())))
                        if cur.rowcount==0:
                            c.rollback();return self.send_json({"error":"already_voted"},409)
                        row=c.execute("SELECT * FROM jokes WHERE id=?",(jid,)).fetchone()
                        dto=joke_dto(c,row,vh);c.commit()
                    except Exception:
                        c.rollback();raise
                return self.send_json(dto,201,extra=[cookie] if cookie else None)
            if path.startswith("/api/jokes/") and path.endswith("/comments"):
                parts=path.strip("/").split("/")
                if len(parts)!=4 or not parts[2].isdigit():return self.send_json({"error":"not_found"},404)
                jid=int(parts[2]);body=data.get("text")
                if not isinstance(body,str) or not 1<=len(body.strip())<=300:return self.send_json({"error":"comment_length_1_to_300"},422)
                with db() as c:
                    if not c.execute("SELECT 1 FROM jokes WHERE id=? AND deleted_at IS NULL",(jid,)).fetchone():return self.send_json({"error":"joke_not_found"},404)
                    cur=c.execute("INSERT INTO comments(joke_id,body,created_at) VALUES(?,?,?)",(jid,body.strip(),int(time.time())))
                    comment={"id":cur.lastrowid,"text":body.strip(),"createdAt":int(time.time())}
                return self.send_json(comment,201)
            return self.send_json({"error":"not_found"},404)
        except PermissionError as e: return self.send_json({"error":str(e)},403)
        except (ValueError, json.JSONDecodeError): return self.send_json({"error":"invalid_request"},400)
        except Exception:
            return self.send_json({"error":"internal_error"},500)

    def do_DELETE(self):
        try:
            self.check_origin()
        except PermissionError as e:
            return self.send_json({"error":str(e)},403)
        path=urlparse(self.path).path
        if not self.admin(): return self.send_json({"error":"admin_required"},401)
        parts=path.strip("/").split("/")
        if len(parts)!=3 or parts[:2]!=["api","jokes"] or not parts[2].isdigit():return self.send_json({"error":"not_found"},404)
        with db() as c:
            cur=c.execute("UPDATE jokes SET deleted_at=? WHERE id=? AND deleted_at IS NULL",(int(time.time()),int(parts[2])))
        return self.send_json({"ok":bool(cur.rowcount)})

def main():
    if len(SECRET)<32:
        raise SystemExit("APP_SECRET must contain at least 32 characters")
    init_db()
    try:
        server=ThreadingHTTPServer(("0.0.0.0",PORT),App)
    except OSError as exc:
        if getattr(exc, "errno", None) in (48, 98, 10048):
            raise SystemExit(f"Port {PORT} is already in use. The server may already be running; do not start a second copy.")
        raise
    print(f"Nikolai LOL listening on :{PORT}",flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServer stopped.", flush=True)
    finally:
        server.server_close()

if __name__=="__main__":main()
