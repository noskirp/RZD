"""Browser smoke check: example, SuperDoc edit and save, assembly, document sources, account and project."""
import time
from playwright.sync_api import sync_playwright
from browser_support import launch, screenshot_path, server, wait_editor, editor_text, workspace


if __name__ == '__main__':
    errors=[]
    with server() as base, sync_playwright() as p:
        browser=launch(p)
        page=browser.new_page(viewport={'width':1500,'height':1000})
        page.on('pageerror',lambda error:errors.append(str(error)))
        page.goto(base)
        page.get_by_role('button',name='Открыть пример',exact=True).click()
        wait_editor(page)
        page.evaluate("""()=>{const editor=DocumentEditor.active.superdoc.activeEditor;
          editor.commands.setTextSelection({from:1,to:1});editor.commands.insertContent('Проверка сохранения ');}""")
        page.get_by_role('button',name='Сохранить',exact=True).click()
        page.get_by_text('Сохранено · версия',exact=False).wait_for()
        original=workspace(page)
        saved=page.request.get(base+'/api/docs/'+original+'/editor').json()
        assert saved['revision']>=1,saved
        page.get_by_role('button',name='Сформировать документ',exact=True).click()
        page.wait_for_function("(id)=>JSON.parse(localStorage.getItem('docflow.workspace')).target!==id",arg=original,timeout=60000)
        wait_editor(page)
        assert editor_text(page).strip(),'Собранный документ пуст'
        page.get_by_role('button',name='Источники документа',exact=True).click()
        page.locator('.selection-sources blockquote').first.wait_for()
        page.locator('.selection-sources button:not(:text-is("Закрыть"))').first.click()
        page.locator('#left .evidence-preview mark').wait_for()
        page.get_by_role('button',name='Пользователи и проекты',exact=True).click()
        page.get_by_label('Логин',exact=True).fill('smoke'+str(int(time.time())))
        page.get_by_label('Пароль',exact=True).fill('isolated-smoke-password')
        page.get_by_role('button',name='Создать учётную запись',exact=True).click()
        page.get_by_label('Название нового проекта',exact=True).fill('Проверка проекта')
        page.get_by_role('button',name='Создать проект',exact=True).click()
        page.wait_for_load_state('load')
        page.locator('.document-menu summary').click()
        page.get_by_role('button',name='Шаблон РЭ',exact=True).click()
        wait_editor(page)
        assert not errors,errors
        screenshot=screenshot_path('docflow-workspace-smoke.png')
        page.screenshot(path=str(screenshot),full_page=True)
        print('Browser smoke passed; screenshot:',screenshot)
        browser.close()
