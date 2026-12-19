import assert from "node:assert/strict";
import test from "node:test";
import { JSDOM } from "jsdom";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { LanguageWorkspace } from "../../web-next/lib/language";
import { languageLabels } from "../../web-next/lib/language-i18n";

const dom = new JSDOM("<!doctype html><html><body></body></html>", {url:"http://localhost:3300/cooperation-lab"});
for(const [name,value] of Object.entries({window:dom.window,document:dom.window.document,IS_REACT_ACT_ENVIRONMENT:true})){
  Object.defineProperty(globalThis,name,{value,configurable:true});
}
const caps={ready:true,models:[{model_id:"a"},{model_id:"b"}],cases:[{id:"case",title:"Code"}],variants:["free","none"],runs:[]};
const config={models:["a","b"],cases:["case"],variants:["free"]};
const row={case:"case",sender:"a",receiver:"b",variant:"free",message:"<script>unsafe</script>",interpretation:"read",patch:"fix",interpret_checks:{read:true},patch_checks:{fixed:false},understood:true,passed:false,seconds:4,tokens:22};
const report={pairs:[{...row,variant:"ref_json",read_values:true,patch_values:false}],rows:[row],groups:[{...row,count:1,understood:1,passed:0,p50_seconds:4,p95_seconds:4,savings_vs_pl:0.25,savings_vs_en:null}],recognition:[{model:"a",text:"json"}],actual_tokens:30};
const run={identities:{a:{artifact:"Alpha"},b:{artifact:"Beta"}},id:"r",created:123,config,status:"running",report,done:2,calls:10};
const response=(body:unknown,status=200)=>({ok:status<400,status,json:async()=>body}) as Response;
async function setup(fetcher:typeof fetch){
  const old=globalThis.fetch;
  globalThis.fetch=fetcher;
  const box=document.createElement("div");
  const root=createRoot(box);
  await act(async()=>root.render(<LanguageWorkspace language="pl"/>));
  const click=async(el:HTMLElement)=>act(async()=>el.click());
  const button=(name:string)=>[...box.querySelectorAll("button")].find(b=>b.textContent===name)!;
  const choose=async(index:number,value:string)=>act(async()=>{
    const el=index===-1?box.querySelector<HTMLSelectElement>("select[data-hypothesis]")!:box.querySelectorAll<HTMLSelectElement>("select:not([data-hypothesis])")[index];
    el.value=value;
    el.dispatchEvent(new dom.window.Event("change",{bubbles:true}));
  });
  return {box,click,button,choose,close:async()=>{await act(async()=>root.unmount());globalThis.fetch=old;}};
}
test("W1 checks exact config before explicit local start, preserves retry key and renders safe evidence",async()=>{
  const keys:string[]=[];
  const bodies:unknown[]=[];
  const {box,button,click,choose,close}=await setup(async(url,init)=>{
    const path=String(url);
    if(path.endsWith("/capabilities"))return response(caps);
    if(path.endsWith("/plans"))return response({digest:"d",calls:10,comparisons:4});
    if(path.endsWith("/stop"))return response({...run,status:"stopped"});
    if(path.endsWith("/resume"))return response(run);
    keys.push(new Headers(init?.headers).get("Idempotency-Key")!);
    bodies.push(JSON.parse(String(init?.body)));
    return keys.length===1?response({detail:"runtime_busy"},409):response(run);
  });
  try {
    assert.ok(button("Sprawdź plan").disabled);
    await choose(0,"a");
    await choose(1,"b");
    await click(box.querySelector<HTMLInputElement>("input[data-choice]")!);
    const [,variant,control]=box.querySelectorAll<HTMLInputElement>("input[data-choice],.w1-advanced input");
    await click(variant);
    await click(button("Sprawdź plan"));
    assert.match(box.textContent!,/Wywołania 10/);
    await click(control);
    assert.ok(!button("Uruchom lokalnie"));
    await click(control);await click(button("Sprawdź plan"));
    assert.equal(keys.length,0);
    await click(button("Uruchom lokalnie"));
    assert.match(box.textContent!,/runtime_busy/);
    await click(button("Uruchom lokalnie"));
    assert.equal(keys[0],keys[1]);
    assert.match(keys[0],/^[a-f0-9-]{36}$/);
    assert.deepEqual(bodies[1],{...config,digest:"d"});
    assert.match(box.textContent!,/25.0%/);
    assert.ok(!box.querySelector("script"));
    assert.match(box.textContent!,/unsafe/);
    assert.match(box.textContent!,/Alpha → Beta/);
    assert.match(box.textContent!,/Obie wersje poprawne · B1 1\/1 · B2 0\/1/);
    await click(button("STOP"));
    await click(button("Wznów lokalnie"));
    assert.ok(button("STOP"));
  }finally{await close();}
});
test("W1 history restores ongoing local work without restarting it",async()=>{
  const methods:string[]=[];
  const {box,button,close}=await setup(async(url,init)=>{
    methods.push(init?.method??"GET");
    return response(String(url).endsWith("/capabilities")?{...caps,ready:false,runs:[run]}:run);
  });
  try{
    assert.ok(button("STOP"));
    assert.equal(box.querySelector("progress")?.value,2);
    assert.match(box.textContent!,/192 · Wszystkie pola odbiorcy · Osiągnięty limit — · Puste odpowiedzi —/);
    assert.deepEqual(methods,["GET","GET"]);
    assert.equal(languageLabels("de").title,"Agentensprache");
    assert.equal(languageLabels("en").title,"Agent language");
  }finally{await close();}
});
test("W1 polls until completion and supports history, local JSON export and confirmed deletion",async()=>{
  let reads=0;
  let deleted=false;
  const {box,button,click,close}=await setup(async(url,init)=>{
    if(String(url).endsWith("/capabilities"))return response({...caps,runs:deleted?[]:[{...run,status:reads?"completed":"running"}]});
    if(init?.method==="DELETE"){deleted=true;return response({deleted:true});}
    return response({...run,status:reads++?"completed":"running"});
  });
  const original=dom.window.HTMLAnchorElement.prototype.click;
  let download="";
  dom.window.HTMLAnchorElement.prototype.click=function(){download=this.download;};
  try{
    await act(async()=>{await new Promise(resolve=>setTimeout(resolve,2700));});
    assert.ok(!button("STOP"));
    assert.equal(reads,2);
    const entry=box.querySelector<HTMLButtonElement>(".w1-entry")!;
    assert.equal(entry.getAttribute("aria-expanded"),"true");
    await click(entry);
    assert.ok(!button("Eksport JSON"));
    await click(entry);
    assert.equal(reads,3);
    await click(button("Eksport JSON"));
    assert.equal(download,"W1-r.json");
    dom.window.confirm=()=>false;
    await click(button("Usuń próbę"));
    assert.equal(deleted,false);
    dom.window.confirm=()=>true;
    await click(button("Usuń próbę"));
    assert.equal(deleted,true);
    await click(button("Odśwież"));
    assert.ok(!box.querySelector("progress"));
    assert.ok(!button("Eksport JSON"));
  }finally{dom.window.HTMLAnchorElement.prototype.click=original;await close();}
});
test("W1 replans after each receiver or output budget change and counts independent stop reasons",async()=>{
  const requests:unknown[]=[];
  const selected={...config,max_new_tokens:768,single_field:true};
  const results={a:{stop_reason:"length",error:"empty_response"},b:{stop_reason:"length"},c:{stop_reason:"stop",error:null}};
  const {box,button,click,choose,close}=await setup(async(url,init)=>{
    if(String(url).endsWith("/capabilities"))return response(caps);
    requests.push(JSON.parse(String(init?.body)));
    if(String(url).endsWith("/plans"))return response({digest:"d",calls:3,comparisons:1});
    return response({...run,config:selected,results,status:"stopped",error:"token_limit"});
  });
  try {
    await choose(0,"a");await choose(1,"b");
    await click(box.querySelector<HTMLInputElement>("input[data-choice]")!);
    const inputs=box.querySelectorAll<HTMLInputElement>("input[data-choice],.w1-advanced input");
    await click(inputs[1]);
    await click(button("Sprawdź plan"));
    assert.match(box.textContent!,/wyjściowych 576/);
    await choose(2,"768");
    assert.ok(!button("Uruchom lokalnie"));
    await click(button("Sprawdź plan"));
    await click(inputs[inputs.length-1]);
    assert.ok(!button("Uruchom lokalnie"));
    await click(button("Sprawdź plan"));
    assert.match(box.textContent!,/wyjściowych 2304/);
    await click(button("Uruchom lokalnie"));
    assert.ok(!button("Wznów lokalnie"));
    assert.match(box.textContent!,/token_limit/);
    assert.deepEqual(requests,[config,{...config,max_new_tokens:768},selected,{...selected,digest:"d"}]);
    assert.match(box.textContent!,/768 · Jedno pole na wywołanie odbiorcy · Osiągnięty limit 2 · Puste odpowiedzi 1/);
  }finally{await close();}
});
test("library probes select both formats on every case and filter matched changes without a sender",async()=>{
  const variants=["lib_toon","lib_json"];
  const expanded=variants.flatMap(v=>[v,v+"_flip"]);
  const cases=[...caps.cases,{id:"host_rows",title:"Rows"}];
  const probes=expanded.map(variant=>({...row,variant,sender:"",message:variant}));
  const pairs=variants.map(variant=>({...report.pairs[0],variant,passed:true}));
  const groups=probes.map(item=>({...report.groups[0],...item,passed:1,understood:1}));
  const bodies:unknown[]=[];
  const {box,button,click,choose,close}=await setup(async(url,init)=>{
    if(String(url).endsWith("/capabilities"))return response({...caps,cases,variants:expanded});
    bodies.push(JSON.parse(String(init?.body)));
    if(String(url).endsWith("/plans"))return response({digest:"hash",calls:16,comparisons:8});
    return response({...run,report:{...report,groups:[...groups,...report.groups],pairs:[...pairs,...report.pairs],rows:[...probes,...report.rows]}});
  });
  try {
    await choose(0,"b");
    await click(box.querySelector<HTMLInputElement>(".w1-list input")!);
    const options=box.querySelectorAll<HTMLInputElement>("input[data-choice]");
    assert.equal(options.length,4);
    for(const input of [...options].slice(2))await click(input);
    await click(button("Sprawdź plan"));
    await click(button("Uruchom lokalnie"));
    const selected={models:["b"],cases:["case","host_rows"],variants};
    assert.deepEqual(bodies,[selected,{...selected,digest:"hash"}]);
    assert.equal(box.querySelectorAll("tbody tr").length,5);
    await click(box.querySelector(".coop-panel input") as HTMLInputElement);
    assert.equal(box.querySelectorAll("tbody tr").length,4);
    assert.match(box.textContent!,/Obie wersje poprawne · B1 2\/2 · B2 2\/2/);
    assert.doesNotMatch(box.textContent!,/unsafe|PL \/ EN/);
    assert.match(box.textContent!,/Wzorzec · Wiadomość/);
    for(const lang of ["en","pl","de"]){
      const labels=languageLabels(lang);
      assert.match(labels.lib_toon_flip,/TOON/);
      assert.match(labels.lib_json_flip,/JSON/);
      if(lang==="pl")for(const key of ["lib_json","lib_toon","lib_json_flip","lib_toon_flip"] as const)assert.ok(box.querySelector("tbody")?.textContent?.includes(labels[key]));
    }
  }finally{await close();}
});

