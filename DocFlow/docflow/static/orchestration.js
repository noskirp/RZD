/* Planning and execution share the existing job queue and document editor. */
window.DocumentOrchestrator = (() => {
  const el = (tag, text) => {const node=document.createElement(tag);if(text!==undefined)node.textContent=text;return node;};
  async function request(path, data) {
    const response=await fetch('/api/orchestrations'+path, data===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
    const value=await response.json();
    if(!response.ok)throw Error(typeof value.detail==='string'?value.detail:'Не удалось выполнить запрос.');
    return value;
  }
  function open(options) {
    const dialog=el('dialog');dialog.className='orchestrator-dialog';dialog.setAttribute('aria-label','Подготовка документа');
    const title=el('h2','Подготовить документ');
    const label=el('label','Что подготовить'),input=el('textarea');input.rows=4;input.maxLength=5000;
    input.placeholder='Например: подготовь инструкцию по использованию М-120 из загруженного каталога';label.append(input);
    const modeLabel=el('label','Способ подготовки'),mode=el('select');
    for(const [value,text] of [['auto','Определить по запросу'],['compose','Подготовить по найденным сведениям'],['copy_full','Перенести все выбранные файлы целиком (direct)']]){
      const option=el('option',text);option.value=value;mode.append(option);
    }
    modeLabel.append(mode);
    const subjectLabel=el('label','Точный товар или модель (необязательно)'),subject=el('input');subject.maxLength=300;subject.placeholder='М-120';subjectLabel.append(subject);
    const help=el('p','Пустой запрос переносит основное содержимое всех выбранных файлов без API. Direct сохраняет содержание по правилам сборки, общая вёрстка DOCX может измениться.');help.className='fine';
    const status=el('p');status.setAttribute('role','status');status.setAttribute('aria-live','polite');
    const preview=el('div');preview.className='orchestrator-preview';
    const prepare=el('button','Подготовить план');prepare.className='primary';
    const build=el('button','Сформировать документ');build.disabled=true;
    const template=el('button','Открыть шаблон в редакторе');template.disabled=true;
    const close=el('button','Закрыть');close.onclick=()=>dialog.close();
    const footer=el('div');footer.className='dlg-foot';footer.append(close,template,build,prepare);
    const recent=el('details');recent.append(el('summary','Последние планы'));const history=el('div');recent.append(history);
    dialog.append(title,label,modeLabel,subjectLabel,help,status,preview,recent,footer);
    let active=null,busy=false,serial=0,version=0;
    function invalidate(){version++;active=null;build.disabled=true;template.disabled=true;preview.replaceChildren();}
    for(const field of [input,mode,subject])field.addEventListener('input',invalidate);
    function show(value) {
      active=value;preview.replaceChildren();const plan=value.plan;
      if(!plan)return;
      preview.append(el('h3',plan.title),el('p',plan.mode==='copy_full'?'Полный перенос выбранных файлов':'Подготовка по найденным фрагментам'));
      if(plan.scope)preview.append(el('p',plan.scope));
      const files=el('p','Зафиксированные исходники: '+plan.snapshots.map(r=>r.name).join(', '));files.className='fine';preview.append(files);
      for(const section of plan.sections){
        const row=el('section');row.append(el('h4',section.title));
        if(section.goal)row.append(el('p',section.goal));
        if(plan.mode==='compose'){
          row.append(el('p','Найдено фрагментов: '+section.evidence.length));
          const details=el('details');details.append(el('summary','Исходные выдержки'));
          for(const evidence of section.evidence){
            const merged=evidence.rule==='custom'&&section.evidence.filter(e=>e.rule==='custom'&&e.group===evidence.group).length>1;
            const processing=evidence.rule==='direct'?'Перенести без изменений':merged?'Свести с другими фрагментами (группа '+(evidence.group+1)+')':evidence.rule==='custom'?'Преобразовать':evidence.rule==='skip'?'Не используется: повтор или не относится к разделу':'Обработка не выбрана';
            details.append(el('p',evidence.name+' · '+processing),el('blockquote',evidence.quote));
            const first=section.evidence.find(e=>e.rule==='custom'&&e.group===evidence.group);
            if(evidence.rule==='custom'&&evidence.instruction&&(!merged||first===evidence))details.append(el('p',evidence.instruction));
          }
          row.append(details);
        }
        for(const missing of section.missing_data)row.append(el('p','Не хватает данных: '+missing));
        preview.append(row);
      }
      for(const warning of plan.warnings)preview.append(el('p',warning));
      const hasData=plan.mode==='copy_full'||plan.sections.some(s=>s.evidence.length);
      build.disabled=value.status!=='ready'||!hasData;template.disabled=false;
      status.textContent=value.status==='ready'?'План готов. Проверьте разделы и исходные выдержки.':value.step;
      if(plan.mode==='copy_full'&&!plan.source_ids?.length){
        build.disabled=true;status.textContent='Старый план не содержит явного выбора файлов. Нажмите «Подготовить план», чтобы создать новый.';
      }
      if(plan.mode==='compose'&&plan.sections.some(s=>s.evidence.some(e=>!['direct','custom','skip'].includes(e.rule)))){
        build.disabled=true;status.textContent='В старом плане не выбрана обработка фрагментов. Нажмите «Подготовить план», чтобы создать новый.';
      }
    }
    async function watch(id, ticket) {
      while(dialog.isConnected&&ticket===serial){
        const value=await request('/'+id);
        if(!dialog.isConnected||ticket!==serial)return;
        status.textContent=value.step;
        if(value.status==='error')throw Error(value.error);
        if(value.status!=='planning'){show(value);return;}
        await new Promise(resolve=>setTimeout(resolve,700));
      }
    }
    async function loadHistory(){
      const rows=await request('');history.replaceChildren();
      if(!rows.length)history.append(el('p','Пока нет сохранённых планов.'));
      for(const row of rows){
        const button=el('button',row.title+' · '+row.step);button.type='button';
        button.onclick=async()=>{
          if(busy)return;
          busy=true;prepare.disabled=true;
          try{await watch(row.id,++serial);}catch(e){status.textContent=e.message;}
          finally{busy=false;prepare.disabled=false;}
        };
        history.append(button);
      }
    }
    prepare.onclick=async()=>{
      if(busy)return;
      if(!options.getSources().length){status.textContent='Добавьте исходные документы.';return;}
      busy=true;prepare.disabled=true;build.disabled=true;template.disabled=true;active=null;
      const before=version,ticket=++serial;
      for(const field of [input,mode,subject])field.disabled=true;
      status.textContent='Сохранение изменений…';
      try{
        await options.flush();
        const result=await request('',{sources:options.getSources().map(d=>d.id),request:input.value,mode:mode.value,subject:subject.value,service:options.getService()});
        if(before===version)await watch(result.id,ticket);
        await loadHistory();
      }catch(e){status.textContent=e.message;}
      finally{busy=false;prepare.disabled=false;for(const field of [input,mode,subject])field.disabled=false;}
    };
    template.onclick=async()=>{
      if(!active?.plan)return;
      try{await options.flush();options.onTemplate(active.plan.template);dialog.close();}catch(e){status.textContent=e.message;}
    };
    build.onclick=async()=>{
      if(!active||busy)return;
      busy=true;build.disabled=true;prepare.disabled=true;
      try{
        await options.flush();
        const result=await request('/'+active.id+'/run',{service:options.getService()});
        await options.onStarted(result.id);dialog.close();
      }catch(e){status.textContent=e.message;build.disabled=false;}
      finally{busy=false;prepare.disabled=false;}
    };
    dialog.addEventListener('close',()=>{serial++;dialog.remove();},{once:true});
    document.body.append(dialog);dialog.showModal();input.focus();
    loadHistory().catch(e=>{status.textContent=e.message;});
  }
  return {open};
})();
