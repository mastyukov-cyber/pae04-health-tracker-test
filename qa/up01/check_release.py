#!/usr/bin/env python3
"""UP01 without MED-01: actual WebKit upgrade, UI, recovery. Synthetic only."""
import functools, hashlib, io, json, os, re, subprocess, sys, tarfile, tempfile, threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.request import urlopen
from playwright.sync_api import sync_playwright
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"home43"))
import check_controller as ctl
from run_webkit import TEST_PIN, PREFIX, sha, blob, run

BASE="3d4ae9209c74ea3fa9922f38d5e6ad45af15d4c8"
OLD="personal-home-v71-home42-cachefix-20261201"
NEW="personal-home-v71-up01-lifecycle-source-20261202"
PREFIX_CACHE="pae04-ht-stable-candidate-synthetic-schema1-cache-"
OLD_PINS={
 "site/app.js":"b7423fa3f86115e7e1e2aa94431f36d212be9e43",
 "site/home.js":"de4c28b60f6e90a54696b6232c9eb6c4147cea31",
 "site/home.css":"e49331b5da9c1632f1d4b384ac05bc57506f50f9",
 "site/sw.js":"f0b644b63bacd96a1dcb40ec9df3b3ee73dc43eb",
 "site/offline_status.js":"bc8a2ea9ba4842fa5cbe099b88d1882dfe9a8414",
 "qa/ui-v23/verify_personal_v23.py":"5e7688653afc95193ac44314e59bfb71137800bf"}
PINS={
 "site/app.js":("dcaeb441c5efcf1b6ba070b032e8b6ac607fd9f5","38de88f1d956888a16aaa299adc503d6c89645546a9420b67152e46f492f8510"),
 "site/home.js":("39d585582ffc918593004e33394decb4887cb6ee","2fd67c18dd33085187b8d800cf2d0203d60bb19ae1e97ea6d844bc490dcbe689"),
 "site/home.css":("1348bc1df4f148e1d1328538f8f9179f5334c454","0c05b99f273a5564bbb785ea796734cc250f5160fd7d2e9b1e8a370c6119c4b3"),
 "site/sw.js":("f890203541c5ad07b61c805b14e3bf7967b986d9","9ebc0d7f6a4f9bd77c6e37c6d974e9c41e6a7b29bc877f9e32888039e0b75480"),
 "site/offline_status.js":("5ce4a7243c154d31f48e340e6c9a1cc77ecbd1ec","7f9dcea5accf3a0b776175887c80bda2759696c9e79aaf25d62fb3966f0db1eb"),
 "qa/ui-v23/verify_personal_v23.py":("1d7f8de77279837201aea63f58a21b2280b88421","1a78b29be40ff29cb26179dcbe485b836bc85a7bf09725f7fc08a63203519abf")}
PATCH=Path(__file__).with_name("UP01_EXACT_SIX_FILE.patch").resolve()
assert sha(PATCH.read_bytes())=="f58a4c92521d7af61e54f82bbad4693675d34c36c1ad66de52800d70f7e84102"
def prepare(root):
    target=root/"target"
    old={}
    for path,pin in OLD_PINS.items():
        with urlopen(f"https://raw.githubusercontent.com/mastyukov/health-tracker/{BASE}/{path}",timeout=30) as f:
            data=f.read()
        assert blob(data)==pin,("old source mismatch",path)
        old[path]=data
        p=target/path;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data)
    run("git","apply","--check",str(PATCH),cwd=target)
    run("git","apply",str(PATCH),cwd=target)
    new={}
    for path,(g,h) in PINS.items():
        data=(target/path).read_bytes()
        assert blob(data)==g and sha(data)==h,("candidate pin",path)
        new[path]=data
    print("UP01_EXACT_SOURCE_6_OF_6_PASS",flush=True)
    run("git","fetch","--no-tags","--depth=1","origin",TEST_PIN)
    archived=subprocess.check_output(["git","archive","--format=tar",TEST_PIN,PREFIX])
    with tarfile.open(fileobj=io.BytesIO(archived),mode="r:") as t:
        t.extractall(root/"synthetic",filter="data")
    site=root/"synthetic"/PREFIX
    assert blob((site/"index.html").read_bytes())=="ce5dfa74e9dae315041733e67e223407528c1325"
    assert blob((site/"personal_adapter.js").read_bytes())=="758122df6b34b94ec747b2b3989622446e4cd398"
    assert "HOME-34 B" in (site/"index.html").read_text(encoding="utf-8")
    return site,old,new

