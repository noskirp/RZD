'use strict';

const $ = id => document.getElementById(id);
let mappingMode = false;
let openingJob = null;
function setMappingView(value){
  mappingMode=value;document.body.classList.toggle('document-mode',!value);
  const mode=$('mappingMode');
  if(mode){mode.textContent=value?'К документу':'Связи';mode.setAttribute('aria-label',value?'Вернуться к документу':'Связи разделов');mode.setAttribute('aria-pressed',String(value));}
}
const elem = (tag, cls, txt) => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (txt !== undefined) n.textContent = txt;
  return n;
};
const svgNS = 'http://www.w3.org/2000/svg';
const svg = (tag, attrs) => {
  const n = document.createElementNS(svgNS, tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  return n;
};
const paths = {
  layers: 'M4 6h12v15H4z M8 3h12v14',
  settings: 'M3 6h9m4 0h5M3 12h3m4 0h11M3 18h12m4 0h2 M12 3v6M6 9v6m9 0v6',
  play: 'm7 4 13 8-13 8z',
  sample: 'M3 5h18v14H3z M3 9h18m-10 0v10',
  folder: 'M3 7V5h6l2 2h10v12H3z',
  save: 'M4 3h13l3 3v15H4z M8 3v6h8V3M8 21v-7h8v7',
  file: 'M6 2h8l5 5v15H6z M14 2v6h5 M9 13h7m-7 4h5',
  files: 'M7 6h9l4 4v12H7z M3 17V2h10',
  plus: 'M12 5v14M5 12h14',
  upload: 'M12 16V3m-5 5 5-5 5 5M4 16v5h16v-5',
  download: 'M12 3v13m-5-5 5 5 5-5M4 16v5h16v-5',
  links: 'm10 14 4-4m-5 0L6 13a3.5 3.5 0 0 0 5 5l3-3m-4-6 3-3a3.5 3.5 0 1 1 5 5l-3 3',
  route: 'M3 7h6q3 0 3 3v4q0 3 3 3h6m-4-4 4 4-4 4',
  x: 'm6 6 12 12M6 18 18 6',
  down: 'm6 9 6 6 6-6',
  right: 'm9 6 6 6-6 6',
  trash: 'M4 6h16M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7'
};
function icon(name) {
  const s = svg('svg', {
    viewBox: '0 0 24 24',
    class: 'ic',
    'aria-hidden': 'true',
    fill: 'none',
    stroke: 'currentColor',
    'stroke-width': 1.65,
    'stroke-linejoin': 'round',
    'stroke-linecap': 'round'
  });
  s.append(svg('path', {
    d: paths[name]
  }));
  return s;
}
document.querySelectorAll('[data-icon]').forEach(n => n.prepend(icon(n.dataset.icon)));
const rules = {
  direct: ['Прямой перенос', '→', '#85b8a5'],
  shorten: ['Сократить', '−', '#d5b275'],
  expand: ['Развернуть', '+', '#8eafd6'],
  custom: ['Преобразовать', '✎', '#bd9dd2']
};
let sources = [],
  target = null,
  links = [],
  pending = null,
  collapsed = new Set(),
  selected = null,
  picked = null,
  editing = null,
  drag = null,
  mouse = null;
let settings = {
    base: '',
    model: '',
    token: '',
    no_think: false
  },
  connected = false,
  noticeTimer,
  frame = 0,
  busy = false;
let matching = false;
let latestSuggestions = [], sourceSuggestions = [], suggestionSignature = '', suggestionWorkspace = '', filterTargets = null, reviewPair = null, suggestionUndo = null;
const previewCache = new Map();
const sourceRows = new Map(),
  targetRows = new Map(),
  cards = new Map(),
  matchScores = new Map();
const matchKey = (source, head, targetHead) => JSON.stringify([target?.id, source, head, targetHead]);
let hoveredConnection = null, pinnedConnection = null, projectedNode = null;
function highlightConnections(connection = null) {
  hoveredConnection = connection;
  connection = pinnedConnection || connection;
  const board = document.querySelector('.board');
  board.classList.toggle('is-highlighting', Boolean(connection));
  board.classList.toggle('has-pinned-group', Boolean(pinnedConnection));
  board.querySelectorAll('.related').forEach(n => n.classList.remove('related'));
  const groups = $('wires').querySelectorAll('g[role="button"]');
  for (const group of groups) {
    const link = links[Number(group.dataset.linkIndex)];
    const related = Boolean(connection && link && ((connection.source !== undefined && link.source === connection.source && link.head === connection.head) || (connection.target !== undefined && link.target === connection.target)));
    group.classList.toggle('related', related);
    const blocked = Boolean(pinnedConnection && !related);
    group.setAttribute('tabindex', blocked ? '-1' : '0');
    group.setAttribute('aria-disabled', String(blocked));
    if (related) {
      sourceRows.get(sid(link.source, link.head))?.classList.add('related');
      targetRows.get(link.target)?.classList.add('related');
    }
  }
}
new ResizeObserver(drawSoon).observe(document.querySelector('.board'));
const sid = (id, n) => id + '-' + n;
const num = (n, forms) => n + ' ' + forms[n % 10 === 1 && n % 100 !== 11 ? 0 : n % 10 >= 2 && n % 10 <= 4 && !(n % 100 >= 12 && n % 100 <= 14) ? 1 : 2];
const relCount = n => num(n, ['связь', 'связи', 'связей']);
function notice(msg, bad = false) {
  const n = $('notice');
  n.hidden = !msg;
  n.className = 'notice' + (bad ? ' error' : '');
  n.textContent = msg;
  clearTimeout(noticeTimer);
  if (!bad) noticeTimer = setTimeout(() => {
    n.hidden = true;
  }, 8000);
}
async function api(path, options = {}) {
  const r = await fetch('/api/' + path, options);
  let data;
  try {
    data = await r.json();
  } catch (e) {
    throw Error('Сервер вернул нечитаемый ответ.');
  }
  if (!r.ok) throw Error(typeof data.detail === 'string' ? data.detail : 'Проверьте формат переданных данных.');
  return data;
}
const post = (path, data) => api(path, {
  method: 'POST',
  headers: {
    'Content-Type': 'application/json'
  },
  body: JSON.stringify(data)
});
function report(e) {
  notice(e.message || String(e), true);
}
function save() {
  const state = {
    sources: sources.map(d => d.id),
    target: target?.id,
    links,
    pending,
    collapsed: [...collapsed]
  };
  localStorage.setItem('docflow.workspace', JSON.stringify(state));
  window.WorkspaceUI?.save(state);
}
function stateChanged() {
  save();
  render();
}
function fromSource(l) {
  return sources.find(d => d.id === l.source);
}
function setConnection() {
  const configured = settings.base && settings.model;
  $('connection').textContent = connected ? 'ИИ подключён' : configured ? 'ИИ настроен' : 'ИИ по желанию';
  $('lamp').classList.toggle('on', connected);
}
function applyScheme(s) {
  Scheme.validate(s);
  pending = s;
  tryPending();
  stateChanged();
}
function tryPending() {
  const n = $('pending');
  if (!pending) {
    n.hidden = true;
    return;
  }
  if (sources.length < pending.sources.length || !target) {
    n.hidden = false;
    const missing = pending.sources.slice(sources.length).map((x, i) => '№' + (i + sources.length + 1) + ' ' + x);
    if (!target) missing.push('шаблон ' + pending.template);
    n.textContent = 'Для применения схемы добавьте: ' + missing.join(', ');
    return;
  }
  const r = Scheme.restore(pending, sources, target);
  links = r.links;
  pending = null;
  n.hidden = true;
  picked = null;
  selected = null;
  notice('Восстановлено связей: ' + links.length + '.' + (r.missing.length ? ' Не найдены разделы: ' + r.missing.join(' · ') : ''), Boolean(r.missing.length));
}
function addConnection(d, h, t, similarity) {
  const existing = links.find(l => l.source === d && l.head === h && l.target === t);
  selected = null;
  if (existing) {
    picked = existing;
    render();
    openRule(existing);
    return;
  }
  const link = {
    source: d,
    head: h,
    target: t,
    rule: 'direct',
    instruction: '',
    tables: true,
    figures: true
  };
  if (Number.isFinite(similarity) && similarity >= -1 && similarity <= 1) link.similarity = similarity;
  links.push(link);
  picked = link;
  stateChanged();
  notice('Связь создана. Дважды щёлкните по стрелке, чтобы изменить правило.');
}
function iconBtn(name, label, fn) {
  const b = elem('button', 'icon');
  b.type = 'button';
  b.title = label;
  b.setAttribute('aria-label', label);
  b.append(icon(name));
  b.onclick = fn;
  return b;
}
function makeCard(d, index, isSource) {
  const c = elem('div', 'doc'),
    head = elem('div', 'doc-head');
  c.dataset.doc = d.id;
  cards.set(d.id, head);
  const folded = collapsed.has(d.id);
  const flags = iconBtn(folded ? 'right' : 'down', folded ? 'Развернуть' : 'Свернуть', () => {
    if (folded) collapsed.delete(d.id);else collapsed.add(d.id);
    stateChanged();
  });
  flags.setAttribute('aria-expanded', String(!folded));
  head.append(flags);
  const name = elem('strong', 'doc-name', (isSource ? index + 1 + '. ' : '') + d.name);
  name.title = d.name;
  head.append(name, elem('span', 'doc-count', num(d.headers.length, ['раздел', 'раздела', 'разделов'])));
  if (isSource) head.append(iconBtn('x', 'Удалить исходник', () => {
    if (!confirm('Удалить «' + d.name + '» и его связи из схемы?')) return;
    sources = sources.filter(x => x.id !== d.id);
    links = links.filter(l => l.source !== d.id);
    selected = null;
    picked = null;
    collapsed.delete(d.id);
    tryPending();
    stateChanged();
  }));
  c.append(head);
  if (folded) return c;
  if (!d.headers.length) c.append(elem('p', 'fine', 'Заголовки со стилем не найдены.'));
  d.headers.forEach(h => {
    const row = elem('button', 'row');
    row.type = 'button';
    row.title = h.text;
    row.setAttribute('aria-label', h.text);
    const node = isSource ? {source: d.id, head: h.id} : {target: h.id};
    const hover = () => {
      const unconnected = isSource ? !links.some(l => l.source === d.id && l.head === h.id) : !links.some(l => l.target === h.id);
      projectedNode = !pinnedConnection && unconnected ? node : null;
      highlightConnections(projectedNode ? null : node);
      drawSoon();
    };
    row.onmouseenter = row.onfocus = hover;
    row.onmouseleave = row.onblur = () => {
      projectedNode = null;
      highlightConnections();
      drawSoon();
    };
    const pin = elem('i', 'pin');
    let count;
    if (isSource) {
      count = links.filter(l => l.source === d.id && l.head === h.id).length;
      sourceRows.set(sid(d.id, h.id), row);
      if (selected?.source === d.id && selected?.head === h.id) row.classList.add('selected');
      row.setAttribute('aria-label', h.text + (count ? ', связей: ' + count : ', нет связей'));
      row.draggable = true;
      row.ondragstart = e => {
        drag = {
          source: d.id,
          head: h.id
        };
        mouse = {
          x: e.clientX,
          y: e.clientY
        };
        e.dataTransfer.setData('text/plain', 'docflow');
        e.dataTransfer.effectAllowed = 'link';
        drawSoon();
      };
      row.ondragend = () => {
        drag = null;
        mouse = null;
        document.querySelectorAll('.targeting').forEach(n => n.classList.remove('targeting'));
        drawSoon();
      };
      row.onclick = () => {
        if (!mappingMode) {
          api('docs/'+d.id+'/sections/'+h.id).then(preview=>{
            const left=$('left');
            left.querySelector('.source-preview')?.remove();
            const panel=elem('section','source-preview citations');
            const close=elem('button','','Закрыть');close.onclick=()=>panel.remove();
            panel.append(close,elem('h3','',h.text),elem('p','',preview.text));
            if(preview.truncated)panel.append(elem('small','','Показано начало раздела.'));
            row.insertAdjacentElement('afterend', panel);
          }).catch(report);
          return;
        }
        if (pinnedConnection?.source === d.id && pinnedConnection.head === h.id) {
          pinnedConnection = hoveredConnection = null;
          selected = picked = null;
          render();
          return;
        }
        pinnedConnection = {source: d.id, head: h.id, template: target?.id};
        selected = {
          source: d.id,
          head: h.id
        };
        picked = null;
        render();
      };
    } else {
      count = links.filter(l => l.target === h.id).length;
      targetRows.set(h.id, row);
      row.append(pin);
      row.ondragover = e => {
        if (drag) {
          e.preventDefault();
          e.dataTransfer.dropEffect = 'link';
          row.classList.add('targeting');
        }
      };
      row.ondragleave = () => row.classList.remove('targeting');
      row.ondrop = e => {
        if (!drag) return;
        e.preventDefault();
        e.stopPropagation();
        const s = drag;
        drag = null;
        mouse = null;
        addConnection(s.source, s.head, h.id);
      };
      row.onclick = () => {
        if (pinnedConnection?.target === h.id) {
          pinnedConnection = hoveredConnection = null;
          selected = picked = null;
          render();
          return;
        }
        pinnedConnection = {target: h.id, template: target?.id};
        picked = null;
        if (selected) addConnection(selected.source, selected.head, h.id);
        else highlightConnections();
      };
    }
    if (count) pin.classList.add('used');
    if (isSource && count) row.append(elem('span', 'connection-label', 'Связан'));
    if (h.number) row.append(elem('span', 'hnum', h.number));
    row.append(elem('span', 'htxt', h.text));
    if (isSource) {
      const info = [];
      if (h.tables) info.push('табл. ' + h.tables);
      if (h.figures) info.push('рис. ' + h.figures);
      if (h.empty) info.push('пусто');
      if (info.length) row.append(elem('span', 'meta', info.join(' · ')));
      row.append(pin);
    } else if (count > 1) row.append(elem('span', 'count', count));
    c.append(row);
  });
  return c;
}
function zone(isSource) {
  const b = elem('button', 'drop');
  b.append(icon(isSource ? 'files' : 'file'), elem('b', '', isSource ? 'Добавить исходники' : 'Выбрать шаблон'), elem('span', '', isSource ? 'Документы, из которых возьмём разделы' : 'Документ, который наполним содержимым'), elem('span', 'drop-action', 'Выберите DOCX или перетащите сюда'));
  b.onclick = () => $(isSource ? 'inSrc' : 'inDst').click();
  return b;
}
function render() {
  if (pinnedConnection && (pinnedConnection.template !== target?.id || (pinnedConnection.source !== undefined && !sources.some(d => d.id === pinnedConnection.source)))) pinnedConnection = null;
  highlightConnections();
  sourceRows.clear();
  targetRows.clear();
  cards.clear();
  const left = $('left'),
    right = $('right'),
    scroll = [left.scrollTop, right.scrollTop];
  left.replaceChildren();
  right.replaceChildren();
  if (sources.length) sources.forEach((d, i) => left.append(makeCard(d, i, true)));else left.append(zone(true));
  if (mappingMode) {
    window.DocumentEditor?.hide();
    if (target) right.append(makeCard(target,0,false));else right.append(zone(false));
  } else if (target) {
    const editingDocument=target;
    window.DocumentEditor?.show(editingDocument,right,{
      getSources:()=>sources,
      onSaved:result=>{
        if(target?.id===editingDocument.id)target.headers=result.headers||target.headers;
        for(const source of sources)if(source.id===editingDocument.id)source.headers=result.headers||source.headers;
        if(result.heading_remap){
          links=links.flatMap(link=>{
            const next={...link};
            if(next.source===editingDocument.id){if(result.heading_remap[String(next.head)]===undefined)return [];next.head=result.heading_remap[String(next.head)];}
            if(target?.id===editingDocument.id){
              if(result.heading_remap[String(next.target)]===undefined)return [];
              next.target=result.heading_remap[String(next.target)];
            }
            return [next];
          });
        }
        if(result.project_revision)window.WorkspaceUI?.adoptRevision(result.project_revision);
        save();
      }
    }).catch(report);
  } else {
    window.DocumentEditor?.hide();
    const empty=elem('div','document-empty');
    const create=elem('button','primary','Создать документ');create.onclick=()=>createDocument();
    const upload=elem('button','','Открыть DOCX');upload.onclick=()=>$('inDst').click();
    empty.append(elem('h2','','Итоговый документ'),elem('p','','Создайте документ или откройте DOCX. Выделите текст в редакторе, чтобы найти его источники.'),create,upload);right.append(empty);
  }
  left.scrollTop = scroll[0];
  right.scrollTop = scroll[1];
  $('sourceCount').textContent = sources.length;
  $('overview').textContent = relCount(links.length);
  $('clearLinks').disabled = !links.length;
  updatePlanAction();
  $('buildHint').textContent = busy ? 'Идёт сборка…' : pending ? 'Добавьте документы из схемы.' : !sources.length ? 'Добавьте исходные документы.' : !target ? 'Создайте или загрузите итоговый документ.' : !links.length ? 'Создайте план или свяжите разделы.' : 'Документ готов к сборке.';
  $('export').disabled = !target || !links.length;
  $('emptyMap').hidden = Boolean(links.length);
  const activeLinks = new Set(links.map(l => matchKey(l.source, l.head, l.target)));
  for (const toggle of $('suggestions').querySelectorAll('input[role="switch"]')) {
    toggle.checked = activeLinks.has(toggle.dataset.key);
  }
  syncSuggestionGroups();
  highlightReview();
  $('matchesPanel').hidden = !sources.length || !target;
  for (const [id, complete] of [['stepSources', sources.length > 0], ['stepTemplate', Boolean(target)], ['stepLinks', links.length > 0]]) {
    $(id).classList.toggle('complete', complete);
  }
  $('saveDocument').disabled = !target || window.WorkspaceUI?.canEdit === false;
  $('downloadDocument').disabled = !target;
  $('addDst').title = target ? 'Заменить документ' : 'Загрузить документ';
  $('addDst').setAttribute('aria-label', $('addDst').title);
  $('hint').textContent = pending ? 'Добавьте документы, перечисленные в загруженной схеме.' : busy ? 'Отправляем документ на сборку…' : selected ? 'Теперь выберите раздел в шаблоне справа.' : links.length ? 'Двойной щелчок по связи открывает правило переноса.' : sources.length && target ? 'Выберите раздел слева, затем раздел в шаблоне справа.' : !sources.length ? 'Начните с исходников: добавьте один или несколько DOCX.' : 'Теперь выберите шаблон — документ с целевыми разделами.';
  drawSoon();
}
function drawSoon() {
  if (!frame) frame = requestAnimationFrame(() => {
    frame = 0;
    draw();
  });
}
function draw() {
  const layer = $('wires');
  layer.replaceChildren();
  if (!mappingMode) return;
  const board = layer.getBoundingClientRect();
  function end(row, doc, left) {
    const lane = $(left ? 'left' : 'right').getBoundingClientRect(),
      r = (row?.querySelector('.pin') || cards.get(doc))?.getBoundingClientRect();
    if (!r) return null;
    const y = r.top + r.height / 2,
      cy = Math.max(lane.top + 6, Math.min(lane.bottom - 6, y));
    return {
      x: row && cy === y ? r.left + r.width / 2 - board.left : (left ? lane.right - 6 : lane.left + 6) - board.left,
      y: cy - board.top,
      clip: !row || cy !== y
    };
  }
  function path(a, b) {
    const off = Math.max(16, (b.x - a.x) * .52);
    return 'M' + a.x + ' ' + a.y + ' C' + (a.x + off) + ' ' + a.y + ' ' + (b.x - off) + ' ' + b.y + ' ' + b.x + ' ' + b.y;
  }
  for (const [i, l] of links.entries()) {
    const a = end(sourceRows.get(sid(l.source, l.head)), l.source, true),
      b = end(targetRows.get(l.target), target?.id, false);
    if (!a || !b) continue;
    const score = matchScores.get(matchKey(l.source, l.head, l.target)) ?? l.similarity;
    const similarity = Number.isFinite(score) && score >= -1 && score <= 1 ? Math.round(score * 100) + '%' : '';
    const [name, symbol, color] = rules[l.rule],
      d = path(a, b),
      g = svg('g', {
        'data-link-index': i,
        'aria-label': name + ' ' + (i + 1) + (similarity ? ', сходство ' + similarity : ''),
        role: 'button',
        tabindex: 0
      });
    const title = svg('title', {});
    title.textContent = name + ' · ' + fromSource(l).headers[l.head].text + ' → ' + target.headers[l.target].text;
    if (similarity) title.textContent += '\nСходство по смыслу и словам: ' + similarity + '. Не вероятность правильной связи.';
    g.append(title);
    const defs = svg('defs', {}),
      marker = svg('marker', {
        id: 'arr' + i,
        viewBox: '0 0 8 8',
        refX: 7,
        refY: 4,
        markerWidth: 5,
        markerHeight: 5,
        orient: 'auto'
      });
    marker.append(svg('path', {
      d: 'M0 0L8 4L0 8z',
      fill: color
    }));
    defs.append(marker);
    layer.append(defs);
    g.append(svg('path', {
      d,
      fill: 'none',
      stroke: 'transparent',
      'stroke-width': 14,
      class: 'wire-hit'
    }), svg('path', {
      d,
      fill: 'none',
      stroke: color,
      'stroke-width': picked === l ? 3.5 : 1.9,
      'stroke-dasharray': a.clip || b.clip ? '5 4' : 'none',
      'marker-end': 'url(#arr' + i + ')',
      class: 'wire-path'
    }));
    const t = symbol + (similarity ? ' ' + similarity : '') + (!l.tables ? ' ⊘Т' : '') + (!l.figures ? ' ⊘Р' : ''),
      width = Math.max(22, t.length * 7 + 8),
      fraction = .5 + (i % 3 - 1) * .075;
    const off = Math.max(16, (b.x - a.x) * .52),
      u = 1 - fraction,
      v = fraction;
    const p = {
      x: u ** 3 * a.x + 3 * u * u * v * (a.x + off) + 3 * u * v * v * (b.x - off) + v ** 3 * b.x,
      y: (u ** 3 + 3 * u * u * v) * a.y + (3 * u * v * v + v ** 3) * b.y
    };
    const label = svg('g', {
      class: 'wire-label'
    });
    label.append(svg('rect', {
      x: p.x - width / 2,
      y: p.y - 9,
      width,
      height: 18,
      rx: 6,
      fill: '#252321',
      stroke: color
    }));
    const text = svg('text', {
      x: p.x,
      y: p.y + 4,
      'text-anchor': 'middle',
      'font-size': 12,
      fill: color
    });
    text.textContent = t;
    label.append(text);
    g.append(label);
    g.onclick = () => {
      if (g.getAttribute('aria-disabled') === 'true') return;
      if (!pinnedConnection) pinnedConnection = {...l, template: target?.id};
      picked = l;
      selected = null;
      highlightConnections();
      for (const group of layer.querySelectorAll('g[role]')) group.querySelector('.wire-path').setAttribute('stroke-width', group === g ? 3.5 : 1.9);
    };
    g.ondblclick = () => {
      if (g.getAttribute('aria-disabled') !== 'true') openRule(l);
    };
    g.onmouseenter = g.onfocus = () => highlightConnections(l);
    g.onmouseleave = g.onblur = () => highlightConnections();
    g.onkeydown = e => {
      if (g.getAttribute('aria-disabled') === 'true') return;
      if (e.key === 'Enter') {
        e.preventDefault();
        openRule(l);
      } else if (e.key === 'Delete') {
        picked = l;
      }
    };
    layer.append(g);
  }
  if (projectedNode) {
    const candidates = (projectedNode.source === undefined ? latestSuggestions.filter(s => s.target === projectedNode.target) : sourceSuggestions.filter(s => s.source === projectedNode.source && s.head === projectedNode.head)).sort((a, b) => b.score - a.score).slice(0, 3);
    for (const suggestion of candidates) {
      const a = end(sourceRows.get(sid(suggestion.source, suggestion.head)), suggestion.source, true),
        b = end(targetRows.get(suggestion.target), target?.id, false);
      if (!a || !b) continue;
      const percent = Math.round(suggestion.score * 100) + '%';
      layer.append(svg('path', {d: path(a, b), fill: 'none', stroke: '#df927f', 'stroke-width': 2, 'stroke-dasharray': '5 4', class: 'projection-path'}));
      const text = svg('text', {x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 - 7, 'text-anchor': 'middle', 'font-size': 12, fill: '#df927f', class: 'projection-label'});
      text.textContent = percent;
      layer.append(text);
    }
  }
  if (drag && mouse) {
    const a = end(sourceRows.get(sid(drag.source, drag.head)), drag.source, true);
    if (a) layer.append(svg('path', {
      d: path(a, {
        x: mouse.x - board.left,
        y: mouse.y - board.top
      }),
      fill: 'none',
      stroke: '#df927f',
      'stroke-width': 2,
      'stroke-dasharray': '4 3'
    }));
  }
  highlightConnections(hoveredConnection);
}
function openRule(l) {
  editing = l;
  const d = fromSource(l),
    h = d.headers[l.head];
  $('pair').textContent = d.name + ' / ' + h.text + ' → ' + target.headers[l.target].text;
  $('ruleType').value = l.rule;
  $('instruction').value = l.instruction;
  $('carryTables').checked = l.tables;
  $('carryFigures').checked = l.figures;
  $('tablesLabel').textContent = 'Перенос таблиц (' + h.tables + ')';
  $('figuresLabel').textContent = 'Перенос рисунков (' + h.figures + ')';
  ruleFields();
  $('ruleDlg').showModal();
}
function ruleFields() {
  const custom = $('ruleType').value === 'custom';
  $('customWrap').hidden = !custom;
  $('instruction').required = custom;
}
$('ruleType').onchange = ruleFields;
$('ruleForm').onsubmit = e => {
  e.preventDefault();
  const rule = $('ruleType').value,
    inst = $('instruction').value.trim();
  if (rule === 'custom' && !inst) {
    $('instruction').focus();
    return;
  }
  Object.assign(editing, {
    rule,
    instruction: rule === 'custom' ? inst : '',
    tables: $('carryTables').checked,
    figures: $('carryFigures').checked
  });
  $('ruleDlg').close();
  stateChanged();
};
function deleteLink(l) {
  links = links.filter(x => x !== l);
  picked = null;
  stateChanged();
}
$('clearLinks').onclick = () => {
  if (!links.length || !confirm('Удалить все связи из схемы? Документы останутся на месте.')) return;
  links = [];
  picked = selected = editing = pinnedConnection = hoveredConnection = projectedNode = reviewPair = suggestionUndo = null;
  stateChanged();
  notice('Все связи удалены.');
};
$('delLink').onclick = () => {
  deleteLink(editing);
  $('ruleDlg').close();
};
document.querySelectorAll('[data-close]').forEach(b => b.onclick = () => $(b.dataset.close).close());
$('server').onclick = () => {
  $('currentServer').textContent = location.origin;
  $('serverUrl').value = '';
  $('serverDlg').showModal();
};
$('serverForm').onsubmit = event => {
  event.preventDefault();
  location.assign($('serverUrl').value.trim());
};
window.addEventListener('keydown', e => {
  if (!mappingMode || e.target.isContentEditable || e.target.closest('textarea,input,select')) return;
  if (document.querySelector('dialog[open]')) return;
  if (e.key === 'Delete' && picked) {
    deleteLink(picked);
  } else if (e.key === 'Escape') {
    pinnedConnection = hoveredConnection = null;
    picked = null;
    selected = null;
    render();
  }
});
document.querySelector('.board').addEventListener('click', e => {
  if (pinnedConnection) return;
  if (e.target.closest('#grid') || e.target === $('left') || e.target === $('right')) {
    pinnedConnection = hoveredConnection = null;
    selected = picked = null;
    render();
  }
});
document.querySelector('.board').addEventListener('dblclick', e => {
  if (e.target.closest('#wires g[role="button"]')) return;
  if (e.target.closest('#left .row, #right .row, .board-header, .lane-header')) return;
  if (!pinnedConnection) return;
  pinnedConnection = hoveredConnection = null;
  selected = picked = null;
  render();
});
['left', 'right'].forEach(id => {
  const lane = $(id);
  lane.onscroll = drawSoon;
  lane.ondragover = e => {
    if (e.dataTransfer.types.includes('Files')) {
      e.preventDefault();
      lane.classList.add('over');
    }
  };
  lane.ondragleave = () => lane.classList.remove('over');
  lane.ondrop = e => {
    e.preventDefault();
    lane.classList.remove('over');
    if (e.dataTransfer.files.length) upload(e.dataTransfer.files, id === 'left').catch(report);
  };
});
document.addEventListener('dragover', e => {
  if (drag) {
    mouse = {
      x: e.clientX,
      y: e.clientY
    };
    drawSoon();
  }
});
window.addEventListener('resize', drawSoon);
async function upload(files, isSource) {
  if (!isSource && files.length > 1) throw Error('Выберите один итоговый документ.');
  for (const file of files) {
    if (!file.name.toLowerCase().endsWith('.docx')) throw Error('Допускаются только файлы DOCX.');
    const fd = new FormData();
    fd.append('file', file);
    const d = await api('docs', {
      method: 'POST',
      body: fd
    });
    if (isSource) sources.push(d);else {
      const remap = target && links.length && !pending ? Scheme.pack(sources, target, links) : null;
      target = d;
      if (remap) {
        pending = remap;
      }
    }
    tryPending();
    stateChanged();
    if (!d.headers.length) notice('В «' + d.name + '» не найдены заголовки, заданные стилями.', true);
  }
}
$('addSrc').onclick = () => $('inSrc').click();
$('addDst').onclick = () => $('inDst').click();
for (const [id, isSource] of [['inSrc', true], ['inDst', false]]) $(id).onchange = async e => {
  try {
    await upload([...e.target.files], isSource);
  } catch (err) {
    report(err);
  } finally {
    e.target.value = '';
  }
};
$('import').onclick = () => $('inMap').click();
$('inMap').onchange = async e => {
  try {
    if (e.target.files[0]) applyScheme(JSON.parse(await e.target.files[0].text()));
  } catch (err) {
    report(err);
  } finally {
    e.target.value = '';
  }
};
$('export').onclick = () => {
  const blob = new Blob([JSON.stringify(Scheme.pack(sources, target, links), null, 2)], {
    type: 'application/json'
  });
  const a = elem('a');
  a.href = URL.createObjectURL(blob);
  a.download = 'схема_' + target.name.replace(/\.docx$/i, '') + '.json';
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
};
$('demo').onclick = async () => {
  if ((sources.length || target) && !confirm('Заменить текущую схему демонстрационными документами?')) return;
  try {
    const d = await post('demo', {});
    sources = d.sources;
    target = d.target;
    collapsed.clear();
    applyScheme(d.scheme);
  } catch (e) {
    report(e);
  }
};
const cfg = () => ({
  base: $('base').value.trim(),
  model: $('model').value.trim(),
  token: $('token').value,
  no_think: $('noThink').checked
});
let testedConfig = '';
$('config').onclick = () => {
  for (const k of ['base', 'model', 'token']) $(k).value = settings[k];
  $('noThink').checked = settings.no_think;
  $('remember').checked = Boolean(localStorage.getItem('docflow.key'));
  $('checkResult').textContent = '';
  $('configDlg').showModal();
};
$('models').onclick = async () => {
  try {
    const {
      models
    } = await post('models', cfg());
    $('modelNames').replaceChildren(...models.map(s => {
      const o = elem('option');
      o.value = s;
      return o;
    }));
    if (!cfg().model && models.length) $('model').value = models[0];
    $('checkResult').textContent = 'Моделей в списке: ' + models.length;
  } catch (e) {
    $('checkResult').textContent = e.message;
  }
};
$('test').onclick = async () => {
  const current = cfg();
  $('test').disabled = true;
  $('checkResult').textContent = 'Ожидание ответа…';
  try {
    const r = await post('check', current);
    $('checkResult').textContent = r.message;
    testedConfig = JSON.stringify(current);
  } catch (e) {
    $('checkResult').textContent = e.message;
    testedConfig = '';
  } finally {
    $('test').disabled = false;
  }
};
$('settingsForm').onsubmit = e => {
  e.preventDefault();
  settings = cfg();
  connected = JSON.stringify(settings) === testedConfig;
  const {
    token,
    ...prefs
  } = settings;
  localStorage.setItem('docflow.config', JSON.stringify(prefs));
  if ($('remember').checked) localStorage.setItem('docflow.key', token);else localStorage.removeItem('docflow.key');
  setConnection();
  $('configDlg').close();
};
async function generateDocument() {
  try { await window.DocumentEditor?.flush(); } catch(e) { report(e); return; }
  busy = true;
  render();
  try {
    const started = await post('jobs', {
      sources: sources.map(d => d.id),
      template: target.id,
      links,
      service: links.every(l => l.rule === 'direct') ? {} : settings
    });
    openingJob=started.id;
    await refreshJobs();
    $('resultsPanel').open = openingJob!==null;
  } catch (e) {
    report(e);
  } finally {
    busy = false;
    render();
  }
}
const statusText = {
  queued: 'В очереди',
  running: 'В работе',
  done: 'Готово',
  error: 'Ошибка'
};
async function refreshJobs() {
  const data = await api('jobs'),
    host = $('jobs');
  const ready=data.find(job=>job.id===openingJob && job.status==='done');
  if(ready){
    openingJob=null;
    target=await api('jobs/'+ready.id+'/edit',{method:'POST'});
    setMappingView(false);
    $('resultsPanel').open=true;
    stateChanged();
  }
  host.replaceChildren();
  $('jobCount').textContent = data.length;
  if (!data.length) {
    host.append(elem('div', 'emptyjobs', 'После сборки откройте результат в редакторе и скачайте DOCX.'));
    return;
  }
  for (const j of data) {
    const row = elem('div', 'jobrow'),
      info = elem('div');
    info.append(elem('div', 'jobname', j.name));
    const secs = Math.max(0, Math.floor((j.finished || Date.now() / 1000) - (j.started || j.created)));
    info.append(elem('div', 'job-meta', new Date(j.created * 1000).toLocaleString('ru-RU') + ' · ' + relCount(j.links) + ' · ' + secs + ' с'));
    const partial = j.status === 'done' && j.rejected > 0;
    const state = partial ? 'Готово с отклонениями · без изменений: ' + j.rejected : statusText[j.status] + (j.queue ? ' №' + j.queue : '');
    row.append(info, elem('div', 'spacer'), elem('span', 'job-status ' + j.status + (partial ? ' warn' : ''), state));
    if (j.status === 'running' || j.status === 'queued') {
      const p = elem('progress');
      p.max = j.total || 1;
      p.value = j.done;
      row.append(p, elem('span', 'job-meta', j.done + ' / ' + j.total));
      row.append(elem('div', 'jobmsg', j.step));
    }
    if (j.status === 'done') {
      const edit = elem('button', '', 'Редактировать');
      edit.onclick = async () => {
        try {
          target = await api('jobs/' + j.id + '/edit', {method:'POST'});
          setMappingView(false);
          $('resultsPanel').open=false;
          stateChanged();
        } catch(e) { report(e); }
      };
      row.append(edit);
    }
    if (!['queued', 'running'].includes(j.status)) row.append(iconBtn('trash', 'Удалить задание', async () => {
      if (confirm('Удалить задание и его результат?')) try {
        await api('jobs/' + j.id, {
          method: 'DELETE'
        });
        await refreshJobs();
      } catch (e) {
        report(e);
      }
    }));
    if (j.error) row.append(elem('div', 'jobmsg', j.error));
    for (const w of j.warnings) row.append(elem('div', 'jobmsg', w));
    host.append(row);
  }
}
function syncSuggestionGroups() {
  const covered = new Set(links.map(l => l.target));
  $('suggestionCoverage').textContent = target ? 'Связаны разделы: ' + covered.size + ' из ' + target.headers.length : '';
  for (const group of $('suggestions').querySelectorAll('.suggestion-group')) {
    const count = links.filter(l => l.source === Number(group.dataset.source)).length;
    group.querySelector('.group-state').textContent = count ? 'Добавлено: ' + count : 'Без изменений';
  }
  $('undoSuggestion').hidden = !suggestionUndo || suggestionUndo.template !== target?.id;
}
function highlightReview() {
  document.querySelectorAll('.row.reviewing').forEach(row => row.classList.remove('reviewing'));
  if (!reviewPair || reviewPair.template !== target?.id) return;
  sourceRows.get(sid(reviewPair.source, reviewPair.head))?.classList.add('reviewing');
  targetRows.get(reviewPair.target)?.classList.add('reviewing');
}
function sectionPreview(id, head) {
  const key = JSON.stringify([id, head]);
  if (!previewCache.has(key)) previewCache.set(key, api('docs/' + id + '/sections/' + head).catch(error => {
    previewCache.delete(key);
    throw error;
  }));
  return previewCache.get(key);
}
function renderSuggestions(force = false) {
  const host = $('suggestions'), templateId = target?.id;
  const workspace = JSON.stringify([templateId, sources.map(d => d.id)]);
  if (workspace !== suggestionWorkspace) {
    suggestionWorkspace = workspace;
    filterTargets = null;
    $('suggestionFilter').value = 'all';
    suggestionUndo = null;
    previewCache.clear();
  }
  const signature = JSON.stringify([templateId, sources.map(d => d.id), latestSuggestions]);
  if (!force && signature === suggestionSignature) return;
  suggestionSignature = signature;
  reviewPair = null;
  highlightReview();
  host.replaceChildren();
  $('suggestionTools').hidden = !latestSuggestions.length;
  if (!target) return;
  for (const source of sources) {
    const candidates = latestSuggestions.filter(s => s.source === source.id && (!filterTargets || filterTargets.has(s.target))).sort((a, b) => b.score - a.score);
    if (!candidates.length) continue;
    const group = elem('details', 'suggestion-group');
    group.dataset.source = source.id;
    const groupTitle = elem('summary', 'suggestion-group-title');
    groupTitle.append(elem('h3', '', source.name), elem('span', 'group-state'));
    group.append(groupTitle);
    for (const suggestion of candidates) {
      const sh = source.headers[suggestion.head], heading = target.headers[suggestion.target];
      if (!sh || !heading) continue;
      const row = elem('div', 'suggestion-row');
      const details = elem('details', 'candidate-preview'), summary = elem('summary');
      const mapping = elem('span', 'candidate-mapping');
      const sourceHeading = elem('span', 'candidate-heading', sh.text);
      sourceHeading.title = sh.text;
      const targetHeading = elem('span', 'candidate-heading', heading.text);
      targetHeading.title = heading.text;
      const sourceSide = elem('span', 'candidate-source');
      sourceSide.append(elem('span', 'candidate-label', 'Из исходника'), sourceHeading);
      const arrow = elem('span', 'candidate-arrow', '→');
      arrow.setAttribute('aria-hidden', 'true');
      const targetSide = elem('span', 'candidate-target');
      targetSide.append(elem('span', 'candidate-label', 'В шаблон'), targetHeading);
      mapping.append(sourceSide, arrow, targetSide);
      summary.append(mapping);
      const preview = elem('div', 'preview-columns');
      details.append(summary, preview);
      details.ontoggle = async () => {
        if (!details.isConnected) return;
        if (!details.open) {
          if (reviewPair?.key === toggle.dataset.key) reviewPair = null;
          highlightReview();
          return;
        }
        reviewPair = {...suggestion, template: templateId, key: toggle.dataset.key};
        highlightReview();
        if (preview.childElementCount) return;
        preview.textContent = 'Загружаем текст…';
        try {
          const excerpts = await Promise.all([sectionPreview(source.id, suggestion.head), sectionPreview(templateId, heading.id)]);
          preview.replaceChildren();
          for (const [i, excerpt] of excerpts.entries()) {
            const pane = elem('div', 'preview-pane');
            pane.append(elem('strong', '', i ? 'В шаблоне' : 'В исходнике'), elem('p', '', excerpt.text || 'Раздел пуст.'));
            if (excerpt.truncated) pane.append(elem('small', '', 'Показаны первые 2500 символов.'));
            preview.append(pane);
          }
        } catch (error) { preview.textContent = error.message; }
      };
      row.append(details);
      const percent = Math.round(suggestion.score * 100);
      const score = elem('span', 'suggestion-score ' + (percent >= 70 ? 'score-high' : percent >= 40 ? 'score-medium' : 'score-low'), percent + '%');
      score.title = 'Сходство по смыслу и словам, не вероятность правильной связи';
      score.setAttribute('aria-label', 'Сходство по смыслу и словам ' + percent + '%');
      const control = elem('span', 'suggestion-toggle'), toggle = elem('input');
      toggle.type = 'checkbox';
      toggle.setAttribute('role', 'switch');
      toggle.setAttribute('aria-label', source.name + ': ' + sh.text + ' → ' + heading.text + ' (сходство ' + percent + '%)');
      toggle.dataset.key = matchKey(suggestion.source, suggestion.head, suggestion.target);
      toggle.checked = links.some(l => l.source === suggestion.source && l.head === suggestion.head && l.target === suggestion.target);
      toggle.onchange = () => {
        if (target?.id !== templateId || !sources.some(d => d.id === suggestion.source)) return;
        const existing = links.find(l => l.source === suggestion.source && l.head === suggestion.head && l.target === suggestion.target);
        if (Boolean(existing) === toggle.checked) return;
        suggestionUndo = {template: templateId, source: suggestion.source, head: suggestion.head, target: suggestion.target, link: existing ? {...existing} : null};
        if (toggle.checked) addConnection(suggestion.source, suggestion.head, suggestion.target, suggestion.score);
        else { deleteLink(existing); notice('Связь убрана из схемы.'); }
      };
      const track = elem('span', 'toggle-track');
      track.setAttribute('aria-hidden', 'true');
      control.append(toggle, track);
      row.append(score, control);
      group.append(row);
    }
    host.append(group);
  }
  if (latestSuggestions.length && !host.childElementCount) host.append(elem('p', 'fine', 'Разделов без связей нет. Выберите «Все разделы».'));
  syncSuggestionGroups();
}
$('suggestionFilter').onchange = () => {
  filterTargets = $('suggestionFilter').value === 'unlinked' ? new Set(target.headers.filter(h => !links.some(l => l.target === h.id)).map(h => h.id)) : null;
  renderSuggestions(true);
};
$('undoSuggestion').onclick = () => {
  if (!suggestionUndo || suggestionUndo.template !== target?.id) return;
  const previous = suggestionUndo;
  links = links.filter(l => l.source !== previous.source || l.head !== previous.head || l.target !== previous.target);
  if (previous.link && fromSource(previous.link)?.headers[previous.head] && target.headers[previous.target]) links.push(previous.link);
  suggestionUndo = null;
  picked = selected = null;
  stateChanged();
  notice('Переключение отменено.');
};
async function refreshMatches(retry = false) {
  if (matching) return;
  const host = $('suggestions');
  if (!sources.length || !target) {
    $('indexProgress').hidden = true;
    $('indexProgress').replaceChildren();
    $('indexSummary').textContent = 'Необязательно';
    $('indexStatus').textContent = 'Добавьте исходные документы и шаблон.';
    $('retryIndex').hidden = true;
    host.replaceChildren();
      latestSuggestions = sourceSuggestions = [];
    suggestionSignature = '';
    $('suggestionTools').hidden = true;
    return;
  }
  const sourceIds = sources.map(d => d.id), targetId = target.id;
  matching = true;
  try {
    const result = await post('matches', {sources: sourceIds, template: targetId, pairs: links.map(({source, head, target}) => [source, head, target]), retry});
    if (target?.id !== targetId || JSON.stringify(sources.map(d => d.id)) !== JSON.stringify(sourceIds)) return;
    matchScores.clear();
    for (const suggestion of result.suggestions) {
      matchScores.set(matchKey(suggestion.source, suggestion.head, suggestion.target), suggestion.score);
    }
    for (const score of result.scores || []) {
      matchScores.set(matchKey(score.source, score.head, score.target), score.score);
    }
    drawSoon();
    const states = Object.entries(result.statuses);
    const failed = states.filter(([, s]) => s.status === 'error');
    const waiting = states.filter(([, s]) => s.status === 'queued' || s.status === 'running');
    const progressHost = $('indexProgress');
    if (waiting.length && progressHost.hidden) $('matchesPanel').open = true;
    progressHost.hidden = !waiting.length && !failed.length;
    progressHost.replaceChildren();
    $('indexSummary').textContent = waiting.length ? 'Готово ' + states.filter(([, s]) => s.status === 'done').length + ' / ' + states.length : 'Необязательно';
    const phases = {queued: 'В очереди', loading: 'Загрузка модели', preparing: 'Подготовка текста', saving: 'Сохранение', done: 'Готово', error: 'Ошибка'};
    for (const [id, state] of states) {
      const row = elem('div', 'index-item');
      const name = sources.find(d => d.id === id)?.name || target.name;
      const percentage = state.total > 0 ? Math.floor(state.done / state.total * 100) : null;
      let label = phases[state.phase || state.status] || 'Подготовка';
      if (state.phase === 'encoding') {
        label = percentage + '% · ' + state.done + ' / ' + state.total + ' фрагментов';
        label += state.eta_seconds != null ? ' · осталось ≈ ' + (state.eta_seconds >= 60 ? Math.ceil(state.eta_seconds / 60) + ' мин' : Math.max(1, state.eta_seconds) + ' с') : ' · оцениваем время…';
      }
      row.append(elem('strong', '', name), elem('span', '', label));
      if (state.status !== 'error') {
        const bar = elem('progress');
        bar.max = state.total || 1;
        if (state.status === 'done') bar.value = bar.max;
        else if (state.total > 0) bar.value = state.done;
        bar.setAttribute('aria-label', 'Индексация ' + name);
        row.append(bar);
      }
      progressHost.append(row);
    }
    $('retryIndex').hidden = !failed.length;
    if (failed.length) {
      $('indexStatus').textContent = 'Индексация не выполнена: ' + failed.map(([id, s]) => (sources.find(d => d.id === id)?.name || target.name) + ' — ' + s.error).join('; ');
    } else if (waiting.length) {
      $('indexStatus').textContent = 'Индексация документов: осталось ' + waiting.length + '.';
    } else {
      $('indexStatus').textContent = result.suggestions.length ? 'Документы проиндексированы. Раскройте кандидата, чтобы сравнить тексты перед выбором.' : 'Предложений нет: проверьте наличие заголовков.';
    }
    latestSuggestions = result.suggestions;
    sourceSuggestions = result.source_suggestions || [];
    renderSuggestions();
  } catch (e) {
    $('indexStatus').textContent = e.message;
  } finally {
    matching = false;
  }
}
$('retryIndex').onclick = () => refreshMatches(true);
async function init() {
  const projectState = await window.WorkspaceUI?.init();
  if (window.WorkspaceUI?.needsProject) return;
  const defaults = await api('config');
  const previousStorage = localStorage.getItem('docflow.storage_id');
  if (defaults.storage_id && ((previousStorage && previousStorage !== defaults.storage_id) || (!previousStorage && defaults.empty))) {
    for (const key of ['docflow.workspace','docflow.config','docflow.key']) localStorage.removeItem(key);
  }
  if (defaults.storage_id) localStorage.setItem('docflow.storage_id',defaults.storage_id);
  settings = {
    ...settings,
    base: defaults.base,
    model: defaults.model,
    ...JSON.parse(localStorage.getItem('docflow.config') || '{}'),
    token: localStorage.getItem('docflow.key') || ''
  };
  const state = projectState ?? JSON.parse(localStorage.getItem('docflow.workspace') || '{}');
  let expired = false;
  async function load(id) {
    try {
      return await api('docs/' + id);
    } catch (e) {
      expired = true;
      return null;
    }
  }
  sources = (await Promise.all((state.sources || []).map(load))).filter(Boolean);
  target = state.target ? await load(state.target) : null;
  collapsed = new Set(state.collapsed || []);
  links = (state.links || []).filter(l => target?.headers[l.target] && fromSource(l)?.headers[l.head]);
  pending = state.pending || null;
  tryPending();
  setConnection();
  render();
  if (expired) notice('Часть документов недоступна. Загрузите их повторно.', true);
  await refreshJobs();
  await refreshMatches();
  setInterval(() => {
    if (!document.hidden) {
      refreshJobs().catch(() => {});
      refreshMatches().catch(() => {});
    }
  }, 2200);
}
async function createDocument() {
  try {
    await window.DocumentEditor?.flush();
    target=await post('documents',{});links=[];
    setMappingView(false);
    stateChanged();
  } catch(e) {report(e);}
}
function canBuildFromLinks() {
  return Boolean(sources.length && target && links.length && !pending && !$('planInput').value.trim());
}
function updatePlanAction() {
  const button = $('run');
  button.disabled = busy || !sources.length;
  button.textContent = busy ? 'В работе…' : canBuildFromLinks() ? 'Сформировать' : 'Подготовить';
}
function planningTools() {
  const tools = document.querySelector('.tools');
  $('planInput').addEventListener('input', updatePlanAction);
  $('planRequest').onsubmit = e => { e.preventDefault(); if (canBuildFromLinks()) { generateDocument(); return; } window.DocumentOrchestrator.open({
    request: $('planInput').value,
    getSources:()=>sources, getService:()=>settings,
    flush:()=>window.DocumentEditor?.flush(),
    onTemplate:doc=>{target=doc;links=[];setMappingView(false);stateChanged();},
    onStarted:async id=>{openingJob=id;await refreshJobs();$('resultsPanel').open=openingJob!==null;}
  }); };
  const mode = elem('button','','Связи');
  mode.title='Связи разделов';mode.setAttribute('aria-label','Связи разделов');
  mode.id='mappingMode';mode.setAttribute('aria-pressed','false');
  mode.onclick=async()=>{
    try {
      await window.DocumentEditor?.flush();
      setMappingView(!mappingMode);
      render();
    } catch(e) { report(e); }
  };
  $('newDocument').onclick=()=>createDocument();
  $('saveDocument').onclick=async()=>{try{await window.DocumentEditor?.active?.flush();}catch(e){report(e);}};
  $('downloadDocument').onclick=()=>window.DocumentEditor?.active?.download();
  tools.append(mode);
  const sourceToggle = document.querySelector('.mobile-source-toggle');
  const narrow = matchMedia('(max-width:650px)');
  const updateSourceToggle = () => {
    const open = narrow.matches ? document.body.classList.contains('sources-open') : !document.body.classList.contains('sources-collapsed');
    sourceToggle.setAttribute('aria-expanded', String(open));
    sourceToggle.setAttribute('aria-label', open ? 'Скрыть источники документов' : 'Показать источники документов');
    sourceToggle.title = open ? 'Скрыть источники' : 'Показать источники';
    sourceToggle.textContent = open ? '‹' : '›';
  };
  sourceToggle.onclick = () => {
    document.body.classList.toggle(narrow.matches ? 'sources-open' : 'sources-collapsed');
    updateSourceToggle();
  };
  narrow.addEventListener('change', updateSourceToggle);
  updateSourceToggle();
}
planningTools();
init().catch(report);
