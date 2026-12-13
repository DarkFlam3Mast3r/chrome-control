"""Real tab selection, page visibility and script injection in an empty Chromium test profile.

Set CHROME_FOR_TESTING to a Chromium test binary that supports --load-extension.
The temporary profile contains only loopback pages, a test file and the test extension.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from queue import Empty, Queue
import shutil
import subprocess
import tempfile
from threading import Event, Thread
import unittest


ROOT = Path(__file__).resolve().parents[1]
MONACO = (ROOT / "tests/node_modules/monaco-editor/min/vs").resolve()
WORKER = """
import { createSession } from "./session.mjs";
import "./worker.mjs";
const base = FIXTURE_ORIGIN;
const file = FIXTURE_FILE;
chrome.runtime.onInstalled.addListener(async () => {
  const session = createSession(chrome);
  const call = session.run;
  let result;
  try {
    await chrome.storage.local.set({ ["site:" + base]: true });
    const allSites = (await call({action:"status"})).allSites;
    const writing = await chrome.tabs.create({url:base+"/writing",active:true});
    await call({action:"wait",tabId:writing.id,condition:"ready"});
    const switches = [];
    chrome.tabs.onActivated.addListener(info => switches.push(info.tabId));
    const target = await call({action:"open-background",url:base+"/reader"});
    const wait = await call({action:"wait",tabId:target.tabId,condition:"text",value:"结尾"});
    const read = await call({action:"read",tabId:target.tabId});
    const selection = await call({action:"select-text",tabId:target.tabId,value:"第二句"});
    const reuse = await call({action:"open-background",url:base+"/reader"});
    const state = id => chrome.scripting.executeScript({target:{tabId:id},func:() => document.visibilityState});
    const [front] = await chrome.tabs.query({active:true,lastFocusedWindow:true});
    let shot;
    try { await call({action:"screenshot",tabId:target.tabId}); }
    catch (e) { shot = e.message; }
    const quiet = url => call({action:"open-background",url:base+url});
    const [one,two] = await Promise.all([quiet("/slow"),quiet("/slow")]);
    const three = await quiet("/slow");
    await fetch(base+"/release-slow",{method:"POST"});
    await call({action:"wait",tabId:one.tabId,condition:"ready"});
    const {tabId} = await quiet("/async");
    const onArticle = (action, args={}) => call({action,tabId,...args});
    await onArticle("wait",{condition:"text",value:"Loading article..."});
    let placeholder;
    try { await onArticle("read-start",{timeoutMs:0}); }
    catch (e) { placeholder = e.message; }
    const reading = onArticle("read-start",{value:"OLD"});
    await fetch(base+"/release-text",{method:"POST"});
    const first = await reading;
    const loading = (await chrome.tabs.get(tabId)).status;
    const button = (await onArticle("controls")).controls.find(c=>c.label==="换版");
    await onArticle("click",{ref:button.ref});
    await fetch(base+"/release-image",{method:"POST"});
    await onArticle("wait",{condition:"ready"});
    const tail = await onArticle("read",{offset:first.nextOffset,documentId:first.documentId,snapshotId:first.snapshotId});
    const latest = await onArticle("read-start",{value:"NEW"});
    const latestTail = await onArticle("read",{offset:latest.nextOffset,documentId:latest.documentId,snapshotId:latest.snapshotId});
    const local = await chrome.tabs.create({url:file,active:false});
    const localWait = await call({action:"read-start",tabId:local.id,value:"本地正文"});
    const reusedFile = await call({action:"open-background",url:file});
    const reader = await chrome.tabs.create({url:chrome.runtime.getURL("reader.html"),active:false});
    async function located(url) {
      for (let i=0;i<25;i++) {
        const found = (await call({action:"locate",value:url})).tabs[0];
        if (found) return found;
        await new Promise(r=>setTimeout(r,100));
      }
      throw new Error("Missing named tab");
    }
    const readerRoute = await located(chrome.runtime.getURL("reader.html"));
    const fileRoute = await located(file);
    const blank = await located("about:blank");
    const existing = await call({action:"open-temporary",url:base+"/reader"});
    const reread = await call({action:"read-start",tabId:existing.tabId});
    const writerVisibility = (await state(writing.id))[0].result;
    const readerVisibility = (await state(target.tabId))[0].result;
    // Exercise all-sites mode without an explicit grant for the fixture origin.
    await chrome.storage.local.remove("site:"+base);
    async function previewProject(id, name) {
      const onForm = (action, opts={}) => call({action,tabId:id,...opts});
      await onForm("wait",{condition:"ready"});
      const {controls} = await onForm("controls");
      const ref = label => controls.find(c=>c.label===label).ref;
      const hidden = (await state(id))[0].result==="hidden";
      const filled = await onForm("fill",{ref:ref("项目名称"),value:name});
      const checked = await onForm("check",{ref:ref("项目名称"),value:name});
      const selected = await onForm("select",{ref:ref("可见范围"),value:"私有"});
      const clicked = await onForm("click",{ref:ref("预览项目")});
      const result = await onForm("read");
      return hidden && filled.matched && checked.matched && selected.matched && clicked.dispatched &&
        result.text.includes("预览 " + name + " private") && !(await chrome.tabs.get(id)).active;
    }
    const project = await quiet("/project");
    const backgroundForm = await previewProject(project.tabId,"新项目");
    const sql = await quiet("/sql/new");
    const edit = (action, options={}) => call({action,tabId:sql.tabId,...options});
    await edit("wait",{condition:"text",value:"original",timeoutMs:10000});
    const fields = (await edit("controls")).controls;
    const editors = fields.filter(c=>c.type==="monaco");
    if (editors.length!==2) throw new Error("Editor count "+editors.length);
    const value = "select '仅预填' as message;\\r\\n-- second line";
    let ref = editors[1].ref;
    const empty = await edit("check",{ref,value:""});
    const filled = await edit("fill",{ref,value});
    await located(base+"/sql/local-draft");
    const current = (await edit("controls")).controls.filter(c=>c.type==="monaco");
    ref = current[1].ref;
    const checked = await edit("check",{ref,value});
    const different = await edit("check",{ref,value:"select 2;"});
    const repeated = await edit("fill",{ref,value});
    let readOnly;
    try { await edit("fill",{ref:current[0].ref,value}); }
    catch (e) { readOnly=e.message; }
    const [stateFrame] = await chrome.scripting.executeScript({target:{tabId:sql.tabId},
      func:()=>JSON.parse(document.querySelector("#state").textContent)});
    const actual = stateFrame.result;
    const monacoForm = current[1].language==="pgsql" && empty.matched && filled.matched &&
      checked.matched && !different.matched && repeated.matched &&
      readOnly==="EDITOR_READ_ONLY" && actual.reference==="original" && actual.changes===1 &&
      actual.draft.replaceAll("\\r\\n","\\n")===value.replaceAll("\\r\\n","\\n") && actual.runs===0 &&
      (await state(sql.tabId))[0].result==="hidden";
    await chrome.windows.update(writing.windowId,{state:"minimized"});
    for (let i=0;i<20 && (await state(writing.id))[0].result!=="hidden";i++) {
      await new Promise(r=>setTimeout(r,100));
    }
    const minimizedVisibility = (await state(writing.id))[0].result;
    const hiddenRead = await call({action:"read-start",tabId:writing.id,value:"草稿尚未发送"});
    const hiddenControls = await call({action:"controls",tabId:writing.id});
    const external = await chrome.tabs.create({url:base+"/project?existing",active:false});
    const original = await located(base+"/project?existing");
    const existingForm = original.route==="page" && original.id===external.id &&
      await previewProject(original.id,"已有项目");
    const reopened = await quiet("/project?existing");
    const temporary = await call({action:"open-temporary",url:base+"/temporary"});
    const tempRead = await call({action:"read-start",tabId:temporary.tabId});
    const closed = await call({action:"close",tabId:temporary.tabId,closeToken:temporary.closeToken});
    const remaining = (await call({action:"locate",value:base+"/temporary"})).tabs.length;
    const timed = await call({action:"awake",minutes:1});
    const released = await call({action:"awake",minutes:0});
    result = {allSites,stayed:front.id===writing.id, switches, read:read.text, wait:wait.matched,
      backgroundForm, existingForm, monacoForm, sameForm:reopened.reused && reopened.tabId===original.id,
      power:timed.holding && !released.holding,
      tempClosed:tempRead.text==="第一句，最后一句。" && closed.closed && !remaining,
      kept:existing.reused && existing.tabId===target.tabId && !existing.closeToken && reread.text===read.text,
      selection:selection.text, reused:reuse.tabId===target.tabId, shot,
      samePendingTab:one.tabId===two.tabId && two.tabId===three.tabId, placeholder, loading,
      firstEdition:first.text+tail.text==="A".repeat(12000)+"OLD",
      nextEdition:latest.text+latestTail.text==="B".repeat(12000)+"NEW",
      fileRead:localWait.text,fileReused:reusedFile.tabId===local.id,fileRoute:fileRoute.route,
      readerLocated:readerRoute.id===reader.id && readerRoute.route==="browser-ui",blankRoute:blank.route,
      writerVisibility, readerVisibility, minimizedVisibility,
      hiddenRead:hiddenRead.matched && hiddenControls.controls.length===1,
      stillSelected:(await call({action:"locate"})).tabs[0].id===writing.id};
  } catch (e) { result = {error:e.message}; }
  finally { session.disconnect(); }
  await fetch(base+"/verdict",{method:"POST",body:JSON.stringify(result)});
  // Close the fixture window normally so the browser releases its profile files.
  const fixture = (await chrome.tabs.query({windowType:"normal"})).find(tab=>tab.url===base+"/writing");
  if (fixture) await chrome.windows.remove(fixture.windowId);
});
"""


class TabFocusTest(unittest.TestCase):
    def test_real_background_tab(self):
        executable = os.environ.get("CHROME_FOR_TESTING")
        if not executable:
            self.skipTest("Set CHROME_FOR_TESTING to a browser supporting unpacked test extensions.")
        self.assertTrue((MONACO / "loader.js").is_file(), "Run npm ci --prefix tests first.")
        verdict = Queue()
        gates = {key: Event() for key in ("slow", "text", "image")}

        class Fixture(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                mime = "text/html; charset=utf-8"
                if self.path.startswith("/vs/"):
                    path = (MONACO / self.path[4:].split("?")[0]).resolve()
                    types = {".js":"text/javascript", ".css":"text/css", ".ttf":"font/ttf"}
                    if MONACO not in path.parents or path.suffix not in types or not path.is_file():
                        self.send_error(404)
                        return
                    body, mime = path.read_bytes(), types[path.suffix]
                elif self.path == "/sql/new":
                    body = (ROOT / "tests/monaco.html").read_bytes()
                elif self.path == "/slow":
                    gates["slow"].wait(12)
                    body = "<article>慢速打开</article>"
                elif self.path in ("/project", "/project?existing"):
                    body = """<title>新项目</title><form>
                        <input aria-label="项目名称" id="project">
                        <select aria-label="可见范围" id="scope"><option>公开</option><option value="private">私有</option></select>
                        <button type="button">预览项目</button></form><p id="result"></p>
                        <script>document.querySelector('button').onclick=()=>{
                          document.getElementById('result').textContent='预览 '+document.getElementById('project').value+
                            ' '+document.getElementById('scope').value;
                        };</script>"""
                elif self.path == "/async":
                    body = """<title>同一篇文章</title>
                        <button onclick="document.querySelector('article').textContent='B'.repeat(12000)+'NEW'">换版</button>
                        <article>Loading article...</article><img src="/image.svg"><script>
                        document.addEventListener('DOMContentLoaded',async()=>{
                          const r=await fetch('/payload'); document.querySelector('article').textContent=await r.text();
                        });</script>"""
                elif self.path == "/payload":
                    gates["text"].wait(12)
                    body, mime = "A" * 12000 + "OLD", "text/plain"
                elif self.path == "/image.svg":
                    gates["image"].wait(12)
                    body, mime = "<svg xmlns='http://www.w3.org/2000/svg' width='1' height='1'/>", "image/svg+xml"
                elif self.path == "/temporary":
                    body = """<article>第一句，</article><script>
                        fetch('/last-sentence').then(r=>r.text()).then(t=>document.querySelector('article').append(t));
                        </script>"""
                elif self.path == "/last-sentence":
                    Event().wait(0.45)
                    body, mime = "最后一句。", "text/plain"
                else:
                    body = ("<title>写文档</title><p>草稿尚未发送</p><textarea>保留的草稿</textarea>" if self.path == "/writing" else
                            "<title>文章</title><article>第一句，<b>第二</b>句是结尾。</article>")
                data = body if isinstance(body, bytes) else body.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                if self.path.startswith("/release-") and self.path[9:] in gates:
                    gates[self.path[9:]].set()
                    self.send_response(204)
                    self.end_headers()
                    return
                if self.path != "/verdict":
                    self.send_error(404)
                    return
                length = int(self.headers["Content-Length"])
                result = json.loads(self.rfile.read(min(length, 8192)))
                self.send_response(204)
                self.end_headers()
                verdict.put(result)

        with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server:
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            folder = Path(tmp)
            extension = folder / "extension"
            extension.mkdir()
            source = ROOT / "chrome-control/extension"
            for name in ("commands.mjs", "sites.mjs", "targets.mjs", "page.mjs", "monaco.mjs",
                         "screenshot.mjs", "worker.mjs", "session.mjs"):
                shutil.copyfile(source / name, extension / name)
            base = "http://127.0.0.1:" + str(server.server_port)
            shipped = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
            manifest = {"manifest_version": 3, "name": "Offline tab test", "version": "1.0",
                        "permissions": [p for p in shipped["permissions"] if p != "nativeMessaging"],
                        "host_permissions": shipped["host_permissions"],
                        "background": {"service_worker": "test.mjs", "type": "module"}}
            (extension / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            local = folder / "本地 reader.html"
            local.write_text('<meta charset="utf-8"><article>本地正文</article>', encoding="utf-8")
            (extension / "reader.html").write_text("<title>Fixture reader</title>", encoding="ascii")
            script = WORKER.replace("FIXTURE_ORIGIN", json.dumps(base)).replace("FIXTURE_FILE", json.dumps(local.as_uri()))
            (extension / "test.mjs").write_text(script, encoding="utf-8")
            args = [executable, "--headless", "--no-first-run", "--no-default-browser-check",
                    "--disable-background-networking", "--disable-component-update", "--user-data-dir=" + str(folder / "profile"),
                    "--load-extension=" + str(extension), "about:blank"]
            try:
                with subprocess.Popen(args, creationflags=subprocess.CREATE_NO_WINDOW,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as browser:
                    try:
                        result = verdict.get(timeout=35)
                    except Empty:
                        self.fail("The test extension did not report a result in the empty browser profile.")
                    finally:
                        for gate in gates.values():
                            gate.set()
                        try:
                            browser.wait(timeout=3)
                        except subprocess.TimeoutExpired:
                            browser.terminate()
                            browser.wait(timeout=8)
            finally:
                server.shutdown()
                worker.join()
            self.assertEqual(result, {"allSites": True, "stayed": True, "switches": [], "read": "第一句，第二句是结尾。", "wait": True,
                                     "backgroundForm": True, "existingForm": True, "sameForm": True, "monacoForm": True,
                                     "power": True, "tempClosed": True, "kept": True,
                                     "selection": "第二句", "reused": True, "shot": "SCREENSHOT_TAB_NOT_VISIBLE",
                                     "samePendingTab": True, "placeholder": "CONTENT_NOT_READY", "loading": "loading",
                                     "firstEdition": True, "nextEdition": True,
                                     "fileRead":"本地正文","fileReused":True,"fileRoute":"page",
                                     "readerLocated":True,"blankRoute":"browser-ui",
                                     "writerVisibility": "visible", "readerVisibility": "hidden",
                                     "minimizedVisibility": "hidden", "hiddenRead": True, "stillSelected": True})


if __name__ == "__main__":
    unittest.main()
