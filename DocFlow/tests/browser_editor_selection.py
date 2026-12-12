"""Editor-first acceptance check with SuperDoc: links, new document, selection search, reload, assembly, provenance, restore."""
from playwright.sync_api import sync_playwright
from browser_support import launch, screenshot_path, server, wait_editor, editor_text, select_text, workspace


def replace_text(page, paragraphs):
    page.evaluate("""(paragraphs)=>{const editor=DocumentEditor.active.superdoc.activeEditor;
      editor.commands.selectAll();editor.commands.insertContent(paragraphs.map(p=>'<p>'+p+'</p>').join(''));}""", paragraphs)


if __name__=='__main__':
    with server() as base, sync_playwright() as p:
        browser=launch(p)
        page=browser.new_page(viewport={'width':1500,'height':1050})
        errors=[];queries=[]
        page.on('pageerror',lambda e:errors.append(str(e)))
        page.on('request',lambda r:queries.append(r.post_data_json) if r.url.endswith('/api/search') else None)
        page.on('dialog',lambda d:d.accept())
        page.goto(base)
        page.get_by_role('button',name='Открыть пример',exact=True).click()
        wait_editor(page)
        assert page.locator('.document-editor').bounding_box()['width']>page.locator('.board').bounding_box()['width']*.65
        # Section links: drag a source section onto the template.
        page.get_by_role('button',name='Связи разделов',exact=True).click()
        page.locator('#right .doc .row').first.wait_for()
        assert page.locator('#left .row[draggable=true]').count()>0
        previous_count=workspace(page,'links.length')
        page.locator('#left .doc').first.locator('.row').first.drag_to(page.locator('#right .doc .row').last)
        page.wait_for_function("(count)=>JSON.parse(localStorage.getItem('docflow.workspace')).links.length===count+1",arg=previous_count)
        page.get_by_role('button',name='Вернуться к документу',exact=True).click()
        wait_editor(page)
        # New document: write, save, search by selection.
        page.locator('.document-menu summary').click()
        page.get_by_role('button',name='Новый документ',exact=True).click()
        page.wait_for_function("DocumentEditor.active?.superdoc?.activeEditor?.state.doc.textContent.includes('Новый документ')")
        wait_editor(page)
        replace_text(page,['Редактор загружает файлы DOCX.','Каждый раздел начинается с заголовка.'])
        page.get_by_text('Есть изменения',exact=False).wait_for()
        page.get_by_role('button',name='Сохранить',exact=True).click()
        page.get_by_text('Сохранено · версия',exact=False).wait_for()
        selected=select_text(page,'Редактор загружает','с заголовка.')
        assert 'Редактор загружает' in selected and 'Каждый раздел' in selected,selected
        page.get_by_role('button',name='Найти в исходниках',exact=True).click()
        drawer=page.locator('.selection-sources')
        drawer.get_by_text('Найденные совпадения требуют сверки.',exact=True).wait_for(timeout=90000)
        assert queries[-1]['query']==selected,(queries,selected)
        assert len(queries[-1]['sources'])==2,queries[-1]
        assert drawer.locator('blockquote').count()>0,'Поиск не нашёл ни одной цитаты'
        drawer.get_by_role('button',name='Закрыть',exact=True).click()
        # Saved text survives a reload.
        replace_text(page,['Объединённый фрагмент.','Добавленный абзац.'])
        page.get_by_role('button',name='Сохранить',exact=True).click()
        page.get_by_text('Сохранено · версия',exact=False).wait_for()
        page.reload()
        wait_editor(page)
        assert 'Объединённый фрагмент.' in editor_text(page) and 'Добавленный абзац.' in editor_text(page),editor_text(page)
        # Choosing a version shows it read-only; «Восстановить» makes it current.
        page.get_by_label('История документа').select_option('1')
        page.get_by_text('Просмотр версии 1',exact=False).wait_for()
        wait_editor(page)
        assert 'Редактор загружает' in editor_text(page) and 'Объединённый' not in editor_text(page),editor_text(page)
        assert page.get_by_role('button',name='Сохранить',exact=True).is_disabled()
        page.get_by_label('История документа').select_option('2')
        page.get_by_text('Версия 2',exact=True).wait_for()
        wait_editor(page)
        assert 'Объединённый' in editor_text(page),editor_text(page)
        page.get_by_label('История документа').select_option('1')
        page.get_by_text('Просмотр версии 1',exact=False).wait_for()
        wait_editor(page)
        page.get_by_role('button',name='Восстановить',exact=True).click()
        page.get_by_text('Версия 3',exact=True).wait_for(timeout=30000)
        wait_editor(page)
        assert 'Редактор загружает' in editor_text(page) and 'Объединённый' not in editor_text(page),editor_text(page)
        # Assembly keeps provenance that opens the cited source text.
        previous=workspace(page)
        page.get_by_role('button',name='Открыть пример',exact=True).click()
        page.wait_for_function("(id)=>JSON.parse(localStorage.getItem('docflow.workspace')).target!==id",arg=previous)
        wait_editor(page)
        template=workspace(page)
        page.get_by_role('button',name='Сформировать документ',exact=True).click()
        page.wait_for_function("(id)=>JSON.parse(localStorage.getItem('docflow.workspace')).target!==id",arg=template,timeout=90000)
        wait_editor(page)
        page.get_by_role('button',name='Источники документа',exact=True).click()
        drawer.locator('blockquote').first.wait_for()
        drawer.locator('button:not(:text-is("Закрыть"))').first.click()
        page.locator('#left .evidence-preview mark').wait_for()
        assert page.locator('#left .evidence-preview mark').inner_text().strip()
        assert not errors,errors
        page.screenshot(path=str(screenshot_path('docflow-editor-primary.png')),full_page=True)
        print('PASS: links, new document, selection search, save and reload, restore, assembly provenance')
        browser.close()
