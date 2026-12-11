"""Read-only production audit: temporary API stores, deterministic LLM double."""
import base64
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import time
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'DocFlow'), str(ROOT/'DocFlow/tests')]
from fastapi.testclient import TestClient
from lxml import etree as E
from docflow.ai import Service
from docflow.server import app_factory
from docflow.word import Word, paragraph, text, w, xml, relfile, resolve, MAIN, R, q, WP, PIC
from test_pipeline import remake, heading, SRC, doc

OUT = ROOT/'render_check/object-audit'
OUT.mkdir(exist_ok=True)
results = []

def table(rows):
    t = E.Element(w('tbl'))
    for values in rows:
        row = E.SubElement(t, w('tr'))
        for value in values:
            cell = E.SubElement(row, w('tc'))
            cell.append(deepcopy(value) if not isinstance(value, str) else paragraph(value))
    return t

def photo():
    return deepcopy(doc(SRC).groups[1][1].value[0])

def wait(c, path, statuses):
    for _ in range(500):
        value = c.get(path).json()
        if value['status'] in statuses:
            return value
        time.sleep(.01)
    raise AssertionError('Background timeout: '+str(value))

def run(name, documents, query, expected_tables=0, expected_photos=0, subject='',
        absent='', before='', after='', request='', mode='compose', expected_hashes=None):
    def chat(service, system, content):
        payload = json.loads(content)
        if 'documents' in payload:
            return json.dumps(dict(mode='compose', title='Audit', subject=subject,
                sections=[dict(title='Result', queries=[query])]), ensure_ascii=False)
        if 'candidate' in payload:
            return '{"ok":true,"issues":[]}'
        return payload['source']
    row = dict(case=name)
    try:
        with tempfile.TemporaryDirectory() as folder, mock.patch('docflow.server.Storage.queue_index'), mock.patch('docflow.retrieval.vectors', side_effect=RuntimeError('offline')), mock.patch.object(Service, 'chat', chat), TestClient(app_factory(folder)) as c:
            ids = [c.post('/api/docs', files={'file':(f'source-{i}.docx',d.bytes())}).json()['id'] for i,d in enumerate(documents)]
            cfg = dict(base='http://localhost/v1', model='mock')
            prepared = c.post('/api/orchestrations', json=dict(sources=ids, request=request or query, subject=subject, mode=mode, service=cfg))
            assert prepared.status_code == 202, prepared.text
            path = '/api/orchestrations/'+prepared.json()['id']
            ready = wait(c, path, ('ready','error'))
            assert ready['status'] == 'ready', ready
            row['evidence'] = [dict(item=e['item'], quote=e['quote'], source=e['source_id']) for s in ready['plan']['sections'] for e in s['evidence']]
            started = c.post(path+'/run', json=dict(service=cfg))
            assert started.status_code == 202, started.text
            job = started.json()['id']
            done = wait(c, path, ('done','error'))
            assert done['status'] == 'done', done
            raw = c.get('/api/jobs/'+job+'/file').content
            (OUT/(name+'.docx')).write_bytes(raw)
            output = Word(raw)
            content = text(output.body)
            row.update(tables=len(list(output.body.iter(w('tbl')))), photos=len(list(output.body.iter(w('drawing')))), text=content)
            rels = {r.get('Id'):r for r in xml(output.parts[relfile(MAIN)])}
            image_bytes = []
            for node in output.root.xpath('//*[@r:embed]', namespaces={'r':R}):
                part = resolve(MAIN, rels[node.get(q(R,'embed'))].get('Target'))
                assert part in output.parts, 'Broken image relationship'
                image_bytes.append(output.parts[part])
            drawids = [n.get('id') for n in output.root.iter(q(WP,'docPr'), q(PIC,'cNvPr'))]
            assert len(drawids) == len(set(drawids)), 'Duplicate drawing ID'
            audit = c.get('/api/jobs/'+job+'/audit').json()['fragments']
            for e in [e for record in audit for e in record['evidence']]:
                params = {k:e[k] for k in ('head','item','start','end','location','row','column') if k in e}
                params['revision'] = e['source_revision']
                response = c.get('/api/docs/'+e['source_id']+'/evidence', params=params)
                assert response.status_code == 200 and response.json()['quote'] == e['quote'], 'Invalid provenance'
            problems = []
            if row['tables'] != expected_tables: problems.append(f"tables: expected {expected_tables}, got {row['tables']}")
            if row['photos'] != expected_photos: problems.append(f"photos: expected {expected_photos}, got {row['photos']}")
            if absent and absent in content: problems.append('Unrequested content included: '+absent)
            if before and after and content.find(before) >= content.find(after): problems.append('Source object order changed')
            if expected_hashes:
                import hashlib
                actual = {hashlib.sha256(b).hexdigest() for b in image_bytes}
                if actual != expected_hashes: problems.append('Image bytes from different sources not preserved')
            row.update(status='FAIL' if problems else 'PASS', problems=problems)
    except Exception as exc:
        row.update(status='ERROR', problems=[str(exc)])
    results.append(row)
    print(name, row['status'], row.get('problems'), flush=True)

