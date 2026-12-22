import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from story_teller.app import create_app


def test_review_page_exposes_workflow_controls(tmp_path: Path):
    response = TestClient(create_app(tmp_path)).get("/")
    assert response.status_code == 200
    for label in ("Upload clip", "Generate video", "Story feedback", "Subtitle position", "Approve story", "Approve video", "Download"):
        assert label in response.text


def test_split_preview_uses_finished_video_duration(tmp_path: Path):
    html = TestClient(create_app(tmp_path)).get("/").text
    assert '<details id="split-preview" hidden>' in html
    script = r"""
const fs = require('fs'), vm = require('vm'), assert = require('node:assert/strict');
const source = fs.readFileSync('src/story_teller/static/app.js', 'utf8').split('Promise.all([request')[0];
const elements = new Map();
function make() {
  return {children: [], append(child) { this.children.push(child); }, replaceChildren() { this.children = []; }};
}
function element(id) {
  if (!elements.has(id)) elements.set(id, make());
  return elements.get(id);
}
let parts = [{end_ms:142400, ending:'Who had signed it?'}, {end_ms:320000, ending:''}];
let calls = 0;
const context = vm.createContext({document: {querySelector: element, createElement: make}, window: {addEventListener() {}}, setInterval() {},
  fetch: async url => {
    assert.equal(url, '/api/v1/runs/example/revisions/2/suggested-parts?duration_ms=320000');
    calls++;
    return {ok:true, json:async()=>parts};
  }});
vm.runInContext(source, context);
vm.runInContext("currentRun='example'; currentRevision=2", context);
const video = element('#video'), panel = element('#split-preview'), list = element('#split-parts');
video.currentSrc = 'http://localhost/api/v1/runs/example/video?preview=1';
(async()=>{
  for (const duration of [NaN, 179, 180]) {
    video.duration = duration;
    await video.onloadedmetadata();
    assert.equal(panel.hidden, true);
  }
  assert.equal(calls, 0);
  video.duration = 320;
  await video.onloadedmetadata();
  assert.equal(panel.open, true);
  assert.equal(list.children[0].children[1].textContent, 'Ends with: Who had signed it?');
  assert.equal(list.children[1].children[0].textContent, 'Part 2 · 2:57.6 (2:22.4–5:20)');
  assert.equal(list.children[1].children[0].href, video.currentSrc+'#t=142.4,320');
  parts = [];
  await video.onloadedmetadata();
  assert.match(element('#split-note').textContent, /too few confirmed sentence endings/);
  assert.equal(list.children.length, 0);
  video.duration = NaN;
  video.currentSrc = '';
  await video.onemptied();
  assert.equal(panel.hidden, true);
})().catch(error=>{console.error(error); process.exitCode=1;});
"""
    subprocess.run(["node", "-e", script], check=True)


