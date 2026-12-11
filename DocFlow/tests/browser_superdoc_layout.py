"""Check centered page geometry and container bounds using real SuperDoc."""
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
from playwright.sync_api import sync_playwright
from docflow.server import app_factory

if __name__=='__main__':
    with tempfile.TemporaryDirectory() as folder,mock.patch('docflow.embeddings.embed_document',return_value=[]):
        sock=socket.socket();sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        server=uvicorn.Server(uvicorn.Config(app_factory(folder),host='127.0.0.1',port=port,log_level='error'))
        thread=Thread(target=lambda:server.run(sockets=[sock]),daemon=True);thread.start()
        failures=[]
        try:
            for _ in range(500):
                if server.started:break
                time.sleep(.01)
            with sync_playwright() as p:
                browser=p.chromium.launch(executable_path=r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',headless=True)
                page=browser.new_page(viewport={'width':1500,'height':1000})
                errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
                page.goto(f'http://127.0.0.1:{port}');page.wait_for_load_state('networkidle')
                page.locator('#inDst').set_input_files(str(Path(__file__).resolve().parents[1]/'examples/Руководство.docx'))
                page.wait_for_function('DocumentEditor.active?.superdoc?.activeEditor && !document.querySelector(".superdoc-editor").hasAttribute("aria-busy")',timeout=30000)
                for width in (1500,1100,800,390):
                    page.set_viewport_size({'width':width,'height':1000})
                    page.wait_for_timeout(500)
                    geometry=page.locator('.superdoc-canvas').evaluate('''root=>{
                      const page=root.querySelector('.superdoc-page')||root.querySelector('.sd-page')||root.querySelector('.super-editor');
                      const box=root.getBoundingClientRect(),p=page?.getBoundingClientRect();
                      const toolbar=document.querySelector('.superdoc-toolbar');
                      return {viewport:innerWidth,outerOverflow:document.documentElement.scrollWidth>innerWidth+1,toolbarOverflow:toolbar.scrollWidth>toolbar.clientWidth+1,canvas:{x:box.x,width:box.width,right:box.right},page:p?{x:p.x,width:p.width,right:p.right}:null};
                    }''')
                    print('GEOMETRY',width,json.dumps(geometry),flush=True)
                    if geometry['outerOverflow']:failures.append(str(width)+': application overflow')
                    if geometry['toolbarOverflow']:failures.append(str(width)+': toolbar overflow')
                    if geometry['page']:
                        box=geometry['canvas'];doc=geometry['page']
                        if doc['x']<box['x']-2 or doc['right']>box['right']+2:failures.append(str(width)+': document clipped')
                        if abs((doc['x']+doc['right'])/2-(box['x']+box['right'])/2)>12:failures.append(str(width)+': document not centered')
                    else:failures.append(str(width)+': page selector missing')
                    page.screenshot(path=str(Path(__file__).resolve().parents[2]/'render_check'/f'superdoc-layout-{width}.png'),full_page=True)
                page.set_viewport_size({'width':1500,'height':1000})
                for trigger in ('.mobile-source-toggle','.mobile-source-toggle'):
                    page.locator(trigger).click()
                    page.wait_for_timeout(500)
                    centered=page.locator('.superdoc-canvas').evaluate('''root=>{const box=root.getBoundingClientRect(),page=root.querySelector('.super-editor').getBoundingClientRect();return page.left>=box.left-2&&page.right<=box.right+2&&Math.abs((page.left+page.right-box.left-box.right)/2)<12;}''')
                    if not centered:failures.append('sidebar toggle: not centered/contained')
                assert not errors,errors
                browser.close()
        finally:
            server.should_exit=True;thread.join(20);sock.close()
        assert not failures,failures
        print('PASS: document centered and contained at desktop, tablet and mobile widths')
