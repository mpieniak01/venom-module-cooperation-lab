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
    await click(button("Wyniki OpenRouter"));
    assert.ok(!calls.some(path=>path.endsWith("/evidence")));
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
    return response(String(url).endsWith("/runs/r")?saved:{...caps,read_only:true,ready:false,runs:[saved]});
  });
  try {
    await click(box.querySelector<HTMLButtonElement>(".w1-entry")!);
    assert.ok(button("Eksport JSON"));
    assert.match(box.querySelector(".w1-entry")?.textContent??"",/Gemma/);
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
    await click(button("Hipotezy H1–H7"));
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
    await click(button("Wyniki OpenRouter"));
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
    await click(button("Wyniki OpenRouter"));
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
    await click(button("Wyniki OpenRouter"));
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
    await click(button("Wyniki OpenRouter"));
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
    await click(button("Wyniki OpenRouter"));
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
    await click(button("Wyniki OpenRouter"));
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
    await click(button("Wyniki OpenRouter"));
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
    if(init?.method==="POST")return ++attempts===1?response({},503):pending;
    if(path.includes("/models/search?"))return response({...catalog,fetched_at:new Date().toISOString()});
    return response(caps);
  });
  try {
    await click(button("Wyniki OpenRouter"));
    await click(box.querySelector<HTMLButtonElement>(".coop-remote-grid button")!);
    await click(button("Wyceń brakujące próby"));
    await click(button("Zatwierdź koszt i wznów W1"));
    assert.ok(received);
    await click(button("Wyceń brakujące próby"));
    await click(button("Zatwierdź koszt i wznów W1"));
    await act(async()=>deliver(response({...evidence,resumable:false})));
    assert.ok(button("Odśwież").disabled);
    await click(button("STOP"));
    assert.ok(stopped.endsWith("/w1-interrupted/stop"));
  }finally{finish(response({}));await close();}
});
