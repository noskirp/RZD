from pathlib import Path
from docx import Document
from docx.shared import Pt, Cm
from docx.enum.text import WD_ALIGN_PARAGRAPH

ROOT = Path(__file__).parent

def para(doc, value, transferred=False):
    p = doc.add_paragraph(value)
    if transferred:
        p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        p.paragraph_format.first_line_indent = Cm(1.25)
        p.paragraph_format.line_spacing = Pt(18)
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(0)
        for run in p.runs:
            run.font.name = 'Times New Roman'
            run.font.size = Pt(14)
    return p

def table(doc):
    t = doc.add_table(rows=2, cols=2)
    t.style = 'Table Grid'
    for cell, value in zip((c for row in t.rows for c in row.cells), ('Параметр', 'Значение', 'Интервал', '15 минут')):
        cell.text = value

def save(doc, name):
    doc.save(ROOT / name)

a = Document()
a.add_heading('Подготовка', level=1)
para(a, 'Оператор проверяет наличие исходных документов.')
a.add_heading('Проверка', level=1)
para(a, 'Перед запуском проверьте параметры.')
para(a, 'Таблица 1 – Параметры проверки')
table(a)
para(a, 'После проверки сохраните протокол.')
a.add_heading('Пустой раздел', level=1)
save(a, '01_источник_регламент.docx')

b = Document()
b.add_heading('Дополнительные действия', level=1)
para(b, 'Ответственный утверждает протокол в течение 2 дней.')
save(b, '02_источник_дополнение.docx')

t = Document()
t.add_heading('Порядок работы', level=1)
para(t, 'Существующий текст шаблона.')
t.add_heading('Контроль', level=1)
para(t, 'Существующее требование контроля.')
save(t, '03_шаблон.docx')

def target():
    d = Document()
    d.add_heading('Порядок работы', level=1)
    para(d, 'Существующий текст шаблона.')
    return d

d = target()
para(d, 'Оператор проверяет наличие исходных документов.', True)
d.add_heading('Контроль', level=1)
para(d, 'Существующее требование контроля.')
save(d, '04_ожидаемый_случай_1.docx')

d = target()
para(d, 'Оператор проверяет наличие исходных документов.', True)
para(d, 'Ответственный утверждает протокол в течение 2 дней.', True)
d.add_heading('Контроль', level=1)
para(d, 'Существующее требование контроля.')
save(d, '05_ожидаемый_случай_2.docx')

d = target()
d.add_heading('Контроль', level=1)
para(d, 'Существующее требование контроля.')
para(d, 'Перед запуском проверьте параметры.', True)
para(d, 'Таблица 1 – Параметры проверки')
table(d)
para(d, 'После проверки сохраните протокол.', True)
save(d, '06_ожидаемый_случай_3.docx')
