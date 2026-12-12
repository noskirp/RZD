"""Workspace UX with the SuperDoc editor: document controls, source panel, search drawer, mobile layout."""
from playwright.sync_api import sync_playwright
from browser_support import launch, screenshot_path, server, wait_editor, select_text

if __name__ == '__main__':
    with server() as base, sync_playwright() as p:
        browser = launch(p)
        page = browser.new_page(viewport={'width': 1440, 'height': 900})
        errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.goto(base)
        page.get_by_role('button', name='Открыть пример', exact=True).click()
        wait_editor(page)
        assert page.get_by_text('Документ готов к сборке.', exact=True).is_visible()
        assert page.locator('.document-menu summary').is_visible()
        # Sources column folds away and comes back.
        page.get_by_role('button', name='Скрыть источники документов', exact=True).click()
        assert not page.locator('#left').is_visible()
        page.get_by_role('button', name='Показать источники документов', exact=True).click()
        assert page.locator('#left').is_visible()
        # Version history and restore are part of the editor controls.
        assert page.get_by_label('История документа').is_visible()
        assert page.get_by_role('button', name='Восстановить', exact=True).is_visible()
        # A source section opens its preview under the document list.
        page.locator('#left .row').first.click()
        page.locator('#left .source-preview').wait_for()
        assert page.locator('#left .doc').first.bounding_box()['y'] < page.locator('#left .source-preview').bounding_box()['y']
        # Search by selection opens the drawer, which closes again.
        page.get_by_role('button', name='Найти в исходниках', exact=True).click()
        drawer = page.locator('.selection-sources')
        drawer.get_by_text('Выделите текст в документе.', exact=True).wait_for()
        select_text(page, 'Руководство', 'редактора')
        page.get_by_role('button', name='Найти в исходниках', exact=True).click()
        drawer.get_by_text('Найденные совпадения требуют сверки.', exact=True).wait_for(timeout=60000)
        drawer.get_by_role('button', name='Закрыть', exact=True).click()
        assert not drawer.is_visible()
        page.screenshot(path=str(screenshot_path('docflow-workspace-ux.png')), full_page=True)
        # Mobile: no horizontal scroll, sources reachable.
        page.set_viewport_size({'width': 390, 'height': 844})
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        page.get_by_role('button', name='Показать источники документов', exact=True).click()
        page.locator('#left').wait_for(state='visible', timeout=5000)
        assert not errors, errors
        print('PASS: document controls, source navigation, search drawer and mobile workspace')
        browser.close()
