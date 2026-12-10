'use strict';
window.DocumentEditor = (() => {
  const n=(tag,text)=>{const e=document.createElement(tag);if(text)e.textContent=text;return e;};
  const request=async(path,method='GET',data)=>{
    const r=await fetch('/api/'+path,{method,headers:{'Content-Type':'application/json'},body:data===undefined?undefined:JSON.stringify(data)});
    const value=await r.json();if(!r.ok)throw Error(value.detail||'Ошибка редактора');return value;
  };
  let generation=0;
  return {
    async show(doc,parent){
      const current=++generation;
      const root=n('section');root.className='document-editor';
      root.append(n('h3','Редактор документа'));
      parent.append(root);
      try{
        const state=await request('docs/'+doc.id+'/editor');
        if(current!==generation)return;
        const status=n('p','Версия '+state.revision);status.setAttribute('role','status');root.append(status);
        const link=n('a','Скачать сохранённый DOCX');link.href='/api/docs/'+doc.id+'/editor/file';root.append(link);
        const history=n('select');history.setAttribute('aria-label','История версий');
        for(const v of state.history){const o=n('option','Версия '+v.revision);o.value=v.revision;history.append(o);}
        const restore=n('button','Восстановить версию');restore.onclick=async()=>{
          try{await request('docs/'+doc.id+'/editor/restore/'+history.value,'POST',{revision:state.revision});root.remove();await this.show(doc,parent);}catch(e){status.textContent=e.message;}
        };root.append(history,restore);
        let writes=Promise.resolve();
        for(const block of state.blocks){
          const row=n('div');row.className='editor-block';
          if(!block.editable){row.append(n('pre',block.text||'Объект Word сохранён без изменений'));}
          else {
          const label=n('label',block.heading?'Заголовок':'Текст');
          const field=n('textarea');field.value=block.text;field.rows=block.heading?2:Math.min(12,Math.max(3,Math.ceil(block.text.length/45)));
          label.append(field);row.append(label);
          let timer;
          const persist=()=>{
            writes=writes.then(async()=>{
            if(field.value===block.text)return;
            status.textContent='Сохранение…';
            try{
              const value=field.value;
              const saved=await request('docs/'+doc.id+'/editor','PUT',{revision:state.revision,block:block.id,text:value});
              state.revision=saved.revision;block.text=value;status.textContent='Сохранено · версия '+state.revision+' · источники требуют сверки';
            }catch(e){status.textContent=e.message;field.setAttribute('aria-invalid','true');}
            });
            return writes;
          };
          field.oninput=()=>{clearTimeout(timer);timer=setTimeout(persist,700);};
          field.onblur=()=>{clearTimeout(timer);persist();};
          }
          const origins=state.audit.filter(a=>a.output_blocks?.includes(block.id));
          if(origins.length){
            if(origins.some(a=>a.status==='rejected'))
              row.append(n('p','ИИ-предложение отклонено. Сохранён исходный текст.'));
            const evidence=origins.flatMap(a=>a.evidence||[]);
            const button=n('button','Источники ('+new Set(evidence.map(e=>e.source_id)).size+')'+(state.revision?' · требуют сверки':''));
            const citations=n('div');citations.hidden=true;citations.className='citations';
            button.onclick=()=>{
              citations.hidden=!citations.hidden;
              document.querySelectorAll('#left .source-used').forEach(e=>e.classList.remove('source-used'));
              for(const e of evidence){
                const card=document.querySelector('[data-doc="'+e.source_id+'"]');if(card)card.classList.add('source-used');
              }
            };
            for(const e of evidence){
              const entry=n('button',(e.name||e.source_id)+' · раздел '+(e.head+1));
              entry.onclick=async()=>{
                try {
                  const params=new URLSearchParams({revision:e.source_revision,head:e.head,item:e.item,start:e.start||0,end:e.end||e.quote.length});
                  const d=await request('docs/'+e.source_id+'/evidence?'+params);
                  const left=document.getElementById('left');
                  left.querySelector('.evidence-preview')?.remove();
                  const preview=n('section');preview.className='evidence-preview citations';
                  preview.append(n('h3',d.name),n('p',d.heading));
                  const excerpt=n('p');
                  excerpt.append(document.createTextNode(d.text.slice(0,d.start)),n('mark',d.quote),document.createTextNode(d.text.slice(d.end)));
                  preview.append(excerpt);left.prepend(preview);preview.scrollIntoView({block:'nearest'});
                }catch(err){status.textContent=err.message;}
              };
              citations.append(entry,n('blockquote',e.quote));
            }
            row.append(button,citations);
          }
          root.append(row);
        }
      }catch(e){root.append(n('p',e.message));}
    }
  };
})();
