"""Read and assemble WordprocessingML while retaining the original template package."""
from collections import defaultdict, deque
from copy import deepcopy
from dataclasses import dataclass
from io import BytesIO
import posixpath as path
import re
from zipfile import ZipFile, ZIP_DEFLATED, BadZipFile
from lxml import etree as E

W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
PKG = 'http://schemas.openxmlformats.org/package/2006/relationships'
CT = 'http://schemas.openxmlformats.org/package/2006/content-types'
WP = 'http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing'
PIC = 'http://schemas.openxmlformats.org/drawingml/2006/picture'
NS = {'w': W, 'r': R, 'wp': WP}
MAIN = 'word/document.xml'
SIG = {'составили', 'согласовано'}
def w(local):
    return '{%s}%s' % (W, local)
def q(ns, local):
    return '{%s}%s' % (ns, local)
def val(node, name='val'):
    return node.get(w(name)) if node is not None else None
def xml(data):
    return E.fromstring(data, E.XMLParser(resolve_entities=False, no_network=True))
def dump(node):
    return E.tostring(node, encoding='UTF-8', xml_declaration=True, standalone=True)
def key(text):
    return ' '.join(text.casefold().split())
def text(node):
    items = []
    for e in node.iter():
        if e.tag == w('t'):
            items.append(e.text or '')
        elif e.tag == w('tab'): items.append('\t')
        elif e.tag in (w('br'),w('cr')) and e.get(w('type'),'textWrapping') == 'textWrapping': items.append('\n')
    return ''.join(items).strip()
def drawing(node):
    return any((next(node.iter(w(tag)), None) is not None for tag in ('drawing', 'pict', 'object')))
def relfile(part):
    return path.join(path.dirname(part), '_rels', path.basename(part) + '.rels')
def resolve(part, target):
    return path.normpath(path.join(path.dirname(part), target)).lstrip('/')
def matchcap(value, prefix): return bool(re.match(prefix+r'\s+[№#]?\s*\d',value,re.I))
def style_id(p):
    return val(p.find('w:pPr/w:pStyle', NS))
def toc_style(name):
    return bool(re.match('^(?:toc|оглавление)\\s*\\d*$', name, re.I))

@dataclass
class Item:
    kind: str
    value: object

