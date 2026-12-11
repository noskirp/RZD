"""Check object previews against isolated local storage in a real browser."""
import json
from pathlib import Path
import socket
import sys
import tempfile
from threading import Thread
import time
from unittest import mock
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'DocFlow'))
import uvicorn
from playwright.sync_api import sync_playwright
from docflow.server import app_factory

results=[]
with tempfile.TemporaryDirectory() as folder, mock.patch('docflow.server.Storage.queue_index'):
    sock=socket.socket();sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    server=uvicorn.Server(uvicorn.Config(app_factory(folder),host='127.0.0.1',port=port,log_level='error'))
    thread=Thread(target=lambda:server.run(sockets=[sock]),daemon=True);thread.start()
    try:
        for _ in range(500):
            if server.started:break
            time.sleep(.01)
        assert server.started
        with sync_playwright() as p:
            browser=p.chromium.launch(executable_path=r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',headless=True)
            page=browser.new_page(viewport={'width':1450,'height':1000})
            errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
            base=f'http://127.0.0.1:{port}'
            page.goto(base);page.wait_for_load_state('networkidle')
            for name,expected in [('standard',1),('two_sources_same_rid',2),('photo_inside_table',1)]:
                path=ROOT/'render_check/object-audit'/(name+'.docx')
                uploaded=page.request.post(base+'/api/docs',multipart={'file':{'name':path.name,'mimeType':'application/vnd.openxmlformats-officedocument.wordprocessingml.document','buffer':path.read_bytes()}})
                assert uploaded.ok,uploaded.text()
                doc=uploaded.json()
                page.evaluate('''async (doc)=>{
                    document.querySelectorAll('.document-editor').forEach(e=>e.remove());
                    document.querySelector('#right').replaceChildren();
                    await DocumentEditor.show(doc,document.querySelector('#right'));
                }''',doc)
                page.wait_for_load_state('networkidle')
                page.wait_for_function("[...document.querySelectorAll('.document-paper img')].every(i=>i.complete)")
                visible=page.locator('.document-paper img').evaluate_all('(imgs)=>imgs.filter(i=>i.naturalWidth>0&&!i.hidden).length')
                results.append(dict(case=name,expected_visible_images=expected,visible_images=visible,status='PASS' if visible==expected else 'FAIL'))
                page.screenshot(path=str(ROOT/'render_check/object-audit'/(name+'-editor.png')),full_page=True)
            browser.close()
            assert not errors,errors
    finally:
        server.should_exit=True;thread.join(20);sock.close()
(ROOT/'render_check/object-audit/editor-results.json').write_text(json.dumps(results,indent=2),encoding='utf-8')
print(json.dumps(results,indent=2))
