#!/usr/bin/env python3
"""HOME-43: one real WebKit run, synthetic fixture only; no deployment."""
import functools, hashlib, io, json, os, re, shutil, subprocess, tarfile, tempfile, threading, time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import urlopen
from playwright.sync_api import sync_playwright

PIN="64867aa452df39d60d4749ee3cbae23909e6bcb4"
TEST_PIN="7e4d1ea984e76534eab0d27c04333266b5d39fc5"
PREFIX="candidates/pae04-home34-iphone-preview-20261124/B/site"
OLD="personal-home-v71-home33-cachefix-20261124"
NEW="personal-home-v71-home42-cachefix-20261201"
CACHE_PREFIX="pae04-ht-stable-candidate-synthetic-schema1-cache-"
OLD_BLOBS={
 "site/app.js":"1925c9a8207f6e81d3cccc1a2ed51764e7ff5a77",
 "site/sw.js":"0c917e5bebc9db580e7ed3385a18cad576911628",
 "site/offline_status.js":"4cf6f52f65b457670ee2bb2ae0c3d81c04d4f3d7",
 "qa/ui-v23/verify_personal_v23.py":"f77ce7e9c804c54d7d6a313f5dac3adb64dc37c0"}
EXPECTED={
 "site/app.js":"d987fe9c6fbb5a4a411ef2e79093c9a388cc9b7cf801d32f1f82ad9046a98e4d",
 "site/sw.js":"f353580d4bbe83412197cebd3d1c640b85cb4242bdb713b85c75ea7b5b2440df",
 "site/offline_status.js":"996957721ff0f51c48510f76ed97334a7ffe7ba62fef59ef36e64732d267ac39",
 "qa/ui-v23/verify_personal_v23.py":"d819b0a4976168d19fb7a6b78fd680f40780bcf44467ab4219caf0f81cc1fca9"}
NAMES=("pressures","medications","intakes","intakeEvents")
def sha(b): return hashlib.sha256(b).hexdigest()
def blob(b): return hashlib.sha1(b"blob "+str(len(b)).encode()+b"\0"+b).hexdigest()
def replace_exact(b,a,c,n):
    assert b.count(a)==n, ("replacement count",n,b.count(a))
    return b.replace(a,c)
def run(*a,**kw): return subprocess.run(a,check=True,**kw)
def rows(prefix,sys,dia,pulse):
    t="2026-11-17T11:00:00.000Z"; d="2026-11-17"; dt=d+"T11:00"
    m=prefix+"_med_001"; i=prefix+"_int_001"
    return {"pressures":[dict(id=prefix+"_pre_001",systolic=sys,diastolic=dia,pulse=pulse,dateTime=dt,arm="right",note="SYNTHETIC ONLY",createdAt=t)],
            "medications":[dict(id=m,name="SYNTHETIC "+prefix,dose="",kind="regular",**{"from":None,"to":None},createdAt=t)],
            "intakes":[dict(id=i,medId=m,date=d,takenAtLocal=dt,markedAt=t,status="active")],
            "intakeEvents":[dict(id=prefix+"_evt_001",intakeId=i,medId=m,action="marked",at=t,newTakenAtLocal=dt)]}
BASE=rows("old_test",123,78,67); INCOMING=rows("new_test",121,77,65)
OTHER=rows("other_test",124,79,66)["pressures"][0]
PATCH=Path(__file__).with_name("HOME42_R1_SOURCE_ONLY.patch").resolve()
assert sha(PATCH.read_bytes())=="ba7ddf7fac1e60bac2e7e6b7aab7c35c0e60554a72a622a35e5f2a91a4a10dbf"

