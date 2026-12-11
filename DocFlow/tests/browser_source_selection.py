"""Three uploaded files, one requested file: actual UI and DOCX, mocked planner."""
import json
from pathlib import Path
import socket
import sys
import tempfile
from threading import Thread
import time
from unittest import mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import uvicorn
from playwright.sync_api import sync_playwright,expect
from docflow.ai import Service
from docflow.server import app_factory
from docflow.word import Word,paragraph,text
from test_pipeline import remake,SRC

def chat(service,system,content):
    payload=json.loads(content)
    assert 'documents' in payload,'Direct copy must not call generator'
    first=next(ident for ident,doc in payload['documents'].items() if doc['position']==1)
    return json.dumps(dict(mode='copy_full',title='Только первый документ',source_ids=[first],scope='Полный перенос только первого загруженного файла'))

if __name__=='__main__':
    with tempfile.TemporaryDirectory() as folder,mock.patch('docflow.embeddings.embed_document',return_value=[]),mock.patch.object(Service,'chat',chat):
        sock=socket.socket();sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        server=uvicorn.Server(uvicorn.Config(app_factory(folder),host='127.0.0.1',port=port,log_level='error'))
        thread=Thread(target=lambda:server.run(sockets=[sock]),daemon=True);thread.start()
        try:
            for _ in range(500):
                if server.started:break
                time.sleep(.01)
            with sync_playwright() as p:
                browser=p.chromium.launch(executable_path=r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',headless=True)
                page=browser.new_page(viewport={'width':1400,'height':1000});errors=[]
                page.on('pageerror',lambda error:errors.append(str(error)))
                page.on('response',lambda response:errors.append(str(response.status)+' '+response.url) if response.status>=500 else None)
                page.goto(f'http://127.0.0.1:{port}');page.wait_for_load_state('networkidle')
                names=['03_Первый.docx','02_Второй.docx','01_Третий.docx']
                markers=['FIRST_SELECTED','SECOND_EXCLUDED','THIRD_EXCLUDED']
                page.locator('#inSrc').set_input_files([dict(name=name,mimeType='application/vnd.openxmlformats-officedocument.wordprocessingml.document',buffer=remake(SRC,[paragraph(marker)]).bytes()) for name,marker in zip(names,markers)])
                expect(page.locator('#sourceCount')).to_have_text('3')
                page.locator('#config').click();page.locator('#base').fill('http://localhost/v1');page.locator('#model').fill('mock')
                page.locator('#settingsForm').get_by_role('button',name='Сохранить',exact=True).click()
                page.locator('#run').click();dialog=page.get_by_role('dialog',name='Подготовка документа')
                dialog.get_by_label('Что подготовить',exact=True).fill('перенеси первый документ полностью')
                dialog.get_by_role('button',name='Подготовить план',exact=True).click()
                build=dialog.get_by_role('button',name='Сформировать документ',exact=True)
                expect(build).to_be_enabled(timeout=20000)
                preview=dialog.locator('.orchestrator-preview')
                expect(preview).to_contain_text(names[0]);expect(preview).not_to_contain_text(names[1]);expect(preview).not_to_contain_text(names[2])
                page.screenshot(path=str(Path(__file__).resolve().parents[2]/'render_check/source-selection-fixed.png'),full_page=True)
                build.click()
                page.wait_for_function("DocumentEditor.active?.superdoc?.activeEditor?.state.doc.textContent.includes('FIRST_SELECTED')",timeout=30000)
                jobs=page.request.get(f'http://127.0.0.1:{port}/api/jobs').json()
                output=Word(page.request.get(f'http://127.0.0.1:{port}/api/jobs/'+jobs[0]['id']+'/file').body())
                assert markers[0] in text(output.body)
                assert all(marker not in text(output.body) for marker in markers[1:])
                assert not errors,errors
                print('PASS: request for first file selects only 03_Первый.docx; other two absent from preview and resulting DOCX')
                browser.close()
        finally:
            server.should_exit=True;thread.join(20);sock.close()
