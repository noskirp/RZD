"""Persistent evidence windows. These never replace pipeline.Item chunks."""
import hashlib
import json
import math
import re
from . import embeddings
from . import checks
from .word import w, text, dump, MAIN, Word


def migrate(store):
    with store.db() as db:
        db.executescript("""
          CREATE TABLE IF NOT EXISTS evidence(id TEXT PRIMARY KEY,doc_id TEXT,revision TEXT,
            head INTEGER,item INTEGER,start INTEGER,end INTEGER,quote TEXT,context TEXT,vector TEXT,model TEXT);
          CREATE INDEX IF NOT EXISTS evidence_docs ON evidence(doc_id);
          CREATE TABLE IF NOT EXISTS evidence_current(doc_id TEXT PRIMARY KEY,revision TEXT);
          CREATE VIRTUAL TABLE IF NOT EXISTS evidence_fts USING fts5(id UNINDEXED,doc_id UNINDEXED,terms);
          CREATE TABLE IF NOT EXISTS evidence_versions(doc_id TEXT PRIMARY KEY,revision TEXT,model TEXT);
          CREATE TABLE IF NOT EXISTS evidence_spans(id TEXT PRIMARY KEY,doc_id TEXT,addresses TEXT);
          CREATE TABLE IF NOT EXISTS evidence_members(doc_id TEXT,revision TEXT,model TEXT,id TEXT,
            PRIMARY KEY(doc_id,revision,model,id));
        """)


def terms(value):
    try:
        return embeddings.lexical_tokens(value)
    except (ImportError,RuntimeError):
        return re.findall(r'[\w]+(?:[-./][\w]+)*',value.casefold())


def vectors(texts, query=False):
    return embeddings.encode(texts, query=query)


def windows(doc, name=''):
    heading=-1
    positions={h['pos']:i for i,h in enumerate(doc.headers)}
    paragraphs=[]
    hierarchy=[]
    def flush():
        value='\n'.join(v for _,v in paragraphs)
        locations=[]
        offset=0
        for pos,original in paragraphs:
            locations.append((offset,offset+len(original),pos,original))
            offset+=len(original)+1
        for start,end in embeddings.token_windows(value):
            addresses=[]
            for left,right,pos,original in locations:
                a,b=max(start,left)-left,min(end,right)-left
                if 0<=a<b:
                    addresses.append(dict(item=pos,head=heading,start=a,end=b,quote=original[a:b]))
            if addresses:
                first=addresses[0]
                yield dict(head=heading,item=first['item'],start=first['start'],end=first['end'],
                           quote=value[start:end],context=' '.join([name,*[h['text'] for h in hierarchy]]),addresses=addresses)
        paragraphs.clear()
    for pos,node in enumerate(doc.body):
        if pos in positions:
            yield from flush()
            heading=positions[pos]
            current=doc.headers[heading]
            while hierarchy and hierarchy[-1].get('level',1)>=current.get('level',1):
                hierarchy.pop()
            hierarchy.append(current)
        title=' '.join([name,*[h['text'] for h in hierarchy]])
        if node.tag==w('tbl'):
            yield from flush()
            rows=node.findall(w('tr'))
            for ri,row in enumerate(rows):
                cells=row.findall(w('tc'))
                for ci,cell in enumerate(cells):
                    quote=text(cell)
                    headers=rows[0].findall(w('tc')) if rows else []
                    col=text(headers[ci]) if ci<len(headers) else ''
                    context=' '.join((title,' | '.join(text(cell) for cell in cells),col))
                    if quote.strip():
                        for start,end in embeddings.token_windows(quote):
                            address=dict(head=heading,item=pos,row=ri,column=ci,start=start,end=end,quote=quote[start:end])
                            yield dict(head=heading,item=pos,start=start,end=end,quote=quote[start:end],
                                       context=context+' [строка '+str(ri)+', столбец '+str(ci)+']',addresses=[address])
        elif node.tag==w('p'):
            value=text(node)
            if value.strip():
                paragraphs.append((pos,value))
            if pos in positions:
                yield from flush()
        else:
            yield from flush()
    yield from flush()


def ready(store,ident,revision=None):
    with store.db() as db:
        row=db.execute('SELECT v.* FROM evidence_versions v JOIN evidence_current c ON c.doc_id=v.doc_id AND c.revision=v.revision WHERE v.doc_id=?',(ident,)).fetchone()
        return bool(row and row['model']==embeddings.MODEL_VERSION and (revision is None or row['revision']==revision))