# Read exactly four public source files. Never read production personal_profile or adapter.
def prepare(root):
    target=root/"target"; old={}
    for path,pin in OLD_BLOBS.items():
        url=f"https://raw.githubusercontent.com/mastyukov/health-tracker/{PIN}/{path}"
        with urlopen(url,timeout=30) as f: b=f.read()
        assert blob(b)==pin, ("source blob mismatch",path)
        old[path]=b; p=target/path; p.parent.mkdir(parents=True,exist_ok=True); p.write_bytes(b)
    run("git","apply","--check",str(PATCH),cwd=target)
    run("git","apply",str(PATCH),cwd=target)
    for path in ("site/sw.js","site/offline_status.js"):
        p=target/path
        p.write_bytes(replace_exact(old[path],OLD.encode(),NEW.encode(),1))
    v=old["qa/ui-v23/verify_personal_v23.py"]
    for path in ("site/app.js","site/sw.js","site/offline_status.js"):
        v=replace_exact(v,OLD_BLOBS[path].encode(),blob((target/path).read_bytes()).encode(),1)
    v=replace_exact(v,OLD.encode(),NEW.encode(),2)
    (target/"qa/ui-v23/verify_personal_v23.py").write_bytes(v)
    for path,pin in EXPECTED.items(): assert sha((target/path).read_bytes())==pin, ("candidate SHA mismatch",path)
    print("HOME43_EXACT_SOURCE_4_OF_4_PASS",flush=True)
    # Pinned synthetic HOME-34 B only; no production profile files.
    run("git","fetch","--no-tags","--depth=1","origin",TEST_PIN)
    archived=subprocess.check_output(["git","archive","--format=tar",TEST_PIN,PREFIX])
    with tarfile.open(fileobj=io.BytesIO(archived),mode="r:") as t:
        t.extractall(root/"synthetic",filter="data")
    site=root/"synthetic"/PREFIX
    assert blob((site/"app.js").read_bytes())=="081a36a8ade32a001cff86785c1916aaf495bc73"
    assert "HOME-34 B" in (site/"index.html").read_text(encoding="utf-8")
    return target,site,old

def seed(page,data):
    page.evaluate("""async baseline=>{
      const before=await readBackupSnapshot();
      if(STORE_NAMES.some(n=>before[n].length))throw Error('nonempty isolated fixture');
      await new Promise((ok,bad)=>{
        const t=db.transaction(STORE_NAMES,'readwrite');
        t.oncomplete=ok;t.onabort=()=>bad(t.error||Error('seed aborted'));
        for(const n of STORE_NAMES)for(const item of baseline[n])t.objectStore(n).add(item);
      });
      await reload();
      if(canonical(await readBackupSnapshot())!==canonical(baseline))throw Error('seed mismatch');
    }""",data)

