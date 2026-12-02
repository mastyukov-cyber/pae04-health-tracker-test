#!/usr/bin/env python3
"""UP01-R2: remaining WebKit scenarios only. No migration/cache handover replay."""
import functools, json, os, tempfile, threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from playwright.sync_api import sync_playwright
from check_release import prepare, await_db, context, page_setup, snapshot, independent, seed, backup, restore, wait_card
from run_webkit import LocalHandler

def wait_mark(page,mid,slots=None):
    return page.evaluate("""async ({mid,slots})=>{
      const end=Date.now()+12000;
      let last=[];
      while(Date.now()<end){
        const snap=await readBackupSnapshot(),day=today();
        last=snap.intakes.filter(i=>i.medId===mid&&i.date===day&&intakeStatus(i)==='active');
        const wanted=slots===null?last.length===1:last.length===slots.length&&slots.every(n=>last.some(i=>i.dailySlot===n));
        if(wanted&&last.every(i=>i.medDoseAtMark&&snap.intakeEvents.some(e=>e.intakeId===i.id&&e.medId===mid&&e.action==='marked'))){
          return last.map(i=>({id:i.id,slot:i.dailySlot??null,dose:i.medDoseAtMark}));
        }
        await new Promise(r=>setTimeout(r,100));
      }
      throw Error('MARK_NOT_CONFIRMED '+JSON.stringify({mid,count:last.length,message:document.getElementById('messages')?.textContent}));
    }""",{"mid":mid,"slots":slots})

def status(page,name,state):
    row=page.locator(".ui01-med-row").filter(has_text=name)
    marker=row.locator(".up01-state-"+state)
    marker.wait_for(state="visible",timeout=12000)
    return marker.evaluate("""el=>({className:el.className,text:el.textContent.trim(),color:getComputedStyle(el).backgroundColor,visible:el.getBoundingClientRect().width>0})""")

def switch(page,section):
    page.locator('[data-page="'+section+'"]').click()

def card(page,name):
    return page.locator("article.med-block").filter(has_text=name)