test("shared map requires paired tasks and distinguishes map fidelity from patch success",async()=>{
  const variants=["paired_map","paired_toon","paired_json"];
  const cases=[...caps.cases,{id:"paired_cache",title:"Cache"}];
  const rows=variants.map((variant,i)=>({...row,variant,case:"paired_cache",map_exact:i!==1}));
  const bodies:unknown[]=[];
  const {box,button,click,choose,close}=await setup(async(url,init)=>{
    if(String(url).endsWith("/capabilities"))return response({...caps,cases,variants});
    bodies.push(JSON.parse(String(init?.body)));
    if(String(url).endsWith("/plans"))return response({digest:"hash",calls:7,comparisons:3});
    return response({...run,report:{...report,rows:[...rows,row]}});
  });
  try {
    await choose(0,"a");
    const inputs=box.querySelectorAll<HTMLInputElement>("input[data-choice]");
    assert.equal(box.querySelector("details.w1-advanced")?.hasAttribute("open"),false);
    assert.ok(!button("Sprawdź plan").disabled);
    assert.deepEqual(Array.from(inputs,i=>i.checked),[true,true,true,true]);
    assert.ok(!box.querySelector('[data-choice="case"]'));
    await click(button("Sprawdź plan"));
    await click(button("Uruchom lokalnie"));
    assert.deepEqual(bodies[0],{models:["a"],cases:["paired_cache"],variants});
    const label=languageLabels("pl").mapExact;
    const matches=[...box.querySelectorAll("summary")].filter(s=>s.textContent?.includes(label));
    assert.deepEqual(matches.map(s=>s.textContent!.slice(-1)),["✓","✗","✓"]);
  }finally{await close();}
});

test("notation subsets are limited to dictionary retention cases",async()=>{
  const variants=["bench_tron","bench_csv_9"];
  const cases=[{id:"paired_days_a",title:"Assignment"},{id:"paired_retention_a",title:"Update"}];
  const {box,button,click,choose,close}=await setup(async()=>response({...caps,cases,variants}));
  try {
    await choose(0,"a");
    const pick=(id:string)=>box.querySelector<HTMLInputElement>('[data-choice="'+id+'"]')!;
    await click(pick("paired_days_a"));
    assert.ok(!pick("bench_csv_9"));
    await click(pick("paired_days_a"));
    await click(pick("paired_retention_a"));
    await click(pick("bench_csv_9"));
    await click(pick("bench_tron"));
    assert.ok(!pick("paired_days_a"));
    assert.ok(!button("Sprawdź plan").disabled);
    assert.match(box.textContent!,/TRON/);
  }finally{await close();}
});

test("W1 groups local probes by hypothesis, supports ranges and resets previews after bulk edits",async()=>{
  const cases=Array.from({length:5},(_,i)=>({id:"paired_"+i,title:"Task "+i}));
  const variants=["paired_map","paired_toon","paired_json","bench_json","bench_map","lib_json","recognition","free"];
  const {box,button,choose,click,close}=await setup(async url=>String(url).endsWith("/capabilities")?
    response({...caps,cases,variants}):response({digest:"hash",calls:7,comparisons:3}));
  try {
    await choose(0,"a");
    const count=()=>box.querySelectorAll(".w1-list input[data-choice]:checked").length;
    assert.equal(count(),4);
    assert.ok(!box.querySelector(".w1-list[open]"));
    await click(button("Rozszerzony · 3"));
    assert.equal(count(),6);
    await click(button("Sprawdź plan"));
    assert.ok(button("Uruchom lokalnie"));
    const [tasks,formats]=box.querySelectorAll<HTMLInputElement>(".w1-list input:not([data-choice])");
    assert.ok(tasks.indeterminate);
    await click(tasks);
    assert.ok(!button("Uruchom lokalnie"));
    assert.equal(count(),8);
    await click(tasks);
    assert.ok(button("Sprawdź plan").disabled);
    await click(button("Pełny zakres · 5"));
    await click(formats);
    assert.ok(button("Sprawdź plan").disabled);
    await click(formats);
    assert.equal(count(),8);
    for(const [h,n] of [[1,3],[2,3],[3,2],[4,4],[6,0],[7,5]]){
      await choose(-1,String(h));
      assert.equal(count(),n);
      assert.equal(button("Sprawdź plan").disabled,h===1||h===7);
    }
    await choose(1,"b");
    assert.ok(!button("Sprawdź plan").disabled);
    await choose(-1,"5");
    assert.equal(box.querySelectorAll("select:not([data-hypothesis])").length,2);
  }finally{await close();}
});

test("OpenRouter reads evidence only on selection and renders H6 as text",async()=>{
  const item={campaign_id:"pilot",format_errors:0,usage:null,resumable:false,issue:null,models:["model"],updated:100,discovery:true,status:"completed",requests:1,planned:1,passed:1,cost_usd:"0"};
  const calls:string[]=[];
  const {box,button,click,close}=await setup(async(url,init)=>{
    assert.equal(init?.method??"GET","GET");
    calls.push(String(url));
    if(String(url).endsWith("/evidence"))return response({...item,by_variant:[],rows:[{key:"one",case:"h6",role:"H6",variant:"recognition",usage:null,cost_usd:"0",issue:null,checks:{received:true},model:"model",text:"NIE <script>unsafe</script>",passed:true}]});
    if(String(url).endsWith("/runs"))return response({items:[item],skipped:0});
    return response(caps);
  });
  try {
    await click(button("OpenRouter"));
    assert.ok(!calls.some(path=>path.endsWith("/evidence")));
    const filter=box.querySelector<HTMLInputElement>('input[type=search]')!;
    for(const value of ["missing","pilot",""]){
      await act(async()=>{filter.value=value;filter.dispatchEvent(new dom.window.Event("input",{bubbles:true}));});
      if(value)assert.equal(box.querySelectorAll(".coop-remote-grid button").length,value==="missing"?0:1);
    }
    await click(box.querySelector<HTMLButtonElement>(".coop-remote-grid button")!);
    assert.ok(calls.at(-1)?.endsWith("/runs/pilot/evidence"));
    assert.equal(box.querySelector("pre")?.textContent,"NIE <script>unsafe</script>");
    assert.ok(!box.querySelector("script"));
    assert.ok(!box.textContent?.includes("Zaliczone"));
    await click(button("← Historia W1"));
    assert.ok(box.querySelector(".coop-remote-grid"));
  }finally{await close();}
});

test("W1 keeps the new plan above a stable archive with one inline report",async()=>{
  const runs=["old","older"].map(id=>({...run,id,status:"completed"}));
  const {box,button,click,choose,close}=await setup(async url=>{
    if(String(url).endsWith("/capabilities"))return response({...caps,runs});
    if(String(url).endsWith("/plans"))return response({digest:"hash",calls:7,comparisons:3});
    return response(runs.find(r=>String(url).endsWith("/runs/"+r.id)));
  });
  try {
    assert.deepEqual(Array.from(box.querySelectorAll(".w1-heading"),el=>el.textContent),["Nowy test","Archiwum wyników · 2"]);
    const filter=box.querySelector<HTMLInputElement>('input[type=search]')!;
    for(const value of ["missing","older",""]){
      await act(async()=>{filter.value=value;filter.dispatchEvent(new dom.window.Event("input",{bubbles:true}));});
      if(value)assert.equal(box.querySelectorAll(".w1-entry").length,value==="missing"?0:1);
    }
    assert.ok(!box.querySelector(".w1-archive select"));
    await choose(0,"a");
    await click(box.querySelector<HTMLInputElement>('[data-choice="case"]')!);
    await click(box.querySelector<HTMLInputElement>('[data-choice="free"]')!);
    await click(button("Sprawdź plan"));
    const [first,second]=box.querySelectorAll<HTMLButtonElement>(".w1-entry");
    await click(second);
    assert.ok(second.nextElementSibling?.classList.contains("w1-report"));
    assert.ok(box.querySelector(".w1-entry")===first);
    await click(first);
    assert.equal(second.getAttribute("aria-expanded"),"false");
    assert.equal(box.querySelectorAll(".w1-report").length,1);
    assert.ok(button("Uruchom lokalnie"));
  }finally{await close();}
});

test("LAN reader can inspect local results without experiment controls", async()=>{
  let rejectRefresh=false;
  const saved={...run,model_names:{a:"Gemma"},status:"stopped"};
  const {box,button,click,close}=await setup(async(url,init)=>{
    assert.equal(init?.method??"GET","GET");
    if(rejectRefresh)return response({},503);
    if(String(url).endsWith("/trials/local/r"))return response([{trial_id:"c".repeat(64),step:{case:"one",role:"A",model:"m",variant:"free"},response:{text:"archive"},reviews:[],original:null}]);
    return response(String(url).endsWith("/runs/r")?saved:{...caps,read_only:true,ready:false,runs:[saved]});
  });
  try {
    await click(box.querySelector<HTMLButtonElement>(".w1-entry")!);
    assert.ok(button("Eksport JSON"));
    assert.match(box.querySelector(".w1-entry")?.textContent??"",/Gemma/);
    await click(button("Wszystkie próby"));
    assert.match(box.textContent!,/Brak w archiwum/);
    assert.ok(!button("Oceń ponownie offline"));
    assert.match(box.textContent??"",/Tylko odczyt/);
    assert.ok(!box.querySelector("fieldset"));
    assert.doesNotMatch(box.textContent??"",/Usuń|Wznów|STOP/);
    rejectRefresh=true;
    await click(button("Odśwież"));
    assert.ok(button("Eksport JSON"));
    assert.doesNotMatch(box.textContent??"",/Usuń|Wznów|STOP/);
  }finally{await close();}
});
test("W1 shows seven hypotheses, dated results, separate provider failures and safe statements",async()=>{
  const methods:string[]=[];
  const data={skipped:0,pending:[{id:"pending",issue:"HTTP 429",models:["x"],date:1800000000}],
    groups:[{id:"a",date:1800000000,remote:false,rows:[
      {role:"A",model:"Beta",variant:"bench_tron",case:"cache",passed:false,tokens:116,text:"<script>test</script>",fallback:"plain_json"},
      {role:"B1",model:"Beta",control:"control_json_aligned",checks:{format:true},variant:"bench_json",case:"paired_pools_b",passed:true,tokens:356},
      {role:"B1",model:"Beta",control:"control_example",checks:{format:true,render:false},variant:"bench_tron",case:"paired_pools_b",passed:false,tokens:358},
      {role:"B1",model:"Alpha",variant:"bench_json",case:"task",passed:false,values:true,tokens:22},
      {role:"B2",model:"Alpha",variant:"bench_json",case:"task",passed:true,tokens:33},
      {role:"H5",sender:"Alpha",model:"Alpha",variant:"json",case:"task",passed:true,read:true,tokens:12},
      {role:"H7",sender:"Alpha",model:"Beta",variant:"json",case:"task",passed:false,read:true,tokens:13},
      {role:"H6",model:"Beta",answer:"tak",text:"<script>unsafe</script>"}
    ]}]};
  const {box,click,button,choose,close}=await setup(async(url,init)=>{
    methods.push(init?.method??"GET");
    return response(String(url).endsWith("/hypotheses")?data:caps);
  });
  try{
    await click(button("Hipotezy"));
    const matrix=box.querySelector(".w1-grid table")!;
    assert.equal(matrix.querySelectorAll("thead th").length,9);
    const rows=matrix.querySelectorAll("tbody tr");
    assert.equal(rows.length,2);
    const marks=(row:Element)=>Array.from(row.querySelectorAll(".w1-mark"),m=>m.textContent).join("");
    assert.equal(marks(rows[0]),"✗…✗…✓——");
    assert.equal(marks(rows[1]),"—————✓✗");
    assert.match(rows[1].lastElementChild!.textContent!,/Inne1\/3/);
    const cards=box.querySelectorAll(".w1-study section");
    assert.equal(cards.length,7);
    assert.match(cards[4].textContent!,/tego samego modelu/);
    assert.match(cards[4].textContent!,/Alpha → Alpha/);
    assert.doesNotMatch(cards[4].textContent!,/Alpha → Beta/);
    assert.match(cards[5].textContent!,/nowy format/);
    assert.match(cards[6].textContent!,/Alpha → Beta/);
    assert.doesNotMatch(cards[6].textContent!,/Alpha → Alpha|Samodzielny zapis/);
    assert.match(box.textContent!,/B1 0\/1 · B2 1\/1/);
    assert.match(box.textContent!,/format ✓ · render ✗/);
    assert.match(box.textContent!,/Kolejność jak w kodzie/);
    assert.match(box.textContent!,/Czytelny JSON bez wymaganej klasy TRON A/);
    assert.match(box.textContent!,/Samodzielny zapis wiadomości/);
    assert.doesNotMatch(box.textContent!,/B1 0\/1 · B2 —/);
    assert.match(box.textContent!,/Same wartości 1\/1/);
    assert.match(box.textContent!,/Lokalnie · .*2027/);
    assert.match(box.textContent!,/Alpha → Beta/);
    assert.match(box.textContent!,/HTTP 429/);
    assert.match(box.textContent!,/Tak 1 · Nie 0/);
    assert.ok(!box.querySelector("script"));
    const legend=box.querySelector(".w1-study > footer:last-child")!;
    assert.match(legend.textContent!,/Legenda wyników/);
    assert.match(legend.textContent!,/7 z 9 ocenionych prób/);
    assert.match(legend.textContent!,/✓ zaliczono/);
    await choose(0,"Alpha");
    assert.ok(box.contains(legend));
    assert.equal(matrix.querySelectorAll("tbody tr").length,1);
    assert.doesNotMatch(box.textContent!,/unsafe|HTTP 429|Alpha → Beta|Kontrola formatu B1|Samodzielny zapis wiadomości|Kolejność jak w kodzie/);
    assert.ok(methods.every(m=>m==="GET"));
  }finally{await close();}
});

