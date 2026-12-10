"""Accounts and project ACLs sharing the application's SQLite catalogue."""
import hashlib
import hmac
import json
import secrets
import sqlite3
import time
from contextlib import closing
from uuid import uuid4
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field


def migrate(store):
    with store.db() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='users'").fetchone():
            has_data = db.execute('SELECT EXISTS(SELECT 1 FROM docs) OR EXISTS(SELECT 1 FROM jobs)').fetchone()[0]
            backup_path = store.root / 'before-projects.sqlite3'
            if has_data and not backup_path.exists():
                with closing(sqlite3.connect(backup_path)) as backup:
                    db.backup(backup)
        db.executescript("""
          CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, login TEXT UNIQUE, password TEXT);
          CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY,user_id TEXT,expires REAL,project TEXT);
          CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY,name TEXT,created REAL);
          CREATE TABLE IF NOT EXISTS members(project TEXT,user_id TEXT,role TEXT,PRIMARY KEY(project,user_id));
          CREATE TABLE IF NOT EXISTS project_state(project TEXT PRIMARY KEY,revision INTEGER,state TEXT);
        """)


def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1).hex()
    return salt + ':' + digest


def session(store, token):
    with store.db() as db:
        row = db.execute('SELECT s.*,u.login FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.id=? AND s.expires>?',
                         (token, time.time())).fetchone()
        return dict(row) if row else None


def permission(store, user, project, roles=('owner','editor','reader')):
    with store.db() as db:
        row = db.execute('SELECT role FROM members WHERE project=? AND user_id=?', (project,user)).fetchone()
    if not row or row['role'] not in roles:
        raise HTTPException(403, 'Недостаточно прав в проекте.')
    return row['role']


class Credentials(BaseModel):
    login: str = Field(min_length=3, max_length=80, pattern=r'^[\w.@-]+$')
    password: str = Field(min_length=10, max_length=256)


