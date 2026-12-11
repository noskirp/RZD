"""Manual browser smoke check against an isolated running server."""
import os
import time
from pathlib import Path
from playwright.sync_api import sync_playwright
from browser_editor_selection import select_blocks


if __name__ == '__main__':
    errors=[]
    with sync_playwright() as p:
        browser=p.chromium.launch(executable_path=r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',headless=True)
        page=browser.new_page(viewport={'width':1500,'height':1000})
        page.on('pageerror',lambda error:errors.append(str(error)))
        page.goto(os.environ.get('DOCFLOW_TEST_URL','http://127.0.0.1:8876'))
        page.get_by_role('button',name='Открыть пример',exact=True).click()
        page.locator('.document-editor:not([aria-busy]) .document-paper').wait_for()
        field=page.locator('.document-paper > p').first
        field.fill('Проверка сохранения в браузере')
        field.blur()
        page.get_by_text('Сохранено · версия',exact=False).wait_for()
        original=page.evaluate("JSON.parse(localStorage.getItem('docflow.workspace')).target")
        page.get_by_role('button',name='Сформировать документ',exact=True).click()
        page.wait_for_function("(id)=>JSON.parse(localStorage.getItem('docflow.workspace')).target!==id",arg=original,timeout=30000)
        target=page.evaluate("JSON.parse(localStorage.getItem('docflow.workspace')).target")
        state=page.request.get(page.url.rstrip('/')+'/api/docs/'+target+'/editor').json()
        source=next(r for r in state['audit'] if r.get('text'))
        select_blocks(page,[source['output_blocks'][0]])
        page.get_by_role('button',name='Показать источники',exact=True).click()
        page.locator('#left .source-used').first.wait_for()
        page.locator('.selection-sources .evidence-card button').first.click()
        page.locator('#left .evidence-preview mark').wait_for()
        page.get_by_role('button',name='Пользователи и проекты',exact=True).click()
        page.get_by_label('Логин',exact=True).fill('smoke'+str(int(time.time())))
        page.get_by_label('Пароль',exact=True).fill('isolated-smoke-password')
        page.get_by_role('button',name='Создать учётную запись',exact=True).click()
        page.get_by_label('Название нового проекта',exact=True).fill('Проверка проекта')
        page.get_by_role('button',name='Создать проект',exact=True).click()
        page.locator('.document-menu summary').click()
        page.get_by_role('button',name='Шаблон РЭ',exact=True).click()
        page.locator('.document-editor:not([aria-busy]) .document-paper').wait_for()
        assert not errors,errors
        screenshot=Path(__file__).resolve().parents[2]/'render_check'/'docflow-workspace-smoke.png'
        page.screenshot(path=str(screenshot),full_page=True)
        print('Browser smoke passed; screenshot:',screenshot)
        browser.close()
