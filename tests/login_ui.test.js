const assert = require('node:assert/strict');
const fs = require('node:fs');
const test = require('node:test');
const vm = require('node:vm');
for (const [mode, role, destination] of [['login','user','/my-plots'], ['login','admin','/fra'], ['register','user','/my-plots'], ['staff','reviewer','/fra']]) {
  test(`${mode} signs in with stored ${role} role`, async () => {
    const elements = new Map();
    class Element { constructor() { this.value='';this.listeners={};this.dataset={};this.textContent='Sign in'; } addEventListener(t,fn){this.listeners[t]=fn;} setAttribute(){} focus(){} }
    const element=(id)=>{if(!elements.has(id))elements.set(id,new Element());return elements.get(id);};
    const modes=['login','register','staff'].map((value)=>{const el=new Element();el.dataset.mode=value;return el;});
    element('username').value='alice';element('password').value='long password';element('displayName').value='Alice';element('accessCode').value='1234';
    let location=null,request=null;
    vm.runInNewContext(fs.readFileSync('app/static/login/app.js','utf8'),{document:{getElementById:element,querySelectorAll:()=>modes},fetch:async(url,options)=>{request={url,body:JSON.parse(options.body)};return{ok:true,json:async()=>({role,redirect:mode==='staff'?undefined:destination})};},window:{location:{assign:(url)=>location=url}}});
    modes.find((el)=>el.dataset.mode===mode).listeners.click();
    assert.equal(element('accessCode').disabled,mode!=='staff');
    assert.equal(element('displayName').disabled,mode!=='register');
    assert.equal(element('username').disabled,mode==='staff');
    await element('loginForm').listeners.submit({preventDefault(){}});
    assert.equal(location,destination);assert.equal(request.url,`/api/auth/${mode==='staff'?'demo-login':mode}`);assert.equal(request.body.role,undefined);
  });
}

for (const [description, response, expected] of [
  ['duplicate username', {status:409, message:'This username is unavailable. Choose another or sign in.'}, 'This username is unavailable. Choose another or sign in.'],
  ['field validation', {status:422, detail:[{loc:['body','username'],msg:'Use 3–80 letters, numbers, dots, hyphens or underscores.'}]}, 'username: Use 3–80 letters, numbers, dots, hyphens or underscores.'],
  ['unavailable backend', {status:503}, 'The request failed (503). Please try again.'],
]) {
  test(`signup explains ${description} and allows another attempt`, async () => {
    const elements=new Map();
    const element=id=>{
      if(!elements.has(id))elements.set(id,{value:'valid value',listeners:{},dataset:{},addEventListener(t,fn){this.listeners[t]=fn;},setAttribute(){},focus(){}});
      return elements.get(id);
    };
    const modes=['login','register','staff'].map(mode=>({...element(mode),dataset:{mode}}));
    let redirected=false;
    vm.runInNewContext(fs.readFileSync('app/static/login/app.js','utf8'),{
      document:{getElementById:element,querySelectorAll:()=>modes},
      fetch:async(url)=>url==='/api/auth/config'
        ? {ok:true,json:async()=>({local_auth_enabled:true,demo_auth_enabled:true})}
        : {ok:false,status:response.status,json:async()=>response},
      window:{location:{assign(){redirected=true;}}},
    });
    modes[1].listeners.click();
    await element('loginForm').listeners.submit({preventDefault(){}});
    assert.equal(element('loginStatus').textContent,expected);
    assert.equal(element('loginButton').disabled,false);
    assert.equal(redirected,false);
  });
}