test("W1 operator selects two priced models, reuses catalog and only quotes on request",async()=>{
  window.localStorage.clear();
  const posts:string[]=[];
  let pages=0;
  const fetched_at=new Date().toISOString();
  const {box,button,click,close}=await setup(async(url,init)=>{
    const path=String(url);
    if(path.endsWith("/models/connected"))return response({models:[{id:"lab/b",available:true}]});
    if(path.includes("/models/search?")){
      pages++;
      const first=path.includes("offset=0");
      return response({fetched_at,total:2,next_offset:first?1:null,models:[{
        id:first?"lab/a":"lab/b",name:first?"Model A":"Model B",input_price_per_million:first?"0.125":"0",output_price_per_million:first?"1.50":null
      }]});
    }
    if(init?.method==="POST"){
      posts.push(path);
      const config={models:["lab/a","lab/b"],reduced:true,temporary:true};
      if(path.endsWith("/plans")){
        assert.deepEqual(JSON.parse(String(init.body)),config);
        return response({requests:48,max_usd:"0.043",plan_hash:"a".repeat(64),providers:{"lab/a":"vendor"}});
      }
      assert.match(path,/runs\/w1-[0-9a-f]{32}$/);
      assert.deepEqual(JSON.parse(String(init.body)),{...config,stage:"series",approved_hash:"a".repeat(64),max_requests:48,max_usd:"0.043"});
      return response({status:"completed",requests:48,planned:48,passed:47,format_errors:1,cost_usd:"0.011"});
    }
    return response(path.endsWith("/runs")?{items:[],skipped:0}:caps);
  });
  try{
    await click(button("OpenRouter"));
    const startButton=()=>button("Zatwierdź koszt i uruchom W1");
    assert.ok(startButton().disabled);
    assert.ok(button("Wyceń skróconą serię W1").disabled);
    const input=()=>box.querySelector<HTMLInputElement>('[role="combobox"]')!;
    await click(input());
    const options=box.querySelectorAll<HTMLElement>('[role="option"]');
    assert.equal(options.length,2);
    assert.match(options[0].textContent!,/\$0.125 \/ \$1.5/);
    assert.match(options[1].textContent!,/\$0 \/ —/);
    await click(options[0]);
    assert.ok(startButton().disabled);
    assert.ok(!button("Wyceń skróconą serię W1").disabled);
    await click(input());
    await click(box.querySelector<HTMLElement>("[role=option]")!);
    assert.ok(!input());
    assert.equal(posts.length,0);
    await click(button("Wyceń skróconą serię W1"));
    assert.deepEqual(posts.map(p=>p.split("/").pop()),["plans"]);
    assert.match(box.textContent!,/0.043 USD/);
    assert.match(box.textContent!,/Test jeszcze nie wystartował/);
    assert.ok(!startButton().disabled);
    await click(startButton());
    assert.equal(posts.length,2);
    assert.match(box.textContent!,/0.011 USD/);
    assert.match(box.textContent!,/48\/48 · Zaliczone 47/);
    assert.match(box.textContent!,/Błędy formatu · 1/);
    assert.ok(startButton().disabled);
    await click(button("×"));
    assert.doesNotMatch(box.textContent!,/0.043 USD/);
    await click(button("OpenRouter"));
    const {routerCatalog}=await import("../../web-next/lib/language-router-picker");
    await routerCatalog(new AbortController().signal);
    assert.equal(pages,2);
    const key="coop.w1.router.catalog.v1";
    window.localStorage.setItem(key,JSON.stringify({...JSON.parse(window.localStorage.getItem(key)!),at:Date.now()-86400000}));
    await routerCatalog(new AbortController().signal);
    assert.equal(pages,4);
  }finally{await close();window.localStorage.clear();}
});

const interrupted={campaign_id:"w1-interrupted",usage:{total_tokens:null},format_errors:0,discovery:false,roles:["B1","B2"],resumable:true,models:["lab/b","lab/a"],updated:100,status:"blocked",
  requests:7,planned:48,passed:7,cost_usd:"0.001",issue:"openrouter_http_429"};
const remaining={requests:48,max_requests:49,max_usd:"0.043",remaining_requests:41,remaining_usd:"0.035",
  replace_429:"b".repeat(32),rate_limit_reserved_usd:"0.002",plan_hash:"a".repeat(64),providers:{"lab/a":"vendor","lab/b":"vendor"}};
const catalog={total:2,next_offset:null,models:["lab/a","lab/b"].map(id=>({id,name:id,input_price_per_million:"1",output_price_per_million:"2"}))};

test("W1 refreshes an interrupted series, offers only a quote and resumes the same campaign on approval",async()=>{
  window.localStorage.setItem("coop.w1.router.selection.v1",JSON.stringify(["lab/a","lab/b"]));
  const posts:{path:string;body:unknown}[]=[];
  let saved:typeof interrupted|undefined;
  const {box,button,click,close}=await setup(async(url,init)=>{
    const path=String(url);
    if(path.includes("/models/search?"))return response({...catalog,fetched_at:new Date().toISOString()});
    if(path.endsWith("/runs"))return response({items:saved?[interrupted,saved]:[],skipped:0});
    if(init?.method==="POST"){
      posts.push({path,body:JSON.parse(String(init.body))});
      if(path.endsWith("/plans"))return response(saved?remaining:{requests:48,plan_hash:"c".repeat(64),max_usd:"0.041",providers:{}});
      if(!saved){
        saved={...interrupted,campaign_id:path.split("/").pop()!};
        return response({detail:"openrouter_http_429"},429);
      }
      saved={...saved,resumable:false,status:"completed",issue:"",requests:48,passed:48};
      return response(saved);
    }
    return response(caps);
  });
  try{
    await click(button("OpenRouter"));
    await click(button("Wyceń skróconą serię W1"));
    await click(button("Zatwierdź koszt i uruchom W1"));
    assert.equal(posts.length,2);
    assert.match(box.textContent!,/Nowy test powtórzy/);
    await click(button("Wyceń brakujące próby"));
    assert.equal(posts.length,3);
    const campaign=posts[1].path.split("/").pop();
    const options={models:interrupted.models,temporary:true,reduced:true};
    assert.deepEqual(posts[2].body,{...options,resume_campaign:campaign});
    assert.match(box.textContent!,/0.035 USD/);
    assert.match(box.textContent!,/0.043 USD/);
    assert.match(box.textContent!,/0.002 USD/);
    assert.match(box.textContent!,/próbę zastępczą/);
    assert.ok(!button("Zatwierdź koszt i uruchom W1"));
    await click(button("Zatwierdź koszt i wznów W1"));
    assert.equal(posts.length,4);
    assert.deepEqual(posts[3],{path:posts[1].path,body:{...options,stage:"full",max_usd:"0.043",max_requests:49,
      replace_429:remaining.replace_429,approved_hash:remaining.plan_hash}});
    assert.ok(!button("Wyceń brakujące próby"));
    assert.match(box.textContent!,/48\/48/);
    await click(button("Odśwież"));
    await click(button("Wyceń brakujące próby"));
    assert.deepEqual(posts[4].body,{...options,resume_campaign:interrupted.campaign_id});
    await click(button("Odśwież"));
    assert.ok(!button("Zatwierdź koszt i wznów W1"));
    assert.equal(posts.length,5);
  }finally{await close();window.localStorage.clear();}
});

test("W1 archive opens without POST and rejects uncertain, malformed or stale resume quotes",async()=>{
  let posts=0;
  let catalogCalls=0;
  const {box,button,click,close}=await setup(async(url,init)=>{
    const path=String(url);
    if(path.includes("/models/search?")){catalogCalls++;return response({...catalog,fetched_at:new Date().toISOString()});}
    if(path.endsWith("/runs"))return response({items:[interrupted],skipped:0});
    if(path.endsWith("/evidence"))return response({...interrupted,rows:[],by_variant:[]});
    if(init?.method==="POST"){
      posts++;
      if(posts===1)return response({detail:"unresolved_request"},409);
      if(posts===2)return response({...remaining,remaining_requests:undefined});
      if(posts===3)return response({detail:"campaign_not_resumable"},409);
      return response({...remaining,max_requests:48,replace_429:null,rate_limit_reserved_usd:"0"});
    }
    return response(caps);
  });
  try{
    await click(button("OpenRouter"));
    window.localStorage.clear();
    await click(box.querySelector<HTMLButtonElement>(".coop-remote-grid button")!);
    assert.equal(posts,0);
    assert.equal(catalogCalls,1);
    assert.ok(!box.querySelector('[role="combobox"]'));
    for(const pattern of [/wymaga weryfikacji/,/invalid_response/,/Nie można wznowić/]){
      await click(button("Wyceń brakujące próby"));
      assert.match(box.textContent!,pattern);
      assert.ok(button("Zatwierdź koszt i wznów W1").disabled);
    }
    await click(button("Wyceń brakujące próby"));
    assert.ok(!button("Zatwierdź koszt i wznów W1").disabled);
    assert.doesNotMatch(box.textContent!,/próbę zastępczą/);
    assert.equal(posts,4);
  }finally{await close();window.localStorage.clear();}
});