def main():
    assert os.environ.get("GITHUB_REPOSITORY")=="mastyukov-cyber/pae04-health-tracker-test"
    assert os.environ.get("GITHUB_REF")=="refs/heads/qa/pae04-home43-webkit-20261201"
    with tempfile.TemporaryDirectory(prefix="pae04-up01-r2-",dir=os.environ["RUNNER_TEMP"]) as d:
      root=Path(d);site,old,new=prepare(root)
      # Install the exact v2 candidate directly in a fresh disposable context.
      # Prior migration and handover PASS remain bound to the same six file pins.
      for path,data in new.items():
          if path.startswith("site/"):(site/Path(path).name).write_bytes(data)
      server=ThreadingHTTPServer(("127.0.0.1",0),functools.partial(LocalHandler,directory=str(site)))
      threading.Thread(target=server.serve_forever,daemon=True).start()
      url=f"http://127.0.0.1:{server.server_port}/"
      try:
        with sync_playwright() as pw:
          browser=pw.webkit.launch()
          print("UP01_R2_ENGINE=WEBKIT "+browser.version,flush=True)
          ctx,foreign=context(browser,url)
          page,errors,dialogs=page_setup(ctx,url)
          assert not any(await_db(page,2)["data"].values())
          baseline=seed(page)
          # A legacy v3-format fixture containing the original, unchanged records.
          # This is not a second run of the previously successful v1 export/upgrade.
          envelope=page.evaluate("""async data=>{
            const b={format:BACKUP_FORMAT,version:3,exportedAt:new Date().toISOString(),data};
            return {...b,sha256:await sha256(b)};
          }""",baseline)
          oldcopy=root/"legacy_v3.json"
          oldcopy.write_text(json.dumps(envelope,ensure_ascii=False),encoding="utf-8")
          print("UP01_R2_FIXTURE_READY LEGACY_RECORDS=7",flush=True)
          switch(page,"overview")
          quick=page.locator(".ui01-med-row").filter(has_text="TEST QUICK")
          n=len(dialogs);quick.locator("button.ui01-check.up01-state-empty").click()
          marks=wait_mark(page,"up01_med_quick")
          recorded=status(page,"TEST QUICK","recorded")
          assert recorded["text"]=="✓" and recorded["visible"] and len(dialogs)==n,(recorded,dialogs[n:])
          assert sum(i["medId"]=="up01_med_quick" for i in independent(page)["intakes"])==1
          print("UP01_R2_ONE_TAP_PASS "+json.dumps({"marks":len(marks),"status":recorded,"confirmations":len(dialogs)-n},ensure_ascii=False),flush=True)

          switch(page,"meds")
          regular=card(page,"TEST REGULAR")
          regular.locator(".intake-time-input").first.fill("00:00")
          regular.locator(".med-schedule-slot input").nth(0).check()
          wait_mark(page,"up01_med_regular",[1])
          switch(page,"overview")
          partial=status(page,"TEST REGULAR","partial")
          assert partial["text"]=="1/2",partial
          switch(page,"meds")
          regular=card(page,"TEST REGULAR")
          regular.locator(".intake-time-input").first.fill("00:01")
          regular.locator(".med-schedule-slot input").nth(1).check()
          wait_mark(page,"up01_med_regular",[1,2])
          switch(page,"overview")
          complete=status(page,"TEST REGULAR","complete")
          assert complete["text"]=="✓" and complete["color"]==recorded["color"] and complete["color"]!=partial["color"],(partial,complete,recorded)
          print("UP01_R2_SCHEDULED_STATUS_PASS "+json.dumps({"partial":partial,"complete":complete},ensure_ascii=False),flush=True)

          switch(page,"meds")
          regular=card(page,"TEST REGULAR")
          regular.locator(".up01-med-actions summary").click()
          regular.get_by_label("Текст дозировки",exact=True).fill("20 mg TEST")
          regular.get_by_label("Дозировка / концентрация",exact=True).fill("20")
          regular.get_by_role("button",name="Сохранить дозировку",exact=True).click()
          edited=wait_card(page,"up01_med_regular","edited")
          assert edited["pae04Lifecycle"]["events"][0]["before"]["product"]["strength"]==10
          assert edited["pae04Lifecycle"]["events"][0]["after"]["product"]["strength"]==20
          regular=card(page,"TEST REGULAR")
          regular.locator(".up01-med-actions summary").click()
          assert regular.get_by_role("button",name="Удалить карточку",exact=True).count()==0
          regular.get_by_role("button",name="В архив",exact=True).click()
          wait_card(page,"up01_med_regular","archived")
          switch(page,"overview")
          page.locator(".ui01-med-row").filter(has_text="TEST REGULAR").wait_for(state="detached",timeout=12000)
          switch(page,"meds")
          archive=page.locator(".up01-med-archive");archive.locator("summary").first.click()
          archived=archive.locator("article.med-block").filter(has_text="TEST REGULAR")
          archived.locator(".up01-med-actions summary").click()
          archived.get_by_role("button",name="Восстановить из архива",exact=True).click()
          wait_card(page,"up01_med_regular","restored")
          unused=card(page,"TEST UNUSED")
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
          print("UP01_R2_REAL_CARD_LIFECYCLE_AND_HISTORY_PASS",flush=True)

          for theme in ("light","dark"):
            switch(page,"settings")
            page.locator("#display-theme").select_option(theme)
            for section in ("overview","pressure","meds","settings"):
              switch(page,section)
              size=page.evaluate("()=>({scroll:document.documentElement.scrollWidth,client:document.documentElement.clientWidth,active:document.querySelector('.page.active')?.id})")
              assert size["scroll"]<=size["client"]+2 and size["active"]=="page-"+section,(theme,section,size)
          print("UP01_R2_FOUR_SECTION_LAYOUT_SMOKE_PASS",flush=True)
          v4=root/"updated_v4.json"
          backup(page,v4,4)
          assert independent(page)==data
          page.evaluate("""async name=>{
            const until=Date.now()+45000;
            while(Date.now()<until){
              const c=navigator.serviceWorker.controller,r=await navigator.serviceWorker.getRegistration('./');
              if(c&&c.state==='activated'&&r?.active===c&&(await caches.keys()).includes(name))return true;
              await new Promise(ok=>setTimeout(ok,100));
            }
            throw Error('offline fixture not controlled');
          }""","pae04-ht-stable-candidate-synthetic-schema1-cache-personal-home-v71-up01-lifecycle-source-20261202")
          ctx.set_offline(True)
          page.reload(wait_until="domcontentloaded",timeout=30000)
          assert await_db(page,2)["data"]==data
          ctx.set_offline(False)
          assert not errors and not foreign,(errors,foreign)
          ctx.close()
          print("UP01_R2_V4_EXPORT_AND_OFFLINE_PASS",flush=True)
          restore(browser,url,oldcopy,root,baseline)
          print("UP01_R2_LEGACY_V3_RESTORE_PASS",flush=True)
          restore(browser,url,v4,root,data)
          print("UP01_R2_V4_COMPLETE_ROUNDTRIP_PASS",flush=True)
          browser.close()
        print("UP01_R2_RESULT=PASS EXACT_SOURCE=6/6 ONE_TAP=PASS STATUS=PASS LIFECYCLE=PASS LAYOUT=PASS V3_RESTORE=PASS V4_ROUNDTRIP=PASS OFFLINE=PASS SYNTHETIC_ONLY=YES MIGRATION_REPLAY=0 MODEL_QA_REPLAY=0",flush=True)
      finally:
        server.shutdown();server.server_close()
if __name__=="__main__":
    main()
