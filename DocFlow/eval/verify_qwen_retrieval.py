"""Evaluate current quote retrieval on the existing 12 labelled synthetic sections."""
import json
from pathlib import Path
import re
import sys
import tempfile
import time
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from docflow import embeddings,retrieval
from docflow.server import Storage
from docflow.word import Word


def main():
    folder=ROOT.parent/'embedding_validation_2026'
    expected=[]
    for line in (folder/'Ответы.txt').read_text(encoding='utf-8-sig').splitlines():
        match=re.fullmatch(r'Источник (\d+): «(.+)» → «(.+)»',line)
        if match:
            expected.append((int(match[1]),match[2],match[3]))
    assert len(expected)==12,'Ground truth changed; review the fixture.'
    cases=[]
    with tempfile.TemporaryDirectory() as path,patch.object(Storage,'queue_index'):
        store=Storage(path,1,30)
        try:
            sources={}
            for number in (1,2,3):
                document=Word((folder/f'{number:02d}_Источник.docx').read_bytes())
                entry=store.add('evaluation',f'source-{number}.docx',document.bytes())
                retrieval.index(store,entry['id'],document)
                sources[entry['id']]=(number,document)
            for number,heading,query in expected:
                started=time.perf_counter()
                result=retrieval.search(store,'evaluation',list(sources),query,limit=5)
                matches=[sources[r['doc_id']][0]==number and r['head']>=0 and sources[r['doc_id']][1].headers[r['head']]['text']==heading for r in result['results']]
                cases.append(dict(query=query,top1=bool(matches and matches[0]),top5=any(matches),mode=result['mode'],milliseconds=round((time.perf_counter()-started)*1000,2)))
        finally:
            store.close()
    report=dict(model=embeddings.MODEL,revision=embeddings.REVISION,device=str(embeddings.model()[1].device),
                scope='12 existing synthetic section labels; not a blind factual QA benchmark; no legacy model run',
                top1=sum(c['top1'] for c in cases),top5=sum(c['top5'] for c in cases),total=len(cases),cases=cases)
    output=ROOT.parent/'render_check/qwen-retrieval-quality.json'
    output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k!='cases'},ensure_ascii=False),flush=True)


if __name__=='__main__':
    main()
