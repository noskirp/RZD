'use strict';

const Scheme = (() => {
  const norm = s => s.trim().toLocaleLowerCase('ru').replace(/\s+/g, ' ');
  const heading = h => ({
    text: h.text,
    number: h.number,
    pos: h.pos
  });
  function match(ref, doc) {
    const candidates = doc.headers.filter(h => norm(h.text) === norm(ref.text));
    candidates.sort((a, b) => Number(b.number === ref.number) - Number(a.number === ref.number) || Math.abs(a.pos - ref.pos) - Math.abs(b.pos - ref.pos) || a.pos - b.pos);
    return candidates[0];
  }
  function pack(sources, target, links) {
    return {
      version: 1,
      sources: sources.map(d => d.name),
      template: target.name,
      links: links.map(l => {
        const n = sources.findIndex(d => d.id === l.source);
        return {
          document: n + 1,
          from: heading(sources[n].headers[l.head]),
          to: heading(target.headers[l.target]),
          rule: l.rule,
          instruction: l.instruction,
          tables: l.tables,
          figures: l.figures
        };
      })
    };
  }
  function validate(s) {
    const ref = h => h && typeof h.text === 'string' && typeof h.number === 'string' && Number.isInteger(h.pos) && h.pos >= 0;
    if (!s || s.version !== 1 || !Array.isArray(s.sources) || !s.sources.every(x => typeof x === 'string') || typeof s.template !== 'string' || !Array.isArray(s.links) || !s.links.every(l => Number.isInteger(l.document) && l.document >= 1 && l.document <= s.sources.length && ref(l.from) && ref(l.to) && ['direct', 'shorten', 'expand', 'custom'].includes(l.rule) && typeof l.instruction === 'string' && (l.rule !== 'custom' || l.instruction.trim()) && typeof l.tables === 'boolean' && typeof l.figures === 'boolean')) throw Error('Файл не соответствует формату схемы версии 1.');
    return s;
  }
  function restore(s, sources, target) {
    const links = [],
      missing = [];
    for (const l of s.links) {
      const doc = sources[l.document - 1],
        a = match(l.from, doc),
        b = match(l.to, target);
      if (!a || !b) {
        missing.push([!a && doc.name + ' / ' + l.from.text, !b && target.name + ' / ' + l.to.text].filter(Boolean).join(', '));
        continue;
      }
      if (!links.some(x => x.source === doc.id && x.head === a.id && x.target === b.id)) links.push({
        source: doc.id,
        head: a.id,
        target: b.id,
        rule: l.rule,
        instruction: l.instruction,
        tables: l.tables,
        figures: l.figures
      });
    }
    return {
      links,
      missing
    };
  }
  return {
    pack,
    validate,
    restore
  };
})();
if (typeof module !== 'undefined') module.exports = Scheme;
