"""Editor-first acceptance check against an isolated test server."""
import os
import sys
from pathlib import Path
from playwright.sync_api import sync_playwright


def select_blocks(page,ids=None):
    page.locator('.document-editor:not([aria-busy]) .document-paper').wait_for()
    page.locator('.document-paper').focus()
    return page.evaluate("""(ids)=>{
      const paper=document.querySelector('.document-paper');
      const rows=ids?ids.map(id=>[...paper.children].find(e=>e.dataset.blockId===id)):
        [...paper.children].filter(e=>e.contentEditable!=='false'&&e.textContent.trim()).slice(0,2);
      const first=rows[0],last=rows[rows.length-1];
      const range=document.createRange();range.setStart(first,0);range.setEnd(last,last.childNodes.length);
      const selection=window.getSelection();selection.removeAllRanges();selection.addRange(range);
      document.dispatchEvent(new Event('selectionchange'));return selection.toString().trim();
    }""",ids)


if __name__=='__main__':
    with sync_playwright() as p:
        browser=p.chromium.launch(executable_path=r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',headless=True)
        page=browser.new_page(viewport={'width':1500,'height':1050})
        errors=[];queries=[]
        saves=[]
        page.on('pageerror',lambda e:errors.append(str(e)))
        page.on('request',lambda r:queries.append(r.post_data_json) if r.url.endswith('/api/search') else None)
        page.on('request',lambda r:saves.append(r.post_data_json) if r.url.endswith('/editor/content') and r.method=='PUT' else None)
        page.on('dialog',lambda d:d.accept())
        base=os.environ.get('DOCFLOW_TEST_URL','http://127.0.0.1:8878')
        page.goto(base)
        page.get_by_role('button',name='Открыть пример',exact=True).click()
        paper=page.get_by_role('textbox',name='Итоговый документ',exact=True)
        paper.wait_for()
        assert page.locator('#right textarea').count()==0
        assert page.locator('.document-editor').bounding_box()['width']>page.locator('.board').bounding_box()['width']*.65
        page.get_by_role('button',name='Связи разделов',exact=True).click()
        page.locator('#right .doc .row').first.wait_for()
        assert page.locator('#left .row[draggable=true]').count()>0
        previous_count=page.evaluate("JSON.parse(localStorage.getItem('docflow.workspace')).links.length")
        page.locator('#left .doc').first.locator('.row').first.drag_to(page.locator('#right .doc .row').last)
        page.wait_for_function("(count)=>JSON.parse(localStorage.getItem('docflow.workspace')).links.length===count+1",arg=previous_count)
        page.get_by_role('button',name='Вернуться к документу',exact=True).click()
        paper.wait_for()
        page.locator('.document-menu summary').click()
        page.get_by_role('button',name='Новый документ',exact=True).click()
        page.wait_for_function("document.querySelector('.document-paper')?.textContent==='Новый документ'")
        paper.click()
        page.keyboard.press('Control+a')
        page.keyboard.type('Редактор загружает файлы DOCX.')
        page.keyboard.press('Enter')
        page.keyboard.type('Каждый раздел начинается с заголовка.')
        page.get_by_text('Сохранено · версия',exact=False).wait_for()
        selected=select_blocks(page)
        assert 'Редактор загружает' in selected and 'Каждый раздел' in selected,selected
        page.get_by_role('button',name='Найти в исходниках',exact=True).click()
        page.get_by_text('Найденные совпадения требуют сверки.',exact=False).wait_for(timeout=90000)
        assert queries[-1]['query']==selected,(queries,selected)
        assert len(queries[-1]['sources'])==2
        page.locator('.selection-sources').get_by_role('button',name='Закрыть',exact=True).click()
        select_blocks(page)
        page.keyboard.type('Объединённый фрагмент.')
        page.keyboard.press('Enter')
        page.keyboard.type('Добавленный абзац.')
        page.get_by_text('Сохранено · версия',exact=False).wait_for()
        page.reload()
        page.locator('.document-editor:not([aria-busy]) .document-paper').wait_for()
        assert 'Объединённый фрагмент.' in paper.inner_text(),paper.inner_text()
        assert 'Добавленный абзац.' in paper.inner_text(),paper.inner_text()
        previous=page.evaluate("JSON.parse(localStorage.getItem('docflow.workspace')).target")
        page.get_by_role('button',name='Открыть пример',exact=True).click()
        page.wait_for_function("(id)=>JSON.parse(localStorage.getItem('docflow.workspace')).target!==id",arg=previous)
        paper.wait_for()
        template=page.evaluate("JSON.parse(localStorage.getItem('docflow.workspace')).target")
        page.get_by_role('button',name='Сформировать документ',exact=True).click()
        page.wait_for_function("(id)=>JSON.parse(localStorage.getItem('docflow.workspace')).target!==id",arg=template,timeout=90000)
        paper.wait_for()
        target=page.evaluate("JSON.parse(localStorage.getItem('docflow.workspace')).target")
        state=page.request.get(base+'/api/docs/'+target+'/editor').json()
        entry=next(r for r in state['audit'] if r.get('text') and r.get('output_blocks'))
        select_blocks(page,[entry['output_blocks'][0]])
        page.get_by_role('button',name='Показать источники',exact=True).click()
        page.locator('#left .source-used').first.wait_for()
        page.locator('.selection-sources .evidence-card button').first.click()
        page.locator('#left .evidence-preview mark').wait_for()
        assert not errors,errors
        page.screenshot(path=str(Path(__file__).resolve().parents[2]/'render_check'/'docflow-editor-primary.png'),full_page=True)
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
        from docflow.word import Word,paragraph,w
        from lxml import etree as E
        fixture=Word((Path(__file__).resolve().parents[1]/'examples'/'Руководство.docx').read_bytes())
        for node in list(fixture.body):fixture.body.remove(node)
        first=paragraph('Alpha');run=first.find(w('r'))
        E.SubElement(run,w('br'));E.SubElement(run,w('t')).text='Beta'
        E.SubElement(run,w('tab'));E.SubElement(run,w('t')).text='Gamma'
        table=E.Element(w('tbl'));E.SubElement(E.SubElement(table,w('tr')),w('tc')).append(paragraph('Protected'))
        for node in [first,paragraph('Probe'),table,paragraph('After'),paragraph('Tail')]:fixture.body.append(node)
        previous=target
        page.locator('#inDst').set_input_files({'name':'whitespace.docx','mimeType':'application/vnd.openxmlformats-officedocument.wordprocessingml.document','buffer':fixture.bytes()})
        page.wait_for_function("(id)=>JSON.parse(localStorage.getItem('docflow.workspace')).target!==id",arg=previous)
        page.locator('.document-editor:not([aria-busy]) .document-paper').wait_for()
        page.locator('.document-paper > p').nth(1).click()
        page.keyboard.press('End');page.keyboard.type('!')
        page.get_by_text('Сохранено · версия',exact=False).wait_for()
        target=page.evaluate("JSON.parse(localStorage.getItem('docflow.workspace')).target")
        snapshot=page.request.get(base+'/api/docs/'+target+'/editor').json()
        assert snapshot['blocks'][0]['text']=='Alpha\nBeta\tGamma',snapshot['blocks'][0]
        page.evaluate("""()=>{
          const node=document.querySelector('.document-paper > [data-block-id="3"]');
          node.focus();const range=document.createRange();range.setStart(node,0);range.collapse(true);
          const s=window.getSelection();s.removeAllRanges();s.addRange(range);
        }""")
        page.keyboard.press('Backspace')
        assert page.locator('.document-paper > [data-protected]').count()==1
        select_blocks(page,['3','4'])
        page.keyboard.type('Merged!')
        page.keyboard.type('!')
        page.get_by_text('Сохранено · версия',exact=False).wait_for()
        merged=next(b for b in saves[-1]['blocks'] if 'Merged' in (b.get('text') or ''))
        assert {'3','4'}<=set(merged.get('parents',[])),merged
        assert not errors,errors
        print('PASS: primary editor, selection search/edit, reload, mapping, provenance, whitespace and protected objects')
        browser.close()
