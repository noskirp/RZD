"""Versioned paragraph editing that preserves untouched OOXML package parts."""
import json
import time
from lxml import etree as E
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from .word import Word, w, text, drawing, paragraph, dump
from . import retrieval

router = APIRouter()


def migrate(store):
    with store.db() as db:
        db.executescript("""
          CREATE TABLE IF NOT EXISTS drafts(doc_id TEXT,revision INTEGER,data BLOB,author TEXT,created REAL,
              PRIMARY KEY(doc_id,revision));
          CREATE TABLE IF NOT EXISTS editor_origins(doc_id TEXT PRIMARY KEY,job_id TEXT);
        """)


def resolve(req, ident):
    store = req.app.state.store
    with store.db() as db:
        store.doc(db, req.state.owner, ident)
        row = db.execute('SELECT * FROM drafts WHERE doc_id=? ORDER BY revision DESC LIMIT 1',(ident,)).fetchone()
        if not row:
            data = (store.root / (ident+'.docx')).read_bytes()
            db.execute('INSERT OR IGNORE INTO drafts VALUES(?,0,?,?,?)',
                       (ident,data,req.state.owner,time.time()))
            row = db.execute('SELECT * FROM drafts WHERE doc_id=? ORDER BY revision DESC LIMIT 1',(ident,)).fetchone()
    return store, row


def blocks(doc):
    heads = {h['pos']:h for h in doc.headers}
    out = []
    for i, node in enumerate(doc.body):
        if node.tag == w('sectPr'):
            continue
        editable = node.tag == w('p') and not drawing(node) and all(c.tag in (w('pPr'),w('r')) for c in node)
        # Fields, tracked changes, links and drawings are kept as protected OOXML.
        if any(n.tag not in (w('p'),w('pPr'),w('r'),w('rPr'),w('t'),w('br'),w('tab'))
               and n.tag.split('}')[-1] in ('fldChar','instrText','drawing','object','del','ins') for n in node.iter()):
            editable = False
        out.append(dict(id=str(i),text=text(node),editable=editable,
                        heading=heads.get(i),kind='table' if node.tag==w('tbl') else 'paragraph'))
    return out


class Edit(BaseModel):
    revision: int = Field(ge=0)
    block: str
    text: str = Field(max_length=100000)


class Restore(BaseModel):
    revision: int = Field(ge=0)


@router.get('/api/docs/{ident}/evidence')
def evidence(req: Request,ident: str,revision: str,head: int,item: int,start: int=0,end: int=100000):
    store=req.app.state.store
    with store.db() as db:
        info=store.doc(db,req.state.owner,ident)
        history=[r['data'] for r in db.execute('SELECT data FROM drafts WHERE doc_id=? ORDER BY revision DESC',(ident,))]
    history.append((store.root/(ident+'.docx')).read_bytes())
    for data in history:
        doc=Word(data)
        if retrieval.document_revision(doc)!=revision:
            continue
        if not (0<=head<len(doc.groups) and 0<=item<len(doc.groups[head])):
            raise HTTPException(404,'Фрагмент не найден.')
        block=doc.groups[head][item]
        value=block.value if block.kind=='text' else ' '.join(text(n) for n in block.value)
        if not (0<=start<=end<=len(value)):
            raise HTTPException(400,'Недопустимый диапазон.')
        return dict(name=info['name'],heading=doc.headers[head]['text'],text=value,quote=value[start:end],
                    start=start,end=end,revision=revision)
    raise HTTPException(404,'Исходная версия не найдена.')


@router.get('/api/docs/{ident}/editor')
def read(req: Request, ident: str):
    store, row = resolve(req,ident)
    with store.db() as db:
        history = [dict(r) for r in db.execute('SELECT revision,author,created FROM drafts WHERE doc_id=? ORDER BY revision DESC',(ident,))]
        origin = db.execute('SELECT job_id FROM editor_origins WHERE doc_id=?',(ident,)).fetchone()
        audit = json.loads(store.job(db,req.state.owner,origin['job_id'])['audit']) if origin else []
    return dict(revision=row['revision'],blocks=blocks(Word(row['data'])),history=history,audit=audit)