def index(store,ident,doc):
    migrate(store)
    revision=document_revision(doc)
    if ready(store,ident,revision):
        return
    with store.db() as db:
        info=db.execute('SELECT name FROM docs WHERE id=?',(ident,)).fetchone()
    chunks=list(windows(doc,info['name'] if info else ''))
    encoded=[]
    try:
        for start in range(0,len(chunks),32):
            encoded.extend(vectors([c['context']+' '+c['quote'] for c in chunks[start:start+32]]))
    except (RuntimeError,ImportError):
        encoded=[]
    data_model=embeddings.MODEL_VERSION if encoded or not chunks else embeddings.MODEL_VERSION+':lexical'
    with store.lock,store.db() as db:
        db.execute('DELETE FROM evidence_members WHERE doc_id=? AND revision=? AND model=?',(ident,revision,data_model))
        for i,c in enumerate(chunks):
            content=json.dumps([c['context'],c['quote'],c['addresses']],ensure_ascii=False,sort_keys=True)
            key=hashlib.sha256((ident+revision+data_model+content).encode()).hexdigest()
            db.execute('INSERT OR REPLACE INTO evidence VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                       (key,ident,revision,c['head'],c['item'],c['start'],c['end'],c['quote'],c['context'],
                         json.dumps(encoded[i]) if encoded else None,data_model))
            db.execute('DELETE FROM evidence_fts WHERE id=?',(key,))
            db.execute('INSERT INTO evidence_fts VALUES(?,?,?)',(key,ident,' '.join(terms(c['context']+' '+c['quote']))))
            db.execute('INSERT OR REPLACE INTO evidence_spans VALUES(?,?,?)', (key,ident,json.dumps(c['addresses'],ensure_ascii=False)))
            db.execute('INSERT INTO evidence_members VALUES(?,?,?,?)',(ident,revision,data_model,key))
        latest = None
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='drafts'").fetchone():
            latest = db.execute('SELECT data FROM drafts WHERE doc_id=? ORDER BY revision DESC LIMIT 1',(ident,)).fetchone()
        current=Word(latest['data'] if latest else (store.root/(ident+'.docx')).read_bytes())
        if document_revision(current)==revision:
            db.execute('INSERT OR REPLACE INTO evidence_current VALUES(?,?)',(ident,revision))
            db.execute('INSERT OR REPLACE INTO evidence_versions VALUES(?,?,?)',(ident,revision,data_model))


def document_revision(doc):
    digest=hashlib.sha256()
    for name,value in sorted(doc.parts.items()):
        if name==MAIN:
            value=dump(doc.root)
        digest.update(name.encode())
        digest.update(len(value).to_bytes(8,'big'))
        digest.update(value)
    return digest.hexdigest()


# Product code: letters, hyphen, digits, optional suffix and edition word. "_" ends the code,
# so a file name like "Паспорт_СК-240_ред1" yields СК-240, not "ск-240_ред1".
MODEL=r'[a-zа-яё]+-\d+[^\W_]*(?:[.-][^\W_]+)*(?:[ \t]+(?:pro|plus|max|ultra|mini))?'


def _normalize(value):
    return ' '.join(value.casefold().rstrip('.').split())


def models(value):
    return {_normalize(v) for v in re.findall(MODEL,value.casefold())}


def document_label(name):
    """File name as text: without extension, with "_" as a separator."""
    return re.sub(r'\.(?:docx|dotx|docm|dotm)$','',name or '',flags=re.I).replace('_',' ')


def search_vectors(store, owner, ids, queries, revisions, limit=30):
    """Rank indexed child windows and retain their parent document and section."""
    if not ids or len(ids) > 100 or not queries or any(not q.strip() or len(q) > 5000 for q in queries):
        raise ValueError('Укажите документы и поисковые запросы.')
    with store.db() as db:
        rows = []
        for ident in ids:
            store.doc(db, owner, ident)
            revision = revisions.get(ident)
            version = db.execute('SELECT model FROM evidence_versions WHERE doc_id=? AND revision=?', (ident, revision)).fetchone()
            if not version or version['model'] != embeddings.MODEL_VERSION:
                raise ValueError('Векторный индекс исходника недоступен. Проверьте индексацию и локальную модель.')
            rows.extend(dict(r) for r in db.execute('''SELECT e.* FROM evidence e JOIN evidence_members m
                ON m.id=e.id AND m.doc_id=e.doc_id AND m.revision=e.revision AND m.model=e.model
                WHERE e.doc_id=? AND e.revision=? AND e.model=? AND e.vector IS NOT NULL''',
                (ident, revision, embeddings.MODEL_VERSION)))
    query_vectors = vectors(queries, query=True)
    hits = []
    for row in rows:
        vector = json.loads(row.pop('vector'))
        scores = [sum(a*b for a,b in zip(query,vector)) for query in query_vectors if len(query) == len(vector)]
        if scores and math.isfinite(max(scores)):
            hits.append(dict(row, score=max(scores)))
    hits.sort(key=lambda hit: (-hit['score'], hit['id']))
    return hits[:max(1,min(100,limit))]