SCENARIO=r"""async ({kind,baseline,incoming,other})=>{
  const check=(v,m)=>{if(!v)throw Error(m)};
  const originalTx=IDBDatabase.prototype.transaction;
  const originalAdd=IDBObjectStore.prototype.add;
  const originalAll=IDBObjectStore.prototype.getAll;
  const originalConfirm=window.confirm;
  const before=await readBackupSnapshot();
  check(canonical(before)===canonical(baseline),'before mismatch');
  const selected={data:incoming,version:3,checkpoint:{baselineHash:await sha256(before),backupHash:'SYNTHETIC_ACK'}};
  pendingImport=selected;$('checkpoint-ack').checked=true;$('checkpoint-ack').disabled=false;
  $('checkpoint-button').disabled=false;syncImportReady();
  check(!$('import-button').disabled,'checkpoint gate');
  let writes=0,commits=0,aborts=0,staged=0,postFault=false,confirmations=0,externalDone=Promise.resolve();
  let firstAdd=true;
  IDBDatabase.prototype.transaction=function(...a){
    const t=originalTx.apply(this,a);
    if(a[1]==='readwrite'){
      writes++;t.addEventListener('complete',()=>commits++);
      t.addEventListener('abort',()=>aborts++);
    }
    return t;
  };
  IDBObjectStore.prototype.add=function(...a){
    const r=originalAdd.apply(this,a);
    if(kind==='rollback'&&firstAdd&&this.transaction.mode==='readwrite'){
      firstAdd=false;const t=this.transaction;
      r.addEventListener('success',()=>{staged++;t.abort()},{once:true});
    }
    return r;
  };
  IDBObjectStore.prototype.getAll=function(...a){
    const r=originalAll.apply(this,a);
    if(kind==='postcommit'&&commits===1&&!postFault&&this.transaction.mode==='readonly'){
      postFault=true;const t=this.transaction;
      r.addEventListener('success',()=>t.abort(),{once:true});
    }
    return r;
  };
  window.confirm=()=>{
    confirmations++;
    if(kind==='stale'){
      const t=originalTx.call(db,STORE_NAMES,'readwrite');
      externalDone=new Promise((ok,bad)=>{t.oncomplete=ok;t.onabort=()=>bad(t.error||Error('external fixture abort'))});
      originalAdd.call(t.objectStore('pressures'),other);
    }
    return true;
  };
  try{await applyImport();await externalDone}
  finally{
    IDBDatabase.prototype.transaction=originalTx;
    IDBObjectStore.prototype.add=originalAdd;
    IDBObjectStore.prototype.getAll=originalAll;window.confirm=originalConfirm;
  }
  check(writes===1&&confirmations===1&&!importInProgress,'transaction/confirmation count');
  // Independent real IDB readback via a second connection.
  const second=await new Promise((ok,bad)=>{
    const req=indexedDB.open(DB_NAME,DB_VERSION);
    req.onsuccess=()=>ok(req.result);req.onerror=()=>bad(req.error);
  });
  const result={};
  try{
    await new Promise((ok,bad)=>{
      const t=second.transaction(STORE_NAMES,'readonly');
      t.oncomplete=ok;t.onabort=()=>bad(t.error||Error('independent read abort'));
      for(const n of STORE_NAMES){
        const req=t.objectStore(n).getAll();
        req.onsuccess=()=>{result[n]=req.result.sort((a,b)=>a.id.localeCompare(b.id))};
      }
    });
  }finally{second.close()}
  const expected=structuredClone(baseline);
  if(kind==='stale')expected.pressures.push(other);
  if(kind==='postcommit'||kind==='positive')for(const n of STORE_NAMES)expected[n].push(...incoming[n]);
  for(const n of STORE_NAMES)expected[n].sort((a,b)=>a.id.localeCompare(b.id));
  check(canonical(result)===canonical(expected),'independent IDB readback mismatch');
  const msg=$('messages').textContent;
  if(kind==='stale'){
    check(commits===0&&aborts===1&&/База изменилась после защитной копии/.test(msg),'stale outcome');
  }else if(kind==='rollback'){
    check(commits===0&&aborts===1&&staged===1&&/изменения этой операции не сохранены/.test(msg),'rollback outcome');
  }else if(kind==='postcommit'){
    check(commits===1&&aborts===0&&postFault&&/Транзакция завершена, но итоговая проверка не подтверждена/.test(msg)&&!/Импорт прерван|Запись импорта не началась/.test(msg),'postcommit outcome');
  }else{
    check(commits===1&&aborts===0&&/Резервная копия импортирована/.test(msg),'positive outcome');
  }
  if(kind!=='rollback'){
    check(selected.checkpoint===null&&!$('checkpoint-ack').checked&&$('import-button').disabled,'checkpoint invalidation');
  }
  if(kind==='positive'||kind==='postcommit')check(pendingImport===null,'pending import not cleared');
  return {scenario:kind,status:'PASS',writes,commits,aborts,staged,postFault,records:STORE_NAMES.reduce((n,k)=>n+result[k].length,0)};
}"""

class LocalHandler(SimpleHTTPRequestHandler):
    def log_message(self,*a): pass

