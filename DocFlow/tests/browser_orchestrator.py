"""Real browser + temporary app, with a local LLM double and no external API calls."""
import json
import socket
import sys
import tempfile
import time
from pathlib import Path
from threading import Thread
from unittest import mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import uvicorn
from playwright.sync_api import sync_playwright, expect
from docflow.ai import Service
from docflow.server import app_factory
from docflow.word import paragraph
from test_pipeline import remake, heading, SRC


def chat(service, system, content):
    value=json.loads(content)
    if 'documents' in value:
        return json.dumps(dict(mode='compose',title='Инструкция М-120',scope='Использование М-120',subject='М-120',sections=[
            dict(title='Использование',goal='Указать скорость М-120',questions=['Скорость М-120'],queries=['Скорость М-120'])]))
    if 'candidate' in value:
        return '{"ok":true,"issues":[]}'
    if 'fragments' in value:
        return json.dumps(dict(routes=[dict(ids=[f['id']], rule='custom' if '30' in f['quote'] else 'direct',
            instruction='Упрости формулировку' if '30' in f['quote'] else '') for f in value['fragments']]))
    return value['source']


if __name__=='__main__':
    with tempfile.TemporaryDirectory(prefix='docflow-orchestrator-') as folder, mock.patch('docflow.embeddings.embed_document',return_value=[]), mock.patch('docflow.retrieval.vectors',side_effect=RuntimeError('offline')), mock.patch.object(Service,'chat',chat):
        sock=socket.socket();sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        server=uvicorn.Server(uvicorn.Config(app_factory(folder),host='127.0.0.1',port=port,log_level='error'))
        thread=Thread(target=lambda:server.run(sockets=[sock]),daemon=True);thread.start()
        try:
            for _ in range(500):
                if server.started:break
                time.sleep(.01)
            assert server.started,'Temporary server failed to start'
            with sync_playwright() as p:
                browser=p.chromium.launch(executable_path=r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',headless=True)
                page=browser.new_page(viewport={'width':1400,'height':1000})
                errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
                page.goto(f'http://127.0.0.1:{port}')
                page.locator('#inSrc').set_input_files([
                    dict(name='Первый.docx',mimeType='application/vnd.openxmlformats-officedocument.wordprocessingml.document',buffer=remake(SRC,[paragraph('Преамбула первого файла'),heading('М-120'),paragraph('М-120: скорость 20 страниц в минуту.'),paragraph('М-120: скорость работы составляет 30 страниц в минуту.')]).bytes()),
                    dict(name='Второй.docx',mimeType='application/vnd.openxmlformats-officedocument.wordprocessingml.document',buffer=remake(SRC,[paragraph('Содержимое файла без заголовков')]).bytes())])
                expect(page.locator('#sourceCount')).to_have_text('2')
                page.locator('#run').click()
                dialog=page.get_by_role('dialog',name='Подготовка документа')
                dialog.get_by_label('Способ подготовки').select_option('copy_full')
                dialog.get_by_role('button',name='Подготовить план',exact=True).click()
                expect(dialog.get_by_role('button',name='Сформировать документ',exact=True)).to_be_enabled(timeout=20000)
                dialog.get_by_role('button',name='Открыть шаблон в редакторе',exact=True).click()
                expect(page.locator('.superdoc-canvas')).to_contain_text('Объединённый документ')
                page.locator('#run').click()
                dialog.get_by_text('Последние планы',exact=True).click()
                dialog.get_by_role('button',name='Объединённый документ · План готов',exact=True).click()
                dialog.get_by_role('button',name='Сформировать документ',exact=True).click()
                expect(page.locator('.superdoc-canvas')).to_contain_text('Преамбула первого файла',timeout=20000)
                expect(page.locator('.superdoc-canvas')).to_contain_text('Содержимое файла без заголовков')
                page.locator('#config').click();page.locator('#base').fill('http://localhost:9999/v1');page.locator('#model').fill('mock')
                page.locator('#settingsForm').get_by_role('button',name='Сохранить',exact=True).click()
                page.locator('#run').click()
                dialog.get_by_label('Что подготовить',exact=True).fill('Инструкция по использованию М-120')
                dialog.get_by_label('Точный товар или модель (необязательно)').fill('М-120')
                dialog.get_by_role('button',name='Подготовить план',exact=True).click()
                expect(dialog.get_by_role('button',name='Сформировать документ',exact=True)).to_be_enabled(timeout=20000)
                expect(dialog.locator('.orchestrator-preview')).to_contain_text('Найдено фрагментов:')
                dialog.get_by_text('Исходные выдержки',exact=True).click()
                expect(dialog.locator('.orchestrator-preview')).to_contain_text('Перенести без изменений')
                expect(dialog.locator('.orchestrator-preview')).to_contain_text('Преобразовать')
                expect(dialog.locator('.orchestrator-preview')).to_contain_text('Упрости формулировку')
                screenshot=Path(__file__).resolve().parents[2]/'render_check'/'docflow-fragment-routing.png'
                page.screenshot(path=str(screenshot),full_page=True)
                page.set_viewport_size({'width':390,'height':844})
                assert dialog.evaluate('(d)=>d.scrollWidth<=d.clientWidth+1'),'Dialog overflows on mobile'
                dialog.get_by_role('button',name='Сформировать документ',exact=True).click()
                expect(page.locator('.superdoc-canvas')).to_contain_text('Инструкция М-120',timeout=20000)
                expect(page.locator('.superdoc-canvas')).to_contain_text('20 страниц')
                page.reload()
                expect(page.locator('.superdoc-canvas')).to_contain_text('Инструкция М-120')
                assert not errors,errors
                browser.close()
                print('Orchestrator browser check passed (temporary data, mock LLM); screenshot:',screenshot)
        finally:
            server.should_exit=True;thread.join(20);sock.close()