class Word:
    def __init__(self,data):
        try:
            with ZipFile(BytesIO(data)) as z:
                infos = z.infolist()
                if len(infos)>10000 or sum(f.file_size for f in infos)>200*1024**2:
                    raise ValueError('Распакованный DOCX превышает допустимый размер.')
                if len({f.filename for f in infos})!=len(infos):
                    raise ValueError('В архиве DOCX повторяются имена частей.')
                self.parts = {f.filename: z.read(f) for f in infos if not f.is_dir()}
            self.root = xml(self.parts[MAIN])
            self.body = self.root.find('w:body', NS)
            self.ct = xml(self.parts['[Content_Types].xml'])
            if self.body is None:
                raise ValueError('Не найдено основное содержимое Word.')
        except (KeyError,BadZipFile,E.XMLSyntaxError,RuntimeError) as exc:
            raise ValueError('Файл повреждён или не является DOCX.') from exc
        self.styles = xml(self.parts.get('word/styles.xml', dump(E.Element(w('styles')))))
        self.sid = {s.get(w('styleId')): s for s in self.styles.findall(w('style'))}
        self.default = next((s for s, e in self.sid.items() if e.get(w('type')) == 'paragraph' and e.get(w('default')) == '1'), None)
        self.num = xml(self.parts.get('word/numbering.xml', dump(E.Element(w('numbering')))))
        self.nums = {val(n, 'numId'): n for n in self.num.findall(w('num'))}
        self.abstracts = {val(n, 'abstractNumId'): n for n in self.num.findall(w('abstractNum'))}
        self.nodes = list(self.body)
        self.headers = []
        self.groups = []
        self._parse()

    def lineage(self,sid):
        visited = set()
        while sid in self.sid and sid not in visited:
            visited.add(sid)
            yield self.sid[sid]
            sid = val(self.sid[sid].find(w('basedOn')))

    def heading(self,p):
        for s in self.lineage(style_id(p) or self.default):
            name = val(s.find(w('name'))) or ''
            if toc_style(name):
                return None
            m = re.fullmatch('(?:heading|заголовок)\\s*([1-9])', name, re.I)
            if m:
                return int(m[1])
            outline = val(s.find('w:pPr/w:outlineLvl', NS))
            if outline is not None:
                return int(outline) + 1 if outline in tuple(map(str, range(9))) else None
        return None

    def numbering(self,p):
        chain = [p, *self.lineage(style_id(p) or self.default)]
        def prop(name):
            return next((v for e in chain if (v := val(e.find('w:pPr/w:numPr/w:' + name, NS))) is not None), None)
        num = prop('numId')
        il = prop('ilvl')
        if num == '0':
            return (None, 0)
        if num and il is None:
            definition = self.nums.get(num)
            abstract = self.abstracts.get(val(definition.find(w('abstractNumId')))) if definition is not None else None
            if abstract is not None:
                il = next((val(l, 'ilvl') for l in abstract.findall(w('lvl')) if val(l.find(w('pStyle'))) == style_id(p)), None)
        return (num, int(il or 0))

    def _number(self,p,counters):
        num, il = self.numbering(p)
        if not num or num not in self.nums:
            return ''
        n = self.nums[num]
        a = self.abstracts.get(val(n.find(w('abstractNumId'))))
        if a is None or not 0 <= il <= 8:
            return ''
        def level(i):
            ov = n.find(f"w:lvlOverride[@w:ilvl='{i}']", NS)
            lvl = ov.find(w('lvl')) if ov is not None else None
            if lvl is None:
                lvl = a.find(f"w:lvl[@w:ilvl='{i}']", NS)
            start = val(ov.find(w('startOverride'))) if ov is not None else None
            return (lvl, int(start or (val(lvl.find(w('start'))) if lvl is not None else None) or 1))
        counts = counters[num]
        for i in range(il):
            if i not in counts:
                counts[i] = level(i)[1]
        lvl, start = level(il)
        counts[il] = counts.get(il, start - 1) + 1
        for i in range(il+1,9):
            deeper = level(i)[0]
            trigger = val(deeper.find(w('lvlRestart'))) if deeper is not None else None
            if trigger != '0' and (trigger is None or int(trigger) - 1 == il):
                counts.pop(i, None)
        if lvl is None:
            return ''
        fmt = val(lvl.find(w('numFmt')))
        if fmt in ('bullet', 'none'):
            return ''
        pattern = val(lvl.find(w('lvlText'))) or f'%{il + 1}'
        def format_number(i):
            sub, _ = level(i)
            fmt = val(sub.find(w('numFmt'))) if sub is not None else 'decimal'
            v = counts.get(i, level(i)[1])
            if fmt in ('lowerLetter','upperLetter') and v>0:
                out = ''
                while v:
                    v, r = divmod(v - 1, 26)
                    out = chr(65 + r) + out
                return out.lower() if fmt == 'lowerLetter' else out
            if fmt in ('lowerRoman','upperRoman') and 0<v<4000:
                out = ''
                for k,l in ((1000,'M'),(900,'CM'),(500,'D'),(400,'CD'),(100,'C'),(90,'XC'),(50,'L'),(40,'XL'),(10,'X'),(9,'IX'),(5,'V'),(4,'IV'),(1,'I')):
                    c, v = divmod(v, k)
                    out += l * c
                return out.lower() if fmt == 'lowerRoman' else out
            return str(v)
        return re.sub('%([1-9])', lambda m: format_number(int(m[1]) - 1), pattern).strip()

    def _parse(self):
        toc = defaultdict(deque)
        for p in self.body.iter(w('p')):
            if any(toc_style(val(s.find(w('name'))) or '') for s in self.lineage(style_id(p))):
                t = text(p).strip()
                m = re.match('^\\s*(\\d+(?:\\.\\d+)*\\.?)\\s*(.*?)\\s*(?:\\t+|\\.{2,})\\s*\\d+\\s*$', t)
                if m:
                    toc[key(m[2])].append(m[1].rstrip('.'))
        counters = defaultdict(dict)
        for index,p in enumerate(self.nodes):
            if p.tag != w('p'):
                continue
            t = text(p)
            number = self._number(p, counters)
            level = self.heading(p)
            if level and t and key(t) not in SIG:
                self.headers.append(dict(id=len(self.headers), text=t, number=toc[key(t)].popleft() if toc[key(t)] else number, level=level, pos=index))
        for i,h in enumerate(self.headers):
            end = self.headers[i + 1]['pos'] if i + 1 < len(self.headers) else len(self.nodes)
            items = self._items(self.nodes[h['pos'] + 1:end])
            self.groups.append(items)
            h.update(tables=sum((x.kind == 'table' for x in items)), figures=sum((x.kind == 'figure' for x in items)), empty=not bool(items))

    def _items(self,nodes):
        out = []
        i = 0
        while i<len(nodes):
            p = nodes[i]
            i += 1
            if p.tag==w('tbl'):
                first = next((text(c) for c in p.iter(w('tc')) if text(c)), '')
                if re.match('^(составили|согласовано)\\b', first, re.I):
                    continue
                out.append(Item('table', [p]))
                continue
            if p.tag != w('p'):
                continue
            t = text(p)
            if key(t) in SIG:
                j = i
                while j < len(nodes) and nodes[j].tag == w('p') and (not text(nodes[j])) and (not drawing(nodes[j])):
                    j += 1
                if j < len(nodes) and nodes[j].tag == w('tbl'):
                    i = j + 1
                continue
            if drawing(p):
                group = [p]
                j = i
                while j < len(nodes) and nodes[j].tag == w('p') and (not text(nodes[j])) and (not drawing(nodes[j])):
                    j += 1
                if not t and j<len(nodes) and nodes[j].tag==w('p') and matchcap(text(nodes[j]),'Рисунок'):
                    group.append(nodes[j])
                    i = j + 1
                out.append(Item('figure', group))
                continue
            if not t:
                continue
            if i<len(nodes) and nodes[i].tag==w('tbl') and matchcap(t,'Таблица'):
                table = nodes[i]
                i += 1
                first = next((text(c) for c in table.iter(w('tc')) if text(c)), '')
                if not re.match('^(составили|согласовано)\\b', first, re.I):
                    out.append(Item('table', [p, table]))
                continue
            listed=self.numbering(p)[0] is not None or any(re.match(r'^(list (bullet|number)|маркированный список|нумерованный список)',val(s.find(w('name'))) or '',re.I) for s in self.lineage(style_id(p)))
            marker = '^(?:[•●▪–—-]|\\d{1,3}[.)])\\s+'
            if listed or re.match(marker, t):
                t = '– ' + re.sub(marker, '', t)
            out.append(Item('text', t))
        return out

    def anchor(self,idx):
        h = self.headers[idx]
        end = self.headers[idx + 1]['pos'] if idx + 1 < len(self.headers) else len(self.nodes)
        anchor = self.nodes[h['pos']]
        for e in self.nodes[h['pos']+1:end]:
            if e.tag == w('tbl') or (e.tag == w('p') and (text(e) or drawing(e))):
                anchor = e
            elif e.tag==w('sdt') and (text(e) or drawing(e)): anchor=e
        # A section break belongs to its closing paragraph. Move just the break
        # onto a following paragraph so the inserted text stays in that section.
        if anchor.tag == w('p'):
            sp = anchor.find('w:pPr/w:sectPr', NS)
            if sp is not None:
                boundary = E.Element(w('p'))
                E.SubElement(boundary, w('pPr')).append(sp)
                anchor.addnext(boundary)
            # A manual break can share a run with the last word in a section.
            # Split trailing page breaks so that they still follow the insertion.
            children = list(anchor)
            trailing = []
            for run in reversed(children):
                if run.tag != w('r'):
                    break
                for part in reversed(list(run)):
                    if part.tag == w('rPr'):
                        continue
                    if part.tag == w('br') and part.get(w('type')) == 'page':
                        trailing.append(part)
                    elif part.tag == w('t') and not (part.text or '').strip():
                        continue
                    else:
                        break
                else:
                    continue
                break
            if trailing:
                boundary = E.Element(w('p'))
                br_run = E.SubElement(boundary, w('r'))
                for br in reversed(trailing):
                    br_run.append(br)
                anchor.addnext(boundary)
        return anchor

    def bytes(self):
        self.parts[MAIN] = dump(self.root)
        data = BytesIO()
        with ZipFile(data,'w',ZIP_DEFLATED) as z:
            for k, v in self.parts.items():
                z.writestr(k, v)
        return data.getvalue()

