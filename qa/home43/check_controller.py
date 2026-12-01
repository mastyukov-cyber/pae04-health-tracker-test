#!/usr/bin/env python3
"""HOME-43-R4: controller handover only. Reuse pinned preparation. No functional QA replay."""
import functools, json, os, tempfile, threading, time
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright
from run_webkit import prepare, LocalHandler, open_page, wait_cache, sha, OLD, NEW, EXPECTED

gate = threading.Event()
class GatedHandler(LocalHandler):
    def do_GET(self):
        if gate.is_set() and urlsplit(self.path).path == "/app.js":
            self.send_response(503)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(b"network disabled for controller evidence")
            return
        super().do_GET()

PROBE = """async expected=>{
  const sw=navigator.serviceWorker,c=sw.controller;
  if(!c||c.state!=='activated')throw Error('probe controller inactive');
  const response=await fetch('./app.js',{cache:'no-store'});
  if(!response.ok)throw Error('network fallback: HTTP '+response.status);
  const digest=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',await response.arrayBuffer())),b=>b.toString(16).padStart(2,'0')).join('');
  if(digest!==expected||sw.controller!==c)throw Error('controller asset digest/identity mismatch');
  return {sha256:digest,controllerState:c.state};
}"""
ARM = """()=>{
  const sw=navigator.serviceWorker,c=sw.controller;
  if(!c||c.state!=='activated')throw Error('initial controller not active');
  const witness={old:c,changes:0,newController:null,events:[]};
  const listener=()=>{witness.changes++;witness.events.push({state:sw.controller?.state??null,different:sw.controller!==witness.old})};
  witness.listener=listener;
  sw.addEventListener('controllerchange',listener);
  window.__home43R4Witness=witness;
  return {changes:witness.changes,oldState:c.state};
}"""
HANDOVER = """async()=>{
  const sw=navigator.serviceWorker,w=window.__home43R4Witness;
  if(!w||!w.old)throw Error('missing armed witness');
  const deadline=Date.now()+45000;
  const r=await sw.getRegistration('./');
  if(!r)throw Error('registration missing');
  await r.update();
  let last=null;
  while(Date.now()<deadline){
    const c=sw.controller,a=await sw.getRegistration('./');
    last={changes:w.changes,differentController:!!c&&c!==w.old,activeMatches:!!c&&c===a?.active,
      oldState:w.old.state,currentState:c?.state??null,installing:!!a?.installing,waiting:!!a?.waiting,
      events:w.events.slice()};
    if(last.changes>0&&last.differentController&&last.activeMatches&&last.currentState==='activated'&&!last.installing&&!last.waiting&&last.events.some(e=>e.different)){
      w.newController=c;
      return last;
    }
    await new Promise(resolve=>setTimeout(resolve,100));
  }
  throw Error('HANDOVER_NOT_CONFIRMED '+JSON.stringify(last));
}"""
def probe(page, expected):
    gate.set()
    try:
        # A network fallback cannot return app.js; HTTP cache is bypassed.
        evidence=page.evaluate(PROBE,expected)
        assert evidence["sha256"]==expected and evidence["controllerState"]=="activated",evidence
        return evidence
    finally:
        gate.clear()

def main():
    assert os.environ.get("GITHUB_REPOSITORY")=="mastyukov-cyber/pae04-health-tracker-test"
    assert os.environ.get("GITHUB_REF")=="refs/heads/qa/pae04-home43-webkit-20261201"
    with tempfile.TemporaryDirectory(prefix="pae04-home43-r4-",dir=os.environ["RUNNER_TEMP"]) as d:
        target,site,old=prepare(Path(d))
        def install(files):
            for path in ("site/app.js","site/sw.js","site/offline_status.js"):
                (site/Path(path).name).write_bytes(files[path])
        install(old)
        server=ThreadingHTTPServer(("127.0.0.1",0),functools.partial(GatedHandler,directory=str(site)))
        threading.Thread(target=server.serve_forever,daemon=True).start()
        url=f"http://127.0.0.1:{server.server_port}/"
        try:
            with sync_playwright() as pw:
                browser=pw.webkit.launch()
                print("HOME43_R4_ENGINE=WEBKIT "+browser.version,flush=True)
                ctx,page,errors,foreign=open_page(browser,url)
                try:
                    wait_cache(page,OLD,sha(old["site/app.js"]),sha(old["site/offline_status.js"]))
                    before=probe(page,sha(old["site/app.js"]))
                    armed=page.evaluate(ARM)
                    assert armed["changes"]==0 and armed["oldState"]=="activated",armed
                    print("HOME43_R4_BEFORE "+json.dumps({"asset":before,"witness":armed}),flush=True)
                    time.sleep(1.1)
                    install({p:(target/p).read_bytes() for p in EXPECTED})
                    # Return proof from the same observation that passes the predicate.
                    proof=page.evaluate(HANDOVER)
                    assert isinstance(proof["changes"],int) and proof["changes"]>0,proof
                    assert proof["differentController"] is True and proof["activeMatches"] is True,proof
                    assert proof["currentState"]=="activated" and not proof["installing"] and not proof["waiting"],proof
                    assert any(e["different"] for e in proof["events"]),proof
                    print("HOME43_R4_ATOMIC_HANDOVER "+json.dumps(proof),flush=True)
                    wait_cache(page,NEW,EXPECTED["site/app.js"],EXPECTED["site/offline_status.js"])
                    after=probe(page,EXPECTED["site/app.js"])
                    assert before["sha256"]!=after["sha256"]
                    stable=page.evaluate("""async()=>{
                      const sw=navigator.serviceWorker,w=window.__home43R4Witness,r=await sw.getRegistration('./');
                      return {sameNewController:sw.controller===w.newController,activeMatches:sw.controller===r?.active,
                        changes:w.changes,differentController:sw.controller!==w.old};
                    }""")
                    assert stable["sameNewController"] is True and stable["activeMatches"] is True and stable["differentController"] is True and stable["changes"]>=proof["changes"],stable
                    assert not errors and not foreign,("browser errors or foreign requests",errors,foreign)
                    print("HOME43_R4_CONTROLLED_ASSET "+json.dumps({"asset":after,"networkFallback":"HTTP_503_IF_REACHED","witness":stable}),flush=True)
                finally:
                    ctx.close()
                    browser.close()
            for path,pin in EXPECTED.items():
                assert sha((target/path).read_bytes())==pin
            print("HOME43_R4_RESULT=PASS CONTROLLER_HANDOVER=PASS CONTROLLED_ASSET=PASS EXACT_SOURCE=4/4 FUNCTIONAL_QA_REPLAY=0",flush=True)
        finally:
            gate.clear()
            server.shutdown()
            server.server_close()
if __name__=="__main__":
    main()