class Project(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class Member(BaseModel):
    role: str = Field(pattern=r'^(editor|reader)$')


class State(BaseModel):
    revision: int = Field(ge=0)
    state: dict


router = APIRouter()


def account(req):
    value = getattr(req.state, 'account', None)
    if not value:
        raise HTTPException(401, 'Войдите в учётную запись.')
    return value


def begin(req, response, user):
    token = secrets.token_hex(32)
    with req.app.state.store.db() as db:
        db.execute('DELETE FROM sessions WHERE expires<?', (time.time(),))
        db.execute('INSERT INTO sessions VALUES(?,?,?,NULL)', (token,user['id'],time.time()+86400*14))
    response.set_cookie('docflow_auth', token, httponly=True, samesite='strict',
                        secure=req.url.scheme=='https', max_age=86400*14)
    return {'id':user['id'], 'login':user['login']}


@router.post('/api/auth/register')
def register(req: Request, response: Response, data: Credentials):
    user = dict(id=uuid4().hex, login=data.login.casefold())
    with req.app.state.store.db() as db:
        try:
            db.execute('INSERT INTO users VALUES(?,?,?)', (user['id'],user['login'],password_hash(data.password)))
        except sqlite3.IntegrityError:
            raise HTTPException(409, 'Такой пользователь уже существует.') from None
    return begin(req,response,user)


@router.post('/api/auth/login')
def login(req: Request, response: Response, data: Credentials):
    with req.app.state.store.db() as db:
        user = db.execute('SELECT * FROM users WHERE login=?', (data.login.casefold(),)).fetchone()
    stored = user['password'] if user else password_hash('invalid-account')
    candidate = password_hash(data.password, stored.split(':')[0])
    if not user or not hmac.compare_digest(stored,candidate):
        raise HTTPException(401, 'Неверный логин или пароль.')
    return begin(req,response,user)


@router.get('/api/auth/me')
def me(req: Request):
    user = account(req)
    return dict(id=user['user_id'],login=user['login'],project=user['project'])


@router.post('/api/auth/logout')
def logout(req: Request, response: Response):
    with req.app.state.store.db() as db:
        db.execute('DELETE FROM sessions WHERE id=?', (req.cookies.get('docflow_auth',''),))
    response.delete_cookie('docflow_auth')
    return {'ok':True}


@router.get('/api/projects')
def projects(req: Request):
    user = account(req)
    with req.app.state.store.db() as db:
        return [dict(r) for r in db.execute('SELECT p.*,m.role FROM projects p JOIN members m ON m.project=p.id WHERE m.user_id=?',
                                           (user['user_id'],))]


@router.post('/api/projects')
def create(req: Request, data: Project):
    user = account(req)
    ident = uuid4().hex
    with req.app.state.store.db() as db:
        db.execute('INSERT INTO projects VALUES(?,?,?)',(ident,data.name,time.time()))
        db.execute('INSERT INTO members VALUES(?,?,?)',(ident,user['user_id'],'owner'))
        db.execute('UPDATE sessions SET project=? WHERE id=?',(ident,user['id']))
    return dict(id=ident,name=data.name,role='owner')


@router.post('/api/projects/{ident}/select')
def select(req: Request, ident: str):
    user = account(req)
    permission(req.app.state.store,user['user_id'],ident)
    with req.app.state.store.db() as db:
        db.execute('UPDATE sessions SET project=? WHERE id=?',(ident,user['id']))
    return {'ok':True}


@router.get('/api/projects/{ident}/members')
def members(req: Request, ident: str):
    user = account(req)
    permission(req.app.state.store,user['user_id'],ident)
    with req.app.state.store.db() as db:
        return [dict(r) for r in db.execute('SELECT u.login,m.role FROM members m JOIN users u ON u.id=m.user_id WHERE m.project=?',(ident,))]


@router.put('/api/projects/{ident}/members/{login}')
def add_member(req: Request, ident: str, login: str, data: Member):
    store = req.app.state.store
    permission(store,account(req)['user_id'],ident,('owner',))
    with store.db() as db:
        user = db.execute('SELECT id FROM users WHERE login=?',(login.casefold(),)).fetchone()
        if not user:
            raise HTTPException(404,'Пользователь не найден.')
        old = db.execute('SELECT role FROM members WHERE project=? AND user_id=?',(ident,user['id'])).fetchone()
        if old and old['role']=='owner':
            raise HTTPException(409,'Роль владельца изменять нельзя.')
        db.execute('INSERT OR REPLACE INTO members VALUES(?,?,?)',(ident,user['id'],data.role))
    return {'ok':True}


@router.delete('/api/projects/{ident}/members/{login}')
def remove_member(req: Request, ident: str, login: str):
    store = req.app.state.store
    permission(store,account(req)['user_id'],ident,('owner',))
    with store.db() as db:
        db.execute("DELETE FROM members WHERE project=? AND role!='owner' AND user_id IN (SELECT id FROM users WHERE login=?)",
                   (ident,login.casefold()))
    return {'ok':True}


@router.get('/api/projects/{ident}/state')
def get_state(req: Request, ident: str):
    store = req.app.state.store
    permission(store,account(req)['user_id'],ident)
    with store.db() as db:
        row = db.execute('SELECT * FROM project_state WHERE project=?',(ident,)).fetchone()
    return dict(revision=row['revision'],state=json.loads(row['state'])) if row else dict(revision=0,state={})


@router.put('/api/projects/{ident}/state')
def put_state(req: Request, ident: str, data: State):
    store = req.app.state.store
    permission(store,account(req)['user_id'],ident,('owner','editor'))
    # Credentials are private to the submitting browser and must not enter shared state.
    if set(data.state)-{'sources','target','links','pending','collapsed'}:
        raise HTTPException(400,'Недопустимые поля состояния.')
    with store.lock, store.db() as db:
        ids = data.state.get('sources', [])
        if not isinstance(ids, list) or not all(isinstance(i,str) for i in ids):
            raise HTTPException(400,'Недопустимый список документов.')
        if data.state.get('target'):
            ids = [*ids, data.state['target']]
        for doc_id in ids:
            store.doc(db,ident,doc_id)
        row = db.execute('SELECT revision FROM project_state WHERE project=?',(ident,)).fetchone()
        if data.revision != (row['revision'] if row else 0):
            raise HTTPException(409,'Схема изменена другим участником. Обновите проект.')
        db.execute('INSERT OR REPLACE INTO project_state VALUES(?,?,?)',(ident,data.revision+1,json.dumps(data.state,ensure_ascii=False)))
    return {'revision':data.revision+1}


@router.post('/api/projects/{ident}/import-legacy')
def import_legacy(req: Request, ident: str):
    store = req.app.state.store
    permission(store,account(req)['user_id'],ident,('owner',))
    legacy = req.cookies.get('docflow_session','')
    with store.lock, store.db() as db:
        if db.execute('SELECT 1 FROM projects WHERE id=?',(legacy,)).fetchone():
            raise HTTPException(403,'Недопустимый прежний сеанс.')
        db.execute('UPDATE docs SET owner=? WHERE owner=?',(ident,legacy))
        db.execute('UPDATE jobs SET owner=? WHERE owner=?',(ident,legacy))
    return {'ok':True}
