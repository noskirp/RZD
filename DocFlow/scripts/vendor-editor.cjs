const fs = require('node:fs');
const path = require('node:path');
const source = path.join(__dirname, '../node_modules/superdoc');
const target = path.join(__dirname, '../docflow/static/vendor/superdoc');
fs.mkdirSync(target, {recursive:true});
for (const [from,to] of [['superdoc.min.js','superdoc.min.js'],['style.css','superdoc.min.css']]) {
  fs.copyFileSync(path.join(source,'dist',from),path.join(target,to));
}
for (const name of ['LICENSE','LICENSE.md','LICENSE.txt']) {
  if (fs.existsSync(path.join(source,name))) fs.copyFileSync(path.join(source,name),path.join(target,name));
}
fs.writeFileSync(path.join(target,'VERSION'), 'superdoc 1.47.6\nhttps://github.com/superdoc/docx-editor\n');
