'use strict';
window.DocumentEditor = (() => {
  const el=(tag,text)=>{const e=document.createElement(tag);if(text!==undefined)e.textContent=text;return e;};
  const request=async(path,method='GET',data)=>{
    const r=await fetch('/api/'+path,{method,headers:{'Content-Type':'application/json'},body:data===undefined?undefined:JSON.stringify(data)});
    const result=await r.json();if(!r.ok)throw Error(result.detail||'Ошибка редактора');return result;
  };
  const instances=new Map();
  let active=null;
  const freshId=()=> 'n-'+crypto.randomUUID().replaceAll('-','');
  function create(doc,options){
    const root=el('section');root.className='document-editor';
    root.setAttribute('aria-busy','true');
    const controls=el('div');controls.className='document-controls';
    const status=el('span','Открытие документа…');status.setAttribute('role','status');
    const exportLink=el('a','Скачать DOCX');exportLink.href='/api/docs/'+doc.id+'/editor/file';
    const history=el('select');history.setAttribute('aria-label','История документа');
    const restore=el('button','Восстановить'),save=el('button','Сохранить');
    const format=el('select');format.setAttribute('aria-label','Стиль выделенного текста');
    for(const [value,label] of [['p','Обычный текст'],['h1','Заголовок 1'],['h2','Заголовок 2'],['h3','Заголовок 3']]){
      const o=el('option',label);o.value=value;format.append(o);
    }
    const historyMenu=el('details');historyMenu.className='document-history';
    const historyTitle=el('summary','История');
    const historyContent=el('div');historyContent.className='history-content';
    historyContent.append(history,restore);historyMenu.append(historyTitle,historyContent);
    controls.append(format,save,status,historyMenu,exportLink);
    const work=el('div');work.className='document-work';
    const viewport=el('div');viewport.className='paper-viewport';
    const paper=el('div');paper.className='document-paper';paper.contentEditable='false';
    paper.setAttribute('role','textbox');paper.setAttribute('aria-label','Итоговый документ');paper.setAttribute('aria-multiline','true');
    paper.spellcheck=true;
    const drawer=el('aside');drawer.className='selection-sources';drawer.hidden=true;drawer.setAttribute('aria-label','Источники выделенного текста');
    const actions=el('div');actions.className='selection-actions';actions.hidden=true;actions.setAttribute('role','toolbar');actions.setAttribute('aria-label','Действия с выделением');
    const showSources=el('button','Показать источники'),search=el('button','Найти в исходниках');
    for(const button of [showSources,search])button.onpointerdown=e=>e.preventDefault();
    actions.append(el('span','Выделенный текст:'),showSources,search);viewport.append(paper);work.append(viewport,drawer);root.append(controls,actions,work);
    let state=null,dirty=false,timer=null,pending=null,mutation=0,savedRange=null,savedText='',querySerial=0,parents=[];
    const instance={root,options,ready:null,flush,selectionChanged,isDirty:()=>dirty||Boolean(pending)};
    if(window.WorkspaceUI?.canEdit===false){
      paper.contentEditable='false';paper.setAttribute('aria-readonly','true');
      for(const control of [save,restore,format])control.disabled=true;
    }
    function setStatus(message,error=false){status.textContent=message;status.classList.toggle('save-error',error);}
    function refreshHistory(){
      history.replaceChildren();
      for(const v of state.history){const o=el('option','Версия '+v.revision);o.value=v.revision;history.append(o);}
    }
    function render(){
      paper.replaceChildren();
      for(const b of state.blocks){
        let node;
        if(b.editable){
          node=el(b.heading?'h'+Math.min(6,b.heading.level):'p',b.text);
          if(!b.text)node.append(el('br'));
        }else{
          node=el('div');node.contentEditable='false';node.dataset.protected='true';node.className='protected-object';
          if(b.kind==='table'){
            const table=el('table');
            for(const row of b.cells||[]){const tr=el('tr');for(const text of row)tr.append(el('td',text));table.append(tr);}
            node.append(table);
          }else{
            for(const rid of b.images||[]){const img=el('img');img.src='/api/docs/'+doc.id+'/editor/media/'+encodeURIComponent(rid);img.alt='Рисунок из документа';img.onerror=()=>{img.hidden=true;};node.append(img);}
            node.append(el('p',b.text||'Объект Word'));
          }
          node.append(el('small','Объект сохранён в исходном формате'));
        }
        node.dataset.blockId=b.id;paper.append(node);
      }
      if(!paper.children.length){const p=el('p');p.dataset.blockId=freshId();p.append(el('br'));paper.append(p);}
    }
    function serialize(){
      const seen=new Set(),content=[];
      for(let node of [...paper.childNodes]){
        if(node.nodeType===Node.TEXT_NODE){const p=el('p',node.textContent);node.replaceWith(p);node=p;}
        if(node.nodeType!==Node.ELEMENT_NODE)continue;
        let id=node.dataset.blockId;const copied=id;
        if(!id||seen.has(id)){id=freshId();node.dataset.blockId=id;}
        seen.add(id);
        if(node.dataset.protected){content.push({id});continue;}
        const level=/^H[1-6]$/.test(node.tagName)?Number(node.tagName[1]):0;
        let lineage=[];try{lineage=JSON.parse(node.dataset.parents||'[]');}catch{}
        if(copied&&copied!==id)lineage.push(copied);
        lineage=lineage.filter(parent=>state.blocks.some(b=>b.id===parent));
        content.push({id,text:node.innerText.replace(/\r/g,'').replace(/\n$/,''),level,parents:[...new Set(lineage)]});
      }
      return content;
    }
    const touched=range=>[...paper.children].filter(node=>range.intersectsNode(node)).map(node=>node.dataset.blockId).filter(Boolean);
    function change(){mutation++;dirty=true;setStatus('Есть изменения…');clearTimeout(timer);if(!paper.isComposing)timer=setTimeout(()=>flush().catch(()=>{}),650);}
    async function flush(){
      await instance.ready;clearTimeout(timer);
      if(pending){await pending;if(dirty)return flush();return;}
      if(!dirty)return;
      pending=(async()=>{
        while(dirty){
          const blocks=serialize(),version=mutation;setStatus('Сохранение…');
          const result=await request('docs/'+doc.id+'/editor/content','PUT',{revision:state.revision,blocks});
          state.audit=state.audit.map(record=>({...record,output_blocks:blocks.filter(block=>(record.output_blocks||[]).includes(block.id)||block.parents?.some(id=>(record.output_blocks||[]).includes(id))).map(b=>b.id)}));
          state.revision=result.revision;state.blocks=result.blocks;state.history.unshift({revision:result.revision});dirty=mutation!==version;
          refreshHistory();setStatus(dirty?'Есть изменения…':'Сохранено · версия '+state.revision);instance.options.onSaved?.(result);
        }
      })();
      try{await pending;}catch(error){setStatus(error.message,true);throw error;}finally{pending=null;}
    }
    function selectionChanged(){
      const selection=window.getSelection();
      if(!selection||selection.isCollapsed||!selection.rangeCount){if(!actions.contains(document.activeElement))actions.hidden=true;return;}
      const range=selection.getRangeAt(0);
      if(!paper.contains(range.startContainer)||!paper.contains(range.endContainer)){if(!actions.contains(document.activeElement))actions.hidden=true;return;}
      if(!selection.toString().trim()){actions.hidden=true;return;}
      savedRange=range.cloneRange();savedText=selection.toString();actions.hidden=false;
      const anchor=selection.anchorNode?.nodeType===Node.ELEMENT_NODE?selection.anchorNode:selection.anchorNode?.parentElement;
      const block=anchor?.closest('h1,h2,h3,p,div[data-block-id]');
      format.value=block&&/^H[1-3]$/.test(block.tagName)?block.tagName.toLowerCase():'p';
    }
    function sourcePanel(title,selected){
      drawer.hidden=false;drawer.replaceChildren();
      const heading=el('div');heading.className='source-panel-heading';
      const close=el('button','Закрыть');close.onclick=()=>{drawer.hidden=true;};
      heading.append(el('h3',title),close);drawer.append(heading);return drawer;
    }
    function highlight(ids){
      document.querySelectorAll('#left .source-used').forEach(e=>e.classList.remove('source-used'));
      document.querySelectorAll('#left [data-doc]').forEach(card=>{if(ids.has(card.dataset.doc))card.classList.add('source-used');});
    }
    async function openEvidence(e){
      const params=new URLSearchParams({revision:e.source_revision,head:e.head,item:e.item,start:e.start||0,end:e.end||e.quote.length});
      for(const field of ['location','row','column'])if(e[field]!==undefined)params.set(field,e[field]);
      const value=await request('docs/'+e.source_id+'/evidence?'+params),panel=document.getElementById('left');
      panel.querySelector('.evidence-preview')?.remove();
      const preview=el('section');preview.className='evidence-preview citations';preview.append(el('h3',value.name),el('p',value.heading));
      const quote=el('p');quote.append(document.createTextNode(value.text.slice(0,value.start)),el('mark',value.quote),document.createTextNode(value.text.slice(value.end)));
      const close=el('button','Закрыть');close.onclick=()=>preview.remove();
      preview.append(close,quote);panel.append(preview);
      const toggle=document.querySelector('.mobile-source-toggle[aria-expanded="false"]');
      if(toggle)toggle.click();
      preview.scrollIntoView({block:'nearest'});
    }
    showSources.onclick=()=>{
      if(!savedRange)return;
      const selected=savedText,ids=new Set(touched(savedRange));
      const selectedBlocks=[...paper.children].filter(node=>ids.has(node.dataset.blockId));
      if(selectedBlocks.length!==1 || selected.trim()!==selectedBlocks[0].innerText.trim()){
        search.onclick();
        return;
      }
      const evidence=state.audit.filter(r=>(r.output_blocks||[]).some(id=>ids.has(id))).flatMap(r=>r.evidence||[]);
      const panel=sourcePanel('Источники фрагмента',selected);
      panel.append(el('p',dirty||state.revision?'Текст редактировался. Источники показывают происхождение и требуют сверки.':'Сохранённые источники затронутых фрагментов.'));
      const unique=new Map(evidence.map(e=>[JSON.stringify([e.source_id,e.source_revision,e.location,e.head,e.item,e.row,e.column,e.start,e.end]),e]));highlight(new Set(evidence.map(e=>e.source_id)));
      if(!unique.size)panel.append(el('p','Для выделенного текста нет сохранённых источников. Можно найти подходящие выдержки.'));
      for(const e of unique.values()){
        const card=el('section');card.className='evidence-card';const name=el('button',e.name||e.source_id);
        name.onclick=()=>openEvidence(e).catch(error=>setStatus(error.message,true));card.append(name,el('blockquote',e.quote));panel.append(card);
      }
    };
    search.onclick=async()=>{
      if(!savedRange)return;
      const selected=savedText.trim(),serial=++querySerial,panel=sourcePanel('Поиск по выделению',selected);
      const files=(instance.options.getSources?.()||[]).filter(source=>source.id!==doc.id);
      if(!files.length){panel.append(el('p','Добавьте исходники слева для поиска.'));return;}
      const progress=el('p','Ищем подходящие выдержки…');progress.setAttribute('role','status');panel.append(progress);search.disabled=true;
      try{
        const result=await request('search','POST',{sources:files.map(f=>f.id),query:selected.slice(0,5000)});
        if(serial!==querySerial)return;
        progress.textContent='Найденные совпадения требуют сверки. Они не заменяют сохранённое происхождение.';
        if(selected.length>5000)panel.append(el('p','Поиск выполнен по первым 5000 символам выделения.'));
        highlight(new Set(result.results.map(e=>e.doc_id)));
        if(!result.results.length)panel.append(el('p','Подходящие выдержки не найдены.'));
        for(const hit of result.results){
          const card=el('section');card.className='evidence-card';
          card.append(el('strong',files.find(f=>f.id===hit.doc_id)?.name||hit.doc_id),el('p',hit.context),el('blockquote',hit.quote));panel.append(card);
        }
      }catch(error){progress.textContent=error.message;}finally{search.disabled=false;}
    };
    paper.onbeforeinput=event=>{
      const selection=window.getSelection();parents=[];
      if(selection?.rangeCount&&paper.contains(selection.anchorNode)){
        const range=selection.getRangeAt(0);parents=touched(range);
        const protectedNodes=[...paper.querySelectorAll('[data-protected]')];
        let blocked=protectedNodes.some(node=>!range.collapsed&&range.intersectsNode(node));
        for(const target of event.getTargetRanges?.()||[]){
          const deletion=document.createRange();deletion.setStart(target.startContainer,target.startOffset);deletion.setEnd(target.endContainer,target.endOffset);
          if(!deletion.collapsed&&protectedNodes.some(node=>deletion.intersectsNode(node)))blocked=true;
        }
        if(range.collapsed&&event.inputType.startsWith('delete')){
          let block=range.startContainer.nodeType===Node.ELEMENT_NODE?range.startContainer:range.startContainer.parentElement;
          while(block&&block.parentNode!==paper)block=block.parentElement;
          if(block){
            const before=range.cloneRange();before.selectNodeContents(block);before.setEnd(range.startContainer,range.startOffset);
            const after=range.cloneRange();after.selectNodeContents(block);after.setStart(range.startContainer,range.startOffset);
            if(event.inputType.includes('Backward')&&!before.toString()&&block.previousElementSibling?.dataset.protected)blocked=true;
            if(event.inputType.includes('Forward')&&!after.toString()&&block.nextElementSibling?.dataset.protected)blocked=true;
          }
        }
        if(blocked){
          event.preventDefault();setStatus('Таблицы и рисунки защищены от удаления вместе с выделенным текстом.',true);
        }
      }
    };
    paper.oninput=()=>{
      let node=window.getSelection()?.anchorNode;if(node?.nodeType===Node.TEXT_NODE)node=node.parentElement;
      while(node&&node.parentNode!==paper)node=node.parentElement;
      if(node&&parents.length){
        let previous=[];try{previous=JSON.parse(node.dataset.parents||'[]');}catch{}
        node.dataset.parents=JSON.stringify([...new Set([...previous,...parents])]);
      }
      change();
    };
    paper.addEventListener('compositionstart',()=>{paper.isComposing=true;clearTimeout(timer);});
    paper.addEventListener('compositionend',()=>{paper.isComposing=false;change();});
    paper.onpaste=event=>{event.preventDefault();document.execCommand('insertText',false,event.clipboardData.getData('text/plain'));};
    paper.onkeydown=event=>{if(event.key==='Escape'){actions.hidden=true;event.stopPropagation();}};
    save.onclick=()=>flush().catch(()=>{});
    exportLink.onclick=async event=>{
      event.preventDefault();try{await flush();const link=el('a');link.href=exportLink.href;link.download='Документ.docx';link.click();}catch{}
    };
    format.onchange=()=>{if(savedRange){const s=window.getSelection();s.removeAllRanges();s.addRange(savedRange);}paper.focus();document.execCommand('formatBlock',false,format.value);change();};
    restore.onclick=async()=>{
      try{
        const version=history.value;await flush();
        const result=await request('docs/'+doc.id+'/editor/restore/'+version,'POST',{revision:state.revision});
        historyMenu.open=false;instance.options.onSaved?.(result);
        instances.delete(doc.id);const parent=root.parentNode;root.remove();await api.show(doc,parent,instance.options);
      }catch(error){setStatus(error.message,true);}
    };
    instance.ready=request('docs/'+doc.id+'/editor').then(value=>{
      state=value;render();refreshHistory();setStatus('Версия '+state.revision);
      paper.contentEditable=String(window.WorkspaceUI?.canEdit!==false);
      paper.setAttribute('aria-readonly',String(window.WorkspaceUI?.canEdit===false));
      root.removeAttribute('aria-busy');
    });
    instance.ready.catch(error=>setStatus(error.message,true));return instance;
  }
  document.addEventListener('selectionchange',()=>active?.selectionChanged());
  window.addEventListener('beforeunload',event=>{if(active?.isDirty()){event.preventDefault();event.returnValue='';}});
  const api={
    async show(doc,parent,options={}){
      let instance=instances.get(doc.id);if(!instance){instance=create(doc,options);instances.set(doc.id,instance);}
      instance.options=options;active=instance;parent.append(instance.root);await instance.ready;
    },
    async flush(){if(active)await active.flush();},
    hide(){if(active)active.root.querySelector('.selection-actions').hidden=true;}
  };
  return api;
})();