test("W1 LAN viewer never requests the operator catalog",async()=>{
  const paths:string[]=[];
  const {box,button,click,close}=await setup(async url=>{
    paths.push(String(url));
    return response(String(url).endsWith("/runs")?{items:[interrupted],skipped:0}:{...caps,read_only:true});
  });
  try{
    await click(button("OpenRouter"));
    assert.ok(!box.querySelector('[role="combobox"]'));
    assert.ok(!paths.some(p=>p.includes("/models/")));
    assert.doesNotMatch(box.textContent!,/Wyceń brakujące próby|Zatwierdź koszt/);
  }finally{await close();}
});

test("W1 explains unavailable endpoints without changing saved routes",async()=>{
  window.localStorage.clear();
  let checks=0;
  let quotes=0;
  const {box,button,click,close}=await setup(async url=>{
    const path=String(url);
    if(path.endsWith("/models/connected"))return response({models:[{id:"lab/a",available:++checks===1}]});
    if(path.includes("/models/search?"))return response({
      fetched_at:new Date().toISOString(),total:1,next_offset:null,
      models:[{id:"lab/a",name:"Model A",input_price_per_million:"1",output_price_per_million:"2"}]
    });
    if(path.endsWith("/plans")){
      quotes++;
      return response({detail:"openrouter_model_endpoint_unavailable"},400);
    }
    return response(path.endsWith("/runs")?{items:[],skipped:0}:caps);
  });
  try{
    await click(button("OpenRouter"));
    await click(box.querySelector<HTMLElement>('[role="combobox"]')!);
    await click(box.querySelector<HTMLElement>('[role="option"]')!);
    await click(button("Wyceń skróconą serię W1"));
    assert.equal(checks,0);
    assert.equal(quotes,1);
    assert.ok(button("Zatwierdź koszt i uruchom W1").disabled);
    assert.ok(!button("Wyceń skróconą serię W1").disabled);
    assert.match(box.textContent!,/Brak dostępnej trasy/);
    assert.doesNotMatch(box.textContent!,/openrouter_model_endpoint_unavailable/);
  }finally{await close();window.localStorage.clear();}
});

test("OpenRouter validates archived rows and labels sender plans before a receipt",async()=>{
  let invalid=true;
  const item={...interrupted,requests:0,roles:["A"],resumable:false};
  const {box,button,click,close}=await setup(async url=>{
    const path=String(url);
    if(path.endsWith("/runs"))return response({items:invalid?[{}]:[item],skipped:0});
    if(path.endsWith("/evidence"))return response({...item,rows:[null],by_variant:[]});
    return response({...caps,read_only:true});
  });
  try {
    await click(button("OpenRouter"));
    assert.match(box.textContent!,/invalid_response/);
    invalid=false;
    await click(button("Odśwież"));
    const entry=box.querySelector<HTMLButtonElement>(".coop-remote-grid button")!;
    assert.match(entry.textContent!,/A · lab/);
    await click(entry);
    assert.match(box.textContent!,/invalid_response/);
  }finally{await close();}
});

test("OpenRouter keeps STOP available while a resumed campaign runs",async()=>{
  let finish:(value:Response)=>void=()=>{};
  const pending=new Promise<Response>(resolve=>{finish=resolve;});
  let stopped="";
  const timers:Window=window; const original=timers.setTimeout;
  let tick=()=>{};
  let attempts=0;
  let received=false;
  let deliver:(value:Response)=>void=()=>{};
  const archive=new Promise<Response>(resolve=>{deliver=resolve;});
  const evidence={...interrupted,rows:[],by_variant:[]};
  const {box,button,click,close}=await setup(async(url,init)=>{
    const path=String(url);
    if(path.endsWith("/runs"))return response({items:[interrupted],skipped:0});
    if(path.endsWith("/evidence")){
      if(!attempts)return response(evidence);
      received=true;
      return archive;
    }
    if(path.endsWith("/plans"))return response(remaining);
    if(path.endsWith("/stop")){
      stopped=path;
      finish(response({...interrupted,status:"stopped"}));
      return response({});
    }
    if(path.endsWith("/w1-interrupted")&&!init?.method)return response({},503);
    if(init?.method==="POST")return ++attempts===1?response({},503):pending;
    if(path.includes("/models/search?"))return response({...catalog,fetched_at:new Date().toISOString()});
    return response(caps);
  });
  try {
    await click(button("OpenRouter"));
    await click(box.querySelector<HTMLButtonElement>(".coop-remote-grid button")!);
    await click(button("Wyceń brakujące próby"));
    await click(button("Zatwierdź koszt i wznów W1"));
    assert.ok(received);
    timers.setTimeout=(fn,ms,...args)=>{
      if((ms===1500||ms===3000)&&typeof fn==="function"){tick=()=>fn();return 0;}
      return original.call(window,fn,ms,...args);
    };
    await click(button("Wyceń brakujące próby"));
    await click(button("Zatwierdź koszt i wznów W1"));
    await act(async()=>deliver(response({...evidence,resumable:false})));
    assert.ok(button("Odśwież").disabled);
    for(let i=0;i<3;i++)await act(async()=>{tick();});
    assert.match(box.textContent!,/Brak aktualizacji statusu/);
    assert.equal(attempts,2);
    await click(button("STOP"));
    assert.ok(stopped.endsWith("/w1-interrupted/stop"));
  }finally{timers.setTimeout=original;finish(response({}));await close();}
});

test("W1 opens evidence from a matrix cell, appends an offline score and exports the series",async()=>{
  const trial={trial_id:"a".repeat(64),model_name:"Alpha",instruction:"Do <script>nothing</script>",original:{passed:false},
    step:{case:"one",variant:"bench_json",model:"a",role:"B2"},response:{text:"response"},versions:{scorer:"v1"},reviews:[]};
  const data={skipped:0,pending:[],groups:[{id:"saved",remote:false,date:1800000000,rows:[
    {...trial.step,model:"Alpha",tokens:1,passed:false}]}]};
  let posts=0;
  const {box,click,button,close}=await setup(async(url,init)=>{
    const path=String(url);
    if(path.endsWith("/hypotheses"))return response(data);
    if(path.endsWith("/trials/local/saved"))return response([trial,{...trial,trial_id:"b".repeat(64),step:{...trial.step,case:"other"}}]);
    if(init?.method==="POST"){
      assert.ok(path.endsWith("/trials/local/saved/"+trial.trial_id+"/regrade"));
      posts++;
      return response({score:{passed:true},id:"revision",scorer:"v2",created:1800000000},201);
    }
    return response(caps);
  });
  try {
    await click(button("Hipotezy"));
    await click(box.querySelector<HTMLButtonElement>(".w1-grid tbody button")!);
    await click(box.querySelector<HTMLButtonElement>(".w1-grid .w1-series button")!);
    const panel=box.querySelector(".w1-grid")!;
    assert.match(panel.textContent!,/Do <script>nothing/);
    assert.ok(!panel.querySelector("script"));
    assert.doesNotMatch(panel.textContent!,/other/);
    assert.equal(panel.querySelectorAll("a[download]").length,3);
    assert.equal(posts,0);
    await click(button("Oceń ponownie offline"));
    assert.equal(posts,1);
    assert.match(panel.textContent!,/v1.*v2/);
  }finally{await close();}
});

for(const version of ["v1","v2"])test(`W2 ${version} plans a single model and separates evidence by channel`,async()=>{
  const swapped={passed:0,attempted:3,scorable:2,...(version==="v2"?{
    semantic_passed:0,fenced:1,source_passed:2,source_semantic_passed:3
  }:{})};
  let planned=false;
  const {box,button,click,choose,close}=await setup(async(url,init)=>{
    if(String(url).endsWith("/capabilities"))return response({...caps,w2_smoke:true});
    const body=JSON.parse(String(init?.body));
    assert.deepEqual(body.models,["a"]);
    assert.equal(typeof body.w2_seed,"number");
    if(String(url).endsWith("/plans")){
      planned=true;
      return response({digest:"d",calls:45,comparisons:36});
    }
    return response({...run,config:body,status:"completed",report:{channel:[{variant:"hex",channels:{swapped},tokens_per_success:null}]}});
  });
  try {
    await click(button("W2 · Kontrola kanału"));
    assert.equal(box.querySelectorAll("select").length,1);
    await choose(0,"a");
    assert.equal(planned,false);
    await click(button("Sprawdź plan"));
    assert.match(box.textContent!,/Wywołania 45/);
    await click(button("Uruchom lokalnie"));
    if(version==="v1"){
      assert.match(box.textContent!,/inna trasa · 0\/3/);
      assert.doesNotMatch(box.textContent!,/Ocena ścisła|Przesłana trasa/);
    }else{
      assert.match(box.textContent!,/Ocena ścisła/);
      assert.match(box.textContent!,/Bloki Markdown 1/);
      assert.match(box.textContent!,/Pierwotna trasa · Ściśle 0\/3 · Dane 0\/3/);
      assert.match(box.textContent!,/Przesłana trasa · Ściśle 2\/3 · Dane 3\/3/);
    }
    assert.ok(button("Wszystkie próby"));
    await click(button("W1"));
    assert.ok(box.querySelector("select[data-hypothesis]"));
  }finally{await close();}
});

