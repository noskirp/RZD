'use strict';
window.WorkspaceUI = (() => {
  let project = null, revision = 0, queued = null, saving = false, conflict = false, reader = false;
  const api = async (path, method = 'GET', data) => {
    const r = await fetch('/api/' + path, {method, headers: {'Content-Type':'application/json'}, body:data===undefined?undefined:JSON.stringify(data)});
    const result = await r.json();
    if (!r.ok) throw Error(result.detail || 'Ошибка сервера');
    return result;
  };
  const node = (tag, text) => {const e=document.createElement(tag); if(text)e.textContent=text; return e;};
  const dialog = node('dialog');
  document.body.append(dialog);
  const button = node('button','Пользователи и проекты');
  button.className='bar-btn';
  document.querySelector('.bar-in').append(button);
  const error = node('p');
  error.setAttribute('role','alert');
  const action = (label, fn) => {
    const b=node('button',label);
    b.onclick=async()=>{b.disabled=true; try{await fn();}catch(e){error.textContent=e.message;}finally{b.disabled=false;}};
    dialog.append(b);
  };
  const input = (label,type='text') => {
    const l=node('label',label), e=node('input'); e.type=type;
    l.append(e); dialog.append(l); return e;
  };
  async function open() {
    dialog.replaceChildren(node('h2','Рабочие проекты'));
    let user;
    try {user=await api('auth/me');} catch(e) {user=null;}
    if (!user) {
      const yandex=node('a','Войти через Яндекс ID');
      yandex.href='/api/auth/yandex';
      dialog.append(yandex);
      const login=input('Логин'), password=input('Пароль','password');
      password.autocomplete='current-password';
      for (const [label,path] of [['Войти','login'],['Создать учётную запись','register']])
        action(label,async()=>{await api('auth/'+path,'POST',{login:login.value,password:password.value}); location.reload();});
    } else {
      dialog.append(node('p','Вы вошли как '+user.login));
      for(const p of await api('projects')) {
        action(p.name+' · '+p.role,async()=>{await api('projects/'+p.id+'/select','POST'); location.reload();});
      }
      const name=input('Название нового проекта');
      action('Создать проект',async()=>{await api('projects','POST',{name:name.value});location.reload();});
      if (user.project) {
        dialog.append(node('h3','Участники'));
        for(const m of await api('projects/'+user.project+'/members')) {
          dialog.append(node('p',m.login+' · '+m.role));
          if(m.role!=='owner')action('Удалить '+m.login,async()=>{await api('projects/'+user.project+'/members/'+encodeURIComponent(m.login),'DELETE');await open();});
        }
        const member=input('Логин коллеги');
        const role=node('select');
        for(const [value,title] of [['editor','Редактор'],['reader','Читатель']]){
          const option=node('option',title); option.value=value;role.append(option);
        }
        dialog.append(role);
        action('Добавить участника',()=>api('projects/'+user.project+'/members/'+encodeURIComponent(member.value),'PUT',{role:role.value}));
        action('Перенести документы прежнего сеанса',async()=>{await api('projects/'+user.project+'/import-legacy','POST');error.textContent='Документы перенесены. Импортируйте сохранённую схему.';});
      }
      action('Выйти',async()=>{await api('auth/logout','POST');location.reload();});
    }
    action('Закрыть',()=>dialog.close());
    dialog.append(error);
    if(!dialog.open)dialog.showModal();
  }
  button.onclick=()=>open().catch(e=>{error.textContent=e.message;});
  const ui={
    needsProject:false,
    get canEdit(){return !reader;},
    adoptRevision(value){if(value>=revision)revision=value;},
    async init(){
      let user;
      try {user=await api('auth/me');}catch(e){return null;}
      project=user.project;
      if(!project){ui.needsProject=true; await open();return {};}
      const data=await api('projects/'+project+'/state');
      reader=(await api('projects')).find(p=>p.id===project)?.role==='reader';
      revision=data.revision;
      button.textContent=user.login+' · Проект';
      return data.state;
    },
    async save(state){
      if(!project || conflict || reader)return;
      queued=state;
      if(saving)return;
      saving=true;
      try {
        while(queued){
          const next=queued;queued=null;
          const r=await api('projects/'+project+'/state','PUT',{revision,state:next});revision=r.revision;
        }
      }catch(e){conflict=true;document.getElementById('notice').hidden=false;document.getElementById('notice').textContent=e.message;}
      finally{saving=false;}
    }
  };
  return ui;
})();
