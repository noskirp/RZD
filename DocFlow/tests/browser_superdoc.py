"""Real SuperDoc, isolated server/storage, no mocked editor or external requests."""
import json
from pathlib import Path
import socket
import sys
import tempfile
from threading import Thread
import time
from unittest import mock
sys.path[:0]=[str(Path(__file__).resolve().parents[1])]
import uvicorn
from playwright.sync_api import sync_playwright
from docflow.server import app_factory
from docflow.word import Word, text, w
from docflow.pipeline import build
from docflow.ai import Service
from test_pipeline import doc, link, SRC, PARAMETERS, TEMPLATE

if __name__=='__main__':
    with tempfile.TemporaryDirectory() as folder, mock.patch('docflow.server.Storage.queue_index'):
        sock=socket.socket();sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        server=uvicorn.Server(uvicorn.Config(app_factory(folder),host='127.0.0.1',port=port,log_level='error'))
        thread=Thread(target=lambda:server.run(sockets=[sock]),daemon=True);thread.start()
        try:
            for _ in range(500):
                if server.started:break
                time.sleep(.01)
            base=f'http://127.0.0.1:{port}'
            with sync_playwright() as p:
                browser=p.chromium.launch(executable_path=r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',headless=True)
                page=browser.new_page(viewport={'width':1500,'height':1000})
                errors=[];external=[]
                page.on('pageerror',lambda e:errors.append(str(e)))
                page.on('request',lambda r:external.append(r.url) if not r.url.startswith((base,'blob:','data:')) else None)
                page.on('console',lambda msg:print('CONSOLE',msg.type,msg.text[:350],flush=True) if msg.type in ('error','warning') else None)
                page.goto(base)
                raw,_,_=build({'s':doc(SRC),'p':doc(PARAMETERS)},doc(TEMPLATE),[link(1),link(0,0,'p')],Service())
                page.locator('#inDst').set_input_files({'name':'editor-fixture.docx','mimeType':'application/vnd.openxmlformats-officedocument.wordprocessingml.document','buffer':raw})
                page.wait_for_function('DocumentEditor.active?.superdoc?.activeEditor && !document.querySelector(".superdoc-editor").hasAttribute("aria-busy")',timeout=30000)
                ident=page.evaluate("JSON.parse(localStorage.getItem('docflow.workspace')).target")
                uploaded=page.request.get(base+'/api/docs/'+ident).json()
                print('READY',flush=True)
                page.screenshot(path=str(Path(__file__).resolve().parents[2]/'render_check/superdoc-editor.png'),full_page=True)
                print('EDITOR',page.evaluate('''()=>({toolbar:document.querySelectorAll('.superdoc-toolbar button').length, editor:!!DocumentEditor.active.superdoc.activeEditor, images:document.querySelectorAll('.superdoc-canvas img').length})'''),flush=True)
                page.evaluate('''()=>{
                    const editor=DocumentEditor.active.superdoc.activeEditor;
                    editor.commands.setTextSelection({from:1,to:1});
                    editor.commands.insertContent('ПроверкаSuperDoc ');
                }''')
                page.get_by_role('button',name='Сохранить',exact=True).click()
                page.wait_for_function("document.querySelector('.superdoc-editor [role=status]').textContent.includes('Сохранено')",timeout=30000)
                url=base+'/api/docs/'+uploaded['id']+'/editor'
                output=Word(page.request.get(url+'/file').body())
                assert 'ПроверкаSuperDoc' in text(output.body),text(output.body)[:300]
                assert len(list(output.body.iter(w('tbl'))))==1
                assert len(list(output.body.iter(w('drawing'))))==1
                original_images={v for k,v in Word(raw).parts.items() if k.startswith('word/media/')}
                assert original_images <= set(output.parts.values()),'Embedded image bytes changed'
                print('SAVED text, table and image',flush=True)
                # Edit the actual table through SuperDoc's command pipeline.
                page.evaluate('''()=>{
                    const editor=DocumentEditor.active.superdoc.activeEditor;
                    let position=null;
                    editor.state.doc.descendants((node,pos)=>{if(position===null&&node.isText&&node.text.includes('Правило'))position=pos;});
                    if(position===null)throw Error('Table cell not found');
                    editor.commands.setTextSelection({from:position,to:position});
                    editor.commands.insertContent('CELL-EDIT ');
                }''')
                page.get_by_role('button',name='Сохранить',exact=True).click()
                page.wait_for_function("document.querySelector('.superdoc-editor [role=status]').textContent.includes('версия 2')",timeout=30000)
                output=Word(page.request.get(url+'/file').body())
                assert 'CELL-EDIT' in text(next(output.body.iter(w('tbl'))))
                # Reload the real application and reopen the saved server revision.
                page.reload()
                page.wait_for_load_state('networkidle')
                page.wait_for_function('DocumentEditor.active?.superdoc?.activeEditor && !document.querySelector(".superdoc-editor").hasAttribute("aria-busy")',timeout=30000)
                assert page.evaluate("DocumentEditor.active.superdoc.activeEditor.state.doc.textContent.includes('CELL-EDIT')")
                assert page.evaluate("DocumentEditor.active.superdoc.activeEditor.state.doc.textContent.includes('ПроверкаSuperDoc')")
                print('RELOADED edited text and table',flush=True)
                # Download comes from the actual editor export, not the original file.
                with page.expect_download() as downloaded:
                    page.get_by_role('button',name='Скачать DOCX',exact=True).click()
                downloaded.value.save_as(str(Path(folder)/'download.docx'))
                exported=Word((Path(folder)/'download.docx').read_bytes())
                assert 'CELL-EDIT' in text(exported.body)
                assert len(list(exported.body.iter(w('drawing'))))==1
                page.get_by_label('История документа').select_option('0')
                page.get_by_role('button',name='Восстановить',exact=True).click()
                page.wait_for_function("DocumentEditor.active?.superdoc?.activeEditor && !DocumentEditor.active.superdoc.activeEditor.state.doc.textContent.includes('CELL-EDIT')",timeout=30000)
                assert 'ПроверкаSuperDoc' not in text(Word(page.request.get(url+'/file').body()).body)
                print('EXPORTED DOCX and RESTORED revision 0',flush=True)
                # The actual project source is also opened and exported by the real editor.
                real_source=next(Path(__file__).resolve().parents[2].glob('01*.docx'))
                page.locator('#inDst').set_input_files(str(real_source))
                page.wait_for_function("DocumentEditor.active?.docId !== '"+ident+"' && DocumentEditor.active?.superdoc?.activeEditor && !document.querySelector('.superdoc-editor').hasAttribute('aria-busy')",timeout=30000)
                with page.expect_download() as downloaded_real:
                    page.get_by_role('button',name='Скачать DOCX',exact=True).click()
                downloaded_real.value.save_as(str(Path(folder)/'real.docx'))
                real_output=Word((Path(folder)/'real.docx').read_bytes())
                assert len(list(real_output.body.iter(w('tbl'))))==2
                assert len(list(real_output.body.iter(w('drawing'))))==1
                actual_original=Word(real_source.read_bytes())
                assert {v for k,v in actual_original.parts.items() if k.startswith('word/media/')} <= set(real_output.parts.values())
                page.screenshot(path=str(Path(__file__).resolve().parents[2]/'render_check/superdoc-real-source.png'),full_page=True)
                print('REAL SOURCE: 2 tables, 1 image, original image bytes preserved',flush=True)
                assert not errors,errors
                print('EXTERNAL',external,flush=True)
                browser.close()
        finally:
            server.should_exit=True;thread.join(20);sock.close()
