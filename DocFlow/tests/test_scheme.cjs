'use strict';

const {
  test
} = require('node:test');
const assert = require('node:assert/strict');
const Scheme = require('../docflow/static/scheme.js');
const h = (id, text, number, pos) => ({
  id,
  text,
  number,
  pos
});
const source = {
  id: 'a',
  name: 'Источник.docx',
  headers: [h(0, 'Режим', '1', 5), h(1, 'Режим', '2', 9)]
};
const target = {
  id: 't',
  name: 'Шаблон.docx',
  headers: [h(0, 'Сборка', '1', 12)]
};
const link = {
  source: 'a',
  head: 1,
  target: 0,
  rule: 'custom',
  instruction: 'Будущее время',
  tables: false,
  figures: true
};
const pack = () => Scheme.pack([source], target, [link]);
test('Схема переносится между сеансами с новыми ID', () => {
  const d = {
    ...source,
    id: 'next'
  };
  assert.deepEqual(Scheme.restore(pack(), [d], target).links, [{
    ...link,
    source: 'next'
  }]);
});
test('Повторяющийся заголовок выбирается сначала по номеру', () => {
  const d = {
    ...source,
    headers: [h(0, 'Режим', '2', 110), h(1, 'Режим', '1', 9)]
  };
  assert.equal(Scheme.restore(pack(), [d], target).links[0].head, 0);
});
test('Без совпавшего номера выбирается ближайшая позиция', () => {
  const d = {
    ...source,
    headers: [h(0, 'Режим', '6', 40), h(1, 'Режим', '7', 11)]
  };
  assert.equal(Scheme.restore(pack(), [d], target).links[0].head, 1);
});
test('Замена шаблона сообщает потерянную цель', () => {
  const r = Scheme.restore(pack(), [source], {
    ...target,
    headers: [h(0, 'Другое', '1', 12)]
  });
  assert.equal(r.links.length, 0);
  assert.match(r.missing[0], /Сборка/);
});
test('Формат и обязательное пользовательское правило проверяются', () => {
  assert.throws(() => Scheme.validate({
    version: 2
  }));
  const s = pack();
  s.links[0].instruction = '  ';
  assert.throws(() => Scheme.validate(s));
});
test('В экспорт попадают только заголовки и параметры связей', () => {
  const s = Scheme.pack([source], target, [{
    ...link,
    token: 'test-secret'
  }]);
  assert.equal(JSON.stringify(s).includes('test-secret'), false);
  assert.deepEqual(Scheme.validate(s), s);
});
