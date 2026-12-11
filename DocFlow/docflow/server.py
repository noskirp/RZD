import json
import os
import re
import sqlite3
import threading
import time
from contextlib import asynccontextmanager, contextmanager
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4
from urllib.parse import urlsplit
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, SecretStr
from .ai import Service, RequestLimiter
from . import embeddings
from .pipeline import RULES, build
from .word import Word, text as word_text
from . import workspace
from . import editor
from . import retrieval
from . import orchestrator
from . import orchestration_runs

ROOT = Path(__file__).resolve().parent
DEMO = ROOT.parent / 'examples'
SCHEMA_VERSION = 4

class Settings(BaseModel):
    base: str = ''
    model: str = ''
    token: SecretStr = SecretStr('')
    no_think: bool = False
class Link(BaseModel):
    source: str
    head: int = Field(ge=0)
    target: int = Field(ge=0)
    rule: str = 'direct'
    instruction: str = ''
    tables: bool = True
    figures: bool = True
class Job(BaseModel):
    sources: list[str]
    template: str
    links: list[Link]
    service: Settings = Field(default_factory=Settings)

class MatchRequest(BaseModel):
    sources: list[str]
    template: str
    pairs: list[tuple[str, int, int]] = Field(default_factory=list)
    retry: bool = False

class SearchRequest(BaseModel):
    sources: list[str]
    query: str = Field(min_length=1,max_length=5000)
    subject: str = ''
    limit: int = Field(default=8,ge=1,le=30)

