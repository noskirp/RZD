import json
import tempfile
import time
from threading import Event, Lock
from unittest import TestCase, mock

from fastapi.testclient import TestClient
from lxml import etree as E

from docflow.ai import Service, ServiceError
from docflow.server import app_factory, Storage
from docflow.word import Word, paragraph, text, w, xml, relfile, resolve, MAIN, R, q
from test_pipeline import remake, heading, SRC, doc
from copy import deepcopy


def routes(value, decide):
    """Answer a section router request; decide(fragment) returns (rule, instruction)."""
    answer, skip = [], []
    for fragment in value['fragments']:
        rule, instruction = decide(fragment)
        if rule == 'skip':
            skip.append(fragment['id'])
        else:
            answer.append(dict(ids=[fragment['id']], rule=rule, instruction=instruction))
    return json.dumps(dict(routes=answer, skip=skip))


class OrchestrationRuns(TestCase):
    def test_compose_routes_each_fragment_and_keeps_mixed_order(self):
        source = remake(SRC, [paragraph('Скорость 20 страниц в минуту.'),
            paragraph('Скорость работы составляет 30 страниц в минуту.'),
            paragraph('Скорость 40 страниц в минуту.')])
        generated = []
        def chat(svc, system, content):
            value = json.loads(content)
            if 'documents' in value:
                return json.dumps(dict(mode='compose', title='Скорость', sections=[
                    dict(title='Параметры', queries=['Скорость'])]))
            if 'fragments' in value:
                return routes(value, lambda f: ('custom', 'Упрости формулировку') if '30' in f['quote'] else ('direct', ''))
            if 'candidate' in value:
                return '{"ok":true,"issues":[]}'
            generated.append(value['source'])
            return value['source'].replace('Скорость работы составляет', 'Скорость')
        with tempfile.TemporaryDirectory() as folder, mock.patch('docflow.server.Storage.queue_index'), mock.patch('docflow.retrieval.vectors', side_effect=RuntimeError('offline')), mock.patch.object(Service, 'chat', chat), TestClient(app_factory(folder)) as c:
            ident = self.upload(c, 'speed.docx', source)
            cfg = {'base':'http://localhost/v1', 'model':'mock'}
            result = c.post('/api/orchestrations', json={'sources':[ident],
                'request':'Первый и последний фрагменты перенеси дословно, средний упрости', 'service':cfg})
            path = '/api/orchestrations/' + result.json()['id']
            ready = self.wait(c, path, ('ready','error'))
            self.assertEqual(ready['status'], 'ready', ready)
            evidence = ready['plan']['sections'][0]['evidence']
            self.assertEqual([e.get('rule') for e in evidence], ['direct','custom','direct'])
            job = c.post(path+'/run', json={'service':cfg}).json()['id']
            finished = self.wait(c, path, ('done','error'))
            self.assertEqual(finished['status'], 'done', finished)
            output = text(Word(c.get('/api/jobs/'+job+'/file').content).body)
            phrases = ['Скорость 20 страниц в минуту.', 'Скорость 30 страниц в минуту.', 'Скорость 40 страниц в минуту.']
            self.assertEqual([output.index(s) for s in phrases], sorted(output.index(s) for s in phrases))
            self.assertEqual(generated, ['Скорость работы составляет 30 страниц в минуту.'])
            audit = c.get('/api/jobs/'+job+'/audit').json()['fragments']
            self.assertEqual([r['rule'] for r in audit], ['direct','custom','direct'])
            for record in audit:
                self.assertEqual(record['evidence'][0]['source_id'], ident)
                self.assertEqual(record['evidence'][0]['quote'], text(source.body[record['evidence'][0]['item']]))

    def test_one_output_fragment_merges_facts_from_several_documents(self):
        first = remake(SRC, [heading('Деталь Д-7'), paragraph('Масса детали Д-7 составляет 5 кг.')])
        second = remake(SRC, [heading('Материалы'), paragraph('Деталь Д-7 изготовлена из стали 40Х.')])
        calls = dict(router=0)
        generated = []
        def chat(svc, system, content):
            value = json.loads(content)
            if 'documents' in value:
                return json.dumps(dict(mode='compose', title='Деталь Д-7', sections=[dict(title='Описание детали', queries=['деталь Д-7'])]))
            if 'fragments' in value:
                calls['router'] += 1
                body = [f['id'] for f in value['fragments'] if 'Д-7 ' in f['quote'] or 'Д-7 изготовлена' in f['quote']]
                rest = [f['id'] for f in value['fragments'] if f['id'] not in body]
                return json.dumps(dict(routes=[dict(ids=body, rule='custom', instruction='Сведи сведения о детали')], skip=rest))
            if 'candidate' in value:
                return '{"ok":true,"issues":[]}'
            generated.append(value)
            return 'Деталь Д-7 массой 5 кг изготовлена из стали 40Х.'
        with tempfile.TemporaryDirectory() as folder, mock.patch('docflow.server.Storage.queue_index'), mock.patch('docflow.retrieval.vectors', side_effect=RuntimeError('offline')), mock.patch.object(Service, 'chat', chat), TestClient(app_factory(folder)) as c:
            ids = [self.upload(c, 'mass.docx', first), self.upload(c, 'materials.docx', second)]
            cfg = {'base':'http://localhost/v1', 'model':'mock'}
            result = c.post('/api/orchestrations', json={'sources':ids, 'request':'Полная документация по детали Д-7', 'service':cfg})
            path = '/api/orchestrations/' + result.json()['id']
            ready = self.wait(c, path, ('ready','error'))
            self.assertEqual(ready['status'], 'ready', ready)
            self.assertEqual(calls['router'], 1)
            custom = [e for e in ready['plan']['sections'][0]['evidence'] if e['rule'] == 'custom']
            self.assertEqual({e['source_id'] for e in custom}, set(ids))
            self.assertEqual(len({e['group'] for e in custom}), 1)
            job = c.post(path+'/run', json={'service':cfg}).json()['id']
            finished = self.wait(c, path, ('done','error'))
            self.assertEqual(finished['status'], 'done', finished)
            self.assertEqual(len(generated), 1)
            self.assertIn('Масса детали Д-7 составляет 5 кг.', generated[0]['source'])
            self.assertIn('Деталь Д-7 изготовлена из стали 40Х.', generated[0]['source'])
            rule = json.loads(generated[0]['rule'])
            self.assertEqual(rule['documents'], ['mass.docx', 'materials.docx'])
            self.assertIn('merge', rule)
            self.assertEqual({ref['name'] for ref in generated[0]['reference_context']}, {'mass.docx', 'materials.docx'})
            output = text(Word(c.get('/api/jobs/'+job+'/file').content).body)
            self.assertEqual(output.count('Деталь Д-7 массой 5 кг изготовлена из стали 40Х.'), 1)
            self.assertNotIn('Масса детали Д-7 составляет 5 кг.', output)
            audit = c.get('/api/jobs/'+job+'/audit').json()['fragments']
            merged = [r for r in audit if r['rule'] == 'custom']
            self.assertEqual(len(merged), 1)
            self.assertEqual({e['source_id'] for e in merged[0]['evidence']}, set(ids))
            for evidence in merged[0]['evidence']:
                params = {k:evidence[k] for k in ('head','item','start','end','location') if k in evidence}
                params['revision'] = evidence['source_revision']
                actual = c.get('/api/docs/'+evidence['source_id']+'/evidence', params=params)
                self.assertEqual(actual.json()['quote'], evidence['quote'])

    def test_router_skips_and_keeps_unmentioned_fragments_verbatim(self):
        from docflow.orchestration_runs import route_fragments
        quotes = ['Скорость 20 страниц в минуту.', 'Скорость 20 страниц в минуту (повтор).', 'Скорость 30 страниц в минуту.']
        source = remake(SRC, [paragraph(q) for q in quotes])
        section = dict(title='Параметры', goal='', questions=[], evidence=[dict(
            source_id='s', source_revision='rev', item=i, head=-1, start=0, end=len(q), quote=q) for i, q in enumerate(quotes)])
        plan = dict(request='Параметры', scope='', subject='')
        with mock.patch.object(Service, 'chat', return_value='{"routes":[{"ids":[0],"rule":"direct"}],"skip":[1]}'):
            routed = route_fragments({'s':source}, plan, section, Service())
        self.assertEqual([e['rule'] for e in routed], ['direct', 'skip', 'direct'])

    def test_fragment_found_by_two_sections_is_used_once(self):
        source = remake(SRC, [paragraph('Скорость 20 страниц в минуту.')])
        def chat(svc, system, content):
            value = json.loads(content)
            if 'documents' in value:
                return json.dumps(dict(mode='compose', title='Документ', sections=[dict(title=t, queries=['Скорость']) for t in ('Первый','Второй')]))
            if 'fragments' in value:
                return routes(value, lambda f: ('direct', ''))
            raise AssertionError('No generation for direct')
        with tempfile.TemporaryDirectory() as folder, mock.patch('docflow.server.Storage.queue_index'), mock.patch('docflow.retrieval.vectors', side_effect=RuntimeError('offline')), mock.patch.object(Service, 'chat', chat), TestClient(app_factory(folder)) as c:
            ident = self.upload(c, 'speed.docx', source)
            cfg = {'base':'http://localhost/v1', 'model':'mock'}
            result = c.post('/api/orchestrations', json={'sources':[ident], 'request':'Скорость', 'service':cfg})
            path = '/api/orchestrations/' + result.json()['id']
            ready = self.wait(c, path, ('ready','error'))
            self.assertEqual(ready['status'], 'ready', ready)
            first, second = ready['plan']['sections']
            self.assertEqual(len(first['evidence']), 1)
            self.assertEqual(second['evidence'], [])
            self.assertIn('другим разделам', second['missing_data'][-1])
            job = c.post(path+'/run', json={'service':cfg}).json()['id']
            self.assertEqual(self.wait(c, path, ('done','error'))['status'], 'done')
            self.assertEqual(text(Word(c.get('/api/jobs/'+job+'/file').content).body).count('Скорость 20 страниц в минуту.'), 1)

    def test_shared_fragment_goes_to_the_section_where_it_ranks_best(self):
        source = remake(SRC, [heading('Характеристики'), paragraph('Скорость 20 страниц в минуту.'),
                              heading('Уход'), paragraph('Скорость вращения проверяют при обслуживании фильтра раз в месяц.')])
        def chat(svc, system, content):
            value = json.loads(content)
            if 'documents' in value:
                return json.dumps(dict(mode='compose', title='Документ', sections=[
                    dict(title='Параметры', queries=['Скорость']), dict(title='Обслуживание', queries=['обслуживание фильтра'])]))
            if 'fragments' in value:
                return routes(value, lambda f: ('skip', '') if f['quote'] in ('Характеристики', 'Уход') else ('direct', ''))
            raise AssertionError('No generation for direct')
        with tempfile.TemporaryDirectory() as folder, mock.patch('docflow.server.Storage.queue_index'), mock.patch('docflow.retrieval.vectors', side_effect=RuntimeError('offline')), mock.patch.object(Service, 'chat', chat), TestClient(app_factory(folder)) as c:
            ident = self.upload(c, 'manual.docx', source)
            result = c.post('/api/orchestrations', json={'sources':[ident], 'request':'Руководство', 'service':{'base':'http://localhost/v1', 'model':'mock'}})
            ready = self.wait(c, '/api/orchestrations/'+result.json()['id'], ('ready','error'))
            self.assertEqual(ready['status'], 'ready', ready)
            first, second = ready['plan']['sections']
            body = lambda section: [e['quote'] for e in section['evidence'] if e['rule'] != 'skip']
            self.assertEqual(body(first), ['Скорость 20 страниц в минуту.'])
            self.assertEqual(body(second), ['Скорость вращения проверяют при обслуживании фильтра раз в месяц.'])

    def test_rewritten_fragment_does_not_repeat_its_source_heading(self):
        source = remake(SRC, [heading('Резервное копирование'), paragraph('Копирование выполняется в 23:00.')])
        generated, contexts = [], []
        def chat(svc, system, content):
            value = json.loads(content)
            if 'documents' in value:
                return json.dumps(dict(mode='compose', title='Памятка', sections=[
                    dict(title='Копирование', queries=['Резервное копирование'])]))
            if 'fragments' in value:
                return routes(value, lambda f: ('custom', 'Укажи время 22:00') if '23:00' in f['quote'] else ('direct', ''))
            if 'candidate' in value:
                return '{"ok":true,"issues":[]}'
            generated.append(value['source'])
            contexts.extend(value.get('reference_context', []))
            return value['source'].replace('23:00', '22:00')
        with tempfile.TemporaryDirectory() as folder, mock.patch('docflow.server.Storage.queue_index'), mock.patch('docflow.retrieval.vectors', side_effect=RuntimeError('offline')), mock.patch.object(Service, 'chat', chat), TestClient(app_factory(folder)) as c:
            ident = self.upload(c, 'backup.docx', source)
            cfg = {'base':'http://localhost/v1', 'model':'mock'}
            result = c.post('/api/orchestrations', json={'sources':[ident], 'request':'Памятка: время копирования 22:00', 'service':cfg})
            path = '/api/orchestrations/' + result.json()['id']
            ready = self.wait(c, path, ('ready','error'))
            self.assertEqual(ready['status'], 'ready', ready)
            self.assertEqual([e['rule'] for e in ready['plan']['sections'][0]['evidence']], ['custom'])
            job = c.post(path+'/run', json={'service':cfg}).json()['id']
            finished = self.wait(c, path, ('done','error'))
            self.assertEqual(finished['status'], 'done', finished)
            self.assertEqual(generated, ['Копирование выполняется в 23:00.'])
            self.assertTrue(any(ref.get('heading') == 'Резервное копирование' for ref in contexts))
            paragraphs = [text(p) for p in Word(c.get('/api/jobs/'+job+'/file').content).body.iter(w('p'))]
            self.assertLessEqual(paragraphs.count('Резервное копирование'), 1, paragraphs)
            self.assertIn('Копирование выполняется в 22:00.', paragraphs)

    def test_full_copy_uppercase_keeps_all_selected_text_and_tables_without_llm(self):
        table=E.Element(w('tbl'))
        E.SubElement(E.SubElement(table,w('tr')),w('tc')).append(paragraph('Значение 12 Вт'))
        first=remake(SRC,[paragraph('Первый источник ALFA-731'),table])
        second=remake(SRC,[paragraph('Второй источник BRAVO-964')])
        with tempfile.TemporaryDirectory() as folder, mock.patch('docflow.server.Storage.queue_index'), TestClient(app_factory(folder)) as c:
            ids=[self.upload(c,'A.docx',first),self.upload(c,'B.docx',second)]
            with mock.patch.object(Service,'chat',side_effect=AssertionError('No model needed')):
                result=c.post('/api/orchestrations',json={'sources':ids,'mode':'copy_full','request':'Сделай всё капсом, перенеси полностью'})
                path='/api/orchestrations/'+result.json()['id']
                self.assertEqual(self.wait(c,path,('ready','error'))['status'],'ready')
                job=c.post(path+'/run',json={}).json()['id']
                self.assertEqual(self.wait(c,path,('done','error'))['status'],'done')
                output=Word(c.get('/api/jobs/'+job+'/file').content)
                value=text(output.body)
                self.assertEqual(value,value.upper())
                for phrase in ('ПЕРВЫЙ ИСТОЧНИК ALFA-731','ВТОРОЙ ИСТОЧНИК BRAVO-964','ЗНАЧЕНИЕ 12 ВТ'):
                    self.assertIn(phrase,value)
                self.assertEqual(len(list(output.body.iter(w('tbl')))),1)

    def test_compose_direct_fragments_run_without_generator_settings(self):
        source = remake(SRC, [paragraph('Скорость 20 страниц в минуту.')])
        def chat(svc, system, content):
            value = json.loads(content)
            if 'documents' in value:
                return json.dumps(dict(mode='compose', title='Выдержка', sections=[
                    dict(title='Параметры', queries=['Скорость'])]))
            if 'fragments' in value:
                return routes(value, lambda f: ('direct', ''))
            raise AssertionError('Direct must not call generator or reviewer')
        with tempfile.TemporaryDirectory() as folder, mock.patch('docflow.server.Storage.queue_index'), mock.patch('docflow.retrieval.vectors', side_effect=RuntimeError('offline')), mock.patch.object(Service, 'chat', chat), TestClient(app_factory(folder)) as c:
            ident = self.upload(c, 'speed.docx', source)
            result = c.post('/api/orchestrations', json={'sources':[ident], 'request':'Перенеси сведения о скорости дословно',
                'service':{'base':'http://localhost/v1','model':'mock'}})
            path = '/api/orchestrations/' + result.json()['id']
            ready = self.wait(c, path, ('ready','error'))
            self.assertEqual(ready['status'], 'ready', ready)
            legacy = deepcopy(ready['plan'])
            legacy['sections'][0]['evidence'][0].pop('rule')
            with c.app.state.store.db() as db:
                db.execute('UPDATE orchestrations SET data=? WHERE id=?', (json.dumps(legacy), result.json()['id']))
            self.assertEqual(c.post(path+'/run', json={}).status_code, 409)
            with c.app.state.store.db() as db:
                db.execute('UPDATE orchestrations SET data=? WHERE id=?', (json.dumps(ready['plan']), result.json()['id']))
            response = c.post(path+'/run', json={})
            self.assertEqual(response.status_code, 202, response.text)
            job = response.json()['id']
            finished = self.wait(c, path, ('done','error'))
            self.assertEqual(finished['status'], 'done', finished)
            self.assertIn('Скорость 20 страниц в минуту.', text(Word(c.get('/api/jobs/'+job+'/file').content).body))
            audit = c.get('/api/jobs/'+job+'/audit').json()['fragments']
            self.assertEqual([r['status'] for r in audit], ['direct'])
            self.assertEqual(audit[0]['source_sha256'], audit[0]['output_sha256'])

    def test_fragment_routing_repairs_schema_but_does_not_retry_provider_errors(self):
        from docflow.orchestration_runs import route_fragments
        source = remake(SRC, [paragraph('Скорость 20 страниц в минуту.')])
        section = dict(title='Параметры', goal='', questions=[], evidence=[dict(
            source_id='s', source_revision='rev', item=0, head=-1,
            start=0, end=29, quote='Скорость 20 страниц в минуту.')])
        plan = dict(request='Перенеси дословно', scope='', subject='')
        svc = Service()
        for invalid in ('not JSON', '{"rule":"direct"}', '{"routes":[{"ids":[0],"rule":"all_direct"}]}',
                        '{"routes":[{"ids":[0],"rule":"custom","instruction":""}]}', '{"routes":[{"ids":[0,0],"rule":"direct"}]}',
                        '{"routes":[{"ids":[5],"rule":"direct"}]}'):
            with self.subTest(invalid=invalid), mock.patch.object(svc, 'chat', side_effect=[invalid, '{"routes":[{"ids":[0],"rule":"direct"}]}']):
                result = route_fragments({'s':source}, plan, deepcopy(section), svc)
                self.assertEqual(result[0]['rule'], 'direct')
                self.assertEqual(result[0]['quote'], 'Скорость 20 страниц в минуту.')
        with mock.patch.object(svc, 'chat', side_effect=ServiceError('HTTP 401')) as chat:
            with self.assertRaisesRegex(ServiceError, '401'):
                route_fragments({'s':source}, plan, deepcopy(section), svc)
            self.assertEqual(chat.call_count, 1)

    def test_direct_table_quote_is_not_lost_or_duplicated(self):
        for label in ('Скорость 20', 'Согласовано 20'):
            with self.subTest(label=label):
                table = E.Element(w('tbl'))
                E.SubElement(E.SubElement(table,w('tr')),w('tc')).append(paragraph(label))
                def chat(svc, system, content):
                    value = json.loads(content)
                    if 'documents' in value:
                        return json.dumps(dict(mode='compose', title='Выдержка', sections=[
                            dict(title='Данные', queries=[label])]))
                    if 'fragments' in value:
                        return routes(value, lambda f: ('direct', ''))
                    raise AssertionError('No generation for direct')
                with tempfile.TemporaryDirectory() as folder, mock.patch('docflow.server.Storage.queue_index'), mock.patch('docflow.retrieval.vectors', side_effect=RuntimeError('offline')), mock.patch.object(Service,'chat',chat), TestClient(app_factory(folder)) as c:
                    ident = self.upload(c,'table.docx',remake(SRC,[table]))
                    result = c.post('/api/orchestrations',json={'sources':[ident],'request':'Перенеси '+label,
                        'service':{'base':'http://localhost/v1','model':'mock'}})
                    path = '/api/orchestrations/'+result.json()['id']
                    ready = self.wait(c,path,('ready','error'))
                    self.assertEqual(ready['status'],'ready',ready)
                    self.assertTrue(ready['plan']['sections'][0]['evidence'])
                    job = c.post(path+'/run',json={}).json()['id']
                    done = self.wait(c,path,('done','error'))
                    self.assertEqual(done['status'],'done',done)
                    self.assertEqual(text(Word(c.get('/api/jobs/'+job+'/file').content).body).count(label),1)

    def test_long_evidence_routes_chunks_with_exact_source_offsets(self):
        from docflow.orchestration_runs import route_fragments
        quote = ('Параметр 20. '*600).rstrip()
        source = remake(SRC, [paragraph(quote)])
        section = dict(title='Параметры', goal='', questions=[], evidence=[dict(
            source_id='s', source_revision='rev', item=0, head=-1,
            start=0, end=len(quote), quote=quote)])
        def chat(svc, system, content):
            fragments = json.loads(content)['fragments']
            self.assertEqual(len(fragments), 2)
            self.assertTrue(all(len(f['quote']) <= 600 and f['truncated'] for f in fragments))
            return json.dumps(dict(routes=[dict(ids=[0], rule='direct'), dict(ids=[1], rule='custom', instruction='Упрости')]))
        with mock.patch.object(Service, 'chat', chat):
            routed = route_fragments({'s':source}, dict(request='Первая часть дословно, остальное упрости', scope='', subject=''), section, Service())
        self.assertEqual([e['rule'] for e in routed], ['direct','custom'])
        self.assertEqual(routed[0]['instruction'], '')
        self.assertEqual(routed[0]['start'], 0)
        self.assertEqual(routed[-1]['end'], len(quote))
        for fragment in routed:
            self.assertEqual(text(source.body[0])[fragment['start']:fragment['end']], fragment['quote'])

    def test_auto_copy_only_requested_document_from_three_sources(self):
        cfg={'base':'http://localhost/v1','model':'mock'}
        for selected in (0,1,2):
            with self.subTest(selected=selected), tempfile.TemporaryDirectory() as folder, mock.patch('docflow.server.Storage.queue_index'), TestClient(app_factory(folder)) as c:
                ids=[self.upload(c, name, remake(SRC,[paragraph(marker)])) for name,marker in
                     [('03_first.docx','FIRST_ONLY'),('02_second.docx','SECOND_ONLY'),('01_third.docx','THIRD_ONLY')]]
                calls=[]
                def chat(svc,system,content):
                    payload=json.loads(content);calls.append(payload)
                    self.assertIn('documents',payload,'Full copy must never call the generator')
                    self.assertEqual([payload['documents'][i]['position'] for i in ids],[1,2,3])
                    return json.dumps(dict(mode='copy_full',title='Один файл',scope='Только выбранный файл',source_ids=[ids[selected]]))
                with mock.patch.object(Service,'chat',chat):
                    result=c.post('/api/orchestrations',json={'sources':ids,'request':f'Перенеси документ номер {selected+1} полностью','service':cfg})
                    path='/api/orchestrations/'+result.json()['id']
                    ready=self.wait(c,path,('ready','error'))
                    self.assertEqual(ready['status'],'ready',ready)
                    plan=ready['plan']
                    self.assertEqual(plan['source_ids'],[ids[selected]])
                    self.assertEqual([s['id'] for s in plan['snapshots']],[ids[selected]])
                    self.assertEqual(len(plan['sections']),1)
                    job=c.post(path+'/run',json={}).json()['id']
                    done=self.wait(c,path,('done','error'));self.assertEqual(done['status'],'done',done)
                    output=text(Word(c.get('/api/jobs/'+job+'/file').content).body)
                    for index,marker in enumerate(('FIRST_ONLY','SECOND_ONLY','THIRD_ONLY')):
                        self.assertEqual(marker in output,index==selected)
                    audit=c.get('/api/jobs/'+job+'/audit').json()['fragments']
                    self.assertEqual({e['source_id'] for r in audit for e in r['evidence']},{ids[selected]})
                    self.assertEqual(len(calls),1)

    def test_auto_copy_requires_valid_explicit_source_ids(self):
        cfg={'base':'http://localhost/v1','model':'mock'}
        with tempfile.TemporaryDirectory() as folder,mock.patch('docflow.server.Storage.queue_index'),TestClient(app_factory(folder)) as c:
            ident=self.upload(c,'first.docx',remake(SRC,[paragraph('Первый')]))
            for selection in (None,[],['foreign'],[ident,ident]):
                with self.subTest(selection=selection):
                    proposed=dict(mode='copy_full',title='Первый файл',scope='Только первый')
                    if selection is not None:proposed['source_ids']=selection
                    with mock.patch.object(Service,'chat',return_value=json.dumps(proposed)) as chat:
                        result=c.post('/api/orchestrations',json={'sources':[ident],'request':'Перенеси первый документ полностью','service':cfg})
                        ready=self.wait(c,'/api/orchestrations/'+result.json()['id'],('ready','error'))
                        self.assertEqual(ready['status'],'error',ready)
                        self.assertEqual(chat.call_count,2)

    def test_old_copy_plan_without_explicit_selection_cannot_run(self):
        with tempfile.TemporaryDirectory() as folder,mock.patch('docflow.server.Storage.queue_index'),TestClient(app_factory(folder)) as c:
            ident=self.upload(c,'first.docx',remake(SRC,[paragraph('Первый')]))
            result=c.post('/api/orchestrations',json={'sources':[ident],'mode':'copy_full'})
            path='/api/orchestrations/'+result.json()['id']
            ready=self.wait(c,path,('ready','error'))
            old_plan=ready['plan'];old_plan.pop('source_ids',None)
            with c.app.state.store.db() as db:
                db.execute('UPDATE orchestrations SET data=? WHERE id=?',(json.dumps(old_plan),result.json()['id']))
            response=c.post(path+'/run',json={})
            self.assertEqual(response.status_code,409,response.text)

    def test_compose_figure_only_does_not_rewrite_or_duplicate_caption(self):
        figure = deepcopy(doc(SRC).groups[1][1].value[0])
        source = remake(SRC, [figure, paragraph('Рисунок 1 – Фотография оборудования')])
        proposed = dict(mode='compose', title='Фотографии', sections=[
            dict(title='Оборудование', queries=['Фотография оборудования'])])
        seen, calls = [], []
        def answer(svc, system, content):
            calls.append(system)
            value = json.loads(content)
            if 'fragments' in value:
                seen.extend(value['fragments'])
                return routes(value, lambda f: ('direct', ''))
            return json.dumps(proposed)
        with tempfile.TemporaryDirectory() as folder, mock.patch('docflow.server.Storage.queue_index'), mock.patch('docflow.retrieval.vectors', side_effect=RuntimeError('offline')), mock.patch.object(Service, 'chat', answer), TestClient(app_factory(folder)) as c:
            ident = self.upload(c, 'photo.docx', source)
            cfg = {'base':'http://localhost/v1', 'model':'mock'}
            result = c.post('/api/orchestrations', json={'sources':[ident], 'request':'Перенеси фотографию оборудования', 'service':cfg})
            path = '/api/orchestrations/'+result.json()['id']
            self.assertEqual(self.wait(c, path, ('ready','error'))['status'], 'ready')
            job = c.post(path+'/run', json={'service':cfg}).json()['id']
            self.assertEqual(self.wait(c, path, ('done','error'))['status'], 'done')
            output = Word(c.get('/api/jobs/'+job+'/file').content)
            self.assertEqual(len(list(output.body.iter(w('drawing')))), 1)
            self.assertEqual(text(output.body).count('Рисунок 1 – Фотография оборудования'), 1)
            # The planner and one router call; the router sees the caption as an object, never rewrites it.
            self.assertEqual(len(calls), 2)
            self.assertTrue(seen and all(f.get('object') == 'рисунок' for f in seen), seen)
            self.assertFalse(any('Пустой перенос' in warning for warning in c.get('/api/jobs/'+job+'/audit').json()['warnings']))

    def test_kept_caption_copies_table_whose_cells_were_skipped(self):
        # A model told «direct on the caption copies the object» keeps the caption and skips the cells.
        table = E.Element(w('tbl'))
        for values in [('Параметр', 'Значение'), ('Рабочее давление', '10')]:
            row = E.SubElement(table, w('tr'))
            for value in values:
                E.SubElement(row, w('tc')).append(paragraph(value))
        source = remake(SRC, [heading('Технические характеристики'), paragraph('Таблица 1 – Основные параметры'), table,
                              paragraph('Площадь площадки не менее 0,5 м.')])
        proposed = dict(mode='compose', title='Паспорт', sections=[dict(title='Характеристики', queries=['Рабочее давление', 'Основные параметры', 'Площадь площадки'])])
        seen = []
        def answer(svc, system, content):
            value = json.loads(content)
            if 'fragments' in value:
                seen.extend(value['fragments'])
                return routes(value, lambda f: ('direct', '') if f.get('object') or 'Площадь' in f['quote'] else ('skip', ''))
            return json.dumps(proposed)
        with tempfile.TemporaryDirectory() as folder, mock.patch('docflow.server.Storage.queue_index'), mock.patch('docflow.retrieval.vectors', side_effect=RuntimeError('offline')), mock.patch.object(Service, 'chat', answer), TestClient(app_factory(folder)) as c:
            ident = self.upload(c, 'passport.docx', source)
            cfg = {'base':'http://localhost/v1', 'model':'mock'}
            path = '/api/orchestrations/'+c.post('/api/orchestrations', json={'sources':[ident], 'request':'Паспорт', 'service':cfg}).json()['id']
            self.assertEqual(self.wait(c, path, ('ready','error'))['status'], 'ready')
            self.assertTrue(any(f.get('object') == 'таблица' for f in seen), seen)
            self.assertTrue(any(f['quote'] == '10' for f in seen), seen)  # cells were offered and skipped
            job = c.post(path+'/run', json={'service':cfg}).json()['id']
            self.assertEqual(self.wait(c, path, ('done','error'))['status'], 'done')
            output = Word(c.get('/api/jobs/'+job+'/file').content)
            tables = list(output.body.iter(w('tbl')))
            self.assertEqual(len(tables), 1)
            self.assertIn('Рабочее давление', text(tables[0]))
            lines = [text(p) for p in output.body if p.tag == w('p') and text(p)]
            self.assertEqual(lines.count('Таблица 1 – Основные параметры'), 1)
            self.assertFalse(any(line in ('10', 'Рабочее давление') for line in lines), lines)  # cells not repeated as text
            self.assertIn('Площадь площадки не менее 0,5 м.', lines)

    def test_router_can_drop_a_table_found_only_by_its_caption(self):
        table = E.Element(w('tbl'))
        for values in [('Параметр', 'Значение'), ('Давление', '10')]:
            row = E.SubElement(table, w('tr'))
            for value in values:
                E.SubElement(row, w('tc')).append(paragraph(value))
        source = remake(SRC, [heading('Коды'), paragraph('Код E04 означает засорение фильтра.'),
                              heading('Параметры'), paragraph('Таблица 1 – Коды и параметры'), table])
        proposed = dict(mode='compose', title='Коды', sections=[dict(title='Коды', queries=['Коды'])])
        def answer(svc, system, content):
            value = json.loads(content)
            if 'fragments' in value:
                return routes(value, lambda f: ('skip', '') if f.get('object') else ('direct', ''))
            return json.dumps(proposed)
        with tempfile.TemporaryDirectory() as folder, mock.patch('docflow.server.Storage.queue_index'), mock.patch('docflow.retrieval.vectors', side_effect=RuntimeError('offline')), mock.patch.object(Service, 'chat', answer), TestClient(app_factory(folder)) as c:
            ident = self.upload(c, 'codes.docx', source)
            cfg = {'base':'http://localhost/v1', 'model':'mock'}
            path = '/api/orchestrations/'+c.post('/api/orchestrations', json={'sources':[ident], 'request':'Коды', 'service':cfg}).json()['id']
            ready = self.wait(c, path, ('ready','error'))
            self.assertEqual(ready['status'], 'ready', ready)
            self.assertIn('Таблица 1 – Коды и параметры', [e['quote'] for e in ready['plan']['sections'][0]['evidence'] if e['rule'] == 'skip'])
            job = c.post(path+'/run', json={'service':cfg}).json()['id']
            self.assertEqual(self.wait(c, path, ('done','error'))['status'], 'done')
            output = Word(c.get('/api/jobs/'+job+'/file').content)
            self.assertIn('Код E04', text(output.body))
            self.assertEqual(len(list(output.body.iter(w('tbl')))), 0)
            self.assertNotIn('Таблица 1', text(output.body))

    def test_compose_direct_keeps_run_formatting(self):
        styled = paragraph('Внимание! Площадь 0,5 м')
        run = styled.find(w('r'))
        E.SubElement(E.SubElement(run, w('rPr')) if run.find(w('rPr')) is None else run.find(w('rPr')), w('b'))
        sup = E.SubElement(styled, w('r'))
        E.SubElement(E.SubElement(sup, w('rPr')), w('vertAlign'), {w('val'): 'superscript'})
        E.SubElement(sup, w('t')).text = '2'
        source = remake(SRC, [heading('Площадка'), styled])
        proposed = dict(mode='compose', title='Площадка', sections=[dict(title='Площадка', queries=['Площадь'])])
        def answer(svc, system, content):
            value = json.loads(content)
            if 'fragments' in value:
                return routes(value, lambda f: ('direct', ''))
            return json.dumps(proposed)
        with tempfile.TemporaryDirectory() as folder, mock.patch('docflow.server.Storage.queue_index'), mock.patch('docflow.retrieval.vectors', side_effect=RuntimeError('offline')), mock.patch.object(Service, 'chat', answer), TestClient(app_factory(folder)) as c:
            ident = self.upload(c, 'area.docx', source)
            cfg = {'base':'http://localhost/v1', 'model':'mock'}
            path = '/api/orchestrations/'+c.post('/api/orchestrations', json={'sources':[ident], 'request':'Площадь', 'service':cfg}).json()['id']
            self.assertEqual(self.wait(c, path, ('ready','error'))['status'], 'ready')
            job = c.post(path+'/run', json={'service':cfg}).json()['id']
            self.assertEqual(self.wait(c, path, ('done','error'))['status'], 'done')
            output = Word(c.get('/api/jobs/'+job+'/file').content)
            moved = next(p for p in output.body.iter(w('p')) if text(p).startswith('Внимание!'))
            self.assertEqual(text(moved), 'Внимание! Площадь 0,5 м2')
            self.assertIsNotNone(moved.find('.//'+w('b')))
            self.assertEqual(moved.find('.//'+w('vertAlign')).get(w('val')), 'superscript')

    def test_compose_copies_selected_objects_with_captions_and_image_parts(self):
        figure = deepcopy(doc(SRC).groups[1][1].value[0])
        table = E.Element(w('tbl'))
        for values in [('Параметр', 'Значение'), ('Скорость', '20')]:
            row = E.SubElement(table, w('tr'))
            for value in values:
                E.SubElement(row, w('tc')).append(paragraph(value))
        source = remake(SRC, [heading('Оборудование'),
            paragraph('Таблица 1 – Скорость оборудования'), table, figure,
            paragraph('Рисунок 1 – Скорость оборудования'),
            heading('Другой раздел'), deepcopy(figure), paragraph('Рисунок 2 – Другое')])
        proposed = dict(mode='compose', title='Документ', sections=[
            dict(title='Оборудование', queries=['Скорость'])])
        def chat(svc, system, content):
            value = json.loads(content)
            if 'documents' in value:
                return json.dumps(proposed)
            if 'fragments' in value:
                return routes(value, lambda f: ('custom', 'Подготовь фрагмент для раздела'))
            if 'candidate' in value:
                return '{"ok":true,"issues":[]}'
            return value['source']
        with tempfile.TemporaryDirectory() as folder, mock.patch('docflow.server.Storage.queue_index'), mock.patch('docflow.retrieval.vectors', side_effect=RuntimeError('offline')), mock.patch.object(Service, 'chat', chat), TestClient(app_factory(folder)) as c:
            ident = self.upload(c, 'objects.docx', source)
            cfg = {'base':'http://localhost/v1', 'model':'mock'}
            prepared = c.post('/api/orchestrations', json={'sources':[ident], 'request':'Перенеси сведения о скорости с таблицей и фотографией', 'service':cfg})
            self.assertEqual(prepared.status_code, 202, prepared.text)
            path = '/api/orchestrations/'+prepared.json()['id']
            self.assertEqual(self.wait(c, path, ('ready','error'))['status'], 'ready')
            job = c.post(path+'/run', json={'service':cfg}).json()['id']
            result = self.wait(c, path, ('done','error'))
            self.assertEqual(result['status'], 'done', result)
            output = Word(c.get('/api/jobs/'+job+'/file').content)
            self.assertEqual(len(list(output.body.iter(w('tbl')))), 1)
            self.assertEqual(len(list(output.body.iter(w('drawing')))), 1)
            for caption in ('Таблица 1 – Скорость оборудования', 'Рисунок 1 – Скорость оборудования'):
                self.assertEqual(text(output.body).count(caption), 1)
            self.assertNotIn('Рисунок 2', text(output.body))
            rels = {r.get('Id'):r for r in xml(output.parts[relfile(MAIN)])}
            for node in output.root.xpath('//*[@r:embed]', namespaces={'r':R}):
                part = resolve(MAIN, rels[node.get(q(R,'embed'))].get('Target'))
                self.assertTrue(output.parts[part].startswith(b'\x89PNG'))
            audit = c.get('/api/jobs/'+job+'/audit').json()['fragments']
            self.assertEqual({r['kind'] for r in audit if r.get('kind')}, {'table','figure'})
            for evidence in [e for record in audit for e in record['evidence']]:
                params = {k:evidence[k] for k in ('head','item','start','end','location','row','column') if k in evidence}
                params['revision'] = evidence['source_revision']
                actual = c.get('/api/docs/'+ident+'/evidence', params=params)
                self.assertEqual(actual.status_code, 200, actual.text)
                self.assertEqual(actual.json()['quote'], evidence['quote'])

    def wait(self, client, path, statuses):
        for _ in range(300):
            value = client.get(path).json()
            if value['status'] in statuses:
                return value
            time.sleep(.01)
        self.fail('Background operation did not finish: ' + str(value))

    def upload(self, client, name, document):
        result = client.post('/api/docs', files={'file': (name, document.bytes())})
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()['id']

    def copy_full(self, files):
        with tempfile.TemporaryDirectory() as folder, mock.patch('docflow.server.Storage.queue_index'), TestClient(app_factory(folder)) as c, \
                mock.patch.object(Service, 'chat', side_effect=AssertionError('Full copy must not call LLM')):
            ids = [self.upload(c, name, document) for name, document in files]
            path = '/api/orchestrations/' + c.post('/api/orchestrations', json={'sources': ids, 'mode': 'copy_full'}).json()['id']
            self.assertEqual(self.wait(c, path, ('ready', 'error'))['status'], 'ready')
            job = c.post(path + '/run', json={}).json()['id']
            self.assertEqual(self.wait(c, path, ('done', 'error'))['status'], 'done')
            return Word(c.get('/api/jobs/' + job + '/file').content), c.get('/api/jobs/' + job + '/audit').json()['warnings']

    def captioned(self, number, cell):
        table = E.Element(w('tbl'))
        E.SubElement(E.SubElement(E.SubElement(table, w('tr')), w('tc')), w('p')).append(paragraph(cell)[-1])
        return [paragraph('Таблица %s – Параметры' % number), table]

    def test_full_copy_of_one_file_has_no_file_name_heading(self):
        source = remake(SRC, [heading('Идентификация'), paragraph('Текст паспорта')])
        output, _ = self.copy_full([('01_Паспорт_КП-30_ред1.docx', source)])
        lines = [text(p) for p in output.body.iter(w('p')) if text(p)]
        self.assertFalse(any('Паспорт' in line or 'docx' in line for line in lines[1:]), lines)
        self.assertEqual(lines[1:3], ['Идентификация', 'Текст паспорта'])

    def test_full_copy_of_two_files_numbers_tables_through(self):
        first = remake(SRC, [heading('Параметры'), *self.captioned(1, 'Давление 8')])
        second = remake(SRC, [heading('Параметры'), *self.captioned(1, 'Давление 10'), *self.captioned(2, 'Масса 40')])
        output, warnings = self.copy_full([('01_Паспорт_КП-30_ред1.docx', first), ('02_Паспорт_КП-30_ред2.docx', second)])
        lines = [text(p) for p in output.body if p.tag == w('p') and text(p)]
        self.assertIn('Паспорт КП-30 ред1', lines)
        self.assertIn('Паспорт КП-30 ред2', lines)
        self.assertFalse(any('docx' in line for line in lines), lines)
        captions = [line for line in lines if line.startswith('Таблица')]
        self.assertEqual(captions, ['Таблица 1 – Параметры', 'Таблица 2 – Параметры', 'Таблица 3 – Параметры'])
        self.assertTrue(any('пронумерованы заново' in warning for warning in warnings), warnings)
        single, warnings = self.copy_full([('one.docx', first)])
        self.assertFalse(any('пронумерованы заново' in warning for warning in warnings), warnings)

    def test_renumber_captions_only_touches_real_captions(self):
        from docflow.word import renumber_captions
        split = paragraph('Таблица 1 – Коды')
        run = split.find(w('r'))
        tail = deepcopy(run)
        run.find(w('t')).text, tail.find(w('t')).text = 'Таблица ', '1 – Коды'
        split.append(tail)
        nodes = [*self.captioned(1, 'А'), paragraph('Таблица 1 – без таблицы ниже'), paragraph('Текст'),
                 split, self.captioned(1, 'Б')[1], *self.captioned('2.1', 'В')]
        body = E.Element(w('body'))
        body.extend(nodes)
        self.assertEqual(renumber_captions(body), 1)
        self.assertEqual([text(p) for p in body if p.tag == w('p')],
                         ['Таблица 1 – Параметры', 'Таблица 1 – без таблицы ниже', 'Текст', 'Таблица 2 – Коды', 'Таблица 2.1 – Параметры'])

    def test_full_copy_includes_preamble_no_heading_and_table_with_provenance(self):
        table = E.Element(w('tbl'))
        E.SubElement(E.SubElement(E.SubElement(table, w('tr')), w('tc')), w('p')).append(paragraph('Ячейка 42')[-1])
        first = remake(SRC, [paragraph('Преамбула'), heading('Первый'), paragraph('Основной текст'), table])
        second = remake(SRC, [paragraph('Файл без заголовков')])
        with tempfile.TemporaryDirectory() as folder, mock.patch('docflow.server.Storage.queue_index'), TestClient(app_factory(folder)) as c:
            ids = [self.upload(c, 'one.docx', first), self.upload(c, 'two.docx', second)]
            with mock.patch.object(Service, 'chat', side_effect=AssertionError('Full copy must not call LLM')):
                r = c.post('/api/orchestrations', json={'sources': ids, 'mode': 'copy_full', 'request': 'Перенести полностью'})
                self.assertEqual(r.status_code, 202, r.text)
                path = '/api/orchestrations/' + r.json()['id']
                ready = self.wait(c, path, ('ready', 'error'))
                self.assertEqual(ready['status'], 'ready', ready)
                self.assertEqual(len(ready['plan']['snapshots']), 2)
                run = c.post(path + '/run', json={})
                self.assertEqual(run.status_code, 202, run.text)
                self.assertEqual(c.post(path + '/run', json={}).status_code, 409)
                job = run.json()['id']
                result = self.wait(c, path, ('done', 'error'))
                self.assertEqual(result['status'], 'done', result)
            output = Word(c.get('/api/jobs/' + job + '/file').content)
            value = text(output.body)
            for expected in ('Преамбула', 'Первый', 'Основной текст', 'Ячейка 42', 'Файл без заголовков'):
                self.assertIn(expected, value)
            self.assertLess(value.index('Преамбула'), value.index('Файл без заголовков'))
            audit = c.get('/api/jobs/' + job + '/audit').json()['fragments']
            evidence = [e for record in audit for e in record['evidence']]
            self.assertEqual({e['source_id'] for e in evidence}, set(ids))
            for e in evidence:
                params = dict(revision=e['source_revision'], head=e['head'], item=e['item'],
                              location=e['location'], start=e['start'], end=e['end'])
                r = c.get('/api/docs/' + e['source_id'] + '/evidence', params=params)
                self.assertEqual(r.status_code, 200, r.text)
                self.assertEqual(r.json()['quote'], e['quote'])
            c.cookies.clear()
            self.assertEqual(c.get(path).status_code, 404)
            self.assertEqual(c.post(path + '/run', json={}).status_code, 404)
            self.assertEqual(c.post('/api/orchestrations', json={'sources': ids, 'mode': 'copy_full'}).status_code, 404)

    def test_compose_uses_retrieval_and_keeps_source_revision(self):
        original = remake(SRC, [heading('М-120'), paragraph('М-120: скорость 20 страниц в минуту.')])
        cfg = {'base': 'http://localhost:9999/v1', 'model': 'mock', 'token': 'SECRET_NOT_PERSISTED'}
        calls = []

        def chat(service, system, content):
            payload = json.loads(content)
            calls.append(payload)
            if 'documents' in payload:
                return json.dumps(dict(mode='compose', title='Инструкция', scope='М-120', subject='М-120',
                    sections=[dict(title='Использование', goal='Указать скорость М-120', questions=['Скорость М-120'],
                                   queries=['Скорость М-120'], missing_data=[])]))
            if 'candidate' in payload:
                return '{"ok":true,"issues":[]}'
            if 'fragments' in payload:
                return routes(payload, lambda f: ('custom', 'Подготовь фрагмент для раздела'))
            return payload['source']

        with tempfile.TemporaryDirectory() as folder, mock.patch('docflow.server.Storage.queue_index'), mock.patch('docflow.retrieval.vectors', side_effect=RuntimeError('offline')), mock.patch.object(Service, 'chat', chat), TestClient(app_factory(folder)) as c:
            ident = self.upload(c, 'product.docx', original)
            r = c.post('/api/orchestrations', json={'sources': [ident], 'request': 'Инструкция М-120', 'service': cfg})
            self.assertEqual(r.status_code, 202, r.text)
            path = '/api/orchestrations/' + r.json()['id']
            ready = self.wait(c, path, ('ready', 'error'))
            self.assertEqual(ready['status'], 'ready', ready)
            self.assertTrue(ready['plan']['sections'][0]['evidence'])
            changed = remake(SRC, [heading('М-120'), paragraph('НОВАЯ версия 99.')])
            with c.app.state.store.db() as db:
                db.execute('INSERT INTO drafts VALUES(?,?,?,?,?)', (ident, 1, changed.bytes(), 'tester', time.time()))
                persisted = db.execute('SELECT data FROM orchestrations').fetchone()[0]
                self.assertNotIn(cfg['token'], persisted)
            job = c.post(path + '/run', json={'service': cfg}).json()['id']
            finished = self.wait(c, path, ('done', 'error'))
            self.assertEqual(finished['status'], 'done', finished)
            output = text(Word(c.get('/api/jobs/' + job + '/file').content).body)
            self.assertIn('20 страниц', output)
            self.assertNotIn('НОВАЯ', output)
            self.assertEqual(sum('documents' in p for p in calls), 1)

    def test_no_evidence_is_explicit_and_never_sent_to_generator(self):
        source = remake(SRC, [paragraph('Принтер М-120 Pro: скорость 26 страниц.')])
        plan = dict(mode='compose', title='Руководство', scope='', subject='М-120', sections=[
            dict(title='Скорость', goal='Скорость М-120', queries=['Скорость М-120'])])
        with tempfile.TemporaryDirectory() as folder, mock.patch('docflow.server.Storage.queue_index'), mock.patch('docflow.retrieval.vectors', side_effect=RuntimeError('offline')), mock.patch.object(Service, 'chat', return_value=json.dumps(plan)) as chat, TestClient(app_factory(folder)) as c:
            ident = self.upload(c, 'pro.docx', source)
            r = c.post('/api/orchestrations', json={'sources': [ident], 'request': 'Руководство М-120', 'service': {'base': 'http://localhost/v1', 'model': 'mock'}})
            self.assertEqual(r.status_code, 202, r.text)
            path = '/api/orchestrations/' + r.json()['id']
            ready = self.wait(c, path, ('ready', 'error'))
            self.assertEqual(ready['status'], 'ready', ready)
            self.assertTrue(ready['plan']['sections'][0]['missing_data'])
            self.assertEqual(ready['plan']['sections'][0]['evidence'], [])
            result = c.post(path + '/run', json={})
            self.assertEqual(result.status_code, 409, result.text)
            self.assertEqual(chat.call_count, 1)

    def test_planner_repairs_schema_once_but_does_not_retry_provider_failure(self):
        cfg = {'base': 'http://localhost/v1', 'model': 'mock'}
        with tempfile.TemporaryDirectory() as folder, mock.patch('docflow.server.Storage.queue_index'), TestClient(app_factory(folder)) as c:
            ident = self.upload(c, 'plain.docx', remake(SRC, [paragraph('Факты')]))
            self.assertEqual(c.post('/api/orchestrations',json={'sources':[ident],'subject':'М-120'}).status_code,400)
            for responses, expected_calls in [(['{"sections":[]}']*2, 2), (ServiceError('HTTP 401'), 1)]:
                with mock.patch.object(Service, 'chat', side_effect=responses) as chat:
                    result = c.post('/api/orchestrations', json={'sources': [ident], 'request': 'Подготовить документ', 'service': cfg}).json()
                    failed = self.wait(c, '/api/orchestrations/'+result['id'], ('ready', 'error'))
                    self.assertEqual(failed['status'], 'error', failed)
                    self.assertEqual(chat.call_count, expected_calls)

    def test_table_citations_and_overlapping_windows_resolve_to_exact_original(self):
        from docflow.orchestration_runs import resolve_hit, select_evidence
        from docflow.retrieval import windows
        table = E.Element(w('tbl'))
        for value in ('Строка один', 'Строка два'):
            cell = E.SubElement(E.SubElement(table, w('tr')), w('tc'))
            cell.append(paragraph(value))
        source = remake(SRC, [paragraph(' '.join(['Скорость']*100)), table])
        hits = [dict(chunk, id=str(i), doc_id='s', revision='rev') for i,chunk in enumerate(windows(source))]
        selected = select_evidence({'s': source}, hits)
        paragraphs = [e for e in selected if e['item']==0]
        self.assertEqual(len(paragraphs), 1)
        self.assertEqual(paragraphs[0]['quote'], text(source.body[0]))
        rows = [resolve_hit(source,h) for h in hits if h['item']==1]
        self.assertEqual([r['row'] for r in rows], [0,1])
        self.assertEqual(rows[1]['quote'], 'Строка два')

    def test_restart_preserves_ready_plan_and_reconciles_completed_job(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch('docflow.server.Storage.queue_index'):
            with TestClient(app_factory(folder)) as c:
                source = self.upload(c, 'source.docx', remake(SRC, [paragraph('Исходник')]))
                ident = c.post('/api/orchestrations', json={'sources':[source], 'mode':'copy_full'}).json()['id']
                path = '/api/orchestrations/'+ident
                self.assertEqual(self.wait(c,path,('ready','error'))['status'],'ready')
                job = c.post(path+'/run',json={}).json()['id']
                self.assertEqual(self.wait(c,path,('done','error'))['status'],'done')
                with c.app.state.store.db() as db:
                    db.execute("UPDATE orchestrations SET status='running' WHERE id=?",(ident,))
                    db.execute("INSERT INTO orchestrations VALUES('interrupted','alice',?,'planning','В очереди',?,'',NULL)", (time.time(),json.dumps({'snapshots':[]})))
            store=Storage(folder,1,30)
            try:
                with store.db() as db:
                    self.assertEqual(db.execute('SELECT status FROM orchestrations WHERE id=?',(ident,)).fetchone()[0],'done')
                    self.assertEqual(db.execute("SELECT status FROM orchestrations WHERE id='interrupted'").fetchone()[0],'error')
                    self.assertEqual(db.execute('SELECT status FROM jobs WHERE id=?',(job,)).fetchone()[0],'done')
            finally:
                store.close()

    def test_table_generation_includes_verified_labels_units_and_cell_provenance(self):
        table=E.Element(w('tbl'))
        for values in [('Модель','Скорость, стр/мин','Масса, кг'),('М-120','20','5')]:
            row=E.SubElement(table,w('tr'))
            for value in values:
                E.SubElement(row,w('tc')).append(paragraph(value))
        source=remake(SRC,[heading('М-120'),table])
        payloads=[]
        proposed=dict(mode='compose',title='Параметры М-120',subject='М-120',sections=[dict(title='Скорость',queries=['Скорость М-120'])])
        def chat(svc,system,content):
            value=json.loads(content)
            if 'documents' in value:return json.dumps(proposed)
            if 'fragments' in value:return routes(value, lambda f: ('custom', 'Подготовь фрагмент для раздела'))
            if 'candidate' in value:return '{"ok":true,"issues":[]}'
            payloads.append(value)
            return value['source']
        with tempfile.TemporaryDirectory() as folder,mock.patch('docflow.server.Storage.queue_index'),mock.patch('docflow.retrieval.vectors',side_effect=RuntimeError('offline')),mock.patch.object(Service,'chat',chat),TestClient(app_factory(folder)) as c:
            ident=self.upload(c,'table.docx',source)
            cfg={'base':'http://localhost/v1','model':'mock'}
            result=c.post('/api/orchestrations',json={'sources':[ident],'request':'Скорость М-120','service':cfg}).json()
            path='/api/orchestrations/'+result['id']
            self.assertEqual(self.wait(c,path,('ready','error'))['status'],'ready')
            job=c.post(path+'/run',json={'service':cfg}).json()['id']
            self.assertEqual(self.wait(c,path,('done','error'))['status'],'done')
            self.assertTrue(any('Скорость, стр/мин' in payload['source'] for payload in payloads))
            self.assertTrue(any(ref.get('column_header')=='Скорость, стр/мин' and ref['quote']=='20' for payload in payloads for ref in payload['reference_context']))
            audit=c.get('/api/jobs/'+job+'/audit').json()['fragments']
            for evidence in [e for record in audit for e in record['evidence']]:
                params={k:evidence[k] for k in ('head','item','start','end','location','row','column') if k in evidence}
                params['revision']=evidence['source_revision']
                actual=c.get('/api/docs/'+ident+'/evidence',params=params)
                self.assertEqual(actual.status_code,200,actual.text)
                self.assertEqual(actual.json()['quote'],evidence['quote'])

    def test_sections_generate_in_parallel_through_existing_build(self):
        proposed=dict(mode='compose',title='Документ',sections=[dict(title=t,queries=[q]) for t,q in (('Первый','Скорость'),('Второй','Масса'))])
        current=peak=0
        lock=Lock()
        def chat(svc,system,content):
            nonlocal current,peak
            value=json.loads(content)
            if 'documents' in value:return json.dumps(proposed)
            if 'fragments' in value:return routes(value, lambda f: ('custom', 'Подготовь фрагмент для раздела'))
            if 'candidate' in value:return '{"ok":true,"issues":[]}'
            self.assertLessEqual(len(value['source']),6000)
            with lock:
                current+=1;peak=max(peak,current)
            time.sleep(.05)
            with lock:current-=1
            return value['source']
        with tempfile.TemporaryDirectory() as folder,mock.patch('docflow.server.Storage.queue_index'),mock.patch('docflow.retrieval.vectors',side_effect=RuntimeError('offline')),mock.patch.object(Service,'chat',chat),TestClient(app_factory(folder)) as c:
            source=self.upload(c,'source.docx',remake(SRC,[paragraph('Скорость 20 страниц в минуту.'),paragraph('Масса 5 кг.')]))
            cfg={'base':'http://localhost/v1','model':'mock'}
            result=c.post('/api/orchestrations',json={'sources':[source],'request':'Подготовить документ','service':cfg}).json()
            path='/api/orchestrations/'+result['id']
            self.assertEqual(self.wait(c,path,('ready','error'))['status'],'ready')
            c.post(path+'/run',json={'service':cfg})
            self.assertEqual(self.wait(c,path,('done','error'))['status'],'done')
            self.assertGreater(peak,1)

    def test_reader_cannot_run_and_revoked_editor_cannot_publish(self):
        from docflow.pipeline import build
        entered,release=Event(),Event()
        def paused(*args,**kwargs):
            entered.set()
            if not release.wait(5):raise ValueError('Test timed out')
            return build(*args,**kwargs)
        with tempfile.TemporaryDirectory() as folder,mock.patch('docflow.server.Storage.queue_index'),TestClient(app_factory(folder)) as c:
            c.post('/api/auth/register',json={'login':'owner','password':'long-password'})
            project=c.post('/api/projects',json={'name':'Проект'}).json()['id']
            owner=dict(c.cookies)
            source=self.upload(c,'source.docx',remake(SRC,[paragraph('Исходные сведения')]))
            c.post('/api/auth/register',json={'login':'editor','password':'long-password'})
            editor=dict(c.cookies)
            def switch(cookies):
                c.cookies.clear();c.cookies.update(cookies)
            switch(owner)
            c.put('/api/projects/'+project+'/members/editor',json={'role':'reader'})
            switch(editor);c.post('/api/projects/'+project+'/select')
            body={'sources':[source],'mode':'copy_full'}
            self.assertEqual(c.post('/api/orchestrations',json=body).status_code,403)
            switch(owner);c.put('/api/projects/'+project+'/members/editor',json={'role':'editor'})
            switch(editor)
            result=c.post('/api/orchestrations',json=body)
            self.assertEqual(result.status_code,202,result.text)
            path='/api/orchestrations/'+result.json()['id']
            self.assertEqual(self.wait(c,path,('ready','error'))['status'],'ready')
            with mock.patch('docflow.orchestration_runs.build',side_effect=paused):
                try:
                    result=c.post(path+'/run',json={})
                    self.assertEqual(result.status_code,202,result.text)
                    job=result.json()['id']
                    self.assertTrue(entered.wait(2))
                    switch(owner)
                    self.assertEqual(c.delete('/api/projects/'+project+'/members/editor').status_code,200)
                finally:release.set()
                self.assertEqual(self.wait(c,path,('done','error'))['status'],'error')
                self.assertFalse((c.app.state.store.root/(job+'.out')).exists())
            switch(editor)
            self.assertEqual(c.get(path).status_code,403)


class ObjectOwnersTests(TestCase):
    """A found table is copied once, in the section that routed its cells, not again for a caption hit."""
    def setUp(self):
        table = E.Element(w('tbl'))
        for values in [('Параметр', 'Значение'), ('Давление', '10')]:
            row = E.SubElement(table, w('tr'))
            for value in values:
                E.SubElement(row, w('tc')).append(paragraph(value))
        self.source = remake(SRC, [heading('Параметры'), paragraph('Таблица 1 – Параметры насоса'), table,
                                   paragraph('Насос работает тихо.')])

    def owners(self, *sections):
        from docflow.orchestration_runs import object_owners
        return object_owners({'s': self.source}, [dict(evidence=[dict(source_id='s', item=i, rule=r) for i, r in s]) for s in sections])

    def test_caption_hit_does_not_copy_a_table_routed_elsewhere(self):
        self.assertEqual(self.owners([(1, 'direct')], [(2, 'direct'), (2, 'direct')]), {('s', 1): 1})
        self.assertEqual(self.owners([(2, 'custom'), (1, 'direct')], [(1, 'direct')]), {('s', 1): 0})

    def test_caption_only_and_skipped_tables(self):
        self.assertEqual(self.owners([(3, 'direct')], [(1, 'direct')]), {('s', 1): 1})
        # The caption stands for the table: direct on it keeps the table, skip on it and every cell drops it.
        self.assertEqual(self.owners([(1, 'direct'), (2, 'skip')]), {('s', 1): 0})
        self.assertEqual(self.owners([(1, 'skip'), (2, 'skip')]), {('s', 1): None})
        self.assertEqual(self.owners([(1, 'skip'), (2, 'direct')]), {('s', 1): 0})
        self.assertEqual(self.owners([(2, 'skip')], [(1, 'direct')]), {('s', 1): 1})


class UppercaseRequestTests(TestCase):
    def test_negation_is_respected(self):
        from docflow.orchestration_runs import wants_uppercase
        for request in ['перенеси весь текст капсом', 'СДЕЛАЙ ВСЁ КАПСОМ', 'в верхнем регистре',
                        'заглавными буквами', 'не трогай таблицы, текст капсом']:
            self.assertTrue(wants_uppercase(request), request)
        for request in ['перенеси документ полностью, НЕ капсом', 'без капса', 'не в верхнем регистре',
                        'заголовки обычные, текст НЕ капсом', 'перенеси полностью']:
            self.assertFalse(wants_uppercase(request), request)