def paragraph(value):
    p = E.Element(w('p'))
    pr = E.SubElement(p, w('pPr'))
    E.SubElement(pr, w('spacing'), {w('before'): '0', w('after'): '0', w('line'): '360', w('lineRule'): 'exact'})
    E.SubElement(pr, w('ind'), {w('left'): '0', w('right'): '0', w('firstLine'): '709'})
    E.SubElement(pr, w('jc'), {w('val'): 'both'})
    r = E.SubElement(p, w('r'))
    rp = E.SubElement(r, w('rPr'))
    E.SubElement(rp, w('rFonts'), {w(k): 'Times New Roman' for k in ('ascii', 'hAnsi', 'eastAsia', 'cs')})
    for tag in ['sz', 'szCs']:
        E.SubElement(rp, w(tag), {w('val'): '28'})
    for i,line in enumerate(value.replace('—','–').splitlines()):
        if i:
            E.SubElement(r, w('br'))
        E.SubElement(r, w('t'), {'{http://www.w3.org/XML/1998/namespace}space': 'preserve'}).text = line
    return p

def formatted_paragraphs(target):
    """Body text and captions; retain table, drawing and TOC layout."""
    for p in target.body.iter(w('p')):
        if not text(p) or drawing(p) or any(a.tag in (w('tbl'), w('drawing'), w('pict')) for a in p.iterancestors()):
            continue
        if any(toc_style(val(s.find(w('name'))) or '') for s in target.lineage(style_id(p))):
            continue
        yield p


