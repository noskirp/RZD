import hashlib
from concurrent.futures import ThreadPoolExecutor
from threading import Condition
from .ai import Service, reviewed, ReviewRejected
from .word import Item, Importer, paragraph, finalize, check_format, check_house_format, text as word_text

RULES = {'direct': 'Прямой перенос', 'shorten': 'Сократить', 'expand': 'Развернуть', 'custom': 'Преобразовать'}

def batches(paras,limit=6000):
    """Keep paragraphs together; split an oversized paragraph at a word when possible."""
    carried = []
    length = 0
    for p in paras:
        parts = []
        while len(p)>limit:
            cut = p.rfind(' ', 0, limit + 1)
            if cut <= 0:
                cut = limit
            parts.append(p[:cut])
            p = p[cut:].lstrip()
        parts.append(p)
        for line in parts:
            if carried and length+len(line)+1>limit:
                yield '\n'.join(carried)
                carried = []
                length = 0
            carried.append(line)
            length += len(line) + (len(carried) > 1)
    if carried:
        yield '\n'.join(carried)

def plan(items,link):
    texts = []
    out = []
    def flush():
        if link['rule'] == 'direct':
            for value, item in texts:
                if item.node is not None and word_text(item.node) == value:
                    # The paragraph moves as a node: bold, sub/superscript and hyperlinks survive.
                    out.append(Item('paragraph', [item.node], origin=item))
                else:
                    out.append(Item('direct', value))
        else: out.extend(Item('rewrite',s) for s in batches([value for value, _ in texts]))
        texts.clear()
    for item in items:
        if item.kind == 'text':
            texts.append((item.value, item))
        elif link['tables' if item.kind=='table' else 'figures']:
            flush()
            out.append(item)
    flush()
    return out


def evidence_for(source, head, original, source_items, cursors):
    """Resolve batches back to input Item locations without changing Item.value."""
    evidence = []
    for line in original.splitlines():
        if not line.strip():
            continue
        for index, item in enumerate(source_items):
            if item.kind != 'text':
                continue
            start = item.value.find(line, cursors.get(index, 0))
            if start >= 0:
                end = start + len(line)
                evidence.append(dict(source_id=source, head=head, item=index,
                                     start=start, end=end, quote=line))
                cursors[index] = end
                break
    return evidence

