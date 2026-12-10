"""Persistent evidence windows. These never replace pipeline.Item chunks."""
import hashlib
import json
import math
import re
from . import embeddings
from .word import w, text, dump, MAIN, Word


def migrate(store):
    with store.db() as db:
        db.executescript("""
          CREATE TABLE IF NOT EXISTS evidence(id TEXT PRIMARY KEY,doc_id TEXT,revision TEXT,
            head INTEGER,item INTEGER,start INTEGER,end INTEGER,quote TEXT,context TEXT,vector TEXT,model TEXT);
          CREATE INDEX IF NOT EXISTS evidence_docs ON evidence(doc_id);
          CREATE TABLE IF NOT EXISTS evidence_current(doc_id TEXT PRIMARY KEY,revision TEXT);
          CREATE VIRTUAL TABLE IF NOT EXISTS evidence_fts USING fts5(id UNINDEXED,doc_id UNINDEXED,terms);
        """)


def terms(value):
    try:
        return embeddings.lexical_tokens(value)
    except (ImportError,RuntimeError):
        return re.findall(r'[\w]+(?:[-./][\w]+)*',value.casefold())


def vectors(texts):
    backend=embeddings.model()
    if backend[0]=='sentence-transformers':
        return backend[1].encode(texts,normalize_embeddings=True,convert_to_numpy=True).tolist()
    from tokenizers import Tokenizer
    tokenizer=Tokenizer.from_str(backend[0].to_str())
    tokenizer.enable_truncation(max_length=embeddings.MAX_LENGTH)
    return embeddings.encode_onnx(backend[1],tokenizer,texts).tolist()


def windows(doc):
    heading=-1
    item=0
    positions={h['pos']:i for i,h in enumerate(doc.headers)}
    for pos,node in enumerate(doc.body):
        if pos in positions:
            heading=positions[pos];item=0
        title=doc.headers[heading]['text'] if heading>=0 else ''
        if node.tag==w('tbl'):
            rows=node.findall(w('tr'))
            for ri,row in enumerate(rows):
                cells=row.findall(w('tc'))
                for ci,cell in enumerate(cells):
                    quote=text(cell)
                    headers=rows[0].findall(w('tc')) if rows else []
                    col=text(headers[ci]) if ci<len(headers) else ''
                    context=' '.join((title,text(cells[0]) if cells else '',col))
                    if quote.strip():
                        yield dict(head=heading,item=pos,start=0,end=len(quote),quote=quote,
                                   context=context+' [строка '+str(ri)+', столбец '+str(ci)+']')
        elif node.tag==w('p'):
            value=text(node)
            for start in range(0,len(value),300):
                quote=value[start:start+400]
                if quote.strip():
                    yield dict(head=heading,item=pos,start=start,end=start+len(quote),quote=quote,context=title)
        item+=1


def index(store,ident,doc):
    migrate(store)
    revision=document_revision(doc)
    chunks=list(windows(doc))
    encoded=[]
    try:
        for start in range(0,len(chunks),32):
            encoded.extend(vectors([c['context']+' '+c['quote'] for c in chunks[start:start+32]]))
    except (RuntimeError,ImportError):
        encoded=[]
    with store.lock,store.db() as db:
        for i,c in enumerate(chunks):
            key=hashlib.sha256((ident+revision+str(i)).encode()).hexdigest()
            db.execute('INSERT OR REPLACE INTO evidence VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                       (key,ident,revision,c['head'],c['item'],c['start'],c['end'],c['quote'],c['context'],
                        json.dumps(encoded[i]) if encoded else None,embeddings.MODEL_VERSION))
            db.execute('DELETE FROM evidence_fts WHERE id=?',(key,))
            db.execute('INSERT INTO evidence_fts VALUES(?,?,?)',(key,ident,' '.join(terms(c['context']+' '+c['quote']))))
        latest = None
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='drafts'").fetchone():
            latest = db.execute('SELECT data FROM drafts WHERE doc_id=? ORDER BY revision DESC LIMIT 1',(ident,)).fetchone()
        current=Word(latest['data'] if latest else (store.root/(ident+'.docx')).read_bytes())
        if document_revision(current)==revision:
            db.execute('INSERT OR REPLACE INTO evidence_current VALUES(?,?)',(ident,revision))


def document_revision(doc):
    digest=hashlib.sha256()
    for name,value in sorted(doc.parts.items()):
        if name==MAIN:
            value=dump(doc.root)
        digest.update(name.encode())
        digest.update(len(value).to_bytes(8,'big'))
        digest.update(value)
    return digest.hexdigest()


def applies_to(subject,content):
    normalize=lambda value:' '.join(value.casefold().rstrip('.').split())
    models={normalize(v) for v in re.findall(r'[a-zа-яё]+-\d+[\w.-]*(?:[ \t]+(?:pro|plus|max|ultra|mini))?',
                          content.casefold())}
    requested=normalize(subject.strip())
    if re.fullmatch(r'[a-zа-яё]+-\d+[\w.-]*(?:[ \t]+(?:pro|plus|max|ultra|mini))?',requested):
        return models=={requested}
    return bool(re.search(r'(?<![\w-])'+re.escape(subject)+r'(?![\w-])',content,re.I))


def search(store,owner,ids,query,limit=8,subject='',revisions=None):
    migrate(store)
    if not ids or len(ids)>100 or not query.strip() or len(query)>5000:
        raise ValueError('Укажите документы и запрос длиной до 5000 символов.')
    with store.db() as db:
        for ident in ids:
            store.doc(db,owner,ident)
        if revisions is None:
            revisions={r['doc_id']:r['revision'] for r in db.execute('SELECT * FROM evidence_current') if r['doc_id'] in ids}
        conditions=' OR '.join('(doc_id=? AND revision=?)' for i in ids if i in revisions) or '0'
        values=[value for i in ids if i in revisions for value in (i,revisions[i])]
        rows=[dict(r) for r in db.execute('SELECT * FROM evidence WHERE '+conditions,values)]
        words=list(dict.fromkeys(terms(query)))[:80]
        match=' OR '.join('"'+s.replace('"','""')+'"' for s in words)
        lexical=[r['id'] for r in db.execute(
            'SELECT id FROM evidence_fts WHERE evidence_fts MATCH ? AND id IN (SELECT id FROM evidence WHERE '+conditions+') ORDER BY bm25(evidence_fts) LIMIT 100',
            [match,*values])] if match else []
    scores={}
    rankings=[lexical]
    mode='lexical'
    try:
        q=vectors([query])[0]
        ranked=[]
        for row in rows:
            if row['model']!=embeddings.MODEL_VERSION or not row['vector']:
                continue
            vector=json.loads(row['vector'])
            if len(vector)!=len(q):
                continue
            score=sum(a*b for a,b in zip(q,vector))
            if math.isfinite(score):
                ranked.append((score,row['id']))
        if ranked:
            rankings.append([ident for score,ident in sorted(ranked,reverse=True)[:100]])
            mode='hybrid'
    except (RuntimeError,ImportError):
        pass
    for ranking in rankings:
        for rank,ident in enumerate(ranking):
            scores[ident]=scores.get(ident,0)+1/(60+rank+1)
    result=[]
    for row in rows:
        if row['id'] not in scores:
            continue
        if subject and not applies_to(subject,row['context']+' '+row['quote']):
            continue
        row.pop('vector')
        row['score']=scores[row['id']]
        result.append(row)
    result.sort(key=lambda r:(-r['score'],r['id']))
    return dict(mode=mode,results=result[:max(1,min(30,limit))],
                warning='Точный товар и полнота подтверждений требуют проверки.' if subject else '')