def open_page(browser,url):
    context=browser.new_context()
    errors=[]; foreign=[]
    def intercept(route):
        if route.request.url.startswith(url): route.continue_()
        else: foreign.append(route.request.url.split("/")[0]);route.abort()
    # Do not intercept same-origin requests; preserve normal cache/SW semantics.
    context.route(re.compile(r"^(?!"+re.escape(url)+r")https?://"),intercept)
    page=context.new_page();page.on("pageerror",lambda e: errors.append(str(e)))
    page.goto(url,wait_until="domcontentloaded",timeout=30000)
    page.wait_for_function("()=>typeof db!=='undefined'&&db!==null",timeout=30000)
    return context,page,errors,foreign

def wait_cache(page,cache,appsha,offsha):
    page.wait_for_function("""async p=>{
      const controller=navigator.serviceWorker.controller;
      if(!controller||controller.state!=='activated')return false;
      const keys=await caches.keys();if(!keys.includes(p.cache))return false;
      const r=await navigator.serviceWorker.getRegistration('./');
      if(!r?.active||r.installing||r.waiting||r.active!==controller)return false;
      const c=await caches.open(p.cache);
      for(const [name,expected] of [['app.js',p.app],['offline_status.js',p.off]]){
        const x=await c.match(new URL(name,location.href).href);if(!x)return false;
        const h=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',await x.arrayBuffer())),b=>b.toString(16).padStart(2,'0')).join('');
        if(h!==expected)return false;
      }
      return true;
    }""",arg={"cache":CACHE_PREFIX+cache,"app":appsha,"off":offsha},timeout=45000)
def arm_handover(page):
    return page.evaluate("""()=>{
      const sw=navigator.serviceWorker;
      if(!sw.controller||sw.controller.state!=='activated')throw Error('old controller not activated');
      window.__home43BeforeController=sw.controller;
      window.__home43ControllerChanges=0;
      sw.addEventListener('controllerchange',()=>{window.__home43ControllerChanges++});
      return {state:sw.controller.state,script:sw.controller.scriptURL};
    }""")

def wait_handover(page):
    page.wait_for_function("""async()=>{
      const sw=navigator.serviceWorker;
      const c=sw.controller,r=await sw.getRegistration('./');
      return !!c&&c.state==='activated'&&!!r&&r.active===c&&
        !r.installing&&!r.waiting&&c!==window.__home43BeforeController&&
        window.__home43ControllerChanges>0;
    }""",timeout=45000)
    print("HOME43_R3_CONTROLLER_HANDOVER "+json.dumps(page.evaluate("""()=>({
      changes:window.__home43ControllerChanges,
      oldState:window.__home43BeforeController.state,
      currentState:navigator.serviceWorker.controller.state
    })""")),flush=True)

def diagnostic(page,errors,foreign,phase,responses):
    try:
        state=page.evaluate("""async()=>{
          const sw=navigator.serviceWorker,r=await sw.getRegistration('./'),c=sw.controller;
          return {url:location.href,readyState:document.readyState,
            dbType:typeof db,dbOpen:typeof db!=='undefined'&&db!==null,
            importInProgressType:typeof importInProgress,
            controller:c?c.state:null,active:r?.active?.state??null,
            sameController:!!c&&c===r?.active,
            waiting:r?.waiting?.state??null,installing:r?.installing?.state??null,
            changes:window.__home43ControllerChanges??null,
            cacheNames:await caches.keys(),
            status:document.getElementById('pae04-offline-status')?.textContent??null,
            message:document.getElementById('messages')?.textContent??null,
            appScripts:[...document.scripts].map(x=>x.getAttribute('src')).filter(x=>x&&x.includes('app.js'))};
        }""")
    except Exception as e:
        state={"diagnostic_error":str(e)}
    print("HOME43_R3_DIAGNOSTIC "+json.dumps({"phase":phase,"state":state,"page_errors":errors,"foreign":foreign,"responses":responses},ensure_ascii=False),flush=True)