def await_db(page,version):
    return page.evaluate("""async v=>{
      const until=Date.now()+25000;
      let last='';
      while(Date.now()<until){
        if(typeof db!=='undefined'&&db&&db.version===v){
          try{const x=await readBackupSnapshot();return {version:db.version,stores:Array.from(db.objectStoreNames),data:x}}
          catch(e){last=String(e)}
        }
        await new Promise(r=>setTimeout(r,100));
      }
      throw Error('DB_READY_TIMEOUT '+v+' '+(document.getElementById('messages')?.textContent??last));
    }""",version)

def page_setup(ctx,url):
    page=ctx.new_page();errors=[];dialogs=[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    def accept(d):
        dialogs.append(d.message);d.accept()
    page.on("dialog",accept)
    page.goto(url,wait_until="domcontentloaded",timeout=30000)
    return page,errors,dialogs

def context(browser,url):
    c=browser.new_context(viewport={"width":390,"height":844},accept_downloads=True)
    foreign=[]
    def intercept(route):
        foreign.append(route.request.url.split("/")[0]);route.abort()
    c.route(re.compile(r"^(?!"+re.escape(url)+r")https?://"),intercept)
    return c,foreign

def snapshot(page):
    return page.evaluate("async()=>await readBackupSnapshot()")
def independent(page):
    return page.evaluate("""async()=>{
      const conn=await new Promise((ok,bad)=>{const r=indexedDB.open(DB_NAME,2);r.onsuccess=()=>ok(r.result);r.onerror=()=>bad(r.error)});
      const out={};
      try{await new Promise((ok,bad)=>{const tx=conn.transaction(STORE_NAMES,'readonly');tx.oncomplete=ok;tx.onabort=()=>bad(tx.error);for(const n of STORE_NAMES){const r=tx.objectStore(n).getAll();r.onsuccess=()=>{out[n]=r.result.sort((a,b)=>a.id.localeCompare(b.id))}}})}finally{conn.close()}
      return out;
    }""")
def wait_card(page,id,predicate):
    return page.evaluate("""async ({id,kind})=>{
      const end=Date.now()+12000;
      while(Date.now()<end){const m=(await readBackupSnapshot()).medications.find(x=>x.id===id);
        if(kind==='edited'&&m?.dose==='20 mg TEST'&&m.pae04Lifecycle?.events.length===1)return m;
        if(kind==='archived'&&m?.pae04Lifecycle?.archivedAt)return m;
        if(kind==='restored'&&m?.pae04Lifecycle?.archivedAt===null&&m.pae04Lifecycle.events.length===3)return m;
        if(kind==='deleted'&&!m)return true;
        await new Promise(r=>setTimeout(r,100))}
      throw Error('card state not observed '+kind);
    }""",{"id":id,"kind":predicate})

def seed(page):
    return page.evaluate("""async()=>{
      const b=await readBackupSnapshot();if(STORE_NAMES.some(n=>b[n].length))throw Error('fixture not empty');
      const d=today(),t=new Date().toISOString(),y=dateLocal(new Date(Date.now()-86400000));
      const data={pressures:[{id:'up01_press_old',systolic:120,diastolic:80,pulse:70,dateTime:y+'T10:00',arm:'right',note:'SYNTHETIC',createdAt:t}],
      medications:[{id:'up01_med_regular',name:'TEST REGULAR',dose:'10 mg TEST',kind:'regular',from:null,to:null,createdAt:t,dailyIntakes:2,pae04v021:{strength:10,unit:'мг',form:'таблетки'}},
        {id:'up01_med_unused',name:'TEST UNUSED',dose:'',kind:'asNeeded',from:null,to:null,createdAt:t},
        {id:'up01_med_course',name:'TEST COURSE',dose:'',kind:'course',from:y,to:d,createdAt:t},
        {id:'up01_med_quick',name:'TEST QUICK',dose:'',kind:'asNeeded',from:null,to:null,createdAt:t}],
      intakes:[{id:'up01_intake_old',medId:'up01_med_regular',date:y,takenAtLocal:y+'T10:00',markedAt:t,status:'active',dailySlot:1}],
      intakeEvents:[{id:'up01_event_old',intakeId:'up01_intake_old',medId:'up01_med_regular',action:'marked',at:t,newTakenAtLocal:y+'T10:00'}]};
      validateBackupData(data,false);
      await new Promise((ok,bad)=>{const tx=db.transaction(STORE_NAMES,'readwrite');tx.oncomplete=ok;tx.onabort=()=>bad(tx.error);for(const n of STORE_NAMES)for(const r of data[n])tx.objectStore(n).add(r)});
      await reload();return await readBackupSnapshot();
    }""")

def backup(page,path,version):
    page.locator('[data-page="settings"]').click()
    with page.expect_download(timeout=15000) as info:
        page.locator("#export-button").click()
    info.value.save_as(str(path))
    data=json.loads(path.read_text(encoding="utf-8"))
    assert data["version"]==version and len(data["sha256"])==64
    page.locator("#verify-file").set_input_files(str(path))
    page.locator("#verify-result .verify-pass").wait_for(timeout=15000)
    assert data["data"]==snapshot(page), "export mismatch"
    return data

def restore(browser,url,path,root,expected):
    c,foreign=context(browser,url)
    page,errors,dialogs=page_setup(c,url)
    try:
        assert not any(await_db(page,2)["data"].values()),"new restore context not empty"
        page.locator('[data-page="settings"]').click()
        page.locator("#import-file").set_input_files(str(path))
        page.locator("#checkpoint-button:enabled").wait_for(timeout=15000)
        with page.expect_download(timeout=15000) as info:
            page.locator("#checkpoint-button").click()
        checkpoint=root/(path.stem+"_checkpoint.json")
        info.value.save_as(str(checkpoint))
        assert not any(json.loads(checkpoint.read_text(encoding="utf-8"))["data"].values())
        page.locator("#checkpoint-ack").check()
        page.locator("#import-button").click()
        page.locator("#import-preview").get_by_text("Добавлено",exact=False).wait_for(timeout=15000)
        assert independent(page)==expected, "independent restore mismatch"
        assert not errors and not foreign,(errors,foreign)
    finally:
        c.close()

def main():
    assert os.environ.get("GITHUB_REPOSITORY")=="mastyukov-cyber/pae04-health-tracker-test"
    assert os.environ.get("GITHUB_REF")=="refs/heads/qa/pae04-home43-webkit-20261201"
    with tempfile.TemporaryDirectory(prefix="pae04-up01-",dir=os.environ["RUNNER_TEMP"]) as d:
      root=Path(d);site,old,new=prepare(root)
      def install(files):
          for path,data in files.items():
              if path.startswith("site/"):(site/Path(path).name).write_bytes(data)
      install(old);ctl.install_release=lambda:install(new)
      server=ThreadingHTTPServer(("127.0.0.1",0),functools.partial(ctl.GatedHandler,directory=str(site)))
      threading.Thread(target=server.serve_forever,daemon=True).start()
      url=f"http://127.0.0.1:{server.server_port}/"
      try:
        with sync_playwright() as pw:
          browser=pw.webkit.launch()
          print("UP01_ENGINE=WEBKIT "+browser.version,flush=True)
          ctx,foreign=context(browser,url)
          page,errors,dialogs=page_setup(ctx,url)
          await_db(page,1)
          baseline=seed(page)
          oldcopy=root/"legacy_v3.json";backup(page,oldcopy,3)
          # Retain an old document with its v1 connection while the new worker activates.
          keeper,keeper_errors,_=page_setup(ctx,url);await_db(keeper,1)
          witness=page.evaluate(ctl.OBSERVE,{"oldCache":PREFIX_CACHE+OLD,"oldApp":sha(old["site/app.js"]),"oldOff":sha(old["site/offline_status.js"]),
              "newCache":PREFIX_CACHE+NEW,"newApp":sha(new["site/app.js"]),"newOff":sha(new["site/offline_status.js"])})
          assert witness["changes"]>0 and witness["differentController"] is True and witness["activeMatches"] is True
          assert witness["before"]["sha256"]==sha(old["site/app.js"]) and witness["after"]["sha256"]==sha(new["site/app.js"])
          assert ctl.switched.is_set() and not ctl.gate.is_set()
          print("UP01_NEW_CACHE_HANDOVER_PASS",flush=True)
          page.close()
          # Old document is still alive. The v2 open must not write or clear data while blocked.
          blocked,blocked_errors,_=page_setup(ctx,url)
          blocked.locator("#messages").get_by_text("Обновление базы заблокировано",exact=False).wait_for(timeout=15000)
          assert blocked.evaluate("()=>typeof db!=='undefined'&&db===null")
          assert snapshot(keeper)==baseline
          assert not keeper_errors and not blocked_errors,(keeper_errors,blocked_errors)
          keeper.close();blocked.close()
          page,errors2,dialogs2=page_setup(ctx,url)
          opened=await_db(page,2)
          assert opened["data"]==baseline and sorted(opened["stores"])==sorted(baseline)
          assert independent(page)==baseline
          old_refusal=page.evaluate("""()=>new Promise((ok,bad)=>{const r=indexedDB.open(DB_NAME,1);r.onsuccess=()=>{r.result.close();bad(Error('old schema unexpectedly opened'))};r.onerror=()=>ok(r.error.name)})""")
          assert old_refusal=="VersionError",old_refusal
          print("UP01_UPGRADE_V1_V2_AND_OLD_WRITER_BLOCK_PASS",flush=True)
          # UI settings and one tap are observed in the real browser; preserve database.
          page.locator('[data-page="settings"]').click()
          toggle=page.locator("#up01-home-pressure")
          assert toggle.is_checked()
          toggle.uncheck()
          page.locator('[data-page="overview"]').click()
          assert not page.locator("#ui01-pressure").is_visible()
          page.reload(wait_until="domcontentloaded");await_db(page,2)
          assert not page.locator("#ui01-pressure").is_visible()
          page.locator('[data-page="pressure"]').click()
          assert page.locator("#pressure-form").is_visible()
          page.locator('[data-page="overview"]').click()
          quick=page.locator(".ui01-med-row").filter(has_text="TEST QUICK")
          n=len(dialogs2);quick.locator("button.ui01-check").click()
          quick.locator(".up01-state-complete").wait_for(timeout=12000)
          assert len(dialogs2)==n,"unwanted intake confirmation"
          # Actual scheduled status: one selected slot then second, different actual times.
          page.locator('[data-page="meds"]').click()
          regular=page.locator("article.med-block").filter(has_text="TEST REGULAR")
          regular.locator(".intake-time-input").first.fill("00:00")
          regular.locator(".med-schedule-slot input").nth(0).check()
          regular.locator(".med-schedule-slot input").nth(0).wait_for(timeout=12000)
          page.locator('[data-page="overview"]').click()
          page.locator(".ui01-med-row").filter(has_text="TEST REGULAR").locator(".up01-state-partial").wait_for(timeout=12000)
          page.locator('[data-page="meds"]').click()
          regular=page.locator("article.med-block").filter(has_text="TEST REGULAR")
          regular.locator(".intake-time-input").first.fill("00:01")
          regular.locator(".med-schedule-slot input").nth(1).check()
          page.locator('[data-page="overview"]').click()
          # Fully marked rows are collapsed; expand the existing completed group.
          done=page.locator(".ui01-v7-finished").filter(has_text="TEST REGULAR")
          done.locator("summary").click()
          done.locator(".ui01-med-row").filter(has_text="TEST REGULAR").locator(".up01-state-complete").wait_for(timeout=12000)
          print("UP01_REAL_UI_STATUS_AND_ONE_TAP_PASS",flush=True)
          # Edit dose, archive, restore and delete via actual controls, not synthetic transaction model.
          page.locator('[data-page="meds"]').click()
          regular=page.locator("article.med-block").filter(has_text="TEST REGULAR")
          regular.locator(".up01-med-actions summary").click()
          regular.get_by_label("Текст дозировки",exact=True).fill("20 mg TEST")
          regular.get_by_label("Дозировка / концентрация",exact=True).fill("20")
          regular.get_by_role("button",name="Сохранить дозировку",exact=True).click()
          wait_card(page,"up01_med_regular","edited")
          regular=page.locator("article.med-block").filter(has_text="TEST REGULAR")
          regular.locator(".up01-med-actions summary").click()
          assert regular.get_by_role("button",name="Удалить карточку",exact=True).count()==0
          regular.get_by_role("button",name="В архив",exact=True).click()
          wait_card(page,"up01_med_regular","archived")
          page.locator('[data-page="overview"]').click()
          assert page.locator(".ui01-med-row").filter(has_text="TEST REGULAR").count()==0
          page.locator('[data-page="meds"]').click()
          archive=page.locator(".up01-med-archive");archive.locator("summary").first.click()
          archived=archive.locator("article.med-block").filter(has_text="TEST REGULAR")
          archived.locator(".up01-med-actions summary").click()
          archived.get_by_role("button",name="Восстановить из архива",exact=True).click()
          wait_card(page,"up01_med_regular","restored")
          unused=page.locator("article.med-block").filter(has_text="TEST UNUSED")
          unused.locator(".up01-med-actions summary").click()
          unused.get_by_role("button",name="Удалить карточку",exact=True).click()
          wait_card(page,"up01_med_unused","deleted")
          data=independent(page)
          assert all(x in data["pressures"] for x in baseline["pressures"])
          assert all(x in data["intakes"] for x in baseline["intakes"])
          assert all(x in data["intakeEvents"] for x in baseline["intakeEvents"])
          new_marks=[x for x in data["intakes"] if x["id"]!="up01_intake_old"]
          assert len(new_marks)==3 and all("medDoseAtMark" in x for x in new_marks)
          assert all(x["medDoseAtMark"]["product"]["strength"]==10 for x in new_marks if x["medId"]=="up01_med_regular")
          assert "medDoseAtMark" not in next(x for x in data["intakes"] if x["id"]=="up01_intake_old")
          print("UP01_REAL_CARD_LIFECYCLE_AND_HISTORY_PASS",flush=True)
          # Four-section responsive layout smoke, not a human visual review.
          for theme in ("light","dark"):
            page.locator('[data-page="settings"]').click()
            page.locator("#display-theme").select_option(theme)
            for section in ("overview","pressure","meds","settings"):
              page.locator(f'[data-page="{section}"]').click()
              size=page.evaluate("()=>({scroll:document.documentElement.scrollWidth,client:document.documentElement.clientWidth,active:document.querySelector('.page.active')?.id})")
              assert size["scroll"]<=size["client"]+2 and size["active"]=="page-"+section,(theme,section,size)
          print("UP01_FOUR_SECTION_LAYOUT_SMOKE_PASS",flush=True)
          v4=root/"updated_v4.json";backup(page,v4,4)
          assert independent(page)==data
          ctx.set_offline(True)
          page.reload(wait_until="domcontentloaded",timeout=30000)
          assert await_db(page,2)["data"]==data
          ctx.set_offline(False)
          assert not errors and not errors2 and not foreign,(errors,errors2,foreign)
          ctx.close()
          restore(browser,url,oldcopy,root,baseline)
          print("UP01_LEGACY_V3_RESTORE_PASS",flush=True)
          restore(browser,url,v4,root,data)
          print("UP01_V4_COMPLETE_ROUNDTRIP_PASS",flush=True)
          browser.close()
        print("UP01_RESULT=PASS EXACT_SOURCE=6/6 UPGRADE=PASS OLD_WRITER_BLOCK=PASS UI=PASS LIFECYCLE=PASS V3_RESTORE=PASS V4_ROUNDTRIP=PASS OFFLINE=PASS SYNTHETIC_ONLY=YES MODEL_QA_REPLAY=0",flush=True)
      finally:
        ctl.gate.clear();server.shutdown();server.server_close()
if __name__=="__main__":
    main()
