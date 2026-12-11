"""Explicit offline-model setup and backed-up index migration. Stop the server for --backfill."""
import argparse
import json
from pathlib import Path
import sqlite3
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from docflow import embeddings, retrieval
from docflow.word import Word


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--download',action='store_true')
    parser.add_argument('--check',action='store_true')
    parser.add_argument('--backfill',action='store_true')
    parser.add_argument('--data',type=Path,default=ROOT/'data')
    args=parser.parse_args()
    if not any((args.download,args.check,args.backfill)):
        parser.error('Укажите --download, --check или --backfill.')
    if args.download:
        from huggingface_hub import snapshot_download
        snapshot_download(embeddings.MODEL,revision=embeddings.REVISION)
    if args.check:
        started=time.perf_counter()
        document=embeddings.encode(['Рабочее давление оборудования составляет 10 МПа.'])[0]
        query=embeddings.encode(['Какое рабочее давление оборудования?'],query=True)[0]
        print(json.dumps(dict(model=embeddings.MODEL,revision=embeddings.REVISION,
            device=str(embeddings.model()[1].device),dimensions=len(document),
            query_dimensions=len(query),seconds=round(time.perf_counter()-started,3)),ensure_ascii=False),flush=True)
    if args.backfill:
        from docflow.server import Storage
        folder=args.data.resolve()
        catalogue=folder/'catalog.sqlite3'
        if not catalogue.exists():
            parser.error('Каталог документов не найден.')
        # Fail before touching the catalogue when neural setup is incomplete.
        embeddings.encode(['Проверка локальной модели.'])
        backup=ROOT/'backups'/('before-qwen-'+time.strftime('%Y%m%d-%H%M%S'))
        backup.mkdir(parents=True,exist_ok=False)
        with sqlite3.connect(catalogue) as source, sqlite3.connect(backup/'catalog.sqlite3') as target:
            if source.execute("SELECT 1 FROM jobs WHERE status IN ('queued','running') LIMIT 1").fetchone() or source.execute("SELECT 1 FROM orchestrations WHERE status IN ('planning','running') LIMIT 1").fetchone():
                raise RuntimeError('Дождитесь завершения заданий и остановите сервер перед --backfill.')
            source.backup(target)
        print('Backup: '+str(backup),flush=True)
        # Migration must not expire documents as a side effect of setup.
        store=Storage(folder,1,365000)
        try:
            with store.db() as db:
                documents=[dict(r) for r in db.execute('SELECT id,owner,name FROM docs ORDER BY created')]
            for position,entry in enumerate(documents,1):
                with store.db() as db:
                    draft=db.execute('SELECT data FROM drafts WHERE doc_id=? ORDER BY revision DESC LIMIT 1',(entry['id'],)).fetchone()
                document=Word(draft['data'] if draft else (folder/(entry['id']+'.docx')).read_bytes())
                retrieval.index(store,entry['id'],document)
                store.queue_index(entry['owner'],entry['id'],retry=True)
                print(json.dumps(dict(done=position,total=len(documents),name=entry['name']),ensure_ascii=False),flush=True)
        finally:
            store.close()
        with sqlite3.connect(catalogue) as db:
            errors=db.execute("SELECT COUNT(*) FROM document_index WHERE model<>? OR status<>'done'",(embeddings.MODEL_VERSION,)).fetchone()[0]
            missing=db.execute('SELECT COUNT(*) FROM docs d LEFT JOIN evidence_versions v ON v.doc_id=d.id WHERE v.model IS NULL OR v.model<>?',(embeddings.MODEL_VERSION,)).fetchone()[0]
            incomplete=db.execute('SELECT COUNT(*) FROM evidence e JOIN evidence_members m ON m.id=e.id WHERE e.model=? AND e.vector IS NULL',(embeddings.MODEL_VERSION,)).fetchone()[0]
            integrity=db.execute('PRAGMA integrity_check').fetchone()[0]
            if errors or missing or incomplete or integrity!='ok':
                raise RuntimeError(f'Проверка индекса: errors={errors}, missing={missing}, incomplete={incomplete}, integrity={integrity}')
        print('Backfill complete; both active indexes use '+embeddings.MODEL_VERSION,flush=True)


if __name__=='__main__':
    main()
