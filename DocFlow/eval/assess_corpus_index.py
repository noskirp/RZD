"""Reproducible, isolated measurements for the corpus-index design.

Does not modify the application or its data. Million-vector measurements use
synthetic normalized vectors, not a million encoded real documents.
"""
import gc
import inspect
import json
import os
from pathlib import Path
import sqlite3
import statistics
import sys
import tempfile
import time
import math
from collections import Counter
from contextlib import closing
from unittest.mock import patch

os.environ.setdefault('HF_HUB_OFFLINE','1')
os.environ.setdefault('TRANSFORMERS_OFFLINE','1')
os.environ.setdefault('HF_HUB_DISABLE_TELEMETRY','1')
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import numpy as np
from threadpoolctl import threadpool_limits
from docflow import embeddings,retrieval
from docflow.server import Storage
from docflow.word import Word,paragraph
from fastapi import HTTPException


def top(scores,k=8):
    indices=np.argpartition(scores,-min(k,len(scores)))[-min(k,len(scores)):]
    return indices[np.argsort(-scores[indices])].tolist()


def measured(call,repeats):
    times=[]
    result=None
    for _ in range(repeats):
        begin=time.perf_counter();result=call();times.append((time.perf_counter()-begin)*1000)
    return dict(median_ms=round(statistics.median(times),3),
                p95_ms=round(float(np.percentile(times,95)),3),samples_ms=[round(t,3) for t in times]),result


def storage_comparison(folder,matrix,q,n):
    values=np.asarray(matrix[:n])
    q64=q.tolist()
    strings=[json.dumps(row.tolist()) for row in values]
    with closing(sqlite3.connect(folder/f'comparison-{n}.sqlite3')) as db:
        db.execute('CREATE TABLE vectors(id INTEGER PRIMARY KEY,json_value TEXT,binary_value BLOB)')
        db.executemany('INSERT INTO vectors VALUES(?,?,?)',((i,s,row.astype('<f4').tobytes()) for i,(s,row) in enumerate(zip(strings,values))))
        db.commit()
        def legacy():
            scores=np.array([sum(a*b for a,b in zip(json.loads(row[0]),q64))
                             for row in db.execute('SELECT json_value FROM vectors ORDER BY id')])
            return top(scores)
        def binary():
            rows=db.execute('SELECT binary_value FROM vectors ORDER BY id').fetchall()
            dense=np.vstack([np.frombuffer(row[0],dtype='<f4') for row in rows])
            return top(dense@q)
        old,old_result=measured(legacy,3)
        new,new_result=measured(binary,5)
        assert old_result==new_result,(old_result,new_result)
    return dict(vectors=n,json_sqlite_python=old,binary_sqlite_numpy=new,
                identical_top8=True,json_vector_bytes=sum(len(s) for s in strings),
                binary_vector_bytes=int(values.nbytes))


def million_vectors(folder):
    n,d=1_000_000,384
    rng=np.random.default_rng(20261211)
    matrix=np.lib.format.open_memmap(folder/'vectors.npy',mode='w+',dtype='<f4',shape=(n,d))
    for start in range(0,n,8192):
        values=rng.standard_normal((min(8192,n-start),d),dtype=np.float32)
        values/=np.linalg.norm(values,axis=1,keepdims=True)
        matrix[start:start+len(values)]=values
    matrix.flush()
    q=np.array(matrix[543210],copy=True)
    output=dict(dimension=d,vectors=n,vector_payload_bytes=int(matrix.nbytes),
                data='synthetic normalized float32; warm file/page cache; one BLAS thread',
                similarity='exact inner product on normalized vectors',scales=[])
    with threadpool_limits(limits=1):
        for size in (1_000,10_000,100_000,1_000_000):
            matrix[:size]@q
            timing,indices=measured(lambda:top(matrix[:size]@q),15)
            output['scales'].append(dict(vectors=size,**timing))
            if size==n:assert indices[0]==543210,indices
        output['formats']=[storage_comparison(folder,matrix,q,size) for size in (1000,10000)]
    matrix._mmap.close()
    del matrix
    gc.collect()
    return output


def example_doc(value):
    doc=Word((ROOT/'examples'/'Руководство.docx').read_bytes())
    for node in list(doc.body):doc.body.remove(node)
    doc.body.append(paragraph(value))
    return Word(doc.bytes())