def finalize(target):
    """Apply the house format to body text/headings/captions and normalize dashes."""
    template = paragraph('')
    paragraph_tags = ('spacing', 'ind', 'jc')
    paragraph_order = ('pStyle','keepNext','keepLines','pageBreakBefore','framePr','widowControl','numPr','suppressLineNumbers','pBdr','shd','tabs','suppressAutoHyphens','kinsoku','wordWrap','overflowPunct','topLinePunct','autoSpaceDE','autoSpaceDN','bidi','adjustRightInd','snapToGrid','spacing','ind','contextualSpacing','mirrorIndents','suppressOverlap','jc','textDirection','textAlignment','textboxTightWrap','outlineLvl','divId','cnfStyle','rPr','sectPr','pPrChange')
    run_order = ('rStyle','rFonts','b','bCs','i','iCs','caps','smallCaps','strike','dstrike','outline','shadow','emboss','imprint','noProof','snapToGrid','vanish','webHidden','color','spacing','w','kern','position','sz','szCs','highlight','u','effect','bdr','shd','fitText','vertAlign','rtl','cs','em','lang','eastAsianLayout','specVanish','oMath','rPrChange')
    def set_property(parent, value, order):
        current = parent.find(value.tag)
        if current is not None:
            parent.replace(current, deepcopy(value))
            return
        rank = order.index(E.QName(value).localname)
        for index, child in enumerate(parent):
            name = E.QName(child).localname
            if name in order and order.index(name) > rank:
                parent.insert(index, deepcopy(value))
                return
        parent.append(deepcopy(value))
    for p in formatted_paragraphs(target):
        pr = p.find(w('pPr'))
        if pr is None:
            pr = E.Element(w('pPr'))
            p.insert(0, pr)
        for tag in paragraph_tags:
            set_property(pr, template.find('w:pPr/w:' + tag, NS), paragraph_order)
        for run in p.iter(w('r')):
            rp = run.find(w('rPr'))
            if rp is None:
                rp = E.Element(w('rPr'))
                run.insert(0, rp)
            for tag in ('rFonts', 'sz', 'szCs'):
                set_property(rp, template.find('w:r/w:rPr/w:' + tag, NS), run_order)
    for node in target.root.iter(w('t')):
        if node.text:
            node.text = node.text.replace('—', '–')
    for name, data in list(target.parts.items()):
        if re.fullmatch(r'word/(?:header\d+|footer\d+|footnotes|endnotes)\.xml', name) and '—'.encode('utf-8') in data:
            root = xml(data)
            for node in root.iter(w('t')):
                if node.text:
                    node.text = node.text.replace('—', '–')
            target.parts[name] = dump(root)


