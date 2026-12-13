from __future__ import annotations
import hashlib, hmac, json, os, secrets, sqlite3, time, uuid
from pathlib import Path
from typing import Optional
from fastapi import FastAPI, HTTPException, Depends, Request, Response, UploadFile, File, Form
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

BASE = Path(__file__).resolve().parent
DB_PATH = Path(os.getenv("FIERCY_DB_PATH", BASE / "data" / "fiercy.sqlite3"))
STORAGE = Path(os.getenv("FIERCY_STORAGE_PATH", BASE / "storage"))
DB_PATH.parent.mkdir(parents=True, exist_ok=True)
STORAGE.mkdir(parents=True, exist_ok=True)
SESSION_TTL = 12 * 60 * 60
COOKIE_SECURE = os.getenv("FIERCY_COOKIE_SECURE", "false").lower() == "true"
ALLOWED_ORIGINS = [x.strip() for x in os.getenv("FIERCY_CORS_ORIGINS", "http://localhost:5500,http://127.0.0.1:5500").split(",") if x.strip()]

app = FastAPI(title="Fiercy API", version="1.0.0", description="Catalog, pack manifests and admin API for FiercyLauncher")
app.add_middleware(CORSMiddleware, allow_origins=ALLOWED_ORIGINS, allow_credentials=True, allow_methods=["GET","POST","PATCH","DELETE","OPTIONS"], allow_headers=["Content-Type","X-CSRF-Token"])

def db():
    con=sqlite3.connect(DB_PATH); con.row_factory=sqlite3.Row
    return con