def safety(folder):
    store=Storage(folder/'safety',1,30)
    checks={}
    try:
        with patch.object(store,'queue_index'):
            a=store.add('owner-a','a.docx',example_doc('Скорость 18 единиц.').bytes())['id']
            b=store.add('owner-b','b.docx',example_doc('FOREIGN_SECRET_NEVER_RETURN').bytes())['id']
        with patch('docflow.retrieval.vectors',side_effect=lambda texts:[[1.,0.] for _ in texts]):
            retrieval.index(store,a,example_doc('Скорость 18 единиц.'))
            retrieval.index(store,b,example_doc('FOREIGN_SECRET_NEVER_RETURN'))
            result=retrieval.search(store,'owner-a',[a],'Скорость')
            for ids in ([b],[a,b]):
                try:retrieval.search(store,'owner-a',ids,'FOREIGN_SECRET')
                except HTTPException as error:assert error.status_code==404
                else:raise AssertionError('Cross-owner request accepted')
            assert 'FOREIGN_SECRET' not in json.dumps(result)
            checks['cross_owner_and_mixed_document_requests']='denied with 404'
            with store.db() as db:
                db.execute('INSERT INTO project_state VALUES(?,?,?)',('owner-a',1,json.dumps({'links':[{'source':b,'target':999}]})))
            assert retrieval.search(store,'owner-a',[a],'Скорость')==result
            checks['changing_arrows_does_not_change_retrieval']=True
            old_revision=retrieval.document_revision(example_doc('Скорость 18 единиц.'))
            changed=example_doc('Скорость 20 единиц.')
            with store.db() as db:
                db.execute('INSERT INTO drafts VALUES(?,1,?,?,?)',(a,changed.bytes(),'owner-a',time.time()))
            retrieval.index(store,a,changed)
            current=retrieval.search(store,'owner-a',[a],'Скорость')
            assert current['results'] and all('18' not in r['quote'] for r in current['results'])
            with store.db() as db:
                assert db.execute('SELECT COUNT(*) FROM evidence WHERE doc_id=? AND revision=?',(a,old_revision)).fetchone()[0]>0
            checks['new_version_active_old_evidence_retained']=True
            with store.db() as db:db.execute('UPDATE evidence SET vector=? WHERE doc_id=?',(json.dumps([1.,2.,3.]),a))
            assert retrieval.search(store,'owner-a',[a],'Скорость')['mode']=='lexical'
            checks['incompatible_dimensions_not_mixed']=True
        checks['encoder_input_parameters']=list(inspect.signature(retrieval.vectors).parameters)
        assert checks['encoder_input_parameters']==['texts']
    finally:store.close()
    return checks


