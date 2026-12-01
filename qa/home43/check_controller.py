#!/usr/bin/env python3
"""HOME-43-R5: controller handover only. Unified async controller observation. No functional QA replay."""
import functools, json, os, tempfile, threading, time
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright
from run_webkit import prepare, LocalHandler, open_page, sha, OLD, NEW, EXPECTED, CACHE_PREFIX

gate = threading.Event()
switched = threading.Event()
switch_lock = threading.Lock()
install_release = None

class GatedHandler(LocalHandler):
    def do_GET(self):
        if gate.is_set() and urlsplit(self.path).path == "/app.js":
            self.send_response(503)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        super().do_GET()

    def do_POST(self):
        # Test-only coordination on the disposable loopback server.
        path=urlsplit(self.path).path
        if path=="/__home43_r5/gate-on":
            gate.set()
        elif path=="/__home43_r5/gate-off":
            gate.clear()
        elif path=="/__home43_r5/switch":
            with switch_lock:
                if switched.is_set() or gate.is_set() or install_release is None:
                    self.send_error(409)
                    return
                install_release()
                switched.set()
        else:
            self.send_error(404)
            return
        self.send_response(204)
        self.send_header("Cache-Control","no-store")
        self.end_headers()

OBSERVE = """async expected=>{
  // A single evaluation observes the actual asynchronous state, not two
  // separate wait_for_function/evaluate snapshots.
  const sw=navigator.serviceWorker;
  const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms));
  const sha=async response=>Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',await response.arrayBuffer())),b=>b.toString(16).padStart(2,'0')).join('');
  const command=async name=>{
    const r=await fetch('./__home43_r5/'+name,{method:'POST',cache:'no-store'});
    if(r.status!==204)throw Error('coordination '+name+' HTTP '+r.status);
  };
  const observe=async()=>{
    const r=await sw.getRegistration('./'),c=sw.controller;
    return {controller:c,registration:r,state:c?.state??null,
      activeMatches:!!c&&c===r?.active,installing:!!r?.installing,waiting:!!r?.waiting};
  };
  const isReady=o=>!!o.controller&&o.state==='activated'&&o.activeMatches&&!o.installing&&!o.waiting;
  const cacheReady=async (name,app,off)=>{
    const keys=await caches.keys();
    if(!keys.includes(name))return false;
    const c=await caches.open(name);
    for(const [path,pin] of [['app.js',app],['offline_status.js',off]]){
      const res=await c.match(new URL(path,location.href).href);
      if(!res||await sha(res)!==pin)return false;
    }
    return true;
  };
  const snapshot=o=>({state:o.state,activeMatches:o.activeMatches,installing:o.installing,waiting:o.waiting});
  const waitStable=async (name,app,off,old=null,witness=null)=>{
    const deadline=Date.now()+45000;
    let last=null;
    while(Date.now()<deadline){
      const a=await observe();
      last=snapshot(a);
      if(isReady(a)&&(!old||a.controller!==old)&&(!witness||witness.events.some(e=>e.different))&&await cacheReady(name,app,off)){
        await pause(150);
        const b=await observe();
        if(isReady(b)&&b.controller===a.controller)return b;
      }
      await pause(100);
    }
    throw Error('CONTROLLER_NOT_STABLE '+JSON.stringify({cache:name,last,events:witness?.events??[]}));
  };
  const controlled=async (c,pin)=>{
    // Arm the network gate only after the worker and its exact cache are ready.
    await command('gate-on');
    try{
      const a=await observe();
      if(!isReady(a)||a.controller!==c)throw Error('controller changed before controlled fetch');
      const response=await fetch('./app.js',{cache:'no-store'});
      if(!response.ok)throw Error('network fallback: HTTP '+response.status);
      const digest=await sha(response),b=await observe();
      if(digest!==pin||!isReady(b)||b.controller!==c)throw Error('controller asset digest/identity mismatch');
      return {sha256:digest,controllerState:b.state,activeMatches:b.activeMatches};
    }finally{await command('gate-off')}
  };
  const initial=await waitStable(expected.oldCache,expected.oldApp,expected.oldOff);
  const old=initial.controller;
  const witness={events:[]};
  const listener=()=>witness.events.push({state:sw.controller?.state??null,different:!!sw.controller&&sw.controller!==old});
  sw.addEventListener('controllerchange',listener);
  try{
    const before=await controlled(old,expected.oldApp);
    if(witness.events.length!==0||sw.controller!==old)throw Error('unexpected handover before release switch');
    await pause(1100);
    await command('switch');
    const registration=await sw.getRegistration('./');
    if(!registration)throw Error('registration missing before update');
    await registration.update();
    const next=await waitStable(expected.newCache,expected.newApp,expected.newOff,old,witness);
    const after=await controlled(next.controller,expected.newApp);
    const final=await observe();
    if(!isReady(final)||final.controller!==next.controller||final.controller===old||
       !witness.events.some(e=>e.different)||before.sha256===after.sha256)throw Error('handover evidence incomplete');
    return {before,after,changes:witness.events.length,events:witness.events.slice(),
      differentController:final.controller!==old,activeMatches:final.activeMatches,
      currentState:final.state,oldState:old.state,installing:final.installing,waiting:final.waiting,
      sameNewController:final.controller===next.controller};
  }finally{sw.removeEventListener('controllerchange',listener)}
}"""
def main():
    assert os.environ.get("GITHUB_REPOSITORY")=="mastyukov-cyber/pae04-health-tracker-test"
    assert os.environ.get("GITHUB_REF")=="refs/heads/qa/pae04-home43-webkit-20261201"
    global install_release
    with tempfile.TemporaryDirectory(prefix="pae04-home43-r5-",dir=os.environ["RUNNER_TEMP"]) as d:
        target,site,old=prepare(Path(d))
        def install(files):
            for path in ("site/app.js","site/sw.js","site/offline_status.js"):
                (site/Path(path).name).write_bytes(files[path])
        install(old)
        install_release=lambda:install({p:(target/p).read_bytes() for p in EXPECTED})
        server=ThreadingHTTPServer(("127.0.0.1",0),functools.partial(GatedHandler,directory=str(site)))
        threading.Thread(target=server.serve_forever,daemon=True).start()
        url=f"http://127.0.0.1:{server.server_port}/"
        try:
            with sync_playwright() as pw:
                browser=pw.webkit.launch()
                print("HOME43_R5_ENGINE=WEBKIT "+browser.version,flush=True)
                ctx,page,errors,foreign=open_page(browser,url)
                try:
                    proof=page.evaluate(OBSERVE,{
                        "oldCache":CACHE_PREFIX+OLD,"oldApp":sha(old["site/app.js"]),"oldOff":sha(old["site/offline_status.js"]),
                        "newCache":CACHE_PREFIX+NEW,"newApp":EXPECTED["site/app.js"],"newOff":EXPECTED["site/offline_status.js"]})
                    assert proof["before"]["sha256"]==sha(old["site/app.js"]),proof
                    assert proof["after"]["sha256"]==EXPECTED["site/app.js"],proof
                    assert proof["before"]["controllerState"]=="activated" and proof["after"]["controllerState"]=="activated",proof
                    assert isinstance(proof["changes"],int) and proof["changes"]>0 and any(e["different"] for e in proof["events"]),proof
                    assert proof["differentController"] is True and proof["activeMatches"] is True and proof["sameNewController"] is True,proof
                    assert proof["currentState"]=="activated" and not proof["installing"] and not proof["waiting"],proof
                    assert switched.is_set() and not gate.is_set(),proof
                    assert not errors and not foreign,("browser errors or foreign requests",errors,foreign)
                    print("HOME43_R5_UNIFIED_WITNESS "+json.dumps(proof),flush=True)
                finally:
                    ctx.close()
                    browser.close()
            for path,pin in EXPECTED.items():
                assert sha((target/path).read_bytes())==pin
            print("HOME43_R5_RESULT=PASS CONTROLLER_HANDOVER=PASS CONTROLLED_ASSET=PASS EXACT_SOURCE=4/4 FUNCTIONAL_QA_REPLAY=0",flush=True)
        finally:
            gate.clear()
            server.shutdown()
            server.server_close()
if __name__=="__main__":
    main()