@router.put('/api/docs/{ident}/editor')
def update(req: Request, ident: str, data: Edit):
    store, _ = resolve(req,ident)
    with store.lock, store.db() as db:
        row = db.execute('SELECT * FROM drafts WHERE doc_id=? ORDER BY revision DESC LIMIT 1',(ident,)).fetchone()
        doc = Word(row['data'])
        if row['revision'] != data.revision:
            base=db.execute('SELECT data FROM drafts WHERE doc_id=? AND revision=?',(ident,data.revision)).fetchone()
            old=Word(base['data']) if base else None
            try:
                unchanged=old is not None and dump(list(old.body)[int(data.block)])==dump(list(doc.body)[int(data.block)])
            except (ValueError,IndexError):
                unchanged=False
            if not unchanged:
                raise HTTPException(409,'Этот блок уже изменён. Сохраните свой текст и обновите редактор.')
        block = next((b for b in blocks(doc) if b['id']==data.block),None)
        if not block or not block['editable']:
            raise HTTPException(400,'Этот объект защищён от изменения.')
        if block['heading'] and not data.text.strip():
            raise HTTPException(400,'Заголовок не может быть пустым.')
        node = list(doc.body)[int(data.block)]
        for child in list(node):
            if child.tag != w('pPr'):
                node.remove(child)
        for run in list(paragraph(data.text))[1:]:
            node.append(run)
        updated=Word(doc.bytes())
        if [h['pos'] for h in updated.headers]!=[h['pos'] for h in doc.headers]:
            raise HTTPException(400,'Изменение нарушает структуру заголовков.')
        author = req.state.account['user_id'] if req.state.account else req.state.owner
        new_revision=row['revision']+1
        db.execute('INSERT INTO drafts VALUES(?,?,?,?,?)',(ident,new_revision,doc.bytes(),author,time.time()))
        db.execute('UPDATE docs SET heads=? WHERE id=?',(json.dumps(updated.headers,ensure_ascii=False),ident))
        db.execute('DELETE FROM evidence_current WHERE doc_id=?',(ident,))
    return {'revision':new_revision}


@router.get('/api/docs/{ident}/editor/file')
def download(req: Request, ident: str):
    _, row = resolve(req,ident)
    return Response(bytes(row['data']),media_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document',
                    headers={'Content-Disposition':'attachment; filename="edited.docx"'})


@router.post('/api/docs/{ident}/editor/restore/{version}')
def restore(req: Request, ident: str, version: int, data: Restore):
    store, _ = resolve(req,ident)
    with store.lock,store.db() as db:
        current = db.execute('SELECT MAX(revision) AS revision FROM drafts WHERE doc_id=?',(ident,)).fetchone()['revision']
        if current != data.revision:
            raise HTTPException(409,'Документ уже изменён.')
        old = db.execute('SELECT data FROM drafts WHERE doc_id=? AND revision=?',(ident,version)).fetchone()
        if not old:
            raise HTTPException(404,'Версия не найдена.')
        db.execute('INSERT INTO drafts VALUES(?,?,?,?,?)',(ident,current+1,old['data'],req.state.owner,time.time()))
        db.execute('UPDATE docs SET heads=? WHERE id=?',(json.dumps(Word(old['data']).headers,ensure_ascii=False),ident))
        db.execute('DELETE FROM evidence_current WHERE doc_id=?',(ident,))
    return {'revision':current+1}


@router.post('/api/jobs/{ident}/edit')
def edit_result(req: Request, ident: str):
    store = req.app.state.store
    with store.db() as db:
        job = store.job(db,req.state.owner,ident)
        if job['status']!='done':
            raise HTTPException(409,'Результат ещё не готов.')
        existing = db.execute('SELECT doc_id FROM editor_origins WHERE job_id=?',(ident,)).fetchone()
    if existing:
        with store.db() as db:
            d = store.doc(db,req.state.owner,existing['doc_id'])
        return dict(id=d['id'],name=d['name'],headers=json.loads(d['heads']))
    doc = store.add(req.state.owner,job['name'],(store.root/(ident+'.out')).read_bytes())
    with store.db() as db:
        db.execute('INSERT INTO editor_origins VALUES(?,?)',(doc['id'],ident))
    return doc