def init_db():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS admins(id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL, created_at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY, admin_id INTEGER NOT NULL, csrf TEXT NOT NULL, expires_at INTEGER NOT NULL, FOREIGN KEY(admin_id) REFERENCES admins(id));
        CREATE TABLE IF NOT EXISTS items(id INTEGER PRIMARY KEY, slug TEXT UNIQUE NOT NULL, type TEXT NOT NULL, title TEXT NOT NULL, description TEXT DEFAULT '', version TEXT DEFAULT '1.0.0', minecraft_version TEXT DEFAULT '', loader TEXT DEFAULT '', icon_url TEXT DEFAULT '', status TEXT DEFAULT 'draft', created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS versions(id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL, version TEXT NOT NULL, changelog TEXT DEFAULT '', status TEXT DEFAULT 'draft', created_at INTEGER NOT NULL, published_at INTEGER, UNIQUE(item_id,version), FOREIGN KEY(item_id) REFERENCES items(id) ON DELETE CASCADE);
        CREATE TABLE IF NOT EXISTS managed_files(id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL, version TEXT NOT NULL, relative_path TEXT NOT NULL, size INTEGER NOT NULL, sha256 TEXT NOT NULL, storage_path TEXT NOT NULL, created_at INTEGER NOT NULL, UNIQUE(item_id,version,relative_path), FOREIGN KEY(item_id) REFERENCES items(id) ON DELETE CASCADE);
        """)
        username=os.getenv("FIERCY_ADMIN_USERNAME","").strip()
        password=os.getenv("FIERCY_ADMIN_PASSWORD","")
        if username and password and not c.execute("SELECT 1 FROM admins LIMIT 1").fetchone():
            c.execute("INSERT INTO admins(username,password_hash,created_at) VALUES(?,?,?)",(username,hash_password(password),int(time.time())))

def hash_password(password:str, salt:Optional[bytes]=None)->str:
    salt=salt or secrets.token_bytes(16)
    digest=hashlib.pbkdf2_hmac("sha256",password.encode(),salt,310000)
    return salt.hex()+":"+digest.hex()

def verify_password(password:str, stored:str)->bool:
    try:
        salt_hex,digest_hex=stored.split(":",1)
        return hmac.compare_digest(hashlib.pbkdf2_hmac("sha256",password.encode(),bytes.fromhex(salt_hex),310000).hex(),digest_hex)
    except Exception: return False

def row_item(r):
    d=dict(r)
    d["latest_version"]=d.get("version")
    return d

def admin_session(request:Request):
    token=request.cookies.get("fiercy_admin")
    if not token: raise HTTPException(401,"Требуется вход администратора")
    with db() as c:
        r=c.execute("SELECT s.*,a.username FROM sessions s JOIN admins a ON a.id=s.admin_id WHERE s.token_hash=? AND s.expires_at>?",(hashlib.sha256(token.encode()).hexdigest(),int(time.time()))).fetchone()
    if not r: raise HTTPException(401,"Сессия истекла")
    return dict(r)

def require_csrf(request:Request, session=Depends(admin_session)):
    supplied=request.headers.get("X-CSRF-Token","")
    if not supplied or not hmac.compare_digest(supplied,session["csrf"]):
        raise HTTPException(403,"CSRF-проверка не пройдена")
    return session

class Login(BaseModel):
    username:str
    password:str
class ItemIn(BaseModel):
    slug:str=Field(pattern=r"^[a-z0-9][a-z0-9-]{1,70}$")
    type:str
    title:str=Field(min_length=1,max_length=120)
    description:str=""
    version:str="1.0.0"
    minecraft_version:str=""
    loader:str=""
    icon_url:str=""
class PublishIn(BaseModel):
    version:str
    changelog:str=""

@app.on_event("startup")
def startup(): init_db()

@app.get("/api/v1/health")
def health(): return {"status":"ok","service":"fiercy-api","time":int(time.time())}

@app.get("/api/v1/catalog")
def catalog(type:Optional[str]=None,q:Optional[str]=None,limit:int=50,offset:int=0):
    limit=max(1,min(limit,100)); offset=max(0,offset)
    sql="SELECT * FROM items WHERE status='published'"; args=[]
    if type: sql+=" AND type=?"; args.append(type)
    if q: sql+=" AND (title LIKE ? OR description LIKE ? OR slug LIKE ?)"; args += [f"%{q}%"]*3
    with db() as c:
        total=c.execute("SELECT COUNT(*) FROM ("+sql+")",args).fetchone()[0]
        rows=c.execute(sql+" ORDER BY updated_at DESC LIMIT ? OFFSET ?",args+[limit,offset]).fetchall()
    return {"items":[row_item(r) for r in rows],"total":total,"limit":limit,"offset":offset}

@app.get("/api/v1/catalog/{slug}")
def catalog_item(slug:str):
    with db() as c:
        r=c.execute("SELECT * FROM items WHERE slug=? AND status='published'",(slug,)).fetchone()
        if not r: raise HTTPException(404,"Материал не найден")
        versions=c.execute("SELECT version,changelog,status,created_at,published_at FROM versions WHERE item_id=? AND status='published' ORDER BY created_at DESC",(r["id"],)).fetchall()
    d=row_item(r); d["versions"]=[dict(v) for v in versions]; return d

@app.get("/api/v1/packs/{slug}/manifest")
def pack_manifest(slug:str,version:Optional[str]=None):
    with db() as c:
        item=c.execute("SELECT * FROM items WHERE slug=? AND type='modpack' AND status='published'",(slug,)).fetchone()
        if not item: raise HTTPException(404,"Сборка не найдена")
        if not version: version=item["version"]
        v=c.execute("SELECT * FROM versions WHERE item_id=? AND version=? AND status='published'",(item["id"],version)).fetchone()
        if not v: raise HTTPException(404,"Опубликованная версия не найдена")
        files=c.execute("SELECT relative_path,size,sha256,storage_path FROM managed_files WHERE item_id=? AND version=? ORDER BY relative_path",(item["id"],version)).fetchall()
    return {"schema":1,"id":slug,"name":item["title"],"version":version,"minecraft_version":item["minecraft_version"],"loader":item["loader"],"changelog":v["changelog"],"files":[{"path":f["relative_path"],"size":f["size"],"sha256":f["sha256"],"url":f"/api/v1/files/{slug}/{version}/{f['relative_path']}"} for f in files]}

@app.get("/api/v1/files/{slug}/{version}/{file_path:path}")
def download_file(slug:str,version:str,file_path:str):
    from fastapi.responses import FileResponse
    with db() as c:
        r=c.execute("SELECT mf.storage_path FROM managed_files mf JOIN items i ON i.id=mf.item_id WHERE i.slug=? AND mf.version=? AND mf.relative_path=? AND i.status='published'",(slug,version,file_path)).fetchone()
    if not r: raise HTTPException(404,"Файл не найден")
    path=Path(r["storage_path"]).resolve()
    if not path.is_relative_to(STORAGE.resolve()) or not path.is_file(): raise HTTPException(404,"Файл отсутствует")
    return FileResponse(path,filename=Path(file_path).name)

@app.post("/api/v1/admin/login")
def login(data:Login,response:Response):
    with db() as c: admin=c.execute("SELECT * FROM admins WHERE username=?",(data.username,)).fetchone()
    if not admin or not verify_password(data.password,admin["password_hash"]): raise HTTPException(401,"Неверный логин или пароль")
    token=secrets.token_urlsafe(48); csrf=secrets.token_urlsafe(32); expiry=int(time.time())+SESSION_TTL
    with db() as c: c.execute("INSERT INTO sessions(token_hash,admin_id,csrf,expires_at) VALUES(?,?,?,?)",(hashlib.sha256(token.encode()).hexdigest(),admin["id"],csrf,expiry))
    response.set_cookie("fiercy_admin",token,httponly=True,secure=COOKIE_SECURE,samesite="strict",max_age=SESSION_TTL,path="/")
    return {"username":admin["username"],"csrf_token":csrf,"expires_at":expiry}

@app.get("/api/v1/admin/session")
def session_info(session=Depends(admin_session)): return {"username":session["username"],"csrf_token":session["csrf"],"expires_at":session["expires_at"]}

@app.post("/api/v1/admin/logout")
def logout(response:Response,session=Depends(require_csrf),request:Request=None):
    token=request.cookies.get("fiercy_admin") if request else None
    if token:
        with db() as c: c.execute("DELETE FROM sessions WHERE token_hash=?",(hashlib.sha256(token.encode()).hexdigest(),))
    response.delete_cookie("fiercy_admin",path="/")
    return {"ok":True}

@app.get("/api/v1/admin/items")
def admin_items(session=Depends(admin_session)):
    with db() as c: rows=c.execute("SELECT * FROM items ORDER BY updated_at DESC").fetchall()
    return {"items":[row_item(r) for r in rows]}

@app.post("/api/v1/admin/items")
def create_item(data:ItemIn,session=Depends(require_csrf)):
    if data.type not in {"modpack","mod","resourcepack","shader","map","config"}: raise HTTPException(400,"Неизвестный тип материала")
    now=int(time.time())
    with db() as c:
        try:
            cur=c.execute("INSERT INTO items(slug,type,title,description,version,minecraft_version,loader,icon_url,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",(data.slug,data.type,data.title,data.description,data.version,data.minecraft_version,data.loader,data.icon_url,"draft",now,now))
            item_id=cur.lastrowid
            c.execute("INSERT INTO versions(item_id,version,changelog,status,created_at) VALUES(?,?,?,?,?)",(item_id,data.version,"","draft",now))
        except sqlite3.IntegrityError: raise HTTPException(409,"Такой slug уже существует")
    return {"id":item_id,"slug":data.slug,"status":"draft"}

@app.delete("/api/v1/admin/items/{item_id}")
def delete_item(item_id:int,session=Depends(require_csrf)):
    with db() as c:
        if not c.execute("SELECT 1 FROM items WHERE id=?",(item_id,)).fetchone(): raise HTTPException(404,"Материал не найден")
        c.execute("DELETE FROM items WHERE id=?",(item_id,))
    return {"ok":True}

@app.post("/api/v1/admin/items/{item_id}/files")
async def upload_file(item_id:int,version:str=Form(...),relative_path:str=Form(...),upload:UploadFile=File(...),session=Depends(require_csrf)):
    rel=Path(relative_path)
    if rel.is_absolute() or ".." in rel.parts or not relative_path.strip() or "\\" in relative_path: raise HTTPException(400,"Недопустимый путь файла")
    with db() as c:
        item=c.execute("SELECT slug FROM items WHERE id=?",(item_id,)).fetchone()
        v=c.execute("SELECT 1 FROM versions WHERE item_id=? AND version=?",(item_id,version)).fetchone()
    if not item or not v: raise HTTPException(404,"Материал или версия не найдены")
    target=(STORAGE/item["slug"]/version/rel).resolve()
    if not target.is_relative_to(STORAGE.resolve()): raise HTTPException(400,"Недопустимый путь")
    target.parent.mkdir(parents=True,exist_ok=True)
    digest=hashlib.sha256(); size=0
    with target.open("wb") as out:
        while chunk:=await upload.read(1024*1024):
            size+=len(chunk)
            if size>2*1024*1024*1024: target.unlink(missing_ok=True); raise HTTPException(413,"Файл превышает лимит 2 ГБ")
            digest.update(chunk); out.write(chunk)
    sha=digest.hexdigest()
    with db() as c:
        c.execute("INSERT INTO managed_files(item_id,version,relative_path,size,sha256,storage_path,created_at) VALUES(?,?,?,?,?,?,?) ON CONFLICT(item_id,version,relative_path) DO UPDATE SET size=excluded.size,sha256=excluded.sha256,storage_path=excluded.storage_path,created_at=excluded.created_at",(item_id,version,relative_path,size,sha,str(target),int(time.time())))
    return {"path":relative_path,"size":size,"sha256":sha}

@app.post("/api/v1/admin/items/{item_id}/publish")
def publish(item_id:int,data:PublishIn,session=Depends(require_csrf)):
    now=int(time.time())
    with db() as c:
        item=c.execute("SELECT * FROM items WHERE id=?",(item_id,)).fetchone()
        if not item: raise HTTPException(404,"Материал не найден")
        c.execute("INSERT INTO versions(item_id,version,changelog,status,created_at,published_at) VALUES(?,?,?,?,?,?) ON CONFLICT(item_id,version) DO UPDATE SET changelog=excluded.changelog,status='published',published_at=excluded.published_at",(item_id,data.version,data.changelog,"published",now,now))
        c.execute("UPDATE items SET version=?,status='published',updated_at=? WHERE id=?",(data.version,now,item_id))
    return {"ok":True,"version":data.version,"status":"published"}

@app.get("/api/v1/admin/items/{item_id}/files")
def admin_files(item_id:int,version:Optional[str]=None,session=Depends(admin_session)):
    with db() as c:
        q="SELECT version,relative_path,size,sha256 FROM managed_files WHERE item_id=?"; args=[item_id]
        if version: q+=" AND version=?"; args.append(version)
        rows=c.execute(q+" ORDER BY version,relative_path",args).fetchall()
    return {"files":[dict(x) for x in rows]}

@app.get("/")
def root(): return {"service":"Fiercy API","docs":"/docs","health":"/api/v1/health"}