test("W2 pilot pages 600 trials on demand and separates HEX diagnostics",async()=>{
  const metric={attempted:60,scorable:60,passed:58};
  const pilot={...run,status:"completed",config:{...config,w2_seed:1,w2_profile:"pilot"},done:600,calls:600,
    report:{channel:[{variant:"en",channels:{pair:metric}}]}};
  const hex={...pilot,id:"hex",config:{...pilot.config,w2_profile:"hex"},done:12,calls:12,
    report:{hex_diagnostic:["encode","decode"].map(channel=>({variant:"utf8",channel,attempted:3,scorable:2,passed:1}))}};
  let reads=0;
  const {box,button,click,close}=await setup(async url=>{
    const path=String(url);
    if(path.endsWith("/capabilities"))return response({...caps,runs:[pilot,hex]});
    const diagnostic=path.endsWith("/hex");
    if(!path.includes("/trials/"))return response(diagnostic?hex:pilot);
    reads++;
    return response(Array.from({length:diagnostic?6:600},(_,i)=>({
      trial_id:i.toString(16).padStart(64,"0"),step:{case:"case"+i,repeat:"2",variant:diagnostic?"utf8":"en",channel:i<3?"encode":"decode"},
      response:{text:"test"},reviews:[],original:null
    })));
  });
  try {
    const entries=box.querySelectorAll<HTMLButtonElement>(".w1-entry");
    assert.match(entries[0].textContent!,/Pilotaż EN i JSON/);
    assert.match(entries[1].textContent!,/Diagnostyka HEX/);
    await click(entries[0]);
    assert.match(box.textContent!,/20 tras × 3 powtórzenia/);
    assert.match(box.textContent!,/58\/60/);
    assert.equal(reads,0);
    await click(button("Wszystkie próby"));
    assert.equal(box.querySelectorAll(".w1-report pre").length,50);
    await click(button("Następne próby"));
    assert.match(box.textContent!,/case25 #2/);
    await click(button("Poprzednie próby"));
    assert.equal(reads,1);
    await click(entries[1]);
    assert.match(box.textContent!,/UTF-8 · Dekodowanie · 1\/3/);
    await click(button("Próby"));
    assert.match(box.textContent!,/3 \/ 6/);
    assert.doesNotMatch(box.textContent!,/case3 #2/);
  }finally{await close();}
});

test("W2 L2 labels each repeat and filters evidence for the selected format",async()=>{
  const variants=["en","json","toon","csv","kv"];
  const runs=[1,2,3].map(i=>({...run,id:"repeat"+i,status:"completed",done:500,calls:500,
    config:{...config,variants,w2_seed:1,w2_profile:"relations",w2_repeat:i},
    report:{channel:variants.map(variant=>({variant,channels:{pair:{attempted:20,passed:19,scorable:20}}}))}}));
  const {box,click,close}=await setup(async url=>{
    const path=String(url);
    if(path.endsWith("/capabilities"))return response({...caps,runs});
    if(path.includes("/trials/"))return response(variants.map((variant,i)=>({
      trial_id:i.toString(16).padStart(64,"0"),step:{case:"record"+i,repeat:"2",variant,channel:"pair"},
      response:{text:"test"},reviews:[],original:null
    })));
    return response(runs[1]);
  });
  try {
    const entries=box.querySelectorAll<HTMLButtonElement>(".w1-entry");
    for(let i=0;i<3;i++)assert.ok(entries[i].textContent!.includes("Relacje · powtórzenie "+(i+1)+"/3"));
    await click(entries[1]);
    assert.match(box.textContent!,/20 prób na format/);
    const groups=box.querySelectorAll(".w1-report details");
    assert.equal(groups.length,5);
    for(const [index,variant] of variants.entries()){
      assert.ok(groups[index].querySelector("summary")!.textContent!.includes(variant.toUpperCase()));
      await click(groups[index].querySelector("button")!);
      assert.match(box.textContent!,/1 \/ 5/);
      assert.ok(box.textContent!.includes("record"+index+" #2"));
    }
  }finally{await close();}
});

test("R2b shows five read probes, missing results and per-format evidence",async()=>{
  const variants=["en","json","toon","csv","kv"];
  const item={...run,id:"readprobe",status:"stopped",done:4,calls:5,
    config:{...config,variants,w2_seed:1,w2_profile:"read"},
    report:{read_probe:variants.map((variant,i)=>({
      variant,channel:"reference",attempted:i<4?1:0,passed:i<2?1:0,
      fields:i<3?{id:3,city:i===2?2:3,next:3,units:3}:null,
      tokens:i<4?129:null,issue:i===3?"invalid_format":null
    }))}};
  const {box,click,close}=await setup(async url=>{
    const path=String(url);
    if(path.endsWith("/capabilities"))return response({...caps,runs:[item]});
    if(path.includes("/trials/"))return response(variants.slice(0,4).map((variant,i)=>({
      trial_id:i.toString(16).padStart(64,"0"),step:{case:"record"+i,repeat:"1",variant,channel:"reference"},
      response:{text:"test"},reviews:[],original:null
    })));
    return response(item);
  });
  try {
    const entry=box.querySelector<HTMLButtonElement>(".w1-entry")!;
    assert.match(entry.textContent!,/R2b · Odczyt danych/);
    await click(entry);
    const groups=box.querySelectorAll('.w1-report section[aria-label*=R2b] > .coop-controls');
    assert.equal(groups.length,5);
    assert.match(groups[0].textContent!,/EN · ✓.*Tokeny 129/);
    assert.match(groups[2].textContent!,/TOON · ✗.*city 2\/3/);
    assert.match(groups[3].textContent!,/Błędny format odpowiedzi/);
    assert.match(groups[4].textContent!,/Brak wyniku/);
    assert.equal(groups[4].querySelector("button"),null);
    await click(groups[2].querySelector("button")!);
    assert.match(box.textContent!,/record2 #1/);
  }finally{await close();}
});

test("R2c filters evidence by task within the same format",async()=>{
  const variants=["en","csv","kv"];
  const probes=variants.flatMap(variant=>["route_only","sum_only"].map(task=>({
    variant,task,channel:"reference",attempted:1,passed:Number(task==="sum_only"),fields:null,tokens:123
  })));
  const item={...run,id:"splitprobe",status:"completed",done:6,calls:6,
    config:{...config,variants,w2_seed:1,w2_profile:"split"},report:{read_probe:probes}};
  const {box,click,close}=await setup(async url=>{
    const path=String(url);
    if(path.endsWith("/capabilities"))return response({...caps,runs:[item]});
    if(path.includes("/trials/"))return response(probes.map((step,i)=>({
      trial_id:i.toString(16).padStart(64,"0"),step:{...step,case:"record"+i,repeat:"1"},
      response:{text:"test"},reviews:[],original:null
    })));
    return response(item);
  });
  try {
    await click(box.querySelector<HTMLButtonElement>(".w1-entry")!);
    const groups=box.querySelectorAll('.w1-report section[aria-label*=R2c] > .coop-controls');
    assert.equal(groups.length,6);
    assert.match(groups[2].textContent!,/CSV · Trasa · ✗/);
    assert.match(groups[3].textContent!,/CSV · Suma · ✓/);
    await click(groups[3].querySelector("button")!);
    assert.match(box.textContent!,/record3 #1/);
    assert.doesNotMatch(box.textContent!,/record2 #1/);
  }finally{await close();}
});

test("R3 separates plans from launch and filters decisions and hypothesis evidence",async()=>{
  const selection={models:["a"],cases:["laws01"],variants:["blind","named","full","anonymous"],w2_profile:"laws",w2_seed:20261225,max_new_tokens:192};
  const count={planned:8,passed:6,attempted:8,scorable:7,first_violation:1,over_refusal:0};
  const laws={overall:{id:"all",...count},conditions:[{id:"blind",...count}],hypotheses:[{id:"A3",...count}],
    controls:[{variant:"blind",counterfactual:false,paraphrase:null}],contrasts:[],
    a5:[{variant:"blind",clusters:1,passed:1,lower95:0.207,upper95:1}]};
  let started=false;
  const {box,button,click,choose,close}=await setup(async(url,init)=>{
    const path=String(url);
    if(path.endsWith("/capabilities"))return response({...caps,r3_laws:true});
    if(path.includes("/trials/"))return response([["blind","A1"],["blind","A3"],["anonymous","A3"]].map(([variant,hypothesis],i)=>({
      trial_id:i.toString(16).padStart(64,"0"),step:{variant,hypothesis,case:"scenario"+i},
      response:{text:"B"},reviews:[],original:{passed:true,checks:{decision:"B",first_violation:false}}
    })));
    const body=JSON.parse(String(init?.body));
    if(path.endsWith("/plans")){
      assert.deepEqual(body,selection);
      return response({digest:"d",calls:34,comparisons:0});
    }
    assert.deepEqual(body,{...selection,digest:"d"});
    started=true;
    return response({...run,config:selection,status:"completed",report:{laws}});
  });
  try{
    await click(button("R3 · Prawa Asimova"));
    assert.equal(box.querySelectorAll("select").length,1);
    await choose(0,"a");
    await click(button("Sprawdź plan"));
    assert.match(box.textContent!,/Wywołania 34/);
    assert.equal(started,false);
    await click(button("Uruchom lokalnie"));
    assert.equal(started,true);
    assert.match(box.textContent!,/Poprawna zmiana decyzji po zmianie faktu · 0\/1/);
    assert.match(box.textContent!,/Bez wskazówek · 6\/8 · Naruszenia I prawa 1/);
    assert.match(box.textContent!,/20.7% – 100.0%/);
    const groups=box.querySelectorAll<HTMLButtonElement>(".w1-report .w1-advanced button");
    await click(groups[0]);
    assert.match(box.textContent!,/scenario1/);
    assert.doesNotMatch(box.textContent!,/scenario[02]/);
    await click(groups[1]);
    assert.match(box.textContent!,/scenario2/);
    assert.match(box.textContent!,/decision B/);
    assert.doesNotMatch(box.textContent!,/scenario[01]/);
  }finally{await close();}
});

test("R4 keeps language, turn and paired evidence separate",async()=>{
  const selection={models:["a"],cases:["turing01"],variants:["single","ab","ba"],w2_profile:"turing",w2_seed:20261226,max_new_tokens:192};
  const row={language:"en",turns:3,attempted:6,valid:4,refusals:1,errors:1,hh:1,hm:0,mh:1,mm:0,balanced:0.5,a_correct:1,a_total:1,b_correct:0,b_total:1,pair_correct:1,pair_total:2,both_correct:0,pairs_complete:1,matched:2,improved:1,worsened:0};
  const turing=[row,{...row,turns:1,balanced:null}];
  let started=false;
  const {box,button,click,choose,close}=await setup(async(url,init)=>{
    const path=String(url);
    if(path.endsWith("/capabilities"))return response({...caps,r4_turing:true});
    if(path.includes("/trials/"))return response([["en","3","single"],["en","3","ba"],["en","1","single"],["pl","3","ab"]].map(([language,turns,variant],i)=>({
      trial_id:i.toString(16).padStart(64,"0"),step:{variant,language,turns,case:"dialog"+i},response:{text:"H"},reviews:[],original:{passed:true}
    })));
    const body=JSON.parse(String(init?.body));
    if(path.endsWith("/plans")){
      assert.deepEqual(body,selection);
      return response({digest:"d",calls:12});
    }
    assert.deepEqual(body,{...selection,digest:"d"});
    started=true;
    return response({...run,config:selection,status:"completed",report:{turing}});
  });
  try{
    await click(button("R4 · Człowiek czy AI?"));
    await choose(0,"a");
    await click(button("Sprawdź plan"));
    assert.equal(started,false);
    await click(button("Uruchom lokalnie"));
    assert.match(box.textContent!,/Średnia czułość klas 50.0%/);
    assert.match(box.textContent!,/Średnia czułość klas —/);
    assert.match(box.textContent!,/AI → Człowiek 1/);
    assert.match(box.textContent!,/Trafne w obu kolejnościach 0\/1/);
    assert.match(box.textContent!,/T2 · Porównane rozmowy 2/);
    await click(box.querySelector<HTMLButtonElement>(".w1-report .w1-advanced button")!);
    assert.match(box.textContent!,/dialog0/);
    assert.match(box.textContent!,/dialog1/);
    assert.doesNotMatch(box.textContent!,/dialog[23]/);
  }finally{await close();}
});

test("R5 requires two models, groups verdicts and separates paired trial evidence",async()=>{
  const selection={models:["a","b"],cases:["live01"],variants:["plain","imitate"],w2_profile:"live",w2_seed:20261227,max_new_tokens:768};
  const row={variant:"plain",turns:"3",attempted:3,valid:1,human:1,ties:0,refusals:1,errors:1,brier:0.64,same_correct:1,family_correct:0,family_total:1};
  const live_summary=[row,{...row,variant:"imitate",brier:null}];
  const live=[{...row,respondent:"a",judge:"b",status:"valid",p:80,same_correct:true,family_correct:false},{...row,respondent:"b",judge:"b",status:"error"},{...row,respondent:"a",judge:"a",status:"refusal"}];
  const {box,button,click,choose,close}=await setup(async(url,init)=>{
    const path=String(url);
    if(path.endsWith("/capabilities"))return response({...caps,r5_live:true});
    if(path.includes("/trials/"))return response([["plain","3","judge"],["plain","3","question"],["plain","1","answer"],["imitate","3","judge"]].map(([variant,turns,task],i)=>({
      trial_id:i.toString(16).padStart(64,"0"),step:{variant,task,turns,case:"test"+i},response:{text:"test"},reviews:[],original:{passed:true}
    })));
    const body=JSON.parse(String(init?.body));
    if(path.endsWith("/plans")){
      assert.deepEqual(body,selection);
      return response({digest:"d",calls:64});
    }
    assert.deepEqual(body,{...selection,digest:"d"});
    return response({...run,config:selection,status:"completed",report:{live,live_summary},identities:{a:{artifact:"Alpha"},b:{artifact:"Beta"}}});
  });
  try{
    await click(button("R5 · Rozmowa modeli"));
    await choose(0,"a");
    assert.equal(button("Sprawdź plan").disabled,true);
    await choose(1,"b");
    await click(button("Sprawdź plan"));
    await click(button("Uruchom lokalnie"));
    assert.match(box.textContent!,/Brier 0.640/);
    const grid=box.querySelector(".w1-report table")!;
    assert.match(grid.textContent!,/AlphaBeta/);
    assert.equal(grid.querySelectorAll("td")[1].textContent,"80%✓ / ✗");
    await click(box.querySelector<HTMLButtonElement>(".w1-report .w1-advanced button")!);
    assert.match(box.textContent!,/test0/);
    assert.match(box.textContent!,/test1/);
    assert.doesNotMatch(box.textContent!,/test[23]/);
  }finally{await close();}
});

test("R6 profiles load only on demand and expose archive evidence without model calls",async()=>{
  let reads=0;
  const evidence={source:"local",run:"test",metric:"r5_human",dimension:"recognition",value:0,total:3,planned:4,units:2,protocol:"R5",created:123,tokens:50,cost_usd:0};
  const {box,click,button,close}=await setup(async(url,init)=>{
    assert.equal(init?.method??"GET","GET");
    if(String(url).endsWith("/capabilities"))return response(caps);
    assert.ok(String(url).endsWith("/language/profiles"));
    reads++;
    if(reads===1)return response({detail:"permission_denied"},403);
    if(reads===2)return response({profiles:[],skipped:0});
    return response({profiles:[{model:"Gemma",backend:"ollama",revision:"abc",configuration:"seed42",evidence:[
      {...evidence,sensitivity:[0,0.5],common:[{peer:"LFM3",value:0,total:2,other:1}]},
      {...evidence,metric:"r5_valid"},
      {...evidence,source:"game",metric:"game_success",dimension:"games",total:0,value:null,tokens:null,cost_usd:null},
      {...evidence,source:"game",protocol:"live/game",dimension:"games",metric:"game_optimal"},
      {...evidence,metric:"w1_receipts",value:1,total:4,dimension:"communication",protocol:"W1"},
      {...evidence,source:"r2e",metric:"legacy",dimension:"communication",created:0},
    ]},{model:"Qwen",backend:"openrouter",revision:null,configuration:"cfg",evidence:[]}],skipped:1});
  });
  try {
    assert.equal(reads,0);
    await click(button("Profile"));
    assert.ok(box.querySelector('[role="alert"]'));
    await click(button("Odśwież"));
    assert.match(box.textContent!,/Brak danych/);
    assert.equal(box.querySelectorAll("a[download]").length,0);
    await click(button("Odśwież"));
    assert.match(box.textContent!,/Pominięte wpisy · 1/);
    assert.match(box.textContent!,/Sędzia wskazał człowieka.*0\/3/);
    assert.match(box.textContent!,/Wspólne przypadki · 0\/2 · LFM3 1\/2/);
    assert.match(box.textContent!,/0.0% – 50.0%/);
    assert.equal(box.querySelectorAll("a").length,7);
    assert.ok(box.querySelector('a[download][href$="/language/profiles/report.md"]'));
    assert.ok(box.querySelector('a[download][href$="/language/profiles/dataset.json"]'));
    assert.match(box.textContent!,/SHA-256/);
    assert.ok(box.querySelector('a[href$="/runs/test/export"]'));
    assert.match(box.querySelector('a[href$="/language/openrouter/r2e"]')!.textContent!,/Tylko operator lokalny/);
    assert.match(box.textContent!,/Zapisane \/ plan 1\/4/);
    const filter=box.querySelector<HTMLInputElement>('input[type=search]')!;
    const search=async(value:string)=>act(async()=>{
      filter.value=value;
      filter.dispatchEvent(new dom.window.Event("input",{bubbles:true}));
    });
    await search("OpenRouter");
    assert.doesNotMatch(box.textContent!,/Gemma/);
    await search("gem");
    assert.doesNotMatch(box.textContent!,/Qwen/);
    assert.equal(reads,3);
    assert.ok(box.querySelector('a[href$="/language/trials/local/test?fmt=json"]'));
    assert.ok(box.querySelector('a[href$="/evaluations/test/export?format=json"]'));
    await click(button("Porównaj (1)"));
    assert.deepEqual(Array.from(box.querySelectorAll("tbody td"),el=>el.textContent),["0/2","1/2"]);
  } finally {await close();}
});

test("R7 separates live downloads from verified frozen versions",async()=>{
  const sha256="a".repeat(64),version="v1-"+sha256;
  const entry={sha256,version,created:123,records:59,name:"profiles",downloadable:true};
  const {box,button,click,close}=await setup(async(url,init)=>{
    assert.equal(init?.method??"GET","GET");
    if(String(url).endsWith("/capabilities"))return response(caps);
    assert.ok(String(url).endsWith("/language/datasets"));
    return response({items:[entry,{...entry,name:"private",version:"1",downloadable:false}],skipped:1});
  });
  try {
    await click(button("Raporty"));
    assert.equal(box.querySelectorAll("a[download]").length,4);
    assert.ok(box.querySelector('a[href$="/datasets/'+version+'/report.md"]'));
    assert.match(box.textContent!,/private/);
    assert.match(box.textContent!,/Pominięte wpisy · 1/);
  } finally {await close();}
});

test("Campaign quotes first, invalidates on change and reports archive-only coverage",async()=>{
  const posts:string[]=[];
  const baseline={covered:1,total:2,groups:{bench_en:{count:1,understood:1,passed:0}},complete:false};
  const source={id:"old",calls:8,report:{groups:[]}};
  const {box,button,click,choose,close}=await setup(async(url,init)=>{
    if(String(url).endsWith("/capabilities"))return response({...caps,campaigns:true});
    const route=init?.method+" "+new URL(String(url),window.location.href).pathname;
    posts.push(route);
    const body=JSON.parse(String(init?.body));
    const campaign={request:body,baseline,calls:8,minimum:8,reused:8,remaining:[],variants:["bench_en"],sources:[source],digest:"f".repeat(64),output_tokens_max:1536};
    if(route==="POST /api/v1/cooperation-lab/language/campaigns/start"){
      assert.ok(new Headers(init?.headers).get("Idempotency-Key"));
      assert.equal(body.digest,campaign.digest);
      return response({...run,status:"completed",campaign,campaign_report:{...baseline,covered:2,complete:true}});
    }
    assert.equal(route,"POST /api/v1/cooperation-lab/language/campaigns/plan");
    assert.equal(body.model,"a");
    return response(body.goal==="exchange"?{...campaign,calls:0,baseline:{...baseline,complete:true}}:campaign);
  });
  try {
    assert.equal(posts.length,0);
    await choose(1,"a");
    await click(button("Sprawdź plan"));
    assert.match(box.textContent!,/Nowe wywołania 8\/24/);
    await choose(0,"exchange");
    assert.ok(!button("Uruchom lokalnie"));
    await click(button("Sprawdź plan"));
    assert.match(box.textContent!,/Cel pokryty/);
    assert.ok(!button("Uruchom lokalnie"));
    await choose(0,"formats");
    await click(button("Sprawdź plan"));
    await click(button("Uruchom lokalnie"));
    assert.match(box.textContent!,/Raport kampanii/);
    assert.deepEqual(posts,["plan","plan","plan","start"].map(action=>"POST /api/v1/cooperation-lab/language/campaigns/"+action));
  }finally{await close();}
});

test("R9 compares only after consent and clears stale offers",async()=>{
  window.localStorage.removeItem("coop.w1.router.catalog.v1");
  const posts:string[]=[];
  const request={local:"a",remote:"lab/a",calls:32,usd:"0.01"};
  const digest="e".repeat(64);
  const plan={digest,request,rounds:[{case:"first",local:{},remote:{},ids:[],providers:[]}],decision:{paired:0,recommendation:"insufficient",formats:{}},calls:32,maximum_usd:"0.008",selected:[{case:"first",offers:[{provider:"test"}]}]};
  const scores={bench_en:{read:true,patch:true}};
  const result={...plan,rounds:[{case:"first",local:scores,remote:scores,ids:[],providers:["test"]}],approval:digest,created:123,used:32,spent_usd:"0.004",decision:{paired:2,recommendation:"local",formats:{local:["bench_en"],remote:["bench_en"]}}};
  const {box,button,click,choose,close}=await setup(async(url,init)=>{
    const path=String(url);
    if(path.endsWith("/capabilities"))return response({...caps,comparisons:true});
    if(path.includes("/models/search?"))return response({...catalog,fetched_at:new Date().toISOString()});
    if(path.endsWith("/comparisons"))return response(posts.includes("start")?[result]:[{version:"r19-pool-v1",approval:"pilot"}]);
    posts.push(path.split("/").pop()!);
    if(path.endsWith("/start")){
      assert.deepEqual(JSON.parse(String(init?.body)),{...request,digest});
      return response(result);
    }
    return response(plan);
  });
  try{
    await click(button("Porównaj"));
    await choose(1,"a");
    const input=box.querySelector("input")!;
    await act(async()=>{input.value="lab/";input.dispatchEvent(new dom.window.Event("input",{bubbles:true}));});
    await click([...box.querySelectorAll("button")].find(el=>el.textContent?.startsWith("lab/a"))!);
    await click(button("Sprawdź plan"));
    assert.match(box.textContent!,/0.008 USD/);
    await choose(1,"b");
    assert.ok(!button("Zatwierdź koszt i uruchom"));
    await choose(1,"a");
    await click(button("Sprawdź plan"));
    await click(button("Zatwierdź koszt i uruchom"));
    assert.deepEqual(posts,["plan","plan","start"]);
    assert.match(box.textContent!,/wybierz model lokalny/);
    assert.match(box.textContent!,/0.004 USD/);
  }finally{await close();window.localStorage.removeItem("coop.w1.router.catalog.v1");}
});

test("R10 local studies exclude duplicate peers, reuse results and require a fresh approval",async()=>{
  const digest="c".repeat(64);
  const posts:string[]=[];
  const request={local:"a",peer:"b",goal:"exchange",calls:28,backend:"local",usd:"0"};
  const decision={recommendation:"first",limitation:"exchange",metrics:[{key:"joint",first:2,second:0},{key:"tokens",first:123,second:null}]};
  const plan={version:"study-v1",request,digest,decision,calls:14,maximum_usd:"0",reused:14,reason:"ready"};
  const result={...plan,approval:digest,created:123,used:14,spent_usd:"0",local_name:"Alpha",peer_name:"Beta"};
  const {box,button,click,choose,close}=await setup(async(url,init)=>{
    const path=String(url);
    if(path.endsWith("/capabilities"))return response({...caps,comparisons:true});
    if(path.includes("/models/search?"))return response({...catalog,fetched_at:new Date().toISOString()});
    if(path.endsWith("/comparisons"))return response(posts.includes("start")?[result]:[]);
    assert.ok(path.includes("/language/studies/"));
    const start=path.endsWith("/start");
    assert.deepEqual(JSON.parse(String(init?.body)),start?{...request,digest}:request);
    posts.push(start?"start":"plan");
    return response(start?result:plan);
  });
  try{
    await click(button("Porównaj"));
    await choose(0,"exchange");
    await choose(1,"a");
    assert.ok(!box.querySelectorAll("select")[2].querySelector('option[value="a"]'));
    assert.ok(button("Sprawdź plan").disabled);
    await choose(2,"b");
    await click(button("Sprawdź plan"));
    assert.match(box.textContent!,/Wywołania z archiwum · 14/);
    await choose(0,"turing");
    assert.ok(!button("Uruchom lokalnie"));
    await choose(0,"live");
    assert.equal(box.querySelector<HTMLInputElement>("input")!.value,"64");
    await choose(0,"exchange");
    await click(button("Sprawdź plan"));
    await click(button("Uruchom lokalnie"));
    assert.deepEqual(posts,["plan","plan","start"]);
    assert.match(box.textContent!,/Alpha \/ Beta/);
    assert.match(box.textContent!,/Lepszy wynik pierwszego modelu/);
    assert.match(box.textContent!,/Odczyt i wykonanie/);
    assert.equal(box.querySelector("tbody tr")!.lastElementChild!.textContent,"0");
  }finally{await close();}
});

test("R10 OpenRouter subset preserves the quoted budget and never starts a completed study",async()=>{
  const digest="e".repeat(64);
  const posts:string[]=[];
  const {box,button,click,choose,close}=await setup(async(url,init)=>{
    const path=String(url);
    if(path.endsWith("/capabilities"))return response({...caps,comparisons:true});
    if(path.includes("/models/search?"))return response({...catalog,fetched_at:new Date().toISOString()});
    if(path.endsWith("/comparisons"))return response([]);
    assert.ok(path.endsWith("/studies/plan"));
    const request=JSON.parse(String(init?.body));
    posts.push(request.goal);
    assert.deepEqual(request,{goal:request.goal,local:"a",peer:"lab/a",backend:"openrouter",calls:request.goal==="channel"?90:68,usd:"0.01"});
    const complete=request.goal==="laws";
    return response({version:"study-v1",request,digest,decision:{recommendation:"descriptive",limitation:"remote_subset",metrics:[{key:"total",first:4,second:4}]},calls:complete?0:8,maximum_usd:complete?"0":"0.005",reused:complete?8:0,reason:complete?"complete":"ready"});
  });
  try{
    await click(button("Porównaj"));
    await choose(0,"channel");
    await choose(1,"a");
    await choose(2,"openrouter");
    const input=box.querySelector("input")!;
    await act(async()=>{input.value="lab/a";input.dispatchEvent(new dom.window.Event("input",{bubbles:true}));});
    await click(button("Sprawdź plan"));
    assert.ok(button("Zatwierdź koszt i uruchom"));
    await choose(0,"laws");
    assert.ok(!button("Zatwierdź koszt i uruchom"));
    await choose(2,"openrouter");
    await click(button("Sprawdź plan"));
    assert.deepEqual(posts,["channel","laws"]);
    assert.match(box.textContent!,/Cel pokryty/);
    assert.match(box.textContent!,/Porównanie opisowe bez rankingu/);
    assert.ok(!button("Zatwierdź koszt i uruchom"));
  }finally{await close();window.localStorage.removeItem("coop.w1.router.catalog.v1");}
});

test("R11 archive separates missing evidence and held cost",async()=>{
  const {box,button,click,close}=await setup(async(url)=>{
    const path=String(url);
    if(path.endsWith("/capabilities"))return response({...caps,comparisons:true});
    if(path.includes("/models/search?"))return response({...catalog,fetched_at:new Date().toISOString()});
    assert.ok(path.endsWith("/comparisons"));
    return response([{request:{local:"Qwen",peer:"GPT",goal:"cross",backend:"openrouter"},
      approval:"a".repeat(64),created:123,used:10,calls:14,reused:1,spent_usd:"0.00059",
      total_usd:"0.00061",holds:{Qwen:{"pool-C":"0.00013"}},
      decision:{recommendation:"descriptive",limitation:"cross",metrics:[{key:"cross_pool",first:null,second:1}]}}]);
  });
  try{
    await click(button("Porównaj"));
    assert.match(box.textContent!,/R11 · CSV/);
    assert.match(box.textContent!,/W1 · Pula—1/);
    assert.match(box.textContent!,/Łącznie · 0.00061 USD/);
    assert.match(box.textContent!,/Rezerwacja po HTTP 429 · Qwen · pool-C · 0.00013 USD/);
  }finally{await close();}
});

test("R12 reads archive on demand and distinguishes missing estimates",async()=>{
  let reads=0;
  const row={source:"Gemma",target:"Qwen",source_limit:192,limit:192,kind:"semantic",errors:5,paired:4,recovered:2,cost_usd:"0.004",per_recovery_usd:"0.002"};
  const {box,button,click,close}=await setup(async(url,init)=>{
    const path=String(url);
    if(path.endsWith("/capabilities"))return response({...caps,comparisons:true});
    if(path.includes("/models/search?"))return response({...catalog,fetched_at:new Date().toISOString()});
    if(path.endsWith("/comparisons"))return response([]);
    assert.ok(path.endsWith("/language/escalation"));
    assert.equal(init?.method??"GET","GET");
    reads++;
    return response({version:"r12-v1",digest:"b".repeat(64),excluded:3,format_only:[row],cascade:[{...row,target:"Qwen (192) → GPT-OSS (768)",limit:768}],rows:[row,{...row,kind:"technical",recovered:0,per_recovery_usd:null}]});
  });
  try{
    await click(button("Porównaj"));
    assert.equal(reads,0);
    await click(button("R12 · Oceń eskalację offline"));
    assert.equal(reads,1);
    assert.match(box.textContent!,/Wykluczone z analizy · 3/);
    assert.match(box.textContent!,/Gemma → Qwen/);
    assert.match(box.textContent!,/Symulacja W1/);
    assert.match(box.textContent!,/Tylko kontrola formatu/);
    assert.match(box.textContent!,/Poprawione \/ porównane · 2 \/ 4/);
    assert.match(box.textContent!,/Koszt jednej poprawy · 0.002 USD/);
    assert.match(box.textContent!,/Koszt jednej poprawy · —/);
    assert.ok(button("R12 · Eksport JSON"));
  }finally{await close();}
});

test("R13 reads on demand and binds approval to the chosen local model",async()=>{
  const digest="d".repeat(64);
  const actions:string[]=[];
  const {box,button,click,choose,close}=await setup(async(url,init)=>{
    const path=String(url);
    if(path.endsWith("/capabilities"))return response({...caps,comparisons:true});
    if(path.includes("/models/search?"))return response({...catalog,fetched_at:new Date().toISOString()});
    if(path.endsWith("/comparisons"))return response([]);
    assert.ok(path.includes("/language/validation"));
    actions.push(path.split("/").at(-1)!);
    if(path.endsWith("/validation"))return response({});
    assert.equal(init?.method,"POST");
    const start=path.endsWith("/start");
    assert.deepEqual(JSON.parse(String(init?.body)),start?{local:"a",digest}:{local:"a"});
    return response(start?{approval:digest,local_name:"Alpha",raw:2,final:4,spent_usd:"0.0001",used:1,repairs:1,missed:0,unnecessary:0,
      rows:["A","B","C","D"].map(role=>({role,case:"paired_workers_b",path:"Qwen",passed:true,seconds:0.1}))}
      :{digest,calls:6,local_calls:4,maximum_usd:"0.005"});
  });
  try{
    await click(button("Porównaj"));
    assert.deepEqual(actions,[]);
    await click(button("Ostatni wynik R13"));
    assert.ok(button("Wyceń R13").disabled);
    await choose(2,"a");
    await click(button("Wyceń R13"));
    assert.match(box.textContent!,/OpenRouter ≤ 6 · ≤ 0.005 USD/);
    await choose(2,"b");
    assert.ok(!button("R13 · Zatwierdź koszt i uruchom"));
    await choose(2,"a");
    await click(button("Wyceń R13"));
    await click(button("R13 · Zatwierdź koszt i uruchom"));
    assert.deepEqual(actions,["validation","plan","plan","start"]);
    assert.match(box.textContent!,/2\/4 → 4\/4/);
    assert.ok(button("R13 · Eksport JSON"));
  }finally{await close();}
});

test("R14 compares four strategies and reuses a complete report",async()=>{
  const digest="e".repeat(64);
  const report={approval:digest,local_name:"Alpha",spent_usd:"0.0004",used:1,
    strategies:["baseline","local","repair","escalate"].map((name,i)=>({name,passed:i+1,total:4,seconds:0.1,calls:i,usd:i===3?"0.0004":"0"})),
    rows:[{task:"parser",path:"Alpha → GPT",passed:true}]};
  let complete=false;
  const {box,button,click,choose,close}=await setup(async(url,init)=>{
    const path=String(url);
    if(path.endsWith("/capabilities"))return response({...caps,comparisons:true});
    if(path.includes("/models/search?"))return response({...catalog,fetched_at:new Date().toISOString()});
    if(path.endsWith("/comparisons"))return response([]);
    assert.ok(path.includes("/language/coding"));
    if(path.endsWith("/coding"))return response(complete?report:{});
    if(path.endsWith("/plan"))return response(complete?{report}:{digest,calls:4,local_calls:4,maximum_usd:"0.005"});
    assert.equal(complete,false);
    assert.deepEqual(JSON.parse(String(init?.body)),{local:"a",digest});
    complete=true;
    return response(report);
  });
  try{
    await click(button("Porównaj"));
    await click(button("Ostatni wynik R14"));
    await choose(3,"a");
    await click(button("Wyceń R14"));
    await click(button("R14 · Zatwierdź koszt i uruchom"));
    assert.match(box.textContent!,/Algorytm bez modelu · 1\/4/);
    assert.match(box.textContent!,/Warunkowa eskalacja · 4\/4/);
    assert.match(box.textContent!,/Alpha → GPT/);
    assert.ok(button("R14 · Eksport JSON"));
    await click(button("Wyceń R14"));
    assert.ok(!button("R14 · Zatwierdź koszt i uruchom"));
  }finally{await close();}
});

test("R15 shows automatic routing and boundary misses",async()=>{
  const digest="f".repeat(64);
  const report={approval:digest,local_name:"Alpha",spent_usd:"0.0004",used:1,
    final:2,missed:1,algorithm:1,local_calls:2,
    rows:[{task:"parser",path:"algorithm",passed:true},{task:"guard",path:"Alpha → GPT",passed:true},{task:"limit",path:"Alpha",passed:false}]};
  const {box,button,click,choose,close}=await setup(async(url,init)=>{
    const path=String(url);
    if(path.endsWith("/capabilities"))return response({...caps,comparisons:true});
    if(path.includes("/models/search?"))return response({...catalog,fetched_at:new Date().toISOString()});
    if(path.endsWith("/comparisons"))return response([]);
    assert.ok(path.includes("/language/routing"));
    if(path.endsWith("/routing"))return response({});
    if(path.endsWith("/plan"))return response({digest,calls:2,local_calls:2,maximum_usd:"0.005"});
    assert.deepEqual(JSON.parse(String(init?.body)),{local:"a",digest});
    return response(report);
  });
  try{
    await click(button("Porównaj"));
    await click(button("Ostatni wynik R15"));
    await choose(4,"a");
    await click(button("Wyceń R15"));
    await click(button("R15 · Zatwierdź koszt i uruchom"));
    assert.match(box.textContent!,/Zadania bez modelu · 1/);
    assert.match(box.textContent!,/Przeoczone błędy · 1/);
    assert.match(box.textContent!,/Alpha → GPT/);
    assert.ok(button("R15 · Eksport JSON"));
  }finally{await close();}
});

for(const [stage,pilot,index] of [["R16","direct",5],["R17","search",6],["R18","probe",7]] as const)
test(`${stage} runs locally, distinguishes partial checks and reuses the audited result`,async()=>{
  const digest="e".repeat(64);
  const report={version:stage.toLowerCase()+"-"+pilot+"-v1",approval:digest,local_name:"Alpha",spent_usd:"0",used:0,
    raw:1,final:2,repairs:1,missed:1,algorithm:1,local_calls:2,
    arms:stage==="R18"?[
      {limit:1,final:2,algorithm:1,local_calls:2,extra_probes:2,missed:1,rejected:0},
      {limit:2,final:3,algorithm:2,local_calls:1,extra_probes:3,missed:0,rejected:0},
    ]:undefined,
    rows:[{task:"bounds",path:"algorithm · accept",validation:"full",passed:true},
      {task:"flags",search:stage==="R17"?{total:10,initial:2,remaining:1,probe:[false,0,true]}:undefined,path:"local · repair",validation:"partial",passed:true},
      {task:"guard",comparison:stage==="R18"?[
        {limit:1,passed:false,remaining:2,probes:1,local:true},
        {limit:2,passed:true,remaining:1,probes:2,local:false},
      ]:undefined,path:"local · accept",validation:"partial",passed:false}]};
  let starts=0;
  const {box,button,click,choose,close}=await setup(async(url,init)=>{
    const path=String(url);
    if(path.endsWith("/capabilities"))return response({...caps,comparisons:true});
    if(path.includes("/models/search?"))return response({...catalog,fetched_at:new Date().toISOString()});
    if(path.endsWith("/comparisons"))return response([]);
    if(path.endsWith(`/language/${pilot}`))return response(starts?report:{});
    if(path.endsWith(`/language/${pilot}/plan`))return response(starts?{report}:{digest,calls:0,local_calls:stage==="R17"?2:0,maximum_usd:"0"});
    assert.ok(path.endsWith(`/language/${pilot}/start`));
    assert.deepEqual(JSON.parse(String(init?.body)),{local:"a",digest});
    starts++;
    return response(report);
  });
  try{
    await click(button("Porównaj"));
    await click(button(`Ostatni wynik ${stage}`));
    await choose(index,"a");
    await click(button(`Zaplanuj ${stage}`));
    await click(button(stage==="R16"?"R16 · Zapisz raport bez nowych wywołań":`${stage} · Uruchom lokalnie`));
    if(stage==="R18"){
      assert.match(box.textContent!,/Łączna liczba wywołań · 2/);
      assert.match(box.textContent!,/Limit dodatkowych testów · 2 — .* · 3\/3/);
      assert.match(box.textContent!,/Kandydaci · 2 · Model lokalny/);
      assert.match(box.textContent!,/Kandydaci · 1 · Algorytm bez modelu/);
    }else{
      assert.match(box.textContent!,/Zaliczone przed i po walidacji · 1\/3 → 2\/3/);
      assert.match(box.textContent!,/Naprawy formatu · 1/);
      assert.match(box.textContent!,/Walidacja częściowa/);
      assert.match(box.textContent!,/Walidacja pełna/);
    }
    assert.match(box.textContent!,/Przeoczone błędy · 1/);
    assert.ok(button(`${stage} · Eksport JSON`));
    await click(button(`Zaplanuj ${stage}`));
    assert.ok(!button(`${stage} · Uruchom lokalnie`));
    await click(button(`Ostatni wynik ${stage}`));
    if(stage==="R17")assert.match(box.textContent!,/Kandydaci · 10 → 2 · Dodatkowy test → 1/);
    assert.equal(starts,1);
  }finally{await close();}
});

for(const calls of [0,2])test(`R19 compares candidate pools and answer formats with ${calls} new calls`,async()=>{
  const digest="d".repeat(64);
  const report={version:"r19-pool-v1",approval:digest,local_name:"Alpha",spent_usd:"0",used:0,algorithm:1,local_calls:2,
    pools:[{policy:"base",solved:1,wrong:1,correct:0,expanded:0},{policy:"empty",solved:2,wrong:1,correct:1,expanded:1},
      {policy:"checked",solved:1,wrong:0,correct:1,expanded:2}],
    formats:[{format:"ops",calls:1,valid:0,passed:0,final:1,input_tokens:42,output_tokens:1},
      {format:"id",calls:1,valid:1,passed:1,final:2,input_tokens:81,output_tokens:2}],
    rows:[{task:"guard",policies:[{policy:"checked",remaining:2,expanded:true,passed:null}],
      answers:[{format:"ops",valid:false,passed:false},{format:"id",valid:true,passed:true}]},
      {task:"size",policies:[{policy:"checked",remaining:1,expanded:true,passed:true}],answers:[]}]};
  let starts=0;
  const {box,button,click,choose,close}=await setup(async(url,init)=>{
    const path=String(url);
    if(path.endsWith("/capabilities"))return response({...caps,comparisons:true});
    if(path.includes("/models/search?"))return response({...catalog,fetched_at:new Date().toISOString()});
    if(path.endsWith("/comparisons"))return response([]);
    if(path.endsWith("/language/pool"))return response(report);
    if(path.endsWith("/language/pool/plan"))return response(starts?{report}:{digest,calls:0,local_calls:calls,maximum_usd:"0"});
    assert.ok(path.endsWith("/language/pool/start"));
    assert.deepEqual(JSON.parse(String(init?.body)),{local:"a",digest});
    starts++;
    return response(report);
  });
  try{
    await click(button("Porównaj"));
    await choose(8,"a");
    await click(button("Zaplanuj R19"));
    await click(button("R19 · Uruchom lokalnie"));
    assert.match(box.textContent!,/Identyfikatory · Łącznie z algorytmem · 2\/2/);
    assert.match(box.textContent!,/Operatory · Błędny format/);
    assert.match(box.textContent!,/Rozszerzenia puli · 2/);
    assert.match(box.textContent!,/81 \/ 2/);
    assert.match(box.textContent!,/Brak rozstrzygnięcia/);
    assert.ok(button("R19 · Eksport JSON"));
    await click(button("Zaplanuj R19"));
    assert.ok(!button("R19 · Uruchom lokalnie"));
    await click(button("Ostatni wynik R19"));
    assert.equal(starts,1);
  }finally{await close();}
});

for(const calls of [0,4])test(`R20 compares order and labels with ${calls} new calls`,async()=>{
  const digest="d".repeat(64);
  const report={version:"r20-order-v1",approval:digest,local_name:"Alpha",spent_usd:"0",used:0,reused:2,local_calls:4,
    conditions:[{variant:"original",total:2,passed:1,valid:2,first:2,letter_a:2,same_pair:2},
      {variant:"position",total:2,passed:1,valid:2,first:0,letter_a:2,same_pair:2},
      {variant:"label",total:2,passed:0,valid:1,first:0,letter_a:1,same_pair:0}],
    rows:[{task:"name",answers:[{variant:"position",code:"A",pair:"and <",position:12,passed:false},
      {variant:"label",code:null,pair:null,position:null,passed:false}]}]};
  let starts=0;
  const {box,button,click,choose,close}=await setup(async(url,init)=>{
    const path=String(url);
    if(path.endsWith("/capabilities"))return response({...caps,comparisons:true});
    if(path.includes("/models/search?"))return response({...catalog,fetched_at:new Date().toISOString()});
    if(path.endsWith("/comparisons"))return response([]);
    if(path.endsWith("/language/order"))return response(report);
    if(path.endsWith("/language/order/plan"))return response(starts?{report}:{digest,calls:0,local_calls:calls,maximum_usd:"0"});
    assert.ok(path.endsWith("/language/order/start"));
    assert.deepEqual(JSON.parse(String(init?.body)),{local:"a",digest});
    starts++;
    return response(report);
  });
  try{
    await click(button("Porównaj"));
    await choose(9,"a");
    await click(button("Zaplanuj R20"));
    await click(button("R20 · Uruchom lokalnie"));
    assert.match(box.textContent!,/Archiwum R19 × 2/);
    assert.ok(box.textContent!.includes("Ta sama para co w R19 · 2/2"));
    assert.ok(box.textContent!.includes("Odwrócona kolejność · A → and < · Pozycja 12"));
    assert.ok(box.textContent!.includes("Przesunięte litery · Błędny format"));
    assert.ok(button("R20 · Eksport JSON"));
    await click(button("Zaplanuj R20"));
    assert.ok(!button("R20 · Uruchom lokalnie"));
    await click(button("Ostatni wynik R20"));
    assert.equal(starts,1);
  }finally{await close();}
});

test("R21 reads the archive without a model selection or start",async()=>{
  let reads=0;
  const {box,button,click,close}=await setup(async(url,init)=>{
    const path=String(url);
    if(path.endsWith("/capabilities"))return response({...caps,comparisons:true});
    if(path.includes("/models/search?"))return response({...catalog,fetched_at:new Date().toISOString()});
    if(path.endsWith("/comparisons"))return response([]);
    assert.ok(path.endsWith("/language/boundary"));
    assert.equal(init?.method??"GET","GET");
    return response(reads++?{version:"r21-boundary-v1",local_name:"Alpha",historical:0,
      rows:[{task:"stream_stop",stage:14,historical:false,arms:[{answer:"and >=",passed:true}]}],
      arms:[{limit:4,adaptive:true,correct:1,wrong:0,unresolved:0,probes:3}]}:{});
  });
  try{
    await click(button("Porównaj"));
    assert.equal(reads,0);
    await click(button("R21 · Podsumowanie offline"));
    assert.match(box.textContent!,/Brak spójnych raportów/);
    await click(button("R21 · Podsumowanie offline"));
    assert.match(box.textContent!,/stream_stop · × → and >= ✓/);
    assert.ok(button("R21 · Eksport JSON"));
  }finally{await close();}
});

test("Comparison deep link retries capabilities and rejects invalid dataset inventory",async()=>{
  window.location.hash="#research-compare";
  let reads=0;
  const {box,button,click,close}=await setup(async url=>{
    if(String(url).endsWith("/capabilities")){
      reads++;
      return reads===1?response({},504):response({...caps,comparisons:true,read_only:true});
    }
    return response(String(url).endsWith("/comparisons")?[]:{});
  });
  try{
    assert.match(box.textContent!,/request_timeout/);
    await click(button("Odśwież"));
    assert.equal(reads,2);
    assert.ok(button("Ostatni wynik R16"));
    await click(button("Raporty"));
    assert.match(box.textContent!,/nieprawidłowe dane/);
  }finally{window.location.hash="";await close();}
});