class Storage:
    def __init__(self,folder,workers,days):
        self.root = Path(folder)
        self.root.mkdir(parents=True, exist_ok=True)
        self.dbpath = self.root / 'catalog.sqlite3'
        with self.db() as db:
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if version > SCHEMA_VERSION:
                raise ValueError(f'Версия базы {version} новее поддерживаемой {SCHEMA_VERSION}.')
        self.days = days
        self.pool = ThreadPoolExecutor(max_workers=workers)
        self.index_pool = ThreadPoolExecutor(max_workers=1)
        self.lock = threading.RLock()
        self.index_progress = {}
        self.stop = threading.Event()
        with self.db() as db:
            db.executescript("""
              PRAGMA journal_mode=WAL;
              CREATE TABLE IF NOT EXISTS docs(id TEXT PRIMARY KEY,owner TEXT,name TEXT,created REAL,heads TEXT);
              CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,owner TEXT,created REAL,started REAL,finished REAL,
                  status TEXT, step TEXT,done INTEGER,total INTEGER,links INTEGER,name TEXT,inputs TEXT,warnings TEXT,audit TEXT,error TEXT);
              CREATE TABLE IF NOT EXISTS document_index(doc_id TEXT PRIMARY KEY,model TEXT,status TEXT,error TEXT);
              CREATE TABLE IF NOT EXISTS vectors(doc_id TEXT,section INTEGER,vector TEXT);
              CREATE INDEX IF NOT EXISTS vectors_document ON vectors(doc_id);
              UPDATE document_index SET status='error',error='Индексация прервана перезапуском сервера.' WHERE status IN ('queued','running');
              UPDATE jobs SET status='error',finished=strftime('%s','now'),error='Работа прервана перезапуском сервера.'
                  WHERE status IN ('queued','running');
            """)
        try:
            workspace.migrate(self)
            editor.migrate(self)
            retrieval.migrate(self)
            orchestrator.migrate(self)
            orchestration_runs.migrate(self)
            with self.db() as db:
                db.execute('CREATE TABLE IF NOT EXISTS app_meta(key TEXT PRIMARY KEY,value TEXT)')
                db.execute("INSERT OR IGNORE INTO app_meta VALUES('storage_id',?)",(uuid4().hex,))
                db.execute(f'PRAGMA user_version={SCHEMA_VERSION}')
        except Exception:
            self.pool.shutdown(wait=True)
            self.index_pool.shutdown(wait=True)
            raise
        self.clean()
        self.cleaner = threading.Thread(target=self.housekeeping, daemon=True)
        self.cleaner.start()
    @contextmanager
    def db(self):
        con = sqlite3.connect(self.dbpath, timeout=20)
        con.row_factory = sqlite3.Row
        try:
            with con:
                yield con
        finally: con.close()
    def clean(self):
        cutoff = time.time() - self.days * 86400
        with self.lock,self.db() as db:
            active = set()
            for row in db.execute("SELECT data FROM orchestrations WHERE created>=? OR status IN ('planning','running')", (cutoff,)):
                plan = json.loads(row['data'])
                active.update(ref['id'] for ref in plan['snapshots'])
                if plan.get('template'):
                    active.add(plan['template']['id'])
            for r in db.execute("SELECT inputs FROM jobs WHERE status IN ('queued','running')"):
                active.update(json.loads(r['inputs']))
            active.update(r['doc_id'] for r in db.execute("SELECT doc_id FROM document_index WHERE status IN ('queued','running')"))
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='editor_origins'").fetchone():
                for row in db.execute('SELECT j.inputs FROM jobs j JOIN editor_origins o ON o.job_id=j.id JOIN docs d ON d.id=o.doc_id WHERE d.created>=?',(cutoff,)):
                    active.update(json.loads(row['inputs']))
            for r in db.execute("SELECT id FROM jobs WHERE finished IS NOT NULL AND finished<?",(cutoff,)).fetchall():
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='editor_origins'").fetchone():
                    if db.execute('SELECT 1 FROM editor_origins WHERE job_id=?',(r['id'],)).fetchone():
                        continue
                (self.root / (r['id'] + '.out')).unlink(missing_ok=True)
                db.execute('DELETE FROM jobs WHERE id=?', (r['id'],))
            for r in db.execute('SELECT id FROM docs WHERE created<?',(cutoff,)).fetchall():
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='projects'").fetchone():
                    if db.execute('SELECT 1 FROM docs d JOIN projects p ON d.owner=p.id WHERE d.id=?',(r['id'],)).fetchone():
                        continue
                if r['id'] not in active:
                    (self.root / (r['id'] + '.docx')).unlink(missing_ok=True)
                    db.execute('DELETE FROM vectors WHERE doc_id=?', (r['id'],))
                    db.execute('DELETE FROM document_index WHERE doc_id=?', (r['id'],))
                    for table in ('drafts','editor_origins','editor_maps','evidence','evidence_fts','evidence_current','evidence_versions','evidence_spans','evidence_members'):
                        if db.execute('SELECT 1 FROM sqlite_master WHERE name=?',(table,)).fetchone():
                            db.execute('DELETE FROM '+table+' WHERE doc_id=?',(r['id'],))
                    self.index_progress.pop(r['id'], None)
                    db.execute('DELETE FROM docs WHERE id=?', (r['id'],))
    def housekeeping(self):
        while not self.stop.wait(300):
            self.clean()
    def close(self):
        self.stop.set()
        self.cleaner.join(2)
        self.pool.shutdown(wait=True)
        self.index_pool.shutdown(wait=True)
    def add(self,user,name,data):
        name = name.replace('\\', '/').rsplit('/', 1)[-1]
        if not name.lower().endswith('.docx'):
            raise ValueError('Допускаются только файлы DOCX.')
        if len(data) > 50 * 1024 ** 2:
            raise ValueError('Размер DOCX превышает 50 МБ.')
        doc = Word(data)
        ident = uuid4().hex
        dest = self.root / (ident + '.docx')
        with self.lock,self.db() as db:
            dest.write_bytes(data)
            try: db.execute('INSERT INTO docs VALUES(?,?,?,?,?)',(ident,user,name,time.time(),json.dumps(doc.headers,ensure_ascii=False)))
            except Exception: dest.unlink(missing_ok=True); raise
        self.queue_index(user, ident)
        return dict(id=ident, name=name, headers=doc.headers)
    def queue_index(self, user, ident, retry=False):
        with self.lock, self.db() as db:
            self.doc(db, user, ident)
            state = db.execute('SELECT * FROM document_index WHERE doc_id=?', (ident,)).fetchone()
            if state and (state['status'] in ('queued', 'running') or (state['model'] == embeddings.MODEL_VERSION and (state['status'] == 'done' or not retry))):
                return
            db.execute('DELETE FROM vectors WHERE doc_id=?', (ident,))
            db.execute("INSERT OR REPLACE INTO document_index VALUES(?,?,'queued','')", (ident, embeddings.MODEL_VERSION))
            self.index_progress[ident] = dict(phase='queued', done=0, total=0, eta_seconds=None)
        self.index_pool.submit(self.index_document, ident)
    def index_document(self, ident):
        def progress(value):
            with self.lock:
                self.index_progress[ident] = value
        try:
            with self.db() as db:
                db.execute("UPDATE document_index SET status='running' WHERE doc_id=?", (ident,))
            vectors = embeddings.embed_document(Word((self.root / (ident + '.docx')).read_bytes()), progress=progress)
            progress(dict(phase='saving', done=len(vectors), total=len(vectors), eta_seconds=None))
            with self.lock, self.db() as db:
                db.executemany('INSERT INTO vectors VALUES(?,?,?)', [(ident, section, json.dumps(vector)) for section, vector in vectors])
                db.execute("UPDATE document_index SET status='done',error='' WHERE doc_id=?", (ident,))
        except Exception as exc:
            with self.db() as db:
                message = str(exc) if isinstance(exc, (RuntimeError, ValueError)) else 'Не удалось создать эмбеддинги документа.'
                db.execute("UPDATE document_index SET status='error',error=? WHERE doc_id=?", (message, ident))
    def matches(self, user, request):
        ids = list(dict.fromkeys([*request.sources, request.template]))
        if not request.sources:
            raise ValueError('Добавьте исходные документы и шаблон.')
        for ident in ids:
            self.queue_index(user, ident, request.retry)
        with self.db() as db:
            states = {ident: dict(db.execute('SELECT status,error FROM document_index WHERE doc_id=?', (ident,)).fetchone()) for ident in ids}
            with self.lock:
                for ident, state in states.items():
                    state.update(self.index_progress.get(ident, {}))
                    if state['status'] == 'done':
                        state.update(phase='done', eta_seconds=0)
                    elif state['status'] == 'error':
                        state.update(phase='error', eta_seconds=None)
            if any(s['status'] != 'done' for s in states.values()):
                return dict(statuses=states, suggestions=[], source_suggestions=[], scores=[])
            vectors = {ident: [(r['section'], json.loads(r['vector'])) for r in db.execute('SELECT section,vector FROM vectors WHERE doc_id=?', (ident,))] for ident in ids}
        source_vectors = {ident: [(section, vector) for section, vector in vectors[ident] if section >= 0] for ident in request.sources}
        target_vectors = [(-section - 1, vector) for section, vector in vectors[request.template] if section < 0]
        documents = {ident: Word((self.root / (ident + '.docx')).read_bytes()) for ident in ids}
        lexical = embeddings.lexical_scores({ident: documents[ident] for ident in request.sources}, documents[request.template])
        scores = embeddings.combined_scores(source_vectors, target_vectors, lexical)
        return dict(
            statuses=states,
            suggestions=embeddings.rank(source_vectors, target_vectors, scores=scores),
            source_suggestions=embeddings.rank_sources(source_vectors, target_vectors, scores=scores),
            scores=embeddings.scores_for(source_vectors, target_vectors, request.pairs, scores=scores),
        )
    def doc(self,db,user,ident):
        row = db.execute('SELECT * FROM docs WHERE owner=? AND id=?', (user, ident)).fetchone()
        if not row:
            raise HTTPException(404, 'Документ отсутствует или срок хранения истёк.')
        return row
    def job(self,db,user,ident):
        row = db.execute('SELECT * FROM jobs WHERE owner=? AND id=?', (user, ident)).fetchone()
        if not row:
            raise HTTPException(404, 'Задание не найдено.')
        return row
    def update(self,ident,**fields):
        with self.db() as db:
            db.execute('UPDATE jobs SET ' + ','.join((k + '=?' for k in fields)) + ' WHERE id=?', (*fields.values(), ident))
    def submit(self,user,data,service):
        ids = data.sources
        if not ids or not data.links or len(set(ids)) != len(ids):
            raise ValueError('Загрузите документы и создайте связи.')
        with self.lock,self.db() as db:
            docs = {i: json.loads(self.doc(db, user, i)['heads']) for i in ids}
            target = self.doc(db, user, data.template)
            heads = json.loads(target['heads'])
            seen = set()
            links = [l.model_dump() for l in data.links]
            for l in links:
                k = (l['source'], l['head'], l['target'])
                if k in seen:
                    raise ValueError('Одна и та же связь задана дважды.')
                seen.add(k)
                if k[0] not in docs or k[1] >= len(docs[k[0]]) or k[2] >= len(heads):
                    raise ValueError('Связь указывает на отсутствующий раздел.')
                if l['rule'] not in RULES:
                    raise ValueError('Неизвестное правило.')
                if l['rule'] == 'custom' and (not l['instruction'].strip()):
                    raise ValueError('Для преобразования требуется текст правила.')
                if l['rule']!='direct':
                    service.url('chat/completions')
                    if not service.model.strip():
                        raise ValueError('Укажите модель в настройках ИИ-сервиса.')
            ident = uuid4().hex
            name = target['name'][:-5] + '_итог.docx'
            db.execute("INSERT INTO jobs VALUES(?,?,?,NULL,NULL,'queued','В очереди',0,0,?,?,?,'[]','[]','')",
                       (ident,user,time.time(),len(links),name,json.dumps([*ids,data.template])))
        self.pool.submit(self.work, ident, ids, data.template, links, service)
        return ident
    def work(self,ident,ids,template,links,service):
        tmp = self.root / (ident + '.tmp')
        dest = self.root / (ident + '.out')
        try:
            self.update(ident, status='running', started=time.time(), step='Чтение документов')
            def read(i):
                with self.db() as db:
                    if db.execute("SELECT 1 FROM sqlite_master WHERE name='drafts'").fetchone():
                        draft = db.execute('SELECT data FROM drafts WHERE doc_id=? ORDER BY revision DESC LIMIT 1',(i,)).fetchone()
                        if draft:
                            return Word(draft['data'])
                return Word((self.root / (i + '.docx')).read_bytes())
            def progress(done, total, step):
                self.update(ident, done=done, total=total, step=step)
            source_documents = {i: read(i) for i in ids}
            if any(link['rule']!='direct' for link in links):
                with self.db() as db:
                    owner = db.execute('SELECT owner FROM jobs WHERE id=?',(ident,)).fetchone()['owner']
                for source_id, document in source_documents.items():
                    retrieval.index(self,source_id,document)
                def context(source,instruction):
                    if service.authorize:
                        service.authorize()
                    result = retrieval.search(self,owner,ids,(instruction+' '+source)[:5000],limit=4,
                                              revisions={i:retrieval.document_revision(d) for i,d in source_documents.items()})
                    return [dict(evidence_id=r['id'],source_id=r['doc_id'],revision=r['revision'],
                                 head=r['head'],item=r['item'],quote=r['quote'],context=r['context']) for r in result['results']]
                service.context_provider = context
            result, warnings, audit = build(source_documents, read(template), links, service, progress)
            with self.db() as db:
                names = {i:db.execute('SELECT name FROM docs WHERE id=?',(i,)).fetchone()['name'] for i in ids}
            for record in audit:
                for evidence in record.get('evidence',[]):
                    source_id=evidence['source_id']
                    evidence['name']=names[source_id]
                    evidence['source_revision']=retrieval.document_revision(source_documents[source_id])
            if service.authorize:
                service.authorize()
            tmp.write_bytes(result)
            os.replace(tmp, dest)
            self.update(ident, status='done', step='Готово', finished=time.time(), warnings=json.dumps(warnings, ensure_ascii=False), audit=json.dumps(audit, ensure_ascii=False))
        except Exception as exc:
            msg = str(exc) if isinstance(exc, ValueError) else 'Не удалось обработать структуру DOCX или ответ сервиса.'
            self.update(ident, status='error', finished=time.time(), error=msg, step='Сборка остановлена')
        finally: tmp.unlink(missing_ok=True)