def check_format(target):
    """Stop publication when a body paragraph violates the agreed house format."""
    # Keep the requirements independent of paragraph(), so generator bugs cannot redefine them.
    paragraph_rules = {'spacing': {'before': '0', 'after': '0', 'line': '360', 'lineRule': 'exact'},
                       'ind': {'left': '0', 'right': '0', 'firstLine': '709'}, 'jc': {'val': 'both'}}
    run_rules = {'rFonts': {key: 'Times New Roman' for key in ('ascii', 'hAnsi', 'eastAsia', 'cs')},
                 'sz': {'val': '28'}, 'szCs': {'val': '28'}}
    for index, p in enumerate(formatted_paragraphs(target), 1):
        for node, prefix, rules in [(p, 'pPr', paragraph_rules),
                                    *((run, 'rPr', run_rules) for run in p.iter(w('r')))]:
            for tag, expected in rules.items():
                actual = node.findall(f'w:{prefix}/w:{tag}', NS)
                attributes = {w(key): value for key, value in expected.items()}
                if len(actual) != 1 or actual[0].attrib != attributes:
                    found = [{E.QName(key).localname: value for key, value in element.attrib.items()}
                             for element in actual]
                    raise ValueError(f'Не пройдена проверка оформления DOCX: абзац {index} «{text(p)[:80]}», '
                                     f'{tag}: ожидается {expected}, получено {found}')

