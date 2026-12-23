"""The video studio page: give it a long video and an idea.

The page is a shell over the app's state route. Uploads go up in
bounded chunks with progress, resuming from the offset the app
holds if a chunk is refused. When an edit's analysis lands, the
page asks for the directing itself (the press carries the house
config the director needs), so the plan appears without another
press; a Run does the same for anything left waiting.
"""

from __future__ import annotations

PAGE_CSS = """
.vs-wrap{max-width:1100px;margin:0 auto;padding:8px 4px 40px}
.vs-card{border:1px solid var(--border,#ccc4);border-radius:12px;
padding:14px 16px;margin:14px 0;background:var(--surface,transparent)}
.vs-card h3{margin:0 0 8px}
.vs-row{display:flex;gap:10px;flex-wrap:wrap;align-items:center}
.vs-muted{color:var(--muted,#888);font-size:.88rem}
.vs-err{color:#c0392b}
.vs-card button{border:1px solid var(--border,#aaa);
background:transparent;color:inherit;border-radius:8px;
padding:5px 12px;cursor:pointer}
.vs-card button:disabled{opacity:.55;cursor:default}
.vs-card textarea,.vs-card input[type=text],.vs-card select{
width:100%;box-sizing:border-box;border:1px solid var(--border,#aaa);
border-radius:8px;background:transparent;color:inherit;
padding:8px;margin:6px 0}
.vs-stage{display:inline-block;border:1px solid var(--border,#aaa);
border-radius:999px;padding:2px 10px;margin:2px 4px 2px 0;
font-size:.84rem}
.vs-stage.done{opacity:.75}
.vs-stage.failed{border-color:#c0392b;color:#c0392b}
.vs-clip{display:flex;gap:12px;border-top:1px solid var(--border,#ccc4);
padding:10px 0;align-items:flex-start}
.vs-clip img{width:160px;border-radius:8px;background:#8882}
.vs-clip .vs-ops{display:flex;gap:6px;flex-wrap:wrap;margin-top:6px}
.vs-clip .vs-ops button{padding:2px 8px;font-size:.82rem}
.vs-video{width:100%;max-height:70vh;background:#000;border-radius:10px}
progress{width:100%}
"""

