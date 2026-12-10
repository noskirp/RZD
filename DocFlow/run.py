from pathlib import Path
import argparse
import threading
import webbrowser
import uvicorn
from docflow.server import app_factory

def main():
    p = argparse.ArgumentParser(description='Документарий · сборка технической документации')
    p.add_argument('--host', default='127.0.0.1')
    p.add_argument('--port', type=int, default=8767)
    p.add_argument('--data', default=str(Path(__file__).resolve().parent / 'data'))
    p.add_argument('--workers', type=int, default=2, help='Параллельные задания в одном серверном процессе')
    p.add_argument('--llm-concurrency', type=int, default=4, help='Общий предел запросов к ИИ в одном процессе')
    p.add_argument('--days', type=int, default=30)
    p.add_argument('--base', default='')
    p.add_argument('--model', default='')
    p.add_argument('--allow-base', action='append', default=[], help='Допустимый базовый URL провайдера, можно повторять')
    p.add_argument('--open', action='store_true')
    args = p.parse_args()
    if min(args.workers, args.days, args.llm_concurrency) < 1 or not 1 <= args.port <= 65535:
        p.error('Проверьте порт, число исполнителей и срок хранения.')
    allowed = tuple((x.rstrip('/') for x in args.allow_base))
    if args.host not in ('localhost','127.0.0.1','::1') and not allowed:
        allowed = (args.base.rstrip('/') or 'disabled',)
    if args.open:
        threading.Timer(1.2, lambda: webbrowser.open(f'http://127.0.0.1:{args.port}')).start()
    uvicorn.run(app_factory(args.data, args.workers, args.days, args.base, args.model, allowed, args.llm_concurrency), host=args.host, port=args.port, access_log=False)
if __name__ == '__main__':
    main()