class Importer:
    """Copy object graphs, image relationships and styles into a separate DOCX."""
    def __init__(self,target):
        self.dest = target
        self.parts = target.parts
        self.graph = {}
        self.rels = {}
        self.styles = {}
        self.serial = 0
        self.draw_id = 0
        for name,data in self.parts.items():
            if name.startswith('word/') and name.endswith('.xml'):
                root = xml(data)
                for e in root.iter(q(WP,'docPr'),q(PIC,'cNvPr')):
                    if (e.get('id') or '').isdigit():
                        self.draw_id = max(self.draw_id, int(e.get('id')))
        self.mainrels = xml(self.parts.get(relfile(MAIN), dump(E.Element(q(PKG, 'Relationships'), nsmap={None: PKG}))))
        self.style_dirty = False
        self.ct_dirty = False

    def rel(self,src,rid):
        cache = (src, rid)
        if cache in self.rels:
            return self.rels[cache]
        original = xml(src.parts[relfile(MAIN)])
        entry = next((e for e in original if e.get('Id') == rid), None)
        if entry is None:
            raise ValueError('У объекта отсутствует связанная часть DOCX.')
        e = deepcopy(entry)
        if e.get('TargetMode')!='External':
            part = self.copy_part(src, resolve(MAIN, e.get('Target')))
            e.set('Target', path.relpath(part, 'word'))
        elif e.get('Type','').endswith('/image'):
            raise ValueError('Рисунок хранится по внешней ссылке. Вставьте изображение в исходный DOCX.')
        existing = {v.get('Id') for v in self.mainrels}
        i = len(existing) + 1
        while 'rId' + str(i) in existing:
            i += 1
        new = 'rId' + str(i)
        e.set('Id', new)
        self.mainrels.append(e)
        self.rels[cache] = new
        return new

    def copy_part(self,src,part):
        k = (src, part)
        if k in self.graph:
            return self.graph[k]
        if part not in src.parts:
            raise ValueError('В исходном DOCX отсутствует файл объекта.')
        while True:
            self.serial += 1
            new = path.join(path.dirname(part), f'docflow{self.serial}' + path.splitext(part)[1])
            if new not in self.parts:
                break
        self.graph[k] = new
        self.parts[new] = src.parts[part]
        types = src.ct
        typename = next((e.get('ContentType') for e in types if e.get('PartName') == '/' + part), None)
        if not typename:
            ext = path.splitext(part)[1][1:].lower()
            typename = next((e.get('ContentType') for e in types if e.get('Extension', '').lower() == ext), None)
        if typename:
            E.SubElement(self.dest.ct, q(CT, 'Override'), PartName='/' + new, ContentType=typename)
            self.ct_dirty = True
        if relfile(part) in src.parts:
            rr = xml(src.parts[relfile(part)])
            for e in rr:
                if e.get('TargetMode')!='External':
                    child = self.copy_part(src, resolve(part, e.get('Target')))
                    e.set('Target', path.relpath(child, path.dirname(new)))
            self.parts[relfile(new)] = dump(rr)
        return new

    def style(self,src,sid):
        k = (src, sid)
        if k in self.styles:
            return self.styles[k]
        old = src.sid.get(sid)
        if old is None:
            return None
        name = val(old.find(w('name'))) or sid
        for dest_id,s in self.dest.sid.items():
            if s.get(w('type'))==old.get(w('type')) and key(val(s.find(w('name'))) or dest_id)==key(name):
                self.styles[k] = dest_id
                return dest_id
        new = sid
        i = 0
        while new in self.dest.sid:
            i += 1
            new = f'DocFlowStyle{i}'
        self.styles[k] = new
        e = deepcopy(old)
        e.set(w('styleId'), new)
        e.attrib.pop(w('default'), None)
        self.dest.sid[new] = e
        for elem in list(e.iter(w('basedOn'),w('next'),w('link'))):
            mapped = self.style(src, val(elem))
            if mapped:
                elem.set(w('val'), mapped)
            else: elem.getparent().remove(elem)
        for elem in list(e.iter(w('numPr'))):
            elem.getparent().remove(elem)
        self.dest.styles.append(e)
        self.style_dirty = True
        return new

    def object(self,src,node):
        e = deepcopy(node)
        skip=('bookmarkStart','bookmarkEnd','commentRangeStart','commentRangeEnd','commentReference','footnoteReference','endnoteReference','sectPr','numPr','lastRenderedPageBreak')
        for n in list(e.iter(*(w(t) for t in skip))):
            n.getparent().remove(n)
        for n in e.iter():
            if n.tag in (w('pStyle'),w('rStyle'),w('tblStyle')):
                mapped = self.style(src, val(n))
                if mapped:
                    n.set(w('val'), mapped)
                else: n.getparent().remove(n)
            for attr,rid in list(n.attrib.items()):
                if attr.startswith('{' + R + '}') or attr == '{urn:schemas-microsoft-com:office:office}relid':
                    n.set(attr, self.rel(src, rid))
            if n.tag in (q(WP,'docPr'),q(PIC,'cNvPr')):
                self.draw_id += 1
                n.set('id', str(self.draw_id))
        for p in e.iter(w('p')):
            if any(s.find('w:pPr/w:numPr',NS) is not None for s in self.dest.lineage(style_id(p))):
                pr = p.find(w('pPr'))
                num = E.SubElement(pr, w('numPr'))
                E.SubElement(num, w('numId'), {w('val'): '0'})
        return e

    def finish(self):
        if self.rels:
            self.parts[relfile(MAIN)] = dump(self.mainrels)
        if self.style_dirty:
            if 'word/styles.xml' not in self.parts:
                used = {e.get('Id') for e in self.mainrels}
                i = 1
                while f'rId{i}' in used:
                    i += 1
                E.SubElement(self.mainrels, q(PKG, 'Relationship'), Id=f'rId{i}', Type=R + '/styles', Target='styles.xml')
                self.parts[relfile(MAIN)] = dump(self.mainrels)
                E.SubElement(self.dest.ct, q(CT, 'Override'), PartName='/word/styles.xml', ContentType='application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml')
                self.ct_dirty = True
            self.parts['word/styles.xml'] = dump(self.dest.styles)
        if self.ct_dirty:
            self.parts['[Content_Types].xml'] = dump(self.dest.ct)
