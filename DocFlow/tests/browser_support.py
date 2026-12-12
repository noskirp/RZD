"""Shared setup for the browser checks: which browser, which server, where screenshots go.

Environment:
  DOCFLOW_BROWSER      path to a Chromium-based browser; default: Edge on Windows if installed,
                       otherwise Playwright's own Chromium (python -m playwright install chromium).
  DOCFLOW_HEADED=1     show the browser window.
  DOCFLOW_TEST_URL     use an already running server instead of a temporary one.
  DOCFLOW_SCREENSHOTS  screenshot folder; default: <temp>/docflow-screenshots, outside the repository.
"""
import contextlib
import os
import socket
import sys
import tempfile
import time
from pathlib import Path
from threading import Thread

ROOT = Path(__file__).resolve().parents[1]
for folder in (str(ROOT), str(ROOT/'tests')):
    if folder not in sys.path:
        sys.path.insert(0, folder)

EDGE = r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'


def launch(playwright, **options):
    path = os.environ.get('DOCFLOW_BROWSER') or (EDGE if os.path.exists(EDGE) else None)
    options.setdefault('headless', os.environ.get('DOCFLOW_HEADED') != '1')
    return playwright.chromium.launch(executable_path=path, **options)


def screenshot_path(name):
    folder = Path(os.environ.get('DOCFLOW_SCREENSHOTS') or Path(tempfile.gettempdir())/'docflow-screenshots')
    folder.mkdir(parents=True, exist_ok=True)
    return folder/name


@contextlib.contextmanager
def server():
    """Base URL of DOCFLOW_TEST_URL, or of a temporary server with empty storage."""
    url = os.environ.get('DOCFLOW_TEST_URL')
    if url:
        yield url.rstrip('/')
        return
    import uvicorn
    from docflow.server import app_factory
    with tempfile.TemporaryDirectory() as folder:
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
        instance = uvicorn.Server(uvicorn.Config(app_factory(folder), host='127.0.0.1', port=port, log_level='error'))
        thread = Thread(target=lambda: instance.run(sockets=[sock]), daemon=True)
        thread.start()
        try:
            for _ in range(1000):
                if instance.started:
                    break
                time.sleep(.01)
            else:
                raise RuntimeError('Временный сервер не запустился.')
            yield f'http://127.0.0.1:{port}'
        finally:
            instance.should_exit = True
            thread.join(10)


def wait_editor(page, timeout=30000):
    """SuperDoc has opened the current document."""
    page.wait_for_function('window.DocumentEditor?.active?.superdoc?.activeEditor && '
                           '!document.querySelector(".superdoc-editor")?.hasAttribute("aria-busy")', timeout=timeout)


def editor_text(page):
    return page.evaluate('DocumentEditor.active.superdoc.activeEditor.state.doc.textContent')


def select_text(page, start, end):
    """Select editor text between two substrings (end inclusive), as a mouse selection would."""
    return page.evaluate('''([start,end])=>{
        const editor=DocumentEditor.active.superdoc.activeEditor,doc=editor.state.doc;
        let from=null,to=null;
        doc.descendants((node,pos)=>{
          if(!node.isText)return;
          const a=node.text.indexOf(start),b=node.text.indexOf(end);
          if(from===null&&a>=0)from=pos+a;
          if(b>=0)to=pos+b+end.length;
        });
        if(from===null||to===null)throw Error('Текст для выделения не найден');
        editor.commands.setTextSelection({from,to});
        document.querySelector('.superdoc-editor').dispatchEvent(new PointerEvent('pointerup',{bubbles:true}));
        return doc.textBetween(from,to,'\\n');
    }''', [start, end])


def workspace(page, key='target'):
    return page.evaluate(f"JSON.parse(localStorage.getItem('docflow.workspace')).{key}")