def build(sources,target,links,service,progress=lambda *args:None):
    order = {k: i for i, k in enumerate(sources)}
    links = sorted(links, key=lambda l: (order[l['source']], l['head']))
    jobs = [(l, plan(sources[l['source']].groups[l['head']], l)) for l in links]
    total = sum((1 for _, items in jobs for x in items if x.kind in ('direct', 'rewrite')))
    done = 0
    warnings = []
    audit = []
    emitted = []
    moved = []  # (title, source nodes, output nodes) of verbatim objects, for check_format
    anchors = {}
    source_cursors = {}
    fragment_index = 0
    objects = Importer(target)
    queue = iter(enumerate((link, item) for link, items in jobs for item in items
                 if item.kind == 'rewrite' and item.value.strip()))
    condition = Condition()
    results = {}
    fatal = []
    next_index = 0
    pool = ThreadPoolExecutor(max_workers=4)
    def worker():
        while True:
            with condition:
                if fatal:
                    return
                entry = next(queue, None)
            if entry is None:
                return
            index, (link, item) = entry
            try:
                result = reviewed(item.value, link['rule'], link['instruction'], service)
            except ReviewRejected as exc:
                result = exc
            except Exception as exc:
                with condition:
                    fatal.append(exc)
                    condition.notify_all()
                return
            with condition:
                results[index] = result
                condition.notify_all()
    def next_result():
        nonlocal next_index
        with condition:
            condition.wait_for(lambda: next_index in results or fatal)
            if fatal:
                raise fatal[0]
            result = results.pop(next_index)
            next_index += 1
            return result
    try:
        for _ in range(4):
            pool.submit(worker)
        for link,items in jobs:
            src = sources[link['source']]
            h = link['head']
            dest = link['target']
            rule = link['rule']
            title = src.headers[h]['text'] + ' → ' + target.headers[dest]['text']
            progress(done, total, RULES[rule] + ' · ' + title)
            anchor = anchors.get(dest)
            if anchor is None:
                anchor = target.anchor(dest)
            if not items:
                warnings.append('Пустой перенос: ' + title)
            for item in items:
                if item.kind in ('table','figure','paragraph'):
                    nodes = [objects.object(src, e) for e in item.value]
                    moved.append((title, item.value, nodes))
                    record = dict(fragment_id=fragment_index,source_id=link['source'],
                                  source_heading=src.headers[h]['text'],
                                  target_heading=target.headers[dest]['text'],target=dest,
                                  rule='direct',status='direct',kind=item.kind,
                                  source_sha256=hashlib.sha256(' '.join(word_text(e) for e in item.value).encode()).hexdigest(),
                                  output_sha256=hashlib.sha256(' '.join(word_text(e) for e in nodes).encode()).hexdigest(),
                                  length_ratio=1.0,checks=[],
                                  evidence=[dict(source_id=link['source'],head=h,
                                                 item=src.groups[h].index(item.origin or item),
                                                 quote=(quote:=' '.join(word_text(e) for e in item.value)),
                                                 start=0,end=len(quote))])
                    audit.append(record)
                    fragment_index += 1
                else:
                    original = item.value
                    if item.kind == 'rewrite' and not original.strip():
                        done += 1
                        progress(done, total, RULES[rule] + ' · ' + title)
                        continue
                    try: result=original if rule=='direct' else next_result()
                    except ValueError as exc: raise ValueError(title+' · '+str(exc)) from exc
                    rejected = isinstance(result, ReviewRejected)
                    result_error = result if rejected else None
                    notes = list(getattr(result, 'notes', ()))
                    if rejected:
                        warnings.append(title + ' · Оставлен исходный текст: ' + str(result))
                        candidate = result.candidate
                        result = original
                    else:
                        result = str(result)
                        warnings.extend(title + ' · ' + note for note in notes)
                    ratio = len(result) / max(1, len(original))
                    if (rule=='shorten' and not .35<=ratio<=.7) or (rule=='expand' and not 1.5<=ratio<=2):
                        warnings.append(f'{title}: отношение длин {ratio:.2f}, вне целевого диапазона.')
                    nodes = [paragraph(s) for s in result.splitlines() if s.strip()] if rule != 'direct' else [paragraph(result)]
                    record = {'source_id':link['source'],'source_heading':src.headers[h]['text'],'target_heading':target.headers[dest]['text'],'rule':rule,'source_sha256':hashlib.sha256(original.encode()).hexdigest(),'output_sha256':hashlib.sha256(result.encode()).hexdigest(),'length_ratio':round(ratio,3),'checks':['review_warning' if rejected else 'semantic_review'] if rule!='direct' else []}
                    cursors = source_cursors.setdefault((link['source'], h, dest), {})
                    record.update(fragment_id=fragment_index, target=dest, text=result,
                                  status='rejected' if rejected else 'direct' if rule == 'direct' else 'reviewed',
                                  evidence=evidence_for(link['source'], h, original, src.groups[h], cursors))
                    if rejected:
                        record['candidate'] = candidate
                        record['reason'] = str(result_error)
                    if notes:
                        record['notes'] = notes
                        record['checks'].append('review_notes')
                    audit.append(record)
                    fragment_index += 1
                    done += 1
                    progress(done, total, RULES[rule] + ' · ' + title)
                emitted.append((record, nodes))
                for n in nodes:
                    anchor.addnext(n)
                    anchor = n
            anchors[dest] = anchor
    finally:
        with condition:
            fatal.append(ValueError('Сборка остановлена.'))
        pool.shutdown(wait=True, cancel_futures=True)
    objects.finish()
    finalize(target)
    check_house_format(target)  # Safety net: nothing is published if finalize missed a paragraph.
    warnings.extend(check_format(moved))
    for record, nodes in emitted:
        record['output_blocks'] = [str(target.body.index(node)) for node in nodes]
    return (target.bytes(), warnings, audit)
