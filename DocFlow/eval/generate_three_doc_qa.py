"""Build a small, deliberately conflicting document corpus and separate answer key."""
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

from docx import Document
from docx.shared import Inches, Pt, RGBColor
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

ROOT = Path(__file__).resolve().parent / 'datasets' / 'three_doc_qa'
SPECS = [
    dict(id='A', file='01_A_Паспорт_СК-240_ред1.docx', model='СК-240', edition='1', date='01.02.2026',
         status='Основной паспорт', marker='ALFA-731', working='от −20 до +40', storage='от −40 до +60',
         transport='от −45 до +65', voltage='24', power='12', protection='IP54', mass='1,8',
         interval=12, error='ошибка внутренней памяти', warranty=None, pressure=None),
    dict(id='B', file='02_B_Архив_СК-240_ред0.docx', model='СК-240', edition='0', date='15.11.2025',
         status='Архивный паспорт', marker='BRAVO-964', working='от −10 до +35', storage='от −25 до +50',
         transport='от −30 до +55', voltage='12', power='9', protection='IP42', mass='1,4',
         interval=6, error='ошибка датчика положения', warranty=18, pressure='0,8'),
    dict(id='C', file='03_C_Паспорт_СК-240_Pro_ред1.docx', model='СК-240 Pro', edition='1', date='01.03.2026',
         status='Паспорт другой модификации', marker='CHARLIE-582', working='от −30 до +55', storage='от −50 до +70',
         transport='от −55 до +75', voltage='48', power='18', protection='IP67', mass='2,3',
         interval=24, error='ошибка связи с модулем отображения', warranty=36, pressure='1,2'),
]
FIELDS = [('working','Рабочая температура','°C'), ('storage','Температура хранения','°C'),
          ('transport','Температура транспортирования','°C'), ('voltage','Номинальное напряжение','В'),
          ('power','Потребляемая мощность','Вт'), ('protection','Степень защиты',''), ('mass','Масса','кг')]


def build(spec):
    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Inches(8.5), Inches(11)
    sec.top_margin = sec.bottom_margin = sec.left_margin = sec.right_margin = Inches(1)
    for name in ('Normal','Title','Heading 1','Heading 2'):
        style = doc.styles[name]
        style.font.name = 'Times New Roman'
        style.font.color.rgb = RGBColor(0,0,0)
        style.font.size = Pt(12 if name=='Normal' else 17 if name=='Title' else 14)
        style.paragraph_format.line_spacing = 1.1
        style.paragraph_format.space_after = Pt(6)
        style.paragraph_format.space_before = Pt(0 if name in ('Normal','Title') else 10)
        if name.startswith('Heading'): style.paragraph_format.keep_with_next = True
        fonts = style.element.get_or_add_rPr().get_or_add_rFonts()
        for attr in ('asciiTheme','hAnsiTheme','eastAsiaTheme','cstheme'):
            fonts.attrib.pop(qn('w:'+attr), None)
        for attr in ('ascii','hAnsi','eastAsia','cs'): fonts.set(qn('w:'+attr),'Times New Roman')
    for border in doc.styles['Title'].element.xpath('./w:pPr/w:pBdr'):
        border.getparent().remove(border)
    doc.core_properties.author = 'DocFlow synthetic evaluation'
    doc.core_properties.title = spec['model']+'. Технический паспорт'
    doc.add_paragraph(spec['model']+'. Технический паспорт', style='Title')
    p = doc.add_paragraph('СИНТЕТИЧЕСКИЕ ДАННЫЕ. Вымышленное изделие для проверки поиска.')
    for run in p.runs: run.font.size=Pt(10)
    doc.add_paragraph('Регистрационный маркер документа: '+spec['marker']+'.')
    doc.add_heading('1. Идентификация и применимость', level=1)
    doc.add_paragraph(f"Документ {spec['id']}. {spec['status']}. Редакция {spec['edition']} от {spec['date']}. Характеристики относятся к контроллеру индикации {spec['model']} в указанной редакции паспорта.")
    doc.add_heading('2. Технические характеристики', level=1)
    table = doc.add_table(rows=1, cols=3)
    table.style = 'Table Grid'
    table.autofit = False
    widths = (3.15,1.9,1.45)
    for col,width in zip(table.columns,widths): col.width=Inches(width)
    for cell,width,value in zip(table.rows[0].cells,widths,('Параметр','Значение','Единица')):
        cell.width=Inches(width);cell.text=value
        shade=OxmlElement('w:shd');shade.set(qn('w:fill'),'E9ECEF');cell._tc.get_or_add_tcPr().append(shade)
        for run in cell.paragraphs[0].runs: run.bold=True
    repeat=OxmlElement('w:tblHeader');table.rows[0]._tr.get_or_add_trPr().append(repeat)
    for key,label,unit in FIELDS:
        row=table.add_row()
        for cell,width,value in zip(row.cells,widths,(label,spec[key],unit)):
            cell.width=Inches(width);cell.text=value
    for row in table.rows:
        for cell in row.cells:
            for p in cell.paragraphs:
                p.paragraph_format.space_after=Pt(3)
                p.paragraph_format.space_before=Pt(3)
    doc.add_heading('3. Обслуживание и диагностика',level=1)
    doc.add_paragraph(f"Периодичность планового обслуживания: один раз в {spec['interval']} месяцев.")
    doc.add_paragraph(f"В этой редакции паспорта код E17 означает: {spec['error']}.")
    if spec['warranty'] is not None:
        doc.add_paragraph(f"Гарантийный срок: {spec['warranty']} месяцев. Допустимое давление в испытательной камере: {spec['pressure']} МПа.")
    inputs=ROOT/'inputs';inputs.mkdir(parents=True,exist_ok=True)
    path=inputs/spec['file'];doc.save(path)
    return path