if __name__ == '__main__':
    basic = table([['Параметр','Значение'],['Скорость','20']])
    run('standard', [remake(SRC,[heading('Оборудование'), paragraph('Таблица 1 – Скорость'), basic, photo(), paragraph('Рисунок 1 – Скорость')])], 'Скорость',1,1)
    run('photo_short_caption', [remake(SRC,[photo(),paragraph('Фото 1 – Оборудование')])], 'Оборудование',0,1)
    run('table_caption_blank', [remake(SRC,[paragraph('Таблица 1 – Характеристики'),paragraph(''),deepcopy(basic)])], 'Характеристики',1,0)
    mixed = photo(); mixed.append(deepcopy(paragraph('Примечание')[-1]))
    run('photo_mixed_paragraph', [remake(SRC,[mixed,paragraph('Рисунок 1 – Оборудование')])], 'Оборудование',0,1)
    run('photo_under_selected_heading', [remake(SRC,[heading('Оборудование'),photo()])], 'Оборудование',0,1)
    mixed_table = table([['Модель','Скорость'],['М-120','20'],['М-999','99']])
    run('subject_table_leak', [remake(SRC,[paragraph('Таблица 1 – Параметры'),mixed_table])], 'Скорость М-120',1,0,subject='М-120',absent='М-999')
    run('source_order', [remake(SRC,[paragraph('Оборудование Начало'),photo(),paragraph('Рисунок 1 – Оборудование'),paragraph('Оборудование Конец')])], 'Оборудование',0,1,before='Рисунок 1',after='Конец')
    sdt = E.Element(w('sdt')); E.SubElement(sdt,w('sdtContent')).append(photo())
    run('photo_content_control', [remake(SRC,[sdt,paragraph('Рисунок 1 – Оборудование')])], 'Оборудование',0,1)
    run('caption_only_table', [remake(SRC,[paragraph('Таблица 1 – Характеристики'),deepcopy(basic)])], 'Характеристики',1,0)
    run('photo_inside_table', [remake(SRC,[paragraph('Таблица 1 – Оборудование'),table([[photo(),'Описание']])])], 'Оборудование',1,1)
    first = remake(SRC,[photo(),paragraph('Рисунок 1 – Оборудование')])
    second = remake(SRC,[photo(),paragraph('Рисунок 1 – Оборудование')])
    png = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=')
    for name in second.parts:
        if name.startswith('word/media/') and name.endswith('.png'):
            second.parts[name] = png
    import hashlib
    expected = {hashlib.sha256(v).hexdigest() for d in (first,second) for k,v in d.parts.items() if k.startswith('word/media/') and k.endswith('.png')}
    run('two_sources_same_rid', [first,second], 'Оборудование',0,2,expected_hashes=expected)
    run('repeated_objects_full_copy', [first,second], '',0,2,mode='copy_full',expected_hashes=expected)
    run('explicit_no_figures', [first], 'Оборудование',0,0,request='Подготовь только текст об оборудовании, без рисунков и фотографий')
    (OUT/'results.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
    print('Summary:', {status:sum(r['status']==status for r in results) for status in ('PASS','FAIL','ERROR')})
