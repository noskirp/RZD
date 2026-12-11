const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');

function setup(){
  const timers=[],writes=[];let editor,revision=0,hold;
  const node=tag=>({tag,children:[],classList:{toggle(){}},setAttribute(){},removeAttribute(){},addEventListener(){},append(...nodes){this.children.push(...nodes);},replaceChildren(){this.children=[];}});
  const window={addEventListener(){}};
  const context={window,document:{createElement:node},Blob,File,FormData,URLSearchParams,Map,
    setTimeout:fn=>timers.push(fn),clearTimeout(){},
    SuperDoc:class {constructor(options){editor=options;queueMicrotask(options.onReady);}async export(){if(hold)await hold;return new Blob(['docx']);}},
    fetch:async(url,options={})=>{
      if(options.method==='PUT'){writes.push(url);return {ok:true,json:async()=>({revision:++revision})};}
      return {ok:true,json:async()=>({revision,history:[{revision}]}),blob:async()=>new Blob(['docx'])};
    }};
  vm.runInNewContext(fs.readFileSync(require.resolve('../docflow/static/superdoc-editor.js'),'utf8'),context);
  const parent=node('main');
  return {api:window.DocumentEditor,parent,writes,timers,change:()=>editor.onEditorUpdate(),hold:value=>hold=value};
}

test('editing does not save; the Save button creates one revision',async()=>{
  const s=setup();await s.api.show({id:'a'},s.parent);
  s.change();s.change();
  for(const timer of s.timers)await timer();
  assert.equal(s.writes.length,0);
  await assert.rejects(s.api.flush(),/Сохранить/);
  const save=s.parent.children[0].children[0].children.find(n=>n.textContent==='Сохранить');
  await save.onclick();assert.equal(s.writes.length,1);
  await save.onclick();assert.equal(s.writes.length,1);
});

test('edits made during saving wait for the next Save click',async()=>{
  const s=setup();await s.api.show({id:'a'},s.parent);s.change();
  let release;s.hold(new Promise(resolve=>release=resolve));
  const save=s.parent.children[0].children[0].children.find(n=>n.textContent==='Сохранить');
  const pending=save.onclick();await Promise.resolve();await Promise.resolve();
  s.change();release();await pending;
  assert.equal(s.writes.length,1);assert.equal(s.api.active.isDirty(),true);
  s.hold(null);await save.onclick();assert.equal(s.writes.length,2);
});

test('switching documents does not save or discard the pending edits',async()=>{
  const s=setup();await s.api.show({id:'a'},s.parent);s.change();
  const first=s.api.active;
  await s.api.show({id:'b'},s.parent);
  assert.equal(s.writes.length,0);assert.equal(first.isDirty(),true);
  await s.api.show({id:'a'},s.parent);
  assert.equal(s.api.active,first);
});
