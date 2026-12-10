from docx import Document
from docx.shared import Cm, Pt
from pathlib import Path
out=Path(r'C:\Users\zov_v\Desktop\RZD')
heads=['Резервное копирование и восстановление','Управление доступом пользователей','Мониторинг производительности','Инвентаризация оборудования']
d=Document()
for h in heads: d.add_heading(h,level=1)
d.save(out/'00_Новый_шаблон.docx')
d=Document()
d.add_heading('Краткий источник',0)
d.add_paragraph('Учебный пример. Все показатели ниже вымышлены; изображение создано ИИ и приведено для иллюстрации.')
d.add_heading(heads[0],level=1)
d.add_paragraph('Копирование выполняется ежедневно в 23:00. Полная копия хранится 30 дней; проверка восстановления проводится раз в квартал. Целевое время восстановления — 4 часа.')
d.add_heading(heads[1],level=1)
d.add_paragraph('Доступ предоставляется по заявке руководителя. Из 120 учетных записей 18 имеют права администратора; пересмотр прав проводится каждые 90 дней.')
d.add_heading(heads[2],level=1)
d.add_paragraph('Средняя загрузка серверов за месяц составила 64,5 %, доступность системы — 99,8 %. При загрузке выше 85 % в течение 15 минут направляется уведомление.')
t=d.add_table(rows=1, cols=3); t.style='Table Grid'
for c,v in zip(t.rows[0].cells,['Показатель','Значение','Период']): c.text=v
for row in [('Среднее время ответа','240 мс','месяц'),('Объем данных','2,4 ТБ','на конец месяца'),('Инциденты','7','месяц')]:
 for c,v in zip(t.add_row().cells,row): c.text=v
d.add_heading(heads[3],level=1)
d.add_paragraph('Инвентаризация проводится ежегодно. На учете числятся 12 серверов и 4 сетевых коммутатора.')
t=d.add_table(rows=1,cols=3); t.style='Table Grid'
for c,v in zip(t.rows[0].cells,['Оборудование','Количество','Возраст, лет']): c.text=v
for row in [('Сервер','12','3,5'),('Коммутатор','4','2')]:
 for c,v in zip(t.add_row().cells,row): c.text=v
d.add_picture(r'C:\Users\zov_v\.codex\generated_images\01a21be4-4529-7ab2-a4d2-736960fd5fc2\exec-8d94e3d0-b146-4dad-b733-20ac493433fe.png',width=Cm(10))
d.add_paragraph('Рисунок 1. Серверная комната — иллюстрация, созданная ИИ.')
d.save(out/'01_Новый_источник.docx')