def app_factory(folder,workers=2,days=30,base='',model='',allowed=(),llm_concurrency=4):
    request_limiter = RequestLimiter(llm_concurrency)
    @asynccontextmanager
    async def life(app):
        app.state.store = Storage(folder, workers, days)
        try: yield
        finally: app.state.store.close()
    app = FastAPI(title='Документарий', docs_url=None, redoc_url=None, openapi_url=None, lifespan=life)
    def identity(req):
        return req.state.owner
    @app.middleware('http')
    async def browser_session(req,call):
        origin = req.headers.get('origin')
        if req.method not in ('GET','HEAD') and origin and urlsplit(origin).netloc!=req.headers.get('host'):
            return JSONResponse({'detail': 'Запрос с другого сайта отклонён.'}, status_code=403)
        sid = req.cookies.get('docflow_session', '')
        fresh = not re.fullmatch('[0-9a-f]{32}', sid)
        req.state.owner = uuid4().hex if fresh else sid
        req.state.account = workspace.session(app.state.store, req.cookies.get('docflow_auth',''))
        path = req.url.path
        if path.startswith('/api/') and path!='/api/config' and not path.startswith(('/api/auth/', '/api/projects')):
            user = req.state.account
            if not user:
                with app.state.store.db() as db:
                    if db.execute('SELECT 1 FROM projects WHERE id=?',(req.state.owner,)).fetchone():
                        return JSONResponse({'detail':'Для доступа к проекту требуется вход.'},status_code=401)
            if req.cookies.get('docflow_auth') and not user:
                response = JSONResponse({'detail':'Сеанс завершён. Войдите снова.'},status_code=401)
                response.delete_cookie('docflow_auth')
                return response
            if user:
                if not user['project']:
                    return JSONResponse({'detail':'Выберите проект.'},status_code=403)
                try:
                    workspace.permission(app.state.store,user['user_id'],user['project'],
                                         ('owner','editor','reader') if req.method=='GET' or path in ('/api/matches','/api/search') else ('owner','editor'))
                except HTTPException as exc:
                    return JSONResponse({'detail':exc.detail},status_code=exc.status_code)
                req.state.owner = user['project']
        response = await call(req)
        if req.cookies.get('docflow_auth') and not req.state.account:
            response.delete_cookie('docflow_auth')
        if fresh:
            response.set_cookie('docflow_session', req.state.owner, httponly=True, samesite='strict', secure=req.url.scheme == 'https', max_age=86400 * max(30, days))
        response.headers['X-Content-Type-Options'] = 'nosniff'
        if req.url.path.startswith('/api/'):
            response.headers['Cache-Control'] = 'no-store'
        return response
    @app.exception_handler(ValueError)
    async def invalid(req, exc):
        return JSONResponse({'detail': str(exc)}, status_code=400)
    def service(cfg):
        return Service(cfg.base.strip(), cfg.model.strip(), cfg.token.get_secret_value(), cfg.no_think, allowed, request_limiter)
    app.state.make_service = service
    @app.get('/api/config')
    def config():
        with app.state.store.db() as db:
            storage_id=db.execute("SELECT value FROM app_meta WHERE key='storage_id'").fetchone()['value']
            empty=bool(db.execute('SELECT NOT EXISTS(SELECT 1 FROM docs) AND NOT EXISTS(SELECT 1 FROM users)').fetchone()[0])
        return dict(base=base, model=model, retention=days,storage_id=storage_id,empty=empty,schema_version=SCHEMA_VERSION)
    @app.post('/api/docs')
    def upload(req:Request,file:UploadFile=File(...)):
        return app.state.store.add(identity(req), file.filename or '', file.file.read(50 * 1024 ** 2 + 1))
    @app.get('/api/docs/{ident}')
    def doc(req:Request,ident:str):
        st = app.state.store
        with st.db() as db:
            d = st.doc(db, identity(req), ident)
            return dict(id=d['id'], name=d['name'], headers=json.loads(d['heads']))
    @app.get('/api/docs/{ident}/sections/{section}')
    def section_preview(req: Request, ident: str, section: int):
        st = app.state.store
        with st.db() as db:
            st.doc(db, identity(req), ident)
        doc = Word((st.root / (ident + '.docx')).read_bytes())
        if section < 0 or section >= len(doc.groups):
            raise HTTPException(404, 'Раздел не найден.')
        content = '\n\n'.join(item.value if item.kind == 'text' else ' '.join(word_text(node) for node in item.value) for item in doc.groups[section])
        return dict(heading=doc.headers[section]['text'], text=content[:2500], truncated=len(content) > 2500)
    @app.post('/api/demo')
    def demo(req:Request):
        st = app.state.store
        user = identity(req)
        def add(file):
            return st.add(user, file, (DEMO / file).read_bytes())
        return {'sources':[add('Регламент.docx'),add('Параметры.docx')],'target':add('Руководство.docx'),'scheme':json.loads((DEMO/'схема_Руководство.json').read_text(encoding='utf-8'))}
    @app.post('/api/matches')
    def matches(req: Request, data: MatchRequest):
        return app.state.store.matches(identity(req), data)
    @app.post('/api/search')
    def search(req: Request, data: SearchRequest):
        store = app.state.store
        if not data.sources or len(data.sources)>100:
            raise ValueError('Выберите от 1 до 100 документов.')
        with store.db() as db:
            for ident in data.sources:
                store.doc(db,identity(req),ident)
        for ident in data.sources:
            if not retrieval.ready(store,ident):
                with store.db() as db:
                    draft = db.execute('SELECT data FROM drafts WHERE doc_id=? ORDER BY revision DESC LIMIT 1',(ident,)).fetchone()
                retrieval.index(store,ident,Word(draft['data'] if draft else (store.root/(ident+'.docx')).read_bytes()))
        return retrieval.search(store,identity(req),data.sources,data.query,data.limit,data.subject)
    @app.post('/api/models')
    def models(cfg: Settings):
        return {'models': service(cfg).models()}
    @app.post('/api/check')
    def check(cfg: Settings):
        return {'message': service(cfg).chat('Ответь одним словом: Готов.', 'Проверка подключения.')[:450]}
    @app.post('/api/jobs',status_code=202)
    def submit(req:Request,data:Job):
        svc = service(data.service)
        if req.state.account:
            actor, project = req.state.account['user_id'], identity(req)
            svc.authorize = lambda: workspace.permission(app.state.store,actor,project,('owner','editor'))
        return {'id': app.state.store.submit(identity(req), data, svc)}
    @app.get('/api/jobs')
    def jobs(req:Request):
        st = app.state.store
        with st.db() as db:
            rows=db.execute('SELECT id,created,started,finished,status,step,done,total,links,name,warnings,error,audit FROM jobs WHERE owner=? ORDER BY created DESC',(identity(req),)).fetchall()
            result = []
            for row in rows:
                j = dict(row)
                j['warnings'] = json.loads(j['warnings'])
                # Rejected rewrites keep the source text: the job is done, but not as requested.
                j['rejected'] = sum(1 for record in json.loads(j.pop('audit') or '[]') if record.get('status') == 'rejected')
                j['queue'] = db.execute("SELECT COUNT(*) FROM jobs WHERE status='queued' AND created<=?", (j['created'],)).fetchone()[0] if j['status'] == 'queued' else 0
                result.append(j)
            return result
    @app.get('/api/jobs/{ident}/file')
    def download(req:Request,ident:str):
        st = app.state.store
        with st.db() as db:
            j = st.job(db, identity(req), ident)
        if j['status'] != 'done':
            raise HTTPException(409, 'Результат ещё не готов.')
        return FileResponse(st.root / (ident + '.out'), filename=j['name'], media_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document')
    @app.get('/api/jobs/{ident}/audit')
    def audit(req:Request,ident:str):
        st = app.state.store
        with st.db() as db:
            j = st.job(db, identity(req), ident)
        return JSONResponse({'job':ident,'status':j['status'],'fragments':json.loads(j['audit']),'warnings':json.loads(j['warnings']),'error':j['error']},headers={'Content-Disposition':'attachment; filename="audit.json"'})
    @app.delete('/api/jobs/{ident}')
    def remove(req:Request,ident:str):
        st = app.state.store
        with st.lock,st.db() as db:
            j = st.job(db, identity(req), ident)
            if db.execute('SELECT 1 FROM editor_origins WHERE job_id=?',(ident,)).fetchone():
                raise HTTPException(409,'Задание связано с документом редактора и хранит его источники.')
            if j['status'] in ('running', 'queued'):
                raise HTTPException(409, 'Дождитесь завершения задания.')
            db.execute('DELETE FROM jobs WHERE id=?', (ident,))
            (st.root / (ident + '.out')).unlink(missing_ok=True)
        return {'ok': True}
    app.include_router(workspace.router)
    app.include_router(editor.router)
    app.include_router(orchestrator.router)
    app.include_router(orchestration_runs.router)
    app.mount('/', StaticFiles(directory=ROOT / 'static', html=True), name='interface')
    return app
