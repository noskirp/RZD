'use strict';
window.DocumentEditor = (() => {
  const DOCX='application/vnd.openxmlformats-officedocument.wordprocessingml.document';
  const instances=new Map();let active=null,serial=0;
  const el=(tag,value)=>{const node=document.createElement(tag);if(value!==undefined)node.textContent=value;return node;};
  async function json(url,options){
    const response=await fetch(url,options),value=await response.json();
    if(!response.ok)throw Error(value.detail||'Не удалось сохранить документ');return value;
  }
  function create(doc,options){
    const root=el('section');root.className='document-editor superdoc-editor';root.setAttribute('aria-busy','true');
    const controls=el('div');controls.className='document-controls';
    const brand=el('strong','SuperDoc'),save=el('button','Сохранить'),download=el('button','Скачать DOCX');
    const status=el('span','Открытие DOCX…');status.setAttribute('role','status');
    const history=el('select');history.setAttribute('aria-label','История документа');
    const restore=el('button','Восстановить'),search=el('button','Найти в исходниках'),origins=el('button','Источники документа');
    const toolbar=el('div');toolbar.id='superdoc-toolbar-'+(++serial);toolbar.className='superdoc-toolbar';
    const work=el('div');work.className='superdoc-work';
    const canvas=el('div');canvas.id='superdoc-canvas-'+serial;canvas.className='superdoc-canvas';
    const drawer=el('aside');drawer.className='selection-sources';drawer.hidden=true;
    controls.append(brand,save,download,search,origins,status,history,restore);work.append(canvas,drawer);root.append(controls,toolbar,work);
    let sd,state,dirty=false,mutation=0,pending,ready=false;
    const instance={root,options,ready:null,isDirty:()=>dirty||Boolean(pending),flush,get superdoc(){return sd;}};
    const setStatus=(value,error=false)=>{status.textContent=value;status.classList.toggle('save-error',error);};
    function refreshHistory(){history.replaceChildren();for(const version of state.history){const option=el('option','Версия '+version.revision+(version.revision===state.revision?' (текущая)':''));option.value=version.revision;history.append(option);}}
    function changed(){
      if(!ready||window.WorkspaceUI?.canEdit===false)return;
      dirty=true;mutation++;setStatus('Есть изменения · нажмите «Сохранить»');
    }
    async function flush(){
      await instance.ready;
      if(pending){await pending;return;}
      if(!dirty)return;
      pending=(async()=>{
          const version=mutation;setStatus('Сохранение…');
          const blob=await sd.export({exportType:['docx'],triggerDownload:false});
          if(!(blob instanceof Blob))throw Error('Редактор не вернул DOCX');
          const form=new FormData();form.append('file',blob,doc.name||'document.docx');
          const result=await json('/api/docs/'+doc.id+'/editor/docx?revision='+state.revision,{method:'PUT',body:form});
          state.revision=result.revision;state.history.unshift({revision:result.revision});dirty=version!==mutation;
          refreshHistory();setStatus(dirty?'Есть изменения…':'Сохранено · версия '+state.revision);instance.options.onSaved?.(result);
      })();
      try{await pending;}catch(error){setStatus(error.message,true);throw error;}finally{pending=null;}
    }
    save.onclick=()=>flush().catch(()=>{});
    download.onclick=async()=>{
      try{await instance.ready;await sd.export({exportType:['docx'],exportedName:(doc.name||'Документ').replace(/\.docx$/i,'')});}
      catch(error){setStatus(error.message,true);}
    };
    restore.onclick=async()=>{
      try{
        if(instance.isDirty())throw Error('Перед восстановлением нажмите «Сохранить».');
        await switching?.catch(()=>{});
        const revision=history.value;
        if(Number(revision)===state.revision)throw Error('Выберите в списке более раннюю версию.');
        const result=await json('/api/docs/'+doc.id+'/editor/restore/'+revision,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({revision:state.revision})});
        const parent=root.parentNode;sd.destroy();root.remove();instances.delete(doc.id);active=null;instance.options.onSaved?.(result);
        if(parent)await api.show(doc,parent,instance.options);
      }catch(error){setStatus(error.message,true);}
    };
    function panel(title){
      drawer.hidden=false;drawer.replaceChildren();const close=el('button','Закрыть');close.onclick=()=>drawer.hidden=true;
      drawer.append(close,el('h3',title));return drawer;
    }
    async function openEvidence(e){
      const params=new URLSearchParams({revision:e.source_revision,head:e.head,item:e.item,start:e.start||0,end:e.end??e.quote.length});
      for(const field of ['location','row','column'])if(e[field]!==undefined)params.set(field,e[field]);
      const value=await json('/api/docs/'+e.source_id+'/evidence?'+params),left=document.getElementById('left');
      left.querySelector('.evidence-preview')?.remove();const preview=el('section');preview.className='evidence-preview citations';
      const quote=el('p');quote.append(document.createTextNode(value.text.slice(0,value.start)),el('mark',value.quote),document.createTextNode(value.text.slice(value.end)));
      const close=el('button','Закрыть');close.onclick=()=>preview.remove();preview.append(close,el('h3',value.name),quote);left.append(preview);preview.scrollIntoView({block:'nearest'});
    }
    origins.onclick=async()=>{
      try{
        const current=await json('/api/docs/'+doc.id+'/editor'),output=panel('Источники документа');
        output.append(el('p','История происхождения документа. После правок она не подтверждает каждую текущую формулировку.'));
        const unique=new Map(current.audit.flatMap(record=>record.evidence||[]).map(e=>[JSON.stringify(e),e]));
        if(!unique.size)output.append(el('p','Нет сохранённых источников.'));
        for(const e of unique.values()){const button=el('button',e.name||e.source_id);button.onclick=()=>openEvidence(e).catch(error=>setStatus(error.message,true));output.append(button,el('blockquote',e.quote));}
      }catch(error){setStatus(error.message,true);}
    };
    let selection='';
    root.addEventListener('pointerup',()=>{
      const editor=sd?.activeEditor,range=editor?.state?.selection;
      if(range&&!range.empty)selection=editor.state.doc.textBetween(range.from,range.to,'\n');
      else {const current=window.getSelection();if(current&&canvas.contains(current.anchorNode))selection=current.toString();}
    });
    search.onclick=async()=>{
      const output=panel('Поиск по выделению'),files=(instance.options.getSources?.()||[]).filter(file=>file.id!==doc.id);
      if(!selection.trim()){output.append(el('p','Выделите текст в документе.'));return;}
      if(!files.length){output.append(el('p','Добавьте исходники слева.'));return;}
      try{
        const result=await json('/api/search',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({sources:files.map(file=>file.id),query:selection.slice(0,5000),limit:5})});
        output.append(el('p','Найденные совпадения требуют сверки.'));
        if(!result.results.length)output.append(el('p','Совпадения не найдены.'));
        for(const hit of result.results)output.append(el('strong',files.find(file=>file.id===hit.doc_id)?.name||hit.doc_id),el('blockquote',hit.quote));
      }catch(error){output.append(el('p',error.message));}
    };
    let viewing=null,switching=null; // an earlier revision shown read-only (null: the current one); its loading
    async function mount(revision){
      const response=await fetch('/api/docs/'+doc.id+'/editor/file'+(revision===null?'':'?revision='+revision));
      if(!response.ok)throw Error('Не удалось открыть DOCX');
      const document=new File([await response.blob()],doc.name||'document.docx',{type:DOCX});
      ready=false;root.setAttribute('aria-busy','true');
      if(sd){sd.destroy();sd=null;canvas.replaceChildren();toolbar.replaceChildren();}
      await new Promise((resolve,reject)=>{
        sd=new SuperDoc({selector:canvas,toolbar:'#'+toolbar.id,document,
          contained:true,zoom:{mode:'fit-width',fitWidth:{min:10,max:100,padding:32}},
          modules:{toolbar:{responsiveToContainer:true}},
          documentMode:revision!==null||window.WorkspaceUI?.canEdit===false?'viewing':'editing',
          user:{name:'Редактор DocFlow'},telemetry:{enabled:false},
          onReady:()=>resolve(),onEditorUpdate:changed,
          onContentError:({error})=>reject(error instanceof Error?error:Error(String(error))),
          onException:({error})=>{if(!ready)reject(error instanceof Error?error:Error(String(error)));else setStatus(String(error),true);}
        });
      });
      ready=true;root.removeAttribute('aria-busy');
    }
    history.onchange=async()=>{
      const revision=Number(history.value),current=revision===state.revision;
      if(instance.isDirty()){history.value=String(viewing??state.revision);setStatus('Перед просмотром другой версии нажмите «Сохранить».',true);return;}
      try{
        switching=mount(current?null:revision);await switching;viewing=current?null:revision;
        save.disabled=!current||window.WorkspaceUI?.canEdit===false;
        setStatus(current?'Версия '+state.revision:'Просмотр версии '+revision+' · «Восстановить» сделает её текущей');
      }catch(error){setStatus(error.message,true);}
    };
    instance.ready=(async()=>{
      state=await json('/api/docs/'+doc.id+'/editor');refreshHistory();
      await mount(null);
      setStatus('Версия '+state.revision);
      if(window.WorkspaceUI?.canEdit===false){save.disabled=true;restore.disabled=true;}
    })();
    instance.ready.catch(error=>{setStatus(error.message,true);root.removeAttribute('aria-busy');});return instance;
  }
  const api={
    async show(doc,parent,options={}){
      let instance=instances.get(doc.id);
      if(!instance){instance=create(doc,options);instance.docId=doc.id;instances.set(doc.id,instance);}
      instance.options=options;active=instance;parent.append(instance.root);await instance.ready;
    },
    async flush(){
      if([...instances.values()].some(instance=>instance.isDirty()))throw Error('Есть несохранённые изменения. Нажмите «Сохранить» в документе перед продолжением.');
    },
    hide(){},get active(){return active;}
  };
  window.addEventListener('beforeunload',event=>{if([...instances.values()].some(instance=>instance.isDirty())){event.preventDefault();event.returnValue='';}});
  return api;
})();
