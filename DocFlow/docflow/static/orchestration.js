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
    const status=el('p');status.setAttribute('role','status');status.setAttribute('aria-live','polite');
    const preview=el('div');preview.className='orchestrator-preview';
    const prepare=el('button','Подготовить план');prepare.className='primary';
    const build=el('button','Сформировать документ');build.disabled=true;
    const template=el('button','Открыть шаблон в редакторе');template.disabled=true;
    const close=el('button','Закрыть');close.onclick=()=>dialog.close();
    const footer=el('div');footer.className='dlg-foot';footer.append(close,template,build,prepare);
    const recent=el('details');recent.append(el('summary','Последние планы'));const history=el('div');recent.append(history);
    dialog.append(title,status,preview,recent,footer);
    let active=null,busy=false,serial=0;
    function show(value) {
      active=value;preview.replaceChildren();const plan=value.plan;
      if(!plan)return;
      const modes={copy_full:'Полный перенос выбранных файлов',transform_full:'Переработка всего содержимого выбранных файлов',compose:'Подготовка по найденным фрагментам'};
      preview.append(el('h3',plan.title),el('p',plan.context?'Подготовка по выбранным исходникам':modes[plan.mode]));
      if(plan.scope)preview.append(el('p',plan.scope));
      const files=el('p','Зафиксированные исходники: '+plan.snapshots.map(r=>r.name).join(', '));files.className='fine';preview.append(files);
      if(plan.context){
        const boundary=el('details');boundary.append(el('summary','Контекст 1 уровня'));
        for(const entry of plan.context){
          const file=plan.snapshots.find(r=>r.id===entry.source),name=file?.name||entry.source;
          const labels=entry.heads.map(head=>plan.source_sections?.[entry.source]?.find(s=>s.head===head)?.title||String(head));
          boundary.append(el('p',name+' · '+labels.join(', ')));
        }
        preview.append(boundary);
      }
      for(const section of plan.sections){
        const row=el('section');row.append(el('h4',section.title));
        if(section.goal)row.append(el('p',section.goal));
        if(section.context){
          const routes=el('details');routes.append(el('summary','Контекст 2 уровня'));
          for(const route of section.context){const file=plan.snapshots.find(r=>r.id===route.source),label=plan.source_sections?.[route.source]?.find(s=>s.head===route.head)?.title||String(route.head);const action=route.rule==='direct'?'Прямой перенос':route.group==null?'Преобразование':'Преобразование '+(route.group+1);const tables=Array.isArray(route.tables)?' · таблиц к переносу: '+route.tables.length:'';routes.append(el('p',(file?.name||route.source)+' · '+label+' · '+action+tables+(route.instruction?' · '+route.instruction:'')));}
          row.append(routes);
        }
        if(!plan.context&&plan.mode!=='copy_full'){
          row.append(el('p',(plan.context||plan.mode==='transform_full'?'Исходных элементов: ':'Найдено фрагментов: ')+section.evidence.length));
          const details=el('details');details.append(el('summary','Исходные выдержки'));
          for(const evidence of section.evidence){
            const merged=evidence.rule==='custom'&&evidence.group!=null&&section.evidence.filter(e=>e.rule==='custom'&&e.group===evidence.group).length>1;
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
      status.textContent=value.status==='ready'?(plan.context?'План готов. Проверьте источники и правила разделов.':'План готов. Проверьте разделы и исходные выдержки.'):value.step;
      if(['copy_full','transform_full'].includes(plan.mode)&&!plan.source_ids?.length){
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
      const ticket=++serial;
      status.textContent='Сохранение изменений…';
      try{
        await options.flush();
        const result=await request('',{sources:options.getSources().map(d=>d.id),request:options.request,mode:'auto',subject:'',service:options.getService()});
        await watch(result.id,ticket);
        await loadHistory();
      }catch(e){status.textContent=e.message;}
      finally{busy=false;prepare.disabled=false;}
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
    document.body.append(dialog);dialog.showModal();
    prepare.click();
  }
  return {open};
})();