def test_youtube_connection_control_is_visible_without_credentials(tmp_path: Path):
    html = TestClient(create_app(tmp_path)).get("/").text
    assert 'id="connect-youtube" href="/api/v1/youtube/connect"' in html
    script = r"""
const fs = require('fs'); const vm = require('vm'); const assert = require('assert');
const source = fs.readFileSync('src/story_teller/static/app.js','utf8').split('Promise.all([request')[0];
const elements = new Map();
function element(id) { if (!elements.has(id)) elements.set(id,{textContent:'',hidden:false}); return elements.get(id); }
const context = vm.createContext({document:{querySelector:element},window:{addEventListener(){}},setInterval(){},fetch:async()=>({ok:true,status:200,json:async()=>({configured:false,connected:false})})});
vm.runInContext(source,context);
vm.runInContext('youtubeStatus()',context).then(()=>{assert.equal(element('#connect-youtube').hidden,false);assert.match(element('#youtube-connection').textContent,/credentials/i);let prevented=false;element('#connect-youtube').onclick({preventDefault(){prevented=true}});assert.equal(prevented,true);assert.match(element('#notice').textContent,/YOUTUBE_CLIENT_ID/)}).catch(error=>{console.error(error);process.exitCode=1});
"""
    result = subprocess.run(["node", "-e", script], check=False, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_youtube_visibility_defaults_per_run_and_keeps_explicit_choice():
    script = r"""
const fs = require('fs'); const vm = require('vm'); const assert = require('assert');
const source = fs.readFileSync('src/story_teller/static/app.js','utf8').split('Promise.all([request')[0];
const elements = new Map();
function element(id) { if (!elements.has(id)) elements.set(id,{textContent:'',value:'',disabled:false,replaceChildren(){},removeAttribute(){},load(){}}); return elements.get(id); }
let status = 'awaiting_review';
const context = vm.createContext({document:{querySelector:element},Option:function(label,value){return {label,value}},window:{addEventListener(){}},setInterval(){},fetch:async url=>({ok:true,status:200,json:async()=>url.endsWith('/revisions/1') ? {story:'Story',summary:'Summary',model_info:{},evaluation:{reasons:[]},posting_copy:null,youtube_publication:null} : url.endsWith('/runs') ? [] : {status,revisions:[{id:'rev',number:1}],approved_revision_id:null}})});
vm.runInContext(source,context); vm.runInContext("currentRun='first'",context);
(async()=>{await vm.runInContext('refresh()',context);assert.equal(element('#youtube-privacy').value,'public');element('#youtube-privacy').value='private';status='approved';await vm.runInContext('refresh()',context);assert.equal(element('#youtube-privacy').value,'private');vm.runInContext("currentRun='second';currentRevision=null",context);await vm.runInContext('refresh()',context);assert.equal(element('#youtube-privacy').value,'public');})().catch(error=>{console.error(error);process.exitCode=1});
"""
    result = subprocess.run(["node", "-e", script], check=False, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_story_review_enables_only_story_approval(tmp_path: Path):
    html = TestClient(create_app(tmp_path)).get("/").text
    assert 'id="approve-story"' in html
    assert 'value="animated_dialogue"' in html
    assert 'name="story_format"' in html and 'value="dialogue"' in html
    script = r"""
const fs = require('fs'); const vm = require('vm'); const assert = require('assert');
const source = fs.readFileSync('src/story_teller/static/app.js','utf8').split('Promise.all([request')[0];
const elements = new Map();
function element(id) { if (!elements.has(id)) elements.set(id,{textContent:'',value:'',disabled:false,href:'',src:'old',replaceChildren(){},removeAttribute(key){this[key]=''},load(){}}); return elements.get(id); }
let status = 'awaiting_story_approval'; let approvedId = null; const posts = [];
const context = vm.createContext({document:{querySelector:element},Option:function(label,value){return {label,value}},window:{addEventListener(){}},setInterval(){},fetch:async (url,options={})=>{if(options.method==='POST') posts.push(url); return {ok:true,status:202,json:async()=>url.endsWith('/revisions/1') ? {dialogue:{plan:{plot:{setup:'A lost key.',turning_point:'A note.',resolution:'They find the key.'}},turns:[{speaker:'Jo',text:'Found it!'}]},story:'Found it!',summary:'A clue',model_info:{story_title:'The clue'},evaluation:{pass:true,reasons:[]},posting_copy:null} : url.endsWith('/runs/r') ? {status,revisions:[{number:1}],error:null,approved_revision_id:approvedId} : []}}});
vm.runInContext(source,context); vm.runInContext("currentRun='r'",context);
(async()=>{await vm.runInContext('refresh()',context); assert.match(element('#story').textContent,/They find the key\.\s+Dialogue\s+Jo: Found it!/); assert.equal(element('#approve-story').disabled,false); assert.equal(element('#approve').disabled,true); assert.equal(element('#video').src,''); assert.equal(element('#download').href,'#'); await element('#approve-story').onclick(); assert.deepEqual(posts,['/api/v1/runs/r/approve-story']); status='awaiting_review'; await vm.runInContext('refresh()',context); assert.equal(element('#approve-story').disabled,true); assert.equal(element('#approve').disabled,false); approvedId='old'; status='awaiting_story_approval'; await vm.runInContext('refresh()',context); assert.match(element('#download').textContent,/previous approved video/i);})().catch(error=>{console.error(error);process.exitCode=1});
"""
    result = subprocess.run(["node", "-e", script], check=False, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_failed_story_is_loaded_after_queued_state():
    script = r"""
const fs = require('fs'); const vm = require('vm'); const assert = require('assert');
const source = fs.readFileSync('src/story_teller/static/app.js','utf8').split('Promise.all([request')[0];
const elements = new Map();
function element(id) { if (!elements.has(id)) elements.set(id,{textContent:'',value:'',replaceChildren(){},removeAttribute(){},load(){},querySelectorAll(){return []}}); return elements.get(id); }
let status = 'queued';
const context = vm.createContext({document:{querySelector:element},Option:function(label,value){return {label,value}},window:{addEventListener(){}},setInterval(){},fetch:async url=>({ok:true,status:200,json:async()=>url.endsWith('/revisions/1') ? {story:status==='failed'?'I found a secret':null,summary:'A clue was resolved.',model_info:{story_title:'The clue',word_count:390,estimated_duration_seconds:90},evaluation:status==='failed'?{reasons:['Too short']}:null,posting_copy:null} : url.endsWith('/runs/r') ? {status,revisions:[{number:1}],error:status==='failed'?'evaluating failed':null,approved_revision_id:null} : []})});
vm.runInContext(source,context); vm.runInContext("currentRun='r'",context);
(async()=>{await vm.runInContext('refresh()',context); status='failed'; await vm.runInContext('refresh()',context); assert.equal(element('#story').textContent,'I found a secret'); assert.equal(element('#story-title').textContent,'The clue'); assert.match(element('#story-meta').textContent,/390 words/); assert.equal(element('#continuity-note').textContent,'A clue was resolved.'); assert.match(element('#evaluation').textContent,/Too short/);})().catch(error=>{console.error(error);process.exitCode=1});
"""
    result = subprocess.run(["node", "-e", script], check=False, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_review_page_has_story_output_fields(tmp_path: Path):
    html = TestClient(create_app(tmp_path)).get("/").text
    assert 'id="story-title"' in html
    assert 'id="story-meta"' in html
    assert 'id="continuity-note"' in html


def test_runs_dropdown_uses_story_title_with_theme_fallback():
    script = r"""
const fs = require('fs'); const vm = require('vm'); const assert = require('assert');
const source = fs.readFileSync('src/story_teller/static/app.js','utf8').split('Promise.all([request')[0];
const select = {value:'',replaceChildren(...options){this.options=options}};
const context = vm.createContext({document:{querySelector:selector=>selector==='#runs'?select:{}},Option:function(label,value){return {label,value}},window:{addEventListener(){}},setInterval(){},fetch:async()=>({ok:true,status:200,json:async()=>[{id:'123456789',title:'My manager took my idea',theme:'workplace drama',status:'approved'},{id:'abcdefghi',title:null,theme:'family conflict',status:'queued'}]})});
vm.runInContext(source,context);
(async()=>{await vm.runInContext('runs()',context); assert.match(select.options[1].label,/My manager took my idea/); assert.match(select.options[2].label,/family conflict/);})().catch(error=>{console.error(error);process.exitCode=1});
"""
    result = subprocess.run(["node", "-e", script], check=False, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_opening_review_selects_latest_reviewable_run_when_idle():
    script = r"""
const fs = require('fs'), vm = require('vm'), assert = require('node:assert/strict');
const js = fs.readFileSync('src/story_teller/static/app.js', 'utf8');
const elements = new Map();
function element(id) {
  if (!elements.has(id)) elements.set(id, {value:'', replaceChildren() {}});
  return elements.get(id);
}
const items = [{id:'failed', status:'failed'}, {id:'latest', status:'approved'}, {id:'older', status:'awaiting_review'}];
const context = vm.createContext({document:{querySelector:element}, window:{addEventListener() {}},
  Option:function() {}, setInterval() {}, fetch:async()=>({ok:true, json:async()=>items})});
vm.runInContext(js.split('Promise.all([request')[0], context);
(async()=>{
  await vm.runInContext('runs(true)', context);
  assert.equal(element('#runs').value, 'latest');
  vm.runInContext("currentRun='older'", context);
  await vm.runInContext('runs()', context);
  assert.equal(element('#runs').value, 'older');
  vm.runInContext("currentRun=null", context);
  items.push({id:'active', status:'rendering'});
  await vm.runInContext('runs(true)', context);
  assert.equal(element('#runs').value, 'active');
})().catch(error=>{ console.error(error); process.exitCode=1; });
"""
    subprocess.run(["node", "-e", script], check=True)


def test_generation_progress_survives_reload_and_reenables_button(tmp_path: Path):
    html = TestClient(create_app(tmp_path)).get("/").text
    assert 'id="generation-progress"' in html
    script = r"""
const fs = require('fs'); const vm = require('vm'); const assert = require('assert');
const source = fs.readFileSync('src/story_teller/static/app.js','utf8').split('Promise.all([request')[0];
const elements = new Map();
function element(id) { if (!elements.has(id)) elements.set(id,{textContent:'',value:'',disabled:false,replaceChildren(...options){this.options=options}}); return elements.get(id); }
let status = 'queued';
let posts = 0;
const context = vm.createContext({document:{querySelector:element},Option:function(label,value){return {label,value}},window:{addEventListener(){}},setInterval(){},fetch:async (url,options={})=>{if(options.method==='POST') posts++; return {ok:true,status:200,json:async()=>url.endsWith('/runs') ? [{id:'run123456',title:'The cake',theme:'family conflict',status}] : {status,revisions:[{number:1}],error:null,approved_revision_id:null}}}});
vm.runInContext(source,context);
(async()=>{
  await vm.runInContext('runs()',context);
  assert.equal(vm.runInContext('currentRun',context),'run123456');
  assert.equal(element('#generate').disabled,true);
  assert.match(element('#generation-progress').textContent,/Queued/);
  await element('#generate').onclick(); assert.equal(posts,0);
  status='evaluating'; await vm.runInContext('runs()',context);
  assert.match(element('#generation-progress').textContent,/Evaluating story/);
  status='awaiting_review'; await vm.runInContext('runs()',context);
  assert.equal(element('#generate').disabled,false);
  assert.match(element('#generation-progress').textContent,/ready for review/i);
  status='failed'; await vm.runInContext('runs()',context);
  assert.equal(element('#generate').disabled,false);
  assert.match(element('#generation-progress').textContent,/Generation failed/);
})().catch(error=>{console.error(error);process.exitCode=1});
"""
    result = subprocess.run(["node", "-e", script], check=False, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_model_selectors_load_provider_labeled_options():
    script = r"""
const fs = require('fs'); const vm = require('vm'); const assert = require('assert');
const source = fs.readFileSync('src/story_teller/static/app.js','utf8').split('Promise.all([request')[0];
const selects = new Map();
function select(name) { if (!selects.has(name)) selects.set(name,{replaceChildren(...options){this.options=options}}); return selects.get(name); }
const context = vm.createContext({document:{querySelector:select},Option:function(label,value){return {label,value}},window:{addEventListener(){}},setInterval(){},fetch:async()=>({ok:true,status:200,json:async()=>[{id:'ollama/gemma4:12b',provider:'ollama',model:'gemma4:12b'},{id:'openai/gpt-6-luna',provider:'openai',model:'gpt-6-luna'}]})});
vm.runInContext(source,context);
(async()=>{await vm.runInContext('models()',context); for(const name of ['writing_model','evaluation_model','posting_model']) { const options=select(`#settings [name="${name}"]`).options; assert.equal(options[1].value,'openai/gpt-6-luna'); assert.match(options[1].label,/OpenAI/); }})().catch(error=>{console.error(error);process.exitCode=1});
"""
    result = subprocess.run(["node", "-e", script], check=False, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_run_delete_requires_confirmation_and_clears_selection(tmp_path: Path):
    html = TestClient(create_app(tmp_path)).get("/").text
    assert 'id="delete-run"' in html
    script = r"""
const fs = require('fs'); const vm = require('vm'); const assert = require('assert');
const source = fs.readFileSync('src/story_teller/static/app.js','utf8').split('Promise.all([request')[0];
const elements = new Map();
function element(id) { if (!elements.has(id)) elements.set(id,{textContent:'old',value:'',src:'old',href:'old',disabled:false,replaceChildren(){this.cleared=true},removeAttribute(key){this[key]=''},load(){},querySelectorAll(){return []}}); return elements.get(id); }
let confirmed = false; let deletes = 0;
const context = vm.createContext({document:{querySelector:element},Option:function(label,value){return {label,value}},confirm:()=>confirmed,window:{addEventListener(){}},setInterval(){},fetch:async (url,options={})=>{if(options.method==='DELETE') deletes++; return {ok:true,status:options.method==='DELETE'?204:200,json:async()=>[]}}});
vm.runInContext(source,context); vm.runInContext("currentRun='abc'",context);
(async()=>{await element('#delete-run').onclick(); assert.equal(deletes,0); confirmed=true; await element('#delete-run').onclick(); assert.equal(deletes,1); assert.equal(vm.runInContext('currentRun',context),null); assert.equal(element('#video').src,''); assert.equal(element('#story').textContent,''); assert.equal(element('#runs').value,'');})().catch(error=>{console.error(error);process.exitCode=1});
"""
    result = subprocess.run(["node", "-e", script], check=False, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