def fixture_quality():
    folder=ROOT.parent/'embedding_validation_2026'
    if not folder.exists():return {'status':'fixture pack unavailable'}
    sources={str(i):Word((folder/f'{i:02d}_Источник.docx').read_bytes()) for i in (1,2,3)}
    target=Word((folder/'00_Шаблон.docx').read_bytes())
    expected={}
    for line in (folder/'Ответы.txt').read_text(encoding='utf-8-sig').splitlines():
        import re
        match=re.fullmatch(r'Источник (\d+): «(.+)» → «(.+)»',line)
        if match:expected[match[3]]=(str(int(match[1])),match[2])
    if not expected:return {'status':'ground truth parsing failed'}
    body_vectors={ident:[entry for entry in embeddings.embed_document(doc) if entry[0]>=0] for ident,doc in sources.items()}
    targets=[(-section-1,vector) for section,vector in embeddings.embed_document(target) if section<0]
    legacy=embeddings.combined_scores(body_vectors,targets,embeddings.lexical_scores(sources,target))
    backend=embeddings.model()
    tokenizer=backend[1].tokenizer if backend[0]=='sentence-transformers' else backend[0]
    texts=[];keys=[]
    for ident,doc in sources.items():
        for head,header in enumerate(doc.headers):
            body='\n'.join(item.value for item in doc.groups[head] if item.kind=='text')
            encoded=tokenizer.encode(header['text']+'\n'+body,add_special_tokens=False)
            ids=encoded.ids if hasattr(encoded,'ids') else encoded
            for start in range(0,len(ids),80):
                texts.append(tokenizer.decode(ids[start:start+96],skip_special_tokens=True))
                keys.append((ident,header['text']))
    encoded=[]
    for start in range(0,len(texts),32):encoded.extend(retrieval.vectors(texts[start:start+32]))
    matrix=np.asarray(encoded,dtype=np.float32)
    parent_keys=[(ident,h['text']) for ident,doc in sources.items() for h in doc.headers]
    parent_texts=[' '.join(item.value for item in doc.groups[h] if item.kind=='text')
                  for doc in sources.values() for h in range(len(doc.headers))]
    parent_counts=[Counter(retrieval.terms(value)) for value in parent_texts]
    frequency=Counter(word for count in parent_counts for word in count)
    def lexical_vector(value):
        count=Counter(retrieval.terms(value))
        weights={word:(1+math.log(n))*(1+math.log((1+len(parent_counts))/(1+frequency[word]))) for word,n in count.items()}
        norm=math.sqrt(sum(v*v for v in weights.values()))
        return {word:v/norm for word,v in weights.items()} if norm else {}
    parent_lexical=[lexical_vector(value) for value in parent_texts]
    context_texts=[]
    for (ident,title),value in zip(keys,texts):
        heading_ids=tokenizer.encode(title,add_special_tokens=False)
        heading_ids=heading_ids.ids if hasattr(heading_ids,'ids') else heading_ids
        prefix=tokenizer.decode(heading_ids[:24],skip_special_tokens=True)
        context_texts.append(prefix+'\n'+value)
    context_encoded=[]
    for start in range(0,len(context_texts),32):context_encoded.extend(retrieval.vectors(context_texts[start:start+32]))
    context_matrix=np.asarray(context_encoded,dtype=np.float32)
    results=[]
    with closing(sqlite3.connect(':memory:')) as db:
        db.execute('CREATE VIRTUAL TABLE corpus USING fts5(id UNINDEXED,terms)')
        db.executemany('INSERT INTO corpus VALUES(?,?)',((i,' '.join(retrieval.terms(s))) for i,s in enumerate(texts)))
        for h,header in enumerate(target.headers):
            query=header['text']
            if query not in expected:continue
            baseline=sorted(((score,(ident,sources[ident].headers[head]['text'])) for (t,ident,head),score in legacy.items() if t==h),reverse=True)
            dense=np.argsort(-(matrix@np.asarray(retrieval.vectors([query])[0],dtype=np.float32))).tolist()
            words=list(dict.fromkeys(retrieval.terms(query)))
            match=' OR '.join('"'+s.replace('"','""')+'"' for s in words)
            lexical=[row[0] for row in db.execute('SELECT id FROM corpus WHERE corpus MATCH ? ORDER BY bm25(corpus)',(match,))] if match else []
            scores={}
            for ranking in (dense,lexical):
                for rank,index in enumerate(ranking):scores[index]=scores.get(index,0)+1/(61+rank)
            ranked=sorted(scores,key=lambda index:-scores[index])
            dedup=list(dict.fromkeys(keys[i] for i in ranked))
            answer=expected[query]
            qvec=np.asarray(retrieval.vectors([query])[0],dtype=np.float32)
            query_lexical=lexical_vector(query)
            section_dense={}
            for key,score in zip(keys,context_matrix@qvec):
                section_dense[key]=max(float(score),section_dense.get(key,-1.))
            hierarchy_scores={}
            for key,lex in zip(parent_keys,parent_lexical):
                overlap=sum(value*lex.get(word,0.) for word,value in query_lexical.items())
                hierarchy_scores[key]=.7*section_dense.get(key,-1.)+.3*overlap
            hierarchy=sorted(hierarchy_scores,key=lambda key:-hierarchy_scores[key])
            unchanged_dense={}
            for ident,entries in body_vectors.items():
                for head,vector in entries:
                    key=(ident,sources[ident].headers[head]['text'])
                    value=float(np.dot(np.asarray(vector,dtype=np.float32),qvec))
                    unchanged_dense[key]=max(value,unchanged_dense.get(key,-1.))
            independent_scores={}
            for key,lex in zip(parent_keys,parent_lexical):
                overlap=sum(value*lex.get(word,0.) for word,value in query_lexical.items())
                independent_scores[key]=.7*unchanged_dense.get(key,-1.)+.3*overlap
            independent=sorted(independent_scores,key=lambda key:-independent_scores[key])
            results.append(dict(query=query,expected=answer,legacy_top1=baseline[0][1]==answer,
                                corpus_top1=dedup[0]==answer,corpus_recall3=answer in dedup[:3],
                                hierarchical_top1=hierarchy[0]==answer,hierarchical_recall3=answer in hierarchy[:3],
                                independent_parent_top1=independent[0]==answer,
                                independent_parent_recall3=answer in independent[:3]))
    return dict(cases=len(results),legacy_top1=sum(r['legacy_top1'] for r in results),
                corpus_top1=sum(r['corpus_top1'] for r in results),corpus_recall3=sum(r['corpus_recall3'] for r in results),
                hierarchical_top1=sum(r['hierarchical_top1'] for r in results),hierarchical_recall3=sum(r['hierarchical_recall3'] for r in results),
                independent_parent_top1=sum(r['independent_parent_top1'] for r in results),
                independent_parent_recall3=sum(r['independent_parent_recall3'] for r in results),
                chunks=len(texts),model=embeddings.MODEL,details=results,
                limitation='Small synthetic fixture set; corpus and legacy use the same local encoder; no proof for arbitrary production documents.')


if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    destination=ROOT/'eval'/'results'/'2026-12-11-corpus-assessment.json'
    destination.parent.mkdir(exist_ok=True)
    report={'scope':'design assessment only; production code/data untouched','model_replacement':'not benchmarked'}
    with tempfile.TemporaryDirectory(prefix='docflow-index-assessment-') as name:
        folder=Path(name).resolve()
        assert folder.parent==Path(tempfile.gettempdir()).resolve()
        print('Running isolated safety checks',flush=True)
        report['safety']=safety(folder)
        if '--quality-only' in sys.argv and destination.exists():
            report['performance']=json.loads(destination.read_text(encoding='utf-8'))['performance']
        else:
            print('Building and measuring 1,000,000 synthetic vectors',flush=True)
            report['performance']=million_vectors(folder)
        destination.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        print('Comparing retrieval on the existing labeled fixture pack',flush=True)
        report['quality']=fixture_quality()
    destination.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({key:value for key,value in report.items() if key!='performance'},ensure_ascii=False),flush=True)
    print('Saved',destination,flush=True)
