"""Manual browser smoke check against an isolated running server."""
import os
import time
from pathlib import Path
from playwright.sync_api import sync_playwright


if __name__ == '__main__':
    errors=[]
    with sync_playwright() as p:
        browser=p.chromium.launch(executable_path=r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',headless=True)
        page=browser.new_page(viewport={'width':1500,'height':1000})
        page.on('pageerror',lambda error:errors.append(str(error)))
        page.goto(os.environ.get('DOCFLOW_TEST_URL','http://127.0.0.1:8876'))
        page.get_by_role('button',name='Открыть пример',exact=True).click()
        page.locator('.document-editor textarea').first.wait_for()
        field=page.locator('.document-editor textarea').nth(1)
        field.fill('Проверка сохранения в браузере')
        field.blur()
        page.get_by_text('Сохранено · версия',exact=False).wait_for()
        page.get_by_role('button',name='Сформировать документ',exact=True).click()
        page.locator('#resultsPanel').evaluate('(e) => e.open=true')
        page.get_by_role('button',name='Редактировать',exact=True).first.wait_for(timeout=30000)
        page.get_by_role('button',name='Редактировать',exact=True).first.click()
        page.locator('.document-editor button').filter(has_text='Источники').first.wait_for()
        page.locator('.document-editor button').filter(has_text='Источники').first.click()
        page.locator('#left .source-used').first.wait_for()
        page.locator('.document-editor .citations button').first.click()
        page.locator('#left .evidence-preview mark').wait_for()
        page.get_by_role('button',name='Пользователи и проекты',exact=True).click()
        page.get_by_label('Логин',exact=True).fill('smoke'+str(int(time.time())))
        page.get_by_label('Пароль',exact=True).fill('isolated-smoke-password')
        page.get_by_role('button',name='Создать учётную запись',exact=True).click()
        page.get_by_label('Название нового проекта',exact=True).fill('Проверка проекта')
        page.get_by_role('button',name='Создать проект',exact=True).click()
        page.get_by_role('button',name='Шаблон РЭ',exact=True).click()
        page.locator('.document-editor textarea').first.wait_for()
        assert not errors,errors
        screenshot=Path(__file__).resolve().parents[2]/'render_check'/'docflow-workspace-smoke.png'
        page.screenshot(path=str(screenshot),full_page=True)
        print('Browser smoke passed; screenshot:',screenshot)
        browser.close()