def applies_to(subject,content,document=''):
    """Does a fragment belong to the product?

    content is the fragment with its headings; document describes the whole file (its name,
    or the codes its text mentions). The nearest level that names any product decides:
    a fragment that names other products or several of them is excluded, and a fragment
    that names none inherits the document's product."""
    requested=_normalize(subject.strip())
    if re.fullmatch(MODEL,requested):
        for scope in (content,document):
            found=models(scope)
            if found:
                return found=={requested}
        return False
    pattern=r'(?<![\w-])'+re.escape(subject.strip())+r'(?![\w-])'
    return bool(re.search(pattern,content,re.I) or re.search(pattern,document,re.I))


def search(store,owner,ids,query,limit=8,subject='',revisions=None):
    migrate(store)
    if not ids or len(ids)>100 or not query.strip() or len(query)>5000:
        raise ValueError('Укажите документы и запрос длиной до 5000 символов.')
    with store.db() as db:
        for ident in ids:
            store.doc(db,owner,ident)
        if revisions is None:
            revisions={r['doc_id']:r['revision'] for r in db.execute('SELECT v.* FROM evidence_versions v JOIN evidence_current c ON c.doc_id=v.doc_id AND c.revision=v.revision WHERE model IN (?,?)',(embeddings.MODEL_VERSION,embeddings.MODEL_VERSION+':lexical')) if r['doc_id'] in ids}
        versions={}
        for ident in ids:
            if ident in revisions:
                available={r['model'] for r in db.execute('SELECT DISTINCT model FROM evidence_members WHERE doc_id=? AND revision=?',(ident,revisions[ident]))}
                for version in (embeddings.MODEL_VERSION,embeddings.MODEL_VERSION+':lexical'):
                    if version in available:
                        versions[ident]=version
                        break
        conditions=' OR '.join('(doc_id=? AND revision=? AND model=? AND id IN (SELECT id FROM evidence_members))' for i in ids if i in versions) or '0'
        values=[value for i in ids if i in versions for value in (i,revisions[i],versions[i])]
        rows=[dict(r) for r in db.execute('SELECT * FROM evidence WHERE '+conditions,values)]
        names={r['id']:r['name'] for r in db.execute('SELECT id,name FROM docs WHERE id IN ('+','.join('?'*len(ids))+')',ids)}
        for row in rows:
            spans=db.execute('SELECT addresses FROM evidence_spans WHERE id=?',(row['id'],)).fetchone()
            if spans:
                row['addresses']=json.loads(spans['addresses'])
        words=list(dict.fromkeys(terms(query)))[:80]
        match=' OR '.join('"'+s.replace('"','""')+'"' for s in words)
        lexical=[r['id'] for r in db.execute(
            'SELECT id FROM evidence_fts WHERE evidence_fts MATCH ? AND id IN (SELECT id FROM evidence WHERE '+conditions+') ORDER BY bm25(evidence_fts) LIMIT 100',
            [match,*values])] if match else []
    scopes={}
    if subject and checks.QUALITY_CHECKS_ENABLED:
        def fragment_scope(row):
            name=names.get(row['doc_id'],'')
            context=row['context'][len(name):] if name and row['context'].startswith(name) else row['context']
            return context+' '+row['quote']
        for ident in ids:
            label=document_label(names.get(ident,''))
            if models(label):
                scopes[ident]=label
            else:
                mentioned=set().union(*(models(fragment_scope(r)) for r in rows if r['doc_id']==ident))
                scopes[ident]=label+' '+', '.join(sorted(mentioned))
    scores={}
    rankings=[lexical]
    mode='lexical'
    try:
        q=vectors([query],query=True)[0]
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
        if checks.QUALITY_CHECKS_ENABLED and subject and not applies_to(subject,fragment_scope(row),scopes[row['doc_id']]):
            continue
        row.pop('vector')
        row['score']=scores[row['id']]
        result.append(row)
    result.sort(key=lambda r:(-r['score'],r['id']))
    distinct=[]
    for row in result:
        def redundant(previous):
            if previous['doc_id']!=row['doc_id']:
                return False
            left=row.get('addresses',[row]); right=previous.get('addresses',[previous])
            shared=sum(max(0,min(a['end'],b['end'])-max(a['start'],b['start'])) for a in left for b in right
                       if (a['item'],a.get('row'),a.get('column'))==(b['item'],b.get('row'),b.get('column')))
            return shared>=.6*max(1,min(sum(a['end']-a['start'] for a in left),sum(b['end']-b['start'] for b in right)))
        if not checks.QUALITY_CHECKS_ENABLED or not any(redundant(p) for p in distinct):
            distinct.append(row)
        if len(distinct)>=max(1,min(30,limit)):
            break
    return dict(mode=mode,results=distinct,
                warning='Точный товар и полнота подтверждений требуют проверки.' if subject else '')
