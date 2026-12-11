"""Check the assembled file and the single download action with real SuperDoc."""
from pathlib import Path
import socket
import sys
import tempfile
from threading import Thread
import time
from unittest import mock

sys.path[:0] = [str(Path(__file__).resolve().parents[1])]
import uvicorn
from playwright.sync_api import sync_playwright, expect
from docflow.server import app_factory
from docflow.word import Word, check_format, text, w


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as folder, mock.patch('docflow.server.Storage.queue_index'):
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        base = f'http://127.0.0.1:{sock.getsockname()[1]}'
        server = uvicorn.Server(uvicorn.Config(app_factory(folder), log_level='error'))
        thread = Thread(target=lambda: server.run(sockets=[sock]), daemon=True)
        thread.start()
        try:
            for _ in range(500):
                if server.started:
                    break
                time.sleep(.01)
            with sync_playwright() as p:
                browser = p.chromium.launch(executable_path=r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe', headless=True)
                page = browser.new_page(viewport={'width': 1500, 'height': 1000})
                # Section suggestions are independent of assembly and require embeddings.
                page.route('**/api/matches', lambda route: route.fulfill(json={'statuses': {}, 'suggestions': [], 'source_suggestions': [], 'scores': []}))
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.goto(base)
                page.wait_for_load_state('networkidle')
                page.get_by_role('button', name='Открыть пример', exact=True).click()
                page.wait_for_function('DocumentEditor.active?.superdoc?.activeEditor && !document.querySelector(".superdoc-editor").hasAttribute("aria-busy")')
                original = page.evaluate('DocumentEditor.active.docId')
                page.get_by_role('button', name='Сформировать документ', exact=True).click()
                page.wait_for_function('(id) => DocumentEditor.active?.docId !== id && DocumentEditor.active?.superdoc?.activeEditor && !document.querySelector(".superdoc-editor").hasAttribute("aria-busy")', arg=original)
                expect(page.locator('#jobs .job-status.done')).to_have_count(1)
                expect(page.get_by_text('Отчёт JSON', exact=True)).to_have_count(0)
                expect(page.get_by_role('link', name='Скачать DOCX', exact=True)).to_have_count(0)
                download = page.get_by_role('button', name='Скачать DOCX', exact=True)
                expect(download).to_have_count(1)
                ident = page.evaluate('DocumentEditor.active.docId')
                assembled = Word(page.request.get(base + '/api/docs/' + ident + '/editor/file').body())
                check_format(assembled)
                with page.expect_download() as downloaded:
                    download.click()
                output = Path(folder) / 'download.docx'
                downloaded.value.save_as(output)
                exported = Word(output.read_bytes())
                check_format(exported)
                assert text(exported.body) == text(assembled.body)
                for tag in ('tbl', 'drawing'):
                    assert len(list(exported.body.iter(w(tag)))) == len(list(assembled.body.iter(w(tag))))
                page.screenshot(path=str(Path(tempfile.gettempdir()) / 'docflow-docx-output.png'), full_page=True)
                print('PASS: one download, no JSON report, assembled and downloaded DOCX formatting verified', flush=True)
                page.evaluate('DocumentEditor.active.superdoc.activeEditor.commands.insertContent("Локальная правка ")')
                with page.expect_download() as edited:
                    download.click()
                edited.value.save_as(output)
                assert 'Локальная правка' in text(Word(output.read_bytes()).body)
                print('PASS: download includes unsaved editor changes', flush=True)
                assert not errors, errors
                browser.close()
        finally:
            server.should_exit = True
            thread.join(10)
