"""Browser checks for the document workspace UX against an isolated server."""
import os
from playwright.sync_api import sync_playwright

base = os.environ.get('DOCFLOW_TEST_URL', 'http://127.0.0.1:8879')
with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe', headless=True)
    page = browser.new_page(viewport={'width': 1440, 'height': 900})
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.goto(base)
    page.get_by_role('button', name='Открыть пример', exact=True).click()
    page.locator('.document-editor:not([aria-busy])').wait_for()
    assert page.get_by_text('Документ готов к сборке.', exact=True).is_visible()
    assert page.locator('.document-menu summary').is_visible()
    page.get_by_role('button', name='Скрыть источники документов', exact=True).click()
    assert not page.locator('#left').is_visible()
    page.get_by_role('button', name='Показать источники документов', exact=True).click()
    assert page.locator('#left').is_visible()
    page.locator('.document-history summary').click()
    assert page.get_by_label('История документа').is_visible()
    assert page.get_by_role('button', name='Восстановить', exact=True).is_visible()
    page.locator('.document-history summary').click()
    page.locator('#left .row').first.click()
    page.locator('#left .source-preview').wait_for()
    assert page.locator('#left .doc').first.bounding_box()['y'] < page.locator('#left .source-preview').bounding_box()['y']
    page.locator('.document-paper').evaluate("paper => {const r=document.createRange();r.selectNodeContents(paper.querySelector('p'));const s=getSelection();s.removeAllRanges();s.addRange(r);document.dispatchEvent(new Event('selectionchange'))}")
    assert page.locator('.selection-actions').is_visible()
    page.get_by_role('button', name='Найти в исходниках', exact=True).click()
    assert page.locator('.selection-sources').is_visible()
    page.locator('.selection-sources button').first.click()
    page.set_viewport_size({'width': 390, 'height': 844})
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    assert page.get_by_role('button', name='Показать источники документов', exact=True).is_visible()
    page.get_by_role('button', name='Показать источники документов', exact=True).click()
    assert page.locator('#left').is_visible()
    assert not errors, errors
    print('PASS: document controls, source navigation, evidence and mobile workspace')
    browser.close()