PAGE_JS = """
(function(){
"use strict";
const API = "/api/video-studio";
function esc(s){const d=document.createElement("div");
  d.textContent=String(s==null?"":s);return d.innerHTML;}
function mmss(s){s=Math.max(0,Math.round(s||0));
  return Math.floor(s/60)+":"+String(s%60).padStart(2,"0");}
let STATE = null;
let DIRECTING = {};
let NOTE = "";

async function post(path, body){
  const r = await fetch(API+path,{method:"POST",
    headers:{"Content-Type":"application/json"},
    body:JSON.stringify(body||{})});
  const data = await r.json().catch(()=>({ok:false,
    error:"the studio did not answer"}));
  if(!data.ok) throw new Error(data.error||data.message||
    "that did not work");
  return data;
}
async function press(path, body){
  try{ const d = await post(path, body);
    NOTE = d.message||""; }
  catch(e){ NOTE = e.message; }
  await refresh();
}

async function upload(file){
  NOTE = "uploading "+file.name+"..."; draw();
  try{
    const begin = await post("/upload/begin",
      {filename:file.name, total_bytes:file.size});
    const id = begin.upload.id;
    const chunk = begin.chunk_bytes;
    let offset = 0;
    while(offset < file.size){
      const part = file.slice(offset, offset+chunk);
      const r = await fetch(API+"/upload/chunk?upload="+id+
        "&offset="+offset,{method:"POST",body:part});
      const data = await r.json().catch(()=>({ok:false}));
      if(!data.ok){
        const held = /byte (\\d+)/.exec(data.error||"");
        if(held){ offset = parseInt(held[1],10); continue; }
        throw new Error(data.error||"a chunk was refused");
      }
      offset = data.upload.received;
      NOTE = "uploading "+file.name+": "+
        Math.round(100*offset/file.size)+"%";
      draw();
    }
    const done = await post("/upload/finish",{upload:id});
    NOTE = done.message;
  }catch(e){ NOTE = e.message; }
  await refresh();
}

function modelsHtml(){
  let h = "<div class='vs-card'><h3>Models</h3>";
  for(const m of STATE.models){
    h += "<div class='vs-row'><span>"+esc(m.label)+"</span>";
    if(m.present) h += "<span class='vs-muted'>on this machine</span>";
    else if(m.downloading)
      h += "<span class='vs-muted'>downloading "+
        esc(m.stage||"")+"</span>";
    else h += "<button data-download='"+esc(m.key)+
      "'>Download</button>";
    if(m.error) h += "<span class='vs-err'>"+esc(m.error)+"</span>";
    h += "</div>";
  }
  return h+"</div>";
}

function ingestHtml(){
  let h = "<div class='vs-card'><h3>Give it a long video</h3>"+
    "<div class='vs-row'><input type='file' id='vs-file' "+
    "accept='video/*'><button id='vs-upload'>Upload</button></div>"+
    "<p class='vs-muted'>Uploads go in chunks and resume if the "+
    "connection drops.</p>";
  if(STATE.inbox_folder){
    h += "<h4>Inbox: "+esc(STATE.inbox_folder)+"</h4>";
    if(!STATE.inbox.length)
      h += "<p class='vs-muted'>No videos in the inbox folder.</p>";
    for(const v of STATE.inbox){
      h += "<div class='vs-row'><span>"+esc(v.name)+"</span>"+
        "<span class='vs-muted'>"+esc(v.modified)+"</span>"+
        "<button data-inbox='"+esc(v.name)+"'>Take in</button></div>";
    }
  } else {
    h += "<p class='vs-muted'>No inbox folder set. Set "+
      "inbox_folder in Controller Settings to take in videos "+
      "already on the house without uploading.</p>";
  }
  return h+"</div>";
}

function stagesHtml(p){
  let h = "";
  for(const name of ["probe","audio","transcribe","watch"]){
    const s = p.stages[name]||{};
    let label = name+": "+s.state;
    if(s.progress) label += " ("+s.progress+")";
    if(s.note) label += " - "+s.note;
    h += "<span class='vs-stage "+esc(s.state)+"'>"+
      esc(label)+"</span>";
  }
  if(p.analysis_state==="failed")
    h += "<p class='vs-err'>Analysis failed: "+
      esc(p.analysis_error)+"</p>"+
      "<button data-analyse='"+p.id+"'>Analyse again</button>";
  else if(p.analysis_state==="waiting")
    h += "<button data-analyse='"+p.id+"'>Analyse</button>";
  return h;
}

function trackOps(p, e, n, track){
  let h = "";
  for(const [which,secs,label] of [["start",-1,"-1s"],["start",1,"+1s"],
                                   ["end",-1,"-1s"],["end",1,"+1s"]])
    h += "<button data-op='nudge' data-track='"+track+
      "' data-which='"+which+"' data-seconds='"+secs+
      "' data-p='"+p.id+"' data-e='"+e.id+"' data-i='"+n+"'>"+
      track+" "+which+" "+label+"</button>";
  return h;
}
function clipHtml(p, e, clip, n){
  const v = clip.video||clip, a = clip.audio;
  let h = "<div class='vs-clip'>";
  if(clip.thumbnail)
    h += "<img src='"+esc(clip.thumbnail)+"' alt=''>";
  h += "<div><strong>"+(n+1)+". "+mmss(clip.duration)+" segment"+
    "</strong><div>"+esc(clip.why)+"</div>"+
    "<div><strong>Audio:</strong> "+
    (a ? mmss(a.start)+" - "+mmss(a.end)+" - "+
         esc(a.line||"") : "silence")+"</div>"+
    "<div><strong>Video:</strong> "+mmss(v.start)+" - "+
    mmss(v.end)+(v.hold_seconds>0 ?
      " (holds last frame "+v.hold_seconds+"s)":"")+" - "+
    esc(v.line||"")+"</div>"+
    (clip.note_id ? "<div class='vs-muted'>video linked by "+
      "edit note "+esc(clip.note_id)+"</div>" : "")+
    "<div class='vs-ops'>"+
    "<button data-op='up' data-p='"+p.id+"' data-e='"+e.id+
    "' data-i='"+n+"'>Move up</button>"+
    "<button data-op='down' data-p='"+p.id+"' data-e='"+e.id+
    "' data-i='"+n+"'>Move down</button>"+
    "<button data-op='remove' data-p='"+p.id+"' data-e='"+e.id+
    "' data-i='"+n+"'>Remove segment</button>"+
    trackOps(p,e,n,"audio")+trackOps(p,e,n,"video")+
    "<button data-op='remove-track' data-track='audio' data-p='"+
    p.id+"' data-e='"+e.id+"' data-i='"+n+"'>Drop audio</button>"+
    "<button data-op='match' data-track='video' data-p='"+p.id+
    "' data-e='"+e.id+"' data-i='"+n+
    "'>Match video to audio</button>"+
    "<button data-op='match' data-track='audio' data-p='"+p.id+
    "' data-e='"+e.id+"' data-i='"+n+
    "'>Match audio to video</button></div></div></div>";
  return h;
}
function notesHtml(p, e){
  if(!e.edit_notes || !e.edit_notes.length) return "";
  let h = "<div><strong>Edit notes heard:</strong>";
  for(const note of e.edit_notes){
    h += "<div class='vs-row'><span>\u201c"+
      esc(note.instruction)+"\u201d</span>"+
      "<span class='vs-muted'>"+esc(note.action)+": "+
      esc(note.applied)+" ("+esc(note.state)+")</span>";
    if(note.state==="heard" && note.action==="obey")
      h += "<button data-undo-note data-p='"+p.id+"' data-e='"+
        e.id+"' data-note='"+esc(note.id)+"'>Undo</button>";
    h += "</div>";
  }
  return h+"</div>";
}
function editHtml(p, e){
  let h = "<div class='vs-card'><h3>Edit: "+
    esc(STATE.presets[e.preset]?.label||e.preset)+"</h3>"+
    "<p>"+esc(e.prompt)+"</p>"+
    "<p class='vs-muted'>target "+mmss(e.target_seconds)+
    (e.chronological?", chronological":"")+
    ", captions "+(e.captions?"on":"off")+
    " - state: "+esc(e.state)+"</p>";
  if(e.error) h += "<p class='vs-err'>"+esc(e.error)+"</p>";
  if(e.state==="waiting-analysis")
    h += "<p class='vs-muted'>Waiting for the analysis; the "+
      "plan is directed as soon as it lands.</p>";
  if(e.state==="ready-to-direct")
    h += "<button data-direct data-p='"+p.id+"' data-e='"+e.id+
      "'>Direct the plan</button>";
  if(e.clips && e.clips.length){
    h += "<p><strong>Plan: "+e.clips.length+" clips, "+
      mmss(e.total_seconds)+" against a "+
      mmss(e.target_seconds)+" target.</strong></p>";
    h += notesHtml(p,e);
    e.clips.forEach((clip,n)=>{ h += clipHtml(p,e,clip,n); });
    h += "<div class='vs-row'>"+
      "<button data-render data-p='"+p.id+"' data-e='"+e.id+
      "'>Render</button>"+
      "<label><input type='checkbox' data-captions data-p='"+
      p.id+"' data-e='"+e.id+"'"+(e.captions?" checked":"")+
      "> burn in captions</label></div>"+
      "<div class='vs-row'><input type='text' "+
      "placeholder='Change the idea and re-direct' "+
      "id='redir-"+e.id+"'><button data-redirect data-p='"+
      p.id+"' data-e='"+e.id+"'>Re-direct</button></div>";
  }
  if(e.render){
    h += "<video class='vs-video' controls src='"+
      esc(e.render.view_url)+"'></video>"+
      "<p class='vs-row'><a href='"+esc(e.render.download_url)+
      "'>Download the video</a> <a href='"+
      esc(e.render.srt_url)+"'>Download captions (SRT)</a>"+
      "<span class='vs-muted'>"+mmss(e.render.duration)+", "+
      esc(e.render.bytes_human)+"</span></p>";
  }
  return h+"</div>";
}

function newEditHtml(p){
  const presets = STATE.presets;
  let options = "";
  for(const key of Object.keys(presets))
    options += "<option value='"+key+"'>"+
      esc(presets[key].label)+"</option>";
  return "<div class='vs-card'><h3>New edit</h3>"+
    "<select id='preset-"+p.id+"'>"+options+"</select>"+
    "<textarea id='prompt-"+p.id+"' rows='4'></textarea>"+
    "<div class='vs-row'><label>Target "+
    "<input type='text' id='target-"+p.id+"' value='3:00' "+
    "style='width:80px'></label>"+
    "<label><input type='checkbox' id='chron-"+p.id+
    "'> chronological</label>"+
    "<label><input type='checkbox' id='caps-"+p.id+
    "' checked> captions</label>"+
    "<label><input type='checkbox' id='straight-"+p.id+
    "'> render straight away</label></div>"+
    "<button data-create='"+p.id+"'>Make the edit</button></div>";
}

function projectHtml(p){
  let h = "<div class='vs-card'><h3>"+esc(p.name)+"</h3>"+
    "<p class='vs-muted'>"+esc(p.source.filename)+" - "+
    esc(p.source_bytes_human)+
    (p.duration?", "+mmss(p.duration):"")+
    (p.utterances?", "+p.utterances+" utterances":"")+
    (p.windows?", "+p.windows+" windows watched":"")+"</p>"+
    stagesHtml(p)+"</div>";
  for(const e of p.edits) h += editHtml(p,e);
  h += newEditHtml(p);
  return h;
}

function jobsHtml(){
  if(!STATE.jobs.length) return "";
  let h = "<div class='vs-card'><h3>Working</h3>";
  for(const j of STATE.jobs)
    h += "<div class='vs-row'><span>"+esc(j.kind)+": "+
      esc(j.stage||j.state)+"</span>"+
      "<button data-stop='"+j.id+"'>Stop</button></div>";
  return h+"</div>";
}

function draw(){
  const root = document.getElementById("vs-root");
  if(!STATE){ root.innerHTML =
    "<p class='vs-muted'>Loading the studio...</p>"; return; }
  let h = "";
  if(NOTE) h += "<p>"+esc(NOTE)+"</p>";
  h += modelsHtml() + ingestHtml() + jobsHtml();
  if(!STATE.projects.length)
    h += "<p class='vs-muted'>No videos yet. Upload a long "+
      "video, or take one in from the inbox, then say what "+
      "the finished cut should tell.</p>";
  for(const p of STATE.projects) h += projectHtml(p);
  root.innerHTML = h;
  bind();
}

function applyPreset(pid){
  const key = document.getElementById("preset-"+pid).value;
  const preset = STATE.presets[key];
  document.getElementById("prompt-"+pid).value = preset.prompt;
  const t = preset.target_seconds;
  document.getElementById("target-"+pid).value =
    Math.floor(t/60)+":"+String(t%60).padStart(2,"0");
  document.getElementById("chron-"+pid).checked =
    preset.chronological;
  document.getElementById("caps-"+pid).checked = preset.captions;
}

function bind(){
  document.querySelectorAll("[data-download]").forEach(b=>{
    b.onclick=()=>press("/download-model",{model:b.dataset.download});
  });
  document.querySelectorAll("[data-inbox]").forEach(b=>{
    b.onclick=()=>press("/inbox/take",{name:b.dataset.inbox});
  });
  document.querySelectorAll("[data-analyse]").forEach(b=>{
    b.onclick=()=>press("/analyse",{project:b.dataset.analyse});
  });
  document.querySelectorAll("[data-stop]").forEach(b=>{
    b.onclick=()=>press("/stop",{job:b.dataset.stop});
  });
  const up = document.getElementById("vs-upload");
  if(up) up.onclick=()=>{
    const f = document.getElementById("vs-file").files[0];
    if(f) upload(f); else { NOTE="pick a video file first"; draw(); }
  };
  for(const p of STATE.projects){
    const sel = document.getElementById("preset-"+p.id);
    if(sel){ sel.onchange=()=>applyPreset(p.id);
      if(!document.getElementById("prompt-"+p.id).value)
        applyPreset(p.id); }
  }
  document.querySelectorAll("[data-create]").forEach(b=>{
    b.onclick=()=>{
      const pid = b.dataset.create;
      press("/edit",{project:pid,
        preset:document.getElementById("preset-"+pid).value,
        prompt:document.getElementById("prompt-"+pid).value,
        target_seconds:document.getElementById("target-"+pid).value,
        chronological:document.getElementById("chron-"+pid).checked,
        captions:document.getElementById("caps-"+pid).checked,
        render_straight:
          document.getElementById("straight-"+pid).checked});
    };
  });
  document.querySelectorAll("[data-direct]").forEach(b=>{
    b.onclick=()=>press("/direct",
      {project:b.dataset.p, edit:b.dataset.e});
  });
  document.querySelectorAll("[data-redirect]").forEach(b=>{
    b.onclick=()=>press("/redirect",{project:b.dataset.p,
      edit:b.dataset.e,
      prompt:document.getElementById("redir-"+b.dataset.e).value});
  });
  document.querySelectorAll("[data-render]").forEach(b=>{
    b.onclick=()=>press("/render",
      {project:b.dataset.p, edit:b.dataset.e});
  });
  document.querySelectorAll("[data-captions]").forEach(b=>{
    b.onchange=()=>press("/captions",{project:b.dataset.p,
      edit:b.dataset.e, on:b.checked});
  });
  document.querySelectorAll("[data-undo-note]").forEach(b=>{
    b.onclick=()=>press("/note/undo",{project:b.dataset.p,
      edit:b.dataset.e, note:b.dataset.note});
  });
  document.querySelectorAll("[data-op]").forEach(b=>{
    b.onclick=()=>{
      const base = {project:b.dataset.p, edit:b.dataset.e,
        index:parseInt(b.dataset.i,10)};
      if(b.dataset.op==="remove") press("/plan/remove",base);
      else if(b.dataset.op==="nudge")
        press("/plan/nudge",{...base, which:b.dataset.which,
          track:b.dataset.track,
          seconds:parseFloat(b.dataset.seconds)});
      else if(b.dataset.op==="remove-track")
        press("/plan/remove-track",{...base,
          track:b.dataset.track});
      else if(b.dataset.op==="match")
        press("/plan/match",{...base, track:b.dataset.track});
      else press("/plan/move",{...base,
        direction:b.dataset.op});
    };
  });
}

async function refresh(){
  try{
    const r = await fetch(API+"/state");
    STATE = await r.json();
  }catch(e){ NOTE = "the studio state could not be read"; }
  draw();
  // Direct anything whose analysis landed while the page is open.
  if(STATE) for(const p of STATE.projects)
    for(const e of p.edits)
      if(e.state==="ready-to-direct" && !DIRECTING[e.id]){
        DIRECTING[e.id] = true;
        press("/direct",{project:p.id, edit:e.id});
      }
}
refresh();
setInterval(refresh, 4000);
})();
"""


def page_body() -> str:
    return ('<div class="vs-wrap"><div id="vs-root">'
            '<p class="vs-muted">Loading the studio...</p></div>'
            f"</div><script>{PAGE_JS}</script>")


def page():
    from yui_shared.hooks import Page

    return Page("Video studio / Yui", "Video studio",
                page_body(), css=PAGE_CSS)
