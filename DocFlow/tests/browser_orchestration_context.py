"""Check the two-level plan in a browser, without an LLM call."""
import json
from pathlib import Path
from playwright.sync_api import sync_playwright, expect


def main():
    plan = dict(mode='compose', title='Расширенный первый документ', scope='', source_ids=['first'],
        snapshots=[dict(id='first', name='Первый.docx')], warnings=[], template=dict(id='template'),
        context=[dict(source='first',heads=[0])], source_sections={'first':[dict(head=0,title='Характеристики')]},
        sections=[dict(title='Характеристики', goal='Расширить текст в 2 раза', missing_data=[],
            context=[dict(source='first',head=0,rule='custom',instruction='Расширить в 2 раза')], evidence=[
            dict(name='Первый.docx', rule='custom', quote=value, instruction='Расширить текст в 2 раза')
            for value in ('Исходный текст первого раздела.', 'Исходный текст второго раздела.')])])
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe', headless=True)
        page = browser.new_page()
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.route('http://docflow.test/**', lambda route: route.fulfill(content_type='text/html', body='<html><body></body></html>'))
        page.goto('http://docflow.test/')
        page.add_script_tag(path=str(Path(__file__).resolve().parents[1] / 'docflow/static/orchestration.js'))
        page.evaluate('''plan => {
            window.fetch = async (path, options) => {
                const data = options?.method === 'POST' ? {id:'plan'} : path.endsWith('/plan') ?
                    {id:'plan',status:'ready',step:'План готов',plan} : [];
                return new Response(JSON.stringify(data), {status:200});
            };
            DocumentOrchestrator.open({getSources:()=>[{id:'first'}], getService:()=>({}),
                request:'перенеси только первый документ, расширив его в 2 раза', flush:async()=>{}});
        }''', plan)
        dialog = page.get_by_role('dialog', name='Подготовка документа')
        expect(dialog.get_by_role('button', name='Сформировать документ', exact=True)).to_be_enabled()
        expect(dialog).to_contain_text('Подготовка по выбранным исходникам')
        dialog.get_by_text('Контекст 1 уровня', exact=True).click()
        dialog.get_by_text('Контекст 2 уровня', exact=True).click()
        expect(dialog).to_contain_text('Первый.docx · Характеристики')
        expect(dialog).to_contain_text('Преобразование · Расширить в 2 раза')
        expect(dialog).not_to_contain_text('Найдено фрагментов')
        expect(dialog).not_to_contain_text('NaN')
        expect(dialog).not_to_contain_text('Свести с другими фрагментами')
        assert not errors, errors
        browser.close()
    print(json.dumps(dict(orchestration_preview='passed', browser_errors=errors)))


if __name__ == '__main__':
    main()
