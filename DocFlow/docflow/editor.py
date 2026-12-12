"""Versioned paragraph editing that preserves untouched OOXML package parts."""
import json
import time
from copy import deepcopy
from uuid import uuid4
from lxml import etree as E
from fastapi import APIRouter, HTTPException, Request, UploadFile, File, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from .word import Word, w, text, drawing, paragraph, dump, R, NS, MAIN, xml, resolve as resolve_part
from . import retrieval

router = APIRouter()


def migrate(store):
    with store.db() as db:
        db.executescript("""
          CREATE TABLE IF NOT EXISTS drafts(doc_id TEXT,revision INTEGER,data BLOB,author TEXT,created REAL,
              PRIMARY KEY(doc_id,revision));
          CREATE TABLE IF NOT EXISTS editor_origins(doc_id TEXT PRIMARY KEY,job_id TEXT);
          CREATE TABLE IF NOT EXISTS editor_maps(doc_id TEXT,revision INTEGER,ids TEXT,origins TEXT,
              PRIMARY KEY(doc_id,revision));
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


def block_map(db,ident,revision):
    row=db.execute('SELECT ids,origins FROM editor_maps WHERE doc_id=? AND revision=?',(ident,revision)).fetchone()
    return (json.loads(row['ids']),json.loads(row['origins'])) if row else ({},{})


def remap_project_links(db,owner,ident,remap):
    state=db.execute('SELECT revision,state FROM project_state WHERE project=?',(owner,)).fetchone()
    if not state:return None
    shared=json.loads(state['state'])
    links=[]
    for original in shared.get('links',[]):
        link=dict(original)
        fields=[]
        if shared.get('target')==ident:fields.append('target')
        if link.get('source')==ident:fields.append('head')
        if any(str(link[field]) not in remap for field in fields):continue
        for field in fields:link[field]=remap[str(link[field])]
        links.append(link)
    if links==shared.get('links',[]):return None
    shared['links']=links
    revision=state['revision']+1
    db.execute('UPDATE project_state SET revision=?,state=? WHERE project=?',
               (revision,json.dumps(shared,ensure_ascii=False),owner))
    return revision


def blocks(doc,ids=None):
    ids=ids or {}
    heads = {h['pos']:h for h in doc.headers}
    out = []
    for i, node in enumerate(doc.body):
        if node.tag == w('sectPr'):
            continue
        editable = node.tag == w('p') and not drawing(node) and all(c.tag in (w('pPr'),w('r')) for c in node)
        if node.find('w:pPr/w:sectPr',NS) is not None:
            editable=False
        # Fields, tracked changes, links and drawings are kept as protected OOXML.
        if any(n.tag not in (w('p'),w('pPr'),w('r'),w('rPr'),w('t'),w('br'),w('tab'))
               and n.tag.split('}')[-1] in ('fldChar','instrText','drawing','object','del','ins') for n in node.iter()):
            editable = False
        value=dict(id=ids.get(str(i),str(i)),position=i,text=text(node),editable=editable,
                   heading=heads.get(i),kind='table' if node.tag==w('tbl') else 'figure' if drawing(node) else 'paragraph')
        if node.tag==w('tbl'):
            value['cells']=[[text(cell) for cell in row.findall(w('tc'))] for row in node.findall(w('tr'))]
        value['images']=list(dict.fromkeys(rid for part in node.iter()
                              if (rid:=part.get('{'+R+'}embed') or part.get('{'+R+'}id'))))
        out.append(value)
    return out


class Edit(BaseModel):
    revision: int = Field(ge=0)
    block: str
    text: str = Field(max_length=100000)


class Restore(BaseModel):
    revision: int = Field(ge=0)


class ContentBlock(BaseModel):
    id: str = Field(min_length=1,max_length=64)
    text: str | None = Field(default=None,max_length=100000)
    level: int = Field(default=0,ge=0,le=6)
    parents: list[str] = Field(default_factory=list,max_length=10000)


class ContentEdit(BaseModel):
    revision: int = Field(ge=0)
    blocks: list[ContentBlock] = Field(max_length=30000)


@router.put('/api/docs/{ident}/editor/docx')
def save_docx(req: Request, ident: str, revision: int = Query(ge=0), file: UploadFile = File(...)):
    """Store the editor's DOCX, retaining history and only proven block origins."""
    from difflib import SequenceMatcher
    store, _ = resolve(req, ident)
    data = file.file.read(50 * 1024 ** 2 + 1)
    if len(data) > 50 * 1024 ** 2:
        raise HTTPException(413, 'DOCX превышает 50 МБ.')
    updated = Word(data)
    with store.lock, store.db() as db:
        row = db.execute('SELECT * FROM drafts WHERE doc_id=? ORDER BY revision DESC LIMIT 1', (ident,)).fetchone()
        if row['revision'] != revision:
            raise HTTPException(409, 'Документ уже изменён. Скачайте свою копию перед обновлением версии.')
        original = Word(row['data'])
        ids, origins = block_map(db, ident, revision)
        old_nodes = [n for n in original.body if n.tag != w('sectPr')]
        new_nodes = [n for n in updated.body if n.tag != w('sectPr')]
        signature = lambda n: E.tostring(n, method='c14n', exclusive=True)
        matcher = SequenceMatcher(None, [signature(n) for n in old_nodes], [signature(n) for n in new_nodes], autojunk=False)
        new_ids, new_origins = {}, {}
        for kind, a, b, c, d in matcher.get_opcodes():
            for pos in range(c, d):
                previous = a + pos - c
                stable = ids.get(str(previous), str(previous)) if kind == 'equal' or (kind == 'replace' and b-a == d-c) else 'n-'+uuid4().hex
                new_ids[str(pos)] = stable
                new_origins[stable] = origins.get(stable, [stable]) if kind == 'equal' else []
        old_heads = {i:ids.get(str(h['pos']), str(h['pos'])) for i,h in enumerate(original.headers)}
        new_heads = {new_ids[str(h['pos'])]:i for i,h in enumerate(updated.headers)}
        remap = {str(i):new_heads[stable] for i,stable in old_heads.items() if stable in new_heads}
        author = req.state.account['user_id'] if req.state.account else req.state.owner
        current = revision + 1
        db.execute('INSERT INTO drafts VALUES(?,?,?,?,?)', (ident,current,data,author,time.time()))
        db.execute('INSERT INTO editor_maps VALUES(?,?,?,?)', (ident,current,json.dumps(new_ids),json.dumps(new_origins)))
        db.execute('UPDATE docs SET heads=? WHERE id=?', (json.dumps(updated.headers,ensure_ascii=False),ident))
        db.execute('DELETE FROM evidence_current WHERE doc_id=?', (ident,))
        project_revision = remap_project_links(db,req.state.owner,ident,remap)
    return dict(revision=current, headers=updated.headers, heading_remap=remap, project_revision=project_revision)


@router.post('/api/documents')
def create_document(req: Request):
    from .orchestrator import template_bytes
    return req.app.state.store.add(req.state.owner,'Новый документ.docx',template_bytes('Новый документ',[]))


@router.get('/api/docs/{ident}/evidence')
def evidence(req: Request,ident: str,revision: str,head: int,item: int,start: int=0,end: int=100000,
             location: str='group',row: int | None=None,column: int | None=None):
    store=req.app.state.store
    with store.db() as db:
        info=store.doc(db,req.state.owner,ident)
        history=[r['data'] for r in db.execute('SELECT data FROM drafts WHERE doc_id=? ORDER BY revision DESC',(ident,))]
    history.append((store.root/(ident+'.docx')).read_bytes())
    for data in history:
        doc=Word(data)
        if retrieval.document_revision(doc)!=revision:
            continue
        if location=='body':
            if not 0<=item<len(doc.body) or list(doc.body)[item].tag==w('sectPr'):
                raise HTTPException(404,'Фрагмент не найден.')
            node=list(doc.body)[item]
            if row is not None or column is not None:
                rows=node.findall(w('tr'))
                if row is None or column is None or not 0<=row<len(rows) or not 0<=column<len(rows[row].findall(w('tc'))):
                    raise HTTPException(404,'Ячейка не найдена.')
                node=rows[row].findall(w('tc'))[column]
            value=text(node)
        elif location=='group':
            if not (0<=head<len(doc.groups) and 0<=item<len(doc.groups[head])):
                raise HTTPException(404,'Фрагмент не найден.')
            block=doc.groups[head][item]
            value=block.value if block.kind=='text' else ' '.join(text(n) for n in block.value)
        else:
            raise HTTPException(400,'Неизвестный адрес фрагмента.')
        if not (0<=start<=end<=len(value)):
            raise HTTPException(400,'Недопустимый диапазон.')
        return dict(name=info['name'],heading=doc.headers[head]['text'] if 0<=head<len(doc.headers) else 'Основное содержимое',text=value,quote=value[start:end],
                    start=start,end=end,revision=revision)
    raise HTTPException(404,'Исходная версия не найдена.')


@router.get('/api/docs/{ident}/editor')
def read(req: Request, ident: str):
    store, row = resolve(req,ident)
    with store.db() as db:
        history = [dict(r) for r in db.execute('SELECT revision,author,created FROM drafts WHERE doc_id=? ORDER BY revision DESC',(ident,))]
        origin = db.execute('SELECT job_id FROM editor_origins WHERE doc_id=?',(ident,)).fetchone()
        audit = json.loads(store.job(db,req.state.owner,origin['job_id'])['audit']) if origin else []
        ids,origins=block_map(db,ident,row['revision'])
    current=blocks(Word(row['data']),ids)
    if origins:
        audit=[dict(record,output_blocks=[block['id'] for block in current
                   if set(origins.get(block['id'],[block['id']])) & set(record.get('output_blocks',[]))])
               for record in audit]
    return dict(revision=row['revision'],blocks=current,history=history,audit=audit)


@router.put('/api/docs/{ident}/editor/content')
def update_content(req: Request,ident: str,data: ContentEdit):
    store,_=resolve(req,ident)
    with store.lock,store.db() as db:
        row=db.execute('SELECT * FROM drafts WHERE doc_id=? ORDER BY revision DESC LIMIT 1',(ident,)).fetchone()
        if row['revision']!=data.revision:
            raise HTTPException(409,'Документ уже изменён. Ваш текст сохранён в редакторе, обновите версию перед объединением.')
        doc=Word(row['data'])
        ids,origins=block_map(db,ident,row['revision'])
        old={block['id']:block for block in blocks(doc,ids)}
        submitted=[block.id for block in data.blocks]
        protected=[block['id'] for block in old.values() if not block['editable']]
        if len(submitted)!=len(set(submitted)):
            raise HTTPException(400,'В документе повторяются идентификаторы.')
        if [ident for ident in submitted if ident in protected]!=protected:
            raise HTTPException(400,'Таблицы, рисунки и служебные объекты должны сохраняться в исходном порядке.')
        old_heads={i:ids.get(str(h['pos']),str(h['pos'])) for i,h in enumerate(doc.headers)}
        nodes=list(doc.body)
        source_nodes={key:nodes[block['position']] for key,block in old.items()}
        missing=set(submitted)-set(old)
        if missing:
            original=Word((store.root/(ident+'.docx')).read_bytes())
            for block in blocks(original):
                if block['id'] in missing and block['editable']:
                    old[block['id']]=block
                    source_nodes[block['id']]=list(original.body)[block['position']]
                    origins.setdefault(block['id'],[block['id']])
            for history in db.execute('SELECT revision,ids,origins FROM editor_maps WHERE doc_id=? ORDER BY revision DESC',(ident,)).fetchall():
                unresolved=missing-set(old)
                history_ids=json.loads(history['ids'])
                if not unresolved.intersection(history_ids.values()):continue
                snapshot=db.execute('SELECT data FROM drafts WHERE doc_id=? AND revision=?',(ident,history['revision'])).fetchone()
                historical=Word(snapshot['data'])
                for block in blocks(historical,history_ids):
                    if block['id'] in unresolved and block['editable']:
                        old[block['id']]=block
                        source_nodes[block['id']]=list(historical.body)[block['position']]
                        origins[block['id']]=json.loads(history['origins']).get(block['id'],[])
        tail=[deepcopy(node) for node in nodes if node.tag==w('sectPr')]
        new_nodes=[]
        new_origins={}
        for block in data.blocks:
            existing=old.get(block.id)
            if existing is None and not (block.id.startswith('n-') and len(block.id)==34 and all(c in '0123456789abcdef' for c in block.id[2:])):
                raise HTTPException(400,'Неизвестный идентификатор блока.')
            if any(parent not in old for parent in block.parents):
                raise HTTPException(400,'Неизвестный родительский фрагмент.')
            if existing and not existing['editable']:
                if block.text is not None and block.text!=existing['text']:
                    raise HTTPException(400,'Защищённый объект нельзя переписать как текст.')
                node=deepcopy(source_nodes[block.id])
            else:
                value=block.text or ''
                if block.level and not value.strip():
                    raise HTTPException(400,'Заголовок не может быть пустым.')
                previous_level=existing['heading']['level'] if existing and existing['heading'] else 0
                if existing and value==existing['text'] and block.level==previous_level:
                    node=deepcopy(source_nodes[block.id])
                else:
                    node=deepcopy(source_nodes[block.id]) if existing else paragraph('')
                    for child in list(node):
                        if child.tag!=w('pPr'):
                            node.remove(child)
                    for run in list(paragraph(value))[1:]:
                        node.append(run)
                    if block.level!=previous_level:
                        pr=node.find(w('pPr'))
                        if pr is None:
                            pr=E.Element(w('pPr'));node.insert(0,pr)
                        for tag in ('pStyle','outlineLvl'):
                            for element in pr.findall(w(tag)):pr.remove(element)
                        if block.level:
                            style_id='Heading'+str(block.level)
                            if style_id not in doc.sid:
                                style=E.SubElement(doc.styles,w('style'),{w('type'):'paragraph',w('styleId'):style_id})
                                E.SubElement(style,w('name'),{w('val'):'heading '+str(block.level)})
                                style_pr=E.SubElement(style,w('pPr'))
                                E.SubElement(style_pr,w('outlineLvl'),{w('val'):str(block.level-1)})
                                doc.sid[style_id]=style
                                doc.parts['word/styles.xml']=dump(doc.styles)
                            pr.insert(0,E.Element(w('pStyle'),{w('val'):style_id}))
                        E.SubElement(pr,w('outlineLvl'),{w('val'):str(block.level-1 if block.level else 9)})
            new_nodes.append(node)
            parents=list(dict.fromkeys(([block.id] if existing else [])+block.parents))
            new_origins[block.id]=list(dict.fromkeys(origin for parent in parents for origin in origins.get(parent,[parent])))
        for node in list(doc.body):doc.body.remove(node)
        for node in new_nodes+tail:doc.body.append(node)
        updated=Word(doc.bytes())
        new_ids={str(i):block.id for i,block in enumerate(data.blocks)}
        new_heads={new_ids[str(h['pos'])]:i for i,h in enumerate(updated.headers)}
        remap={str(i):new_heads[stable] for i,stable in old_heads.items() if stable in new_heads}
        revision=row['revision']+1
        author=req.state.account['user_id'] if req.state.account else req.state.owner
        db.execute('INSERT INTO drafts VALUES(?,?,?,?,?)',(ident,revision,doc.bytes(),author,time.time()))
        db.execute('INSERT INTO editor_maps VALUES(?,?,?,?)',(ident,revision,json.dumps(new_ids),json.dumps(new_origins)))
        db.execute('UPDATE docs SET heads=? WHERE id=?',(json.dumps(updated.headers,ensure_ascii=False),ident))
        db.execute('DELETE FROM evidence_current WHERE doc_id=?',(ident,))
        project_revision=remap_project_links(db,req.state.owner,ident,remap)
    return dict(revision=revision,blocks=blocks(updated,new_ids),headers=updated.headers,
                heading_remap=remap,project_revision=project_revision)


@router.put('/api/docs/{ident}/editor')
def update(req: Request, ident: str, data: Edit):
    store, _ = resolve(req,ident)
    with store.lock, store.db() as db:
        row = db.execute('SELECT * FROM drafts WHERE doc_id=? ORDER BY revision DESC LIMIT 1',(ident,)).fetchone()
        doc = Word(row['data'])
        ids,origins=block_map(db,ident,row['revision'])
        if row['revision'] != data.revision:
            base=db.execute('SELECT data FROM drafts WHERE doc_id=? AND revision=?',(ident,data.revision)).fetchone()
            old=Word(base['data']) if base else None
            old_ids,_=block_map(db,ident,data.revision)
            try:
                current_block=next(b for b in blocks(doc,ids) if b['id']==data.block)
                base_block=next(b for b in blocks(old,old_ids) if b['id']==data.block) if old else None
                unchanged=base_block is not None and dump(list(old.body)[base_block['position']])==dump(list(doc.body)[current_block['position']])
            except (ValueError,IndexError,StopIteration):
                unchanged=False
            if not unchanged:
                raise HTTPException(409,'Этот блок уже изменён. Сохраните свой текст и обновите редактор.')
        block = next((b for b in blocks(doc,ids) if b['id']==data.block),None)
        if not block or not block['editable']:
            raise HTTPException(400,'Этот объект защищён от изменения.')
        if block['heading'] and not data.text.strip():
            raise HTTPException(400,'Заголовок не может быть пустым.')
        node = list(doc.body)[block['position']]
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
        if ids:
            db.execute('INSERT INTO editor_maps VALUES(?,?,?,?)',(ident,new_revision,json.dumps(ids),json.dumps(origins)))
        db.execute('UPDATE docs SET heads=? WHERE id=?',(json.dumps(updated.headers,ensure_ascii=False),ident))
        db.execute('DELETE FROM evidence_current WHERE doc_id=?',(ident,))
    return {'revision':new_revision}


@router.get('/api/docs/{ident}/editor/file')
def download(req: Request, ident: str, revision: int | None = Query(default=None, ge=0)):
    store, row = resolve(req,ident)
    if revision is not None and revision != row['revision']:
        # An earlier version, read-only: the history list previews it before «Восстановить».
        with store.db() as db:
            row = db.execute('SELECT data FROM drafts WHERE doc_id=? AND revision=?',(ident,revision)).fetchone()
        if not row:
            raise HTTPException(404,'Версия не найдена.')
    return Response(bytes(row['data']),media_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document',
                    headers={'Content-Disposition':'attachment; filename="edited.docx"'})


@router.get('/api/docs/{ident}/editor/media/{rid}')
def image(req: Request,ident: str,rid: str):
    _,row=resolve(req,ident)
    doc=Word(row['data'])
    rels=xml(doc.parts.get('word/_rels/document.xml.rels',b'<Relationships/>'))
    rel=next((r for r in rels if r.get('Id')==rid and r.get('TargetMode')!='External'),None)
    if rel is None:raise HTTPException(404,'Рисунок не найден.')
    part=resolve_part(MAIN,rel.get('Target',''))
    suffix=part.rsplit('.',1)[-1].lower()
    mime={'png':'image/png','jpg':'image/jpeg','jpeg':'image/jpeg','gif':'image/gif','webp':'image/webp'}.get(suffix)
    if not mime or part not in doc.parts:raise HTTPException(404,'Предпросмотр этого объекта недоступен.')
    return Response(doc.parts[part],media_type=mime,headers={'X-Content-Type-Options':'nosniff'})


@router.post('/api/docs/{ident}/editor/restore/{version}')
def restore(req: Request, ident: str, version: int, data: Restore):
    store, _ = resolve(req,ident)
    with store.lock,store.db() as db:
        latest=db.execute('SELECT * FROM drafts WHERE doc_id=? ORDER BY revision DESC LIMIT 1',(ident,)).fetchone()
        current=latest['revision']
        if current != data.revision:
            raise HTTPException(409,'Документ уже изменён.')
        old = db.execute('SELECT data FROM drafts WHERE doc_id=? AND revision=?',(ident,version)).fetchone()
        if not old:
            raise HTTPException(404,'Версия не найдена.')
        author=req.state.account['user_id'] if req.state.account else req.state.owner
        db.execute('INSERT INTO drafts VALUES(?,?,?,?,?)',(ident,current+1,old['data'],author,time.time()))
        current_ids,_=block_map(db,ident,current)
        ids,origins=block_map(db,ident,version)
        if ids:
            db.execute('INSERT INTO editor_maps VALUES(?,?,?,?)',(ident,current+1,json.dumps(ids),json.dumps(origins)))
        restored=Word(old['data'])
        current_heads={i:current_ids.get(str(h['pos']),str(h['pos'])) for i,h in enumerate(Word(latest['data']).headers)}
        restored_heads={ids.get(str(h['pos']),str(h['pos'])):i for i,h in enumerate(restored.headers)}
        remap={str(i):restored_heads[stable] for i,stable in current_heads.items() if stable in restored_heads}
        project_revision=remap_project_links(db,req.state.owner,ident,remap)
        db.execute('UPDATE docs SET heads=? WHERE id=?',(json.dumps(restored.headers,ensure_ascii=False),ident))
        db.execute('DELETE FROM evidence_current WHERE doc_id=?',(ident,))
    return dict(revision=current+1,headers=restored.headers,heading_remap=remap,project_revision=project_revision)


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