def main():
    assert os.environ.get("GITHUB_REPOSITORY")=="mastyukov-cyber/pae04-health-tracker-test"
    assert os.environ.get("GITHUB_REF")=="refs/heads/qa/pae04-home43-webkit-20261201"
    with tempfile.TemporaryDirectory(prefix="pae04-home43-",dir=os.environ["RUNNER_TEMP"]) as d:
      target,site,old=prepare(Path(d))
      def install(files):
        for path in ("site/app.js","site/sw.js","site/offline_status.js"):
          (site/Path(path).name).write_bytes(files[path])
      install(old)
      server=ThreadingHTTPServer(("127.0.0.1",0),functools.partial(LocalHandler,directory=str(site)))
      thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
      url=f"http://127.0.0.1:{server.server_port}/"
      try:
        with sync_playwright() as pw:
          browser=pw.webkit.launch()
          print("HOME43_ENGINE=WEBKIT "+browser.version,flush=True)
          ctx,page,errors,foreign=open_page(browser,url)
          seed(page,BASE)
          wait_cache(page,OLD,sha(old["site/app.js"]),sha(old["site/offline_status.js"]))
          responses=[]
          def observe(response):
              if response.url.startswith(url) and response.url.split("?")[0].endswith(("/app.js","/offline_status.js","/sw.js")):
                  responses.append({"path":response.url[len(url):],"status":response.status,"service_worker":response.from_service_worker})
          page.on("response",observe)
          phase="arm_handover"
          try:
            print("HOME43_R3_OLD_CONTROLLER "+json.dumps(arm_handover(page)),flush=True)
            time.sleep(1.1)
            install({p:(target/p).read_bytes() for p in EXPECTED})
            phase="update"
            page.evaluate("async()=>{const r=await navigator.serviceWorker.getRegistration('./');await r.update()}")
            phase="controller_handover"
            wait_handover(page)
            phase="new_cache"
            wait_cache(page,NEW,EXPECTED["site/app.js"],EXPECTED["site/offline_status.js"])
            phase="online_reload"
            page.reload(wait_until="domcontentloaded",timeout=30000)
            page.wait_for_function("()=>typeof importInProgress==='boolean'&&db!==null",timeout=30000)
            assert page.evaluate("async()=>canonical(await readBackupSnapshot())")==page.evaluate("(b)=>canonical(b)",BASE)
            print("HOME43_R3_ONLINE_RELOAD_PASS",flush=True)
            phase="offline_reload"
            ctx.set_offline(True)
            page.reload(wait_until="domcontentloaded",timeout=30000)
            page.wait_for_function("()=>typeof importInProgress==='boolean'&&db!==null",timeout=30000)
            assert page.evaluate("async()=>canonical(await readBackupSnapshot())")==page.evaluate("(b)=>canonical(b)",BASE)
            wait_cache(page,NEW,EXPECTED["site/app.js"],EXPECTED["site/offline_status.js"])
            assert not errors and not foreign,("browser errors or foreign requests",errors,foreign)
          except Exception:
            diagnostic(page,errors,foreign,phase,responses)
            raise
          ctx.close();print("HOME43_CACHE_UPGRADE_OFFLINE_PASS",flush=True)
          for kind in ("stale","rollback","postcommit","positive"):
            ctx,page,errors,foreign=open_page(browser,url)
            seed(page,BASE)
            outcome=page.evaluate(SCENARIO,{"kind":kind,"baseline":BASE,"incoming":INCOMING,"other":OTHER})
            assert not errors and not foreign,("browser errors or foreign requests",errors,foreign)
            print(json.dumps(outcome,ensure_ascii=False),flush=True);ctx.close()
          browser.close()
        for path,pin in EXPECTED.items():assert sha((target/path).read_bytes())==pin
        print("HOME43_WEBKIT_RESULT=PASS EXACT_SOURCE=4/4 REAL_INDEXEDDB=4/4 CACHE_UPGRADE_OFFLINE=PASS SYNTHETIC_ONLY=YES",flush=True)
      finally:
        server.shutdown();server.server_close()
if __name__=="__main__":main()