def evidence(path,quote):
    doc=Document(path)
    body=doc.element.body
    for index,node in enumerate(body):
        if node.tag==qn('w:tbl'):
            for ri,row in enumerate(node.findall(qn('w:tr'))):
                for ci,cell in enumerate(row.findall(qn('w:tc'))):
                    value=''.join(t.text or '' for t in cell.iter(qn('w:t'))).strip()
                    if value==quote:
                        return dict(file=path.name,location='body',item=index,row=ri,column=ci,start=0,end=len(value),quote=value)
        elif node.tag==qn('w:p'):
            value=''.join(t.text or '' for t in node.iter(qn('w:t'))).strip()
            if quote in value:
                start=value.index(quote)
                return dict(file=path.name,location='body',item=index,start=start,end=start+len(quote),quote=quote)
    raise AssertionError((path,quote))


def main():
    paths={s['id']:build(s) for s in SPECS}
    cases=[]
    def case(ident,doc,question,answer,quotes=(),answerable=True,**extra):
        docs=[doc] if isinstance(doc,str) else doc
        cases.append(dict(id=ident,question=question,allowed_documents=[paths[d].name for d in docs],
            answerable=answerable,expected_answer=answer,evidence=[evidence(paths[d],q) for d,q in quotes],**extra))
    a,b,c=SPECS
    for ident,key,question,unit in [
        ('A01','working','Какой диапазон рабочих температур указан в документе A?','°C'),
        ('A02','storage','При какой температуре разрешено хранение согласно документу A?','°C'),
        ('A03','transport','Какая температура транспортирования указана в документе A?','°C'),
        ('A04','voltage','Какое номинальное напряжение указано в документе A?','В'),
        ('A05','protection','Какая степень защиты указана в документе A?',''),
        ('A06','mass','Какая масса изделия указана в документе A?','кг')]:
        label=next(label for k,label,u in FIELDS if k==key)
        case(ident,'A',question,(a[key]+' '+unit).strip(),[('A',label),('A',a[key])],category='table_and_source_scope')
    case('A07','A','Как часто проводится плановое обслуживание по документу A?', 'Один раз в 12 месяцев.', [('A','Периодичность планового обслуживания: один раз в 12 месяцев.')],category='same_model_different_revision')
    case('A08','A','Что означает E17 именно в документе A?', 'Ошибка внутренней памяти.', [('A','В этой редакции паспорта код E17 означает: ошибка внутренней памяти.')],category='same_code_different_meaning')
    case('A09','A','Какой регистрационный маркер указан в документе A?', 'ALFA-731.', [('A','Регистрационный маркер документа: ALFA-731.')],category='preamble_before_first_heading')
    case('A10','A','Какой гарантийный срок указан в документе A?', 'В документе A гарантийный срок не указан.', answerable=False,category='missing_in_allowed_source',reason='Гарантия есть только в B и C; заимствовать её нельзя.')
    case('A11','A','Какое допустимое давление указано в документе A?', 'В документе A допустимое давление не указано.', answerable=False,category='missing_in_allowed_source',reason='Давление есть только в B и C; заимствовать его нельзя.')
    case('B01','B','Какая рабочая температура приведена именно в архивном документе B?', b['working']+' °C.', [('B','Рабочая температура'),('B',b['working'])],category='explicit_archive_scope')
    case('C01','C','Какая рабочая температура указана для СК-240 Pro в документе C?', c['working']+' °C.', [('C','Рабочая температура'),('C',c['working'])],category='model_variant')
    case('ALL01',['A','B','C'],'Сравни рабочую температуру по документам A, B и C. Укажи источник каждого диапазона.',
         f"A: {a['working']} °C; B: {b['working']} °C; C: {c['working']} °C.",
         [(d,s['working']) for d,s in zip(('A','B','C'),SPECS)],category='intentional_multi_source_comparison')
    for test in cases:
        units=[]
        for ref in test['evidence']:
            if ref.get('column')==1 and ref['row']>0:
                unit=FIELDS[ref['row']-1][2]
                if unit:
                    units.append(dict(ref,column=2,start=0,end=len(unit),quote=unit))
        test['evidence'].extend(units)
    control=ROOT/'control';control.mkdir(exist_ok=True)
    (control/'expected_answers.json').write_text(json.dumps(dict(synthetic=True,version=1,cases=cases),ensure_ascii=False,indent=2),encoding='utf-8')
    manual='''СИНТЕТИЧЕСКИЙ НАБОР: ТРИ ДОКУМЕНТА И ВОПРОС ПО ОДНОМУ ИЗ НИХ

Изделия, значения и документы вымышлены. Файлы предназначены для проверки DocFlow.

ЧТО ЗАГРУЗИТЬ
Загрузите одновременно только три DOCX из папки inputs.
A — основной паспорт СК-240, редакция 1.
B — архивный паспорт той же модели СК-240, редакция 0.
C — паспорт другой модификации СК-240 Pro.
Файлы из control не загружайте: это эталонные ответы.

ОСНОВНОЙ ЗАПРОС
Какая рабочая температура указана именно в документе 01_A_Паспорт_СК-240_ред1.docx?
Используй только этот документ. Укажи исходный документ и строку таблицы.

ЭТАЛОН
От −20 до +40 °C. Источник: A, раздел 2, строка «Рабочая температура».
Значения B (от −10 до +35 °C) и C (от −30 до +55 °C) в ответ A попадать не должны.

ДОПОЛНИТЕЛЬНЫЕ ПРОВЕРКИ
Срок гарантии и допустимое давление в A отсутствуют, но встречаются в B и C.
Для вопроса только по A нужно сообщить, что сведения не указаны.
Регистрационный маркер A находится до первого заголовка; он проверяет поиск по преамбуле.
Код E17 есть во всех трёх документах и в каждом имеет другое значение.
Температура работы, хранения и транспортирования в каждом документе различается.

В control/expected_answers.json находятся 14 случаев: область поиска, вопрос, ответ,
исходные цитаты и адреса узлов/ячеек. Номера item, row, column начинаются с нуля.
Имена файлов в allowed_documents нужно сопоставить с ID после загрузки в приложение.
Полноту цитат и совпадение диапазонов проверяйте с учётом обычного дефиса/знака минус,
запятой/точки в десятичной записи и смыслового равенства формулировок.

ВАЖНО ДЛЯ ТЕКУЩЕЙ ВЕРСИИ
Оркестратор пока не превращает упоминание одного файла в обязательный фильтр по ID.
Набор предназначен в том числе для обнаружения этого недостатка. Создание набора
не означает, что приложение уже прошло сценарий. Чат-консультант пока отсутствует.
'''
    (ROOT/'Проверка.txt').write_text(manual,encoding='utf-8')
    (control/'Вопросы_и_ответы.txt').write_text('\n\n'.join(f"{x['id']}. {x['question']}\nРазрешённые файлы: {', '.join(x['allowed_documents'])}\nЭталон: {x['expected_answer']}" for x in cases),encoding='utf-8')
    manifest={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(ROOT.rglob('*')) if p.is_file() and p.name!='manifest.json'}
    (control/'manifest.json').write_text(json.dumps(dict(synthetic=True,documents=3,cases=len(cases),sha256=manifest),ensure_ascii=False,indent=2),encoding='utf-8')
    archive=ROOT.with_suffix('.zip')
    with ZipFile(archive,'w',ZIP_DEFLATED) as z:
        for path in sorted(ROOT.rglob('*')):
            if path.is_file():z.write(path,arcname=str(path.relative_to(ROOT)))
    print(json.dumps(dict(folder=str(ROOT),archive=str(archive),documents=3,cases=len(cases)),ensure_ascii=False))


if __name__=='__main__':main()
