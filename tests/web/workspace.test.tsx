import assert from "node:assert/strict";
import test from "node:test";
import { JSDOM } from "jsdom";
import { act } from "react";
import { createRoot } from "react-dom/client";
import CooperationLabPage from "../../web-next/page";
import metadata from "../contracts/capabilities.json";
import type { LabEvent, Run } from "../../web-next/lib/protocol";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://localhost:3300/cooperation-lab" });
for (const [name, value] of Object.entries({window:dom.window,document:dom.window.document,localStorage:dom.window.localStorage,IS_REACT_ACT_ENVIRONMENT:true})) {
  Object.defineProperty(globalThis, name, {value,configurable:true});
}
class Stream {
  static CLOSED = 2;
  static instances: Stream[] = [];
  readyState = 1;
  listeners = new Map<string, EventListener>();
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  closed = false;
  constructor(readonly url: string) { Stream.instances.push(this); }
  addEventListener(kind: string, listener: EventListener) { this.listeners.set(kind, listener); }
  close() { this.closed = true; this.readyState = 2; }
  emit(event: LabEvent) { this.listeners.get(event.kind)?.({data:JSON.stringify(event)} as unknown as Event); }
}
Object.defineProperty(globalThis,"EventSource",{value:Stream,configurable:true});
const caps = { ...metadata, ready:true,state:"ready",models:metadata.models.map((model)=>({...model,qualified:true})) };
const aRun = (status = "running"): Run => ({id:"r1",status,created:1,last_seq:0,bytes:1,config:{model_id:"rwkv7-g1d-0.4b"}});
const response = (body: unknown, status=200) => ({ok:status<400,status,json:async()=>body}) as Response;
const settle = () => act(async () => { await new Promise((resolve)=>setImmediate(resolve)); });
const findButton = (root: Element, text: string) => [...root.querySelectorAll("button")].find((b)=>b.textContent===text)!;

test("workspace has no automatic generation, double start uses one request, SSE deduplicates and STOP keeps a stable control group", async()=>{
  const oldFetch=globalThis.fetch;
  const calls: {url:string;init?:RequestInit}[]=[];
  localStorage.clear(); Stream.instances=[];
  let current: Run | null=null;
  globalThis.fetch=async(url,init)=>{
    const path=new URL(String(url),"http://localhost:3300").pathname;
    calls.push({url:String(url),init});
    if(path.endsWith("/capabilities")) return response(caps);
    if(init?.method==="POST" && path.endsWith("/runs")) { current=aRun("created"); return response({run:current,created:true},202); }
    if(init?.method==="POST" && path.endsWith("/cancel")) { current=aRun("cancelling"); return response({run:current},202); }
    if(path.endsWith("/events")) return response({events:[],last_seq:0,resync:false});
    if(path.endsWith("/runs/r1")) return response({run:current});
    return response({runs:current?[current]:[]});
  };
  const box=document.createElement("div"); document.body.append(box);
  const root=createRoot(box);
  try {
    await act(async()=>root.render(<CooperationLabPage/>)); await settle();
    assert.equal(box.querySelectorAll("h1").length,1);
    assert.ok(box.querySelector(".page-heading h1"));
    const tablist=box.querySelector('[role="tablist"]')!;
    assert.equal(tablist.querySelectorAll('[role="tab"]').length,3);
    for (const tab of tablist.querySelectorAll('[role="tab"]')) {
      assert.ok(box.querySelector(`#${tab.getAttribute("aria-controls")}`));
    }
    assert.ok(box.querySelector(".page-heading")!.compareDocumentPosition(tablist) & dom.window.Node.DOCUMENT_POSITION_FOLLOWING);
    assert.equal(box.querySelector('[role="tab"][aria-selected="true"] .coop-long')?.textContent,"Rozmowa i serie");
    assert.equal(box.querySelector('[role="tab"][aria-selected="true"] .coop-short')?.textContent,"Rozmowy");
    assert.equal(box.querySelector(".coop-header h2")?.textContent,"Rozmowa i serie");
    const conversationTab=box.querySelector('[role="tab"][aria-selected="true"]')!;
    await act(async()=>{conversationTab.dispatchEvent(new dom.window.KeyboardEvent("keydown",{key:"ArrowRight",bubbles:true}));});await settle();
    assert.equal(box.querySelector('[role="tab"][aria-selected="true"] .coop-long')?.textContent,"Gry i strategie");
    assert.equal(box.querySelector('[role="tab"][aria-selected="true"] .coop-short')?.textContent,"Gry");
    assert.equal(box.querySelectorAll("h1").length,1);
    const evaluationTab=box.querySelector('[role="tab"][aria-selected="true"]')!;
    await act(async()=>{evaluationTab.dispatchEvent(new dom.window.KeyboardEvent("keydown",{key:"ArrowLeft",bubbles:true}));});await settle();
    assert.equal(box.querySelector('[role="tab"][aria-selected="true"] .coop-long')?.textContent,"Rozmowa i serie");
    assert.equal(box.querySelector('[role="tab"][aria-selected="true"] .coop-short')?.textContent,"Rozmowy");
    assert.equal(calls.filter((c)=>c.init?.method==="POST").length,0);
    const languageSelect=[...box.querySelectorAll("select")].find(s=>s.parentElement?.textContent?.startsWith("Język rozmowy modeli"))!;
    assert.equal(languageSelect.value,"pl");
    assert.match(box.textContent??"",/Rozdzielone informacje/);
    await act(async()=>{languageSelect.value="en";languageSelect.dispatchEvent(new dom.window.Event("change",{bubbles:true}));});
    const start=findButton(box,"Rozpocznij eksperyment"); assert.equal(start.disabled,false);
    await act(async()=>{start.click();start.click();}); await settle();
    const posts=calls.filter((c)=>c.init?.method==="POST" && c.url.endsWith("/runs"));
    assert.equal(posts.length,1); assert.ok((posts[0].init?.headers as Record<string,string>)["Idempotency-Key"]);
    assert.equal(JSON.parse(String(posts[0].init?.body)).communication_language,"en");
    assert.equal(Stream.instances.length,1);
    const stream=Stream.instances[0]; assert.match(stream.url,/after=0/);
    const first:LabEvent={run_id:"r1",seq:1,kind:"message",timestamp:1,payload:{sender:"A",recipient:"B",kind:"proposal",content:"I can collect facts."}};
    const second:LabEvent={...first,seq:2,payload:{sender:"B",recipient:"A",kind:"message",content:"I received your proposal."}};
    await act(async()=>{stream.onopen?.();stream.emit(first);stream.emit(first);stream.emit(second);});
    assert.equal(box.querySelectorAll("ol li").length,2);
    assert.match(box.textContent??"",/I received your proposal/);
    const stop=findButton(box,"Zatrzymaj"); const controls=stop.parentElement;
    await act(async()=>stop.click());
    assert.equal(calls.filter((c)=>c.url.endsWith("/cancel")).length,1);
    assert.equal(stop.parentElement,controls); assert.match(box.textContent??"",/Zatrzymywanie obliczeń/);
    await act(async()=>stream.emit({run_id:"r1",seq:3,kind:"end",timestamp:2,payload:{status:"cancelled"}}));
    await act(async()=>stream.emit({run_id:"r1",seq:1,kind:"run",timestamp:1,payload:{status:"running"}}));
    assert.equal(stream.closed,true); assert.equal(stop.disabled,true);
    assert.equal(findButton(box,"Rozpocznij eksperyment").disabled,false);
  } finally { await act(async()=>root.unmount());box.remove();globalThis.fetch=oldFetch; }
});

test("reloaded selected run replays persisted events; disconnect never cancels computation",async()=>{
  const oldFetch=globalThis.fetch;const calls:string[]=[];Stream.instances=[];
  localStorage.setItem("cooperation-lab.run","r1");
  const event:LabEvent={run_id:"r1",seq:1,kind:"message",timestamp:1,payload:{sender:"A",recipient:"B",content:"Saved message",kind:"message"}};
  globalThis.fetch=async(url,init)=>{
    calls.push((init?.method??"GET")+" "+String(url));
    if(String(url).endsWith("/capabilities"))return response(caps);
    if(String(url).includes("/events"))return response({events:[event],last_seq:1});
    if(String(url).endsWith("/runs/r1"))return response({run:aRun()});
    return response({runs:[aRun()]});
  };
  const box=document.createElement("div");document.body.append(box);const root=createRoot(box);
  try {
    await act(async()=>root.render(<CooperationLabPage/>));await settle();
    assert.match(box.textContent??"",/Saved message/);assert.match(Stream.instances[0].url,/after=1/);
    await act(async()=>{const stream=Stream.instances[0];stream.onerror?.();stream.onerror?.();stream.onerror?.();});
    assert.match(box.textContent??"",/Połączenie przerwane/);
    assert.equal(findButton(box,"Zatrzymaj").disabled,false);
    assert.ok(calls.every((c)=>c.startsWith("GET ")));
    await act(async()=>findButton(box,"Odśwież").click());await settle();
    assert.equal(Stream.instances.length,2);
    await act(async()=>{const stream=Stream.instances[1];stream.onerror?.();stream.onerror?.();stream.onerror?.();});
    assert.match(box.textContent??"",/Połączenie przerwane/);
    await act(async()=>findButton(box,"Połącz ponownie").click());await settle();
    assert.equal(Stream.instances.length,3);assert.equal(box.querySelectorAll("ol li").length,1);
  }finally{await act(async()=>root.unmount());box.remove();globalThis.fetch=oldFetch;localStorage.clear();}
});

test("LAN history renders summaries without replay, SSE, export or mutation controls",async()=>{
  const old=globalThis.fetch;
  const calls:string[]=[];
  Stream.instances=[];
  globalThis.fetch=async url=>{
    calls.push(String(url));
    return response(String(url).endsWith("/capabilities")?
      {...caps,ready:false,read_only:true,models:[],scenarios:[],modes:[]}:
      {runs:[aRun(),{...aRun("completed"),id:"r2"}]});
  };
  const box=document.createElement("div");const root=createRoot(box);
  try{
    await act(async()=>root.render(<CooperationLabPage/>));await settle();
    assert.match(box.textContent??"",/Tylko podgląd historii/);
    assert.equal(box.querySelectorAll("li").length,2);
    assert.equal(box.querySelectorAll("#coop-panel-conversation button").length,1);
    assert.equal(calls.length,2);
    assert.equal(Stream.instances.length,0);
  }finally{await act(async()=>root.unmount());globalThis.fetch=old;}
});

test("failed discovery and invalid server data remain visible without starting a model",async()=>{
  const oldFetch=globalThis.fetch;localStorage.clear();
  globalThis.fetch=async()=>response({unexpected:"shape"});
  const box=document.createElement("div");const root=createRoot(box);
  try{
    await act(async()=>root.render(<CooperationLabPage/>));await settle();
    assert.equal(box.querySelector('output.coop-notice')?.textContent?.trim(), "Otrzymano nieprawidłowe dane z laboratorium.");
    assert.equal(box.querySelector("details code")?.textContent, "invalid_response");
    assert.equal(findButton(box,"Rozpocznij eksperyment").disabled,true);
    globalThis.fetch=async()=>{throw new Error("network");};
    await act(async()=>findButton(box,"Odśwież").click());await settle();
    assert.equal(box.querySelector('output.coop-notice')?.textContent?.trim(), "Brak połączenia z laboratorium.");
    assert.equal(box.querySelector("details code")?.textContent, "connection_unavailable");
    for (const [fetcher,code,message] of [
      [async()=>{throw new DOMException("timeout","TimeoutError");},"request_timeout","Upłynął czas"],
      [async()=>response({detail:{reason_code:"PERMISSION_DENIED"}},403),"permission_denied","Polityka hosta"],
      [async()=>new Response("<html>error</html>"),"invalid_response","nieprawidłowe dane"],
    ] as const){
      globalThis.fetch=fetcher;
      await act(async()=>findButton(box,"Odśwież").click());await settle();
      assert.equal(box.querySelector("details code")?.textContent,code);
      assert.ok(box.querySelector("output.coop-notice")?.textContent?.includes(message));
    }
  }finally{await act(async()=>root.unmount());globalThis.fetch=oldFetch;}
});


test("readiness reasons and unknown errors share one fixed notice slot and preserve stable diagnostic codes", async () => {
  const oldFetch = globalThis.fetch;
  localStorage.clear();
  let reason = "runtime_admission_disabled";
  globalThis.fetch = async (url, init) => {
    assert.ok(!init?.method || init.method === "GET");
    return String(url).endsWith("/capabilities")
      ? response({...caps, ready:false, state:"not_ready", reason_code:reason})
      : response({runs:[]});
  };
  const box = document.createElement("div"); document.body.append(box);
  const root = createRoot(box);
  try {
    await act(async () => root.render(<CooperationLabPage/>)); await settle();
    const notice = box.querySelector('output.coop-notice')!;
    const controls = findButton(box, "Zatrzymaj").parentElement;
    assert.match(notice.className, /h-5/);
    assert.equal(notice.textContent?.trim(), "Współdzielona kontrola zasobów jest wyłączona.");
    assert.equal(box.querySelector("details code")?.textContent, reason);
    assert.equal(findButton(box, "Rozpocznij eksperyment").disabled, true);
    for (const [next, translated] of [
      ["module_disabled", "Laboratorium jest wyłączone."],
      ["future_backend_code", "Nie udało się wykonać operacji."],
    ]) {
      reason = next;
      await act(async () => findButton(box, "Odśwież").click()); await settle();
      assert.equal(box.querySelector('output.coop-notice'), notice);
      assert.equal(notice.textContent?.trim(), translated);
      assert.equal(box.querySelector("details code")?.textContent, next);
      assert.equal(findButton(box, "Zatrzymaj").parentElement, controls);
    }
  } finally {
    await act(async () => root.unmount()); box.remove(); globalThis.fetch = oldFetch; localStorage.clear();
  }
});


test("selected Qwen history shows its actual immutable settings and module styles work without host Tailwind", async () => {
  const oldFetch = globalThis.fetch;
  localStorage.clear(); Stream.instances = [];
  localStorage.setItem("cooperation-lab.run", "qwen-history");
  const selected: Run = {id:"qwen-history", status:"running", created:1,last_seq:0,bytes:1,
    config:{model:{model_id:"qwen3-4b-control"},scenario_id:"correction",mode:"no_contact",seed:17,budgets:{max_turns:4,max_new_tokens:32}}};
  globalThis.fetch = async (url, init) => {
    assert.ok(!init?.method || init.method === "GET");
    const path = new URL(String(url),"http://localhost:3300").pathname;
    if (path.endsWith("/capabilities")) return response(caps);
    if (path.endsWith("/events")) return response({events:[]});
    if (path.endsWith("/runs/qwen-history")) return response({run:selected});
    return response({runs:[selected]});
  };
  const box = document.createElement("div"); document.body.append(box); const root = createRoot(box);
  try {
    await act(async () => root.render(<CooperationLabPage/>)); await settle();
    const settings = box.querySelector<HTMLFieldSetElement>("fieldset.coop-settings")!;
    assert.equal(settings.disabled,true);
    assert.deepEqual([...settings.querySelectorAll("select")].map((select) => select.value),["correction","no_contact","ollama","qwen3-4b-control","en"]);
    assert.deepEqual([...settings.querySelectorAll("input")].map((input) => input.value),["4","32","17"]);
    const view = box.querySelector<HTMLElement>(".coop-workspace")!;
    const body = box.querySelector<HTMLElement>(".coop-body")!;
    assert.equal(dom.window.getComputedStyle(view).display,"flex");
    assert.equal(dom.window.getComputedStyle(view).overflowY,"auto");
    assert.equal(dom.window.getComputedStyle(body).overflowY,"auto");
    assert.equal(dom.window.getComputedStyle(findButton(box,"Rozpocznij eksperyment")).backgroundColor,"rgb(6, 95, 70)");
    assert.equal(dom.window.getComputedStyle(findButton(box,"Zatrzymaj")).backgroundColor,"rgb(159, 18, 57)");
    assert.equal(view.style.getPropertyValue("--coop-top"),"0px");
  } finally {
    await act(async () => root.unmount()); box.remove(); globalThis.fetch=oldFetch; localStorage.clear();
  }
});


test("switching Qwen history to RWKV replaces the model with its dotted immutable ID", async () => {
  const oldFetch = globalThis.fetch;
  localStorage.clear(); Stream.instances = [];
  localStorage.setItem("cooperation-lab.run", "qwen-history");
  const saved = (id:string, model:string, turns:number, tokens:number, seed:number):Run => ({id,status:"completed",created:1,last_seq:0,bytes:1,
    config:{model:{model_id:model},scenario_id:"split_facts",mode:"dialog",seed,budgets:{max_turns:turns,max_new_tokens:tokens}}});
  const qwen = saved("qwen-history","qwen3-4b-control",4,32,17);
  const rwkv = saved("rwkv-history","rwkv7-g1d-0.4b",2,16,3);
  globalThis.fetch = async (url, init) => {
    assert.ok(!init?.method || init.method === "GET");
    const path = new URL(String(url),"http://localhost:3300").pathname;
    if (path.endsWith("/capabilities")) return response(caps);
    if (path.endsWith("/events")) return response({events:[]});
    if (path.endsWith("/runs/qwen-history")) return response({run:qwen});
    if (path.endsWith("/runs/rwkv-history")) return response({run:rwkv});
    return response({runs:[qwen,rwkv]});
  };
  const box = document.createElement("div"); document.body.append(box); const root = createRoot(box);
  try {
    await act(async () => root.render(<CooperationLabPage/>)); await settle();
    const settings = box.querySelector<HTMLFieldSetElement>("fieldset.coop-settings")!;
    const model = [...settings.querySelectorAll("select")].find(select=>select.parentElement?.textContent?.startsWith("Model"))!;
    assert.equal(model.value,"qwen3-4b-control");
    const history = [...box.querySelectorAll("select")].find((select) => select.parentElement?.textContent?.startsWith("Historia prób"))!;
    assert.equal(history.disabled,false);
    await act(async () => {history.value="rwkv-history"; history.dispatchEvent(new dom.window.Event("change",{bubbles:true}));}); await settle();
    assert.equal(history.value,"rwkv-history");
    assert.equal(model.value,"rwkv7-g1d-0.4b");
    assert.deepEqual([...settings.querySelectorAll("input")].map((input) => input.value),["2","16","3"]);
  } finally {
    await act(async () => root.unmount()); box.remove(); globalThis.fetch=oldFetch; localStorage.clear();
  }
});


test("tic-tac-toe selects dialog and nine moves and live game events update the board",async()=>{
 const old=globalThis.fetch;localStorage.clear();Stream.instances=[];
 const game:Run={...aRun(),config:{model_id:"rwkv7-g1d-0.4b",scenario_id:"tic_tac_toe",mode:"dialog",communication_language:"pl",budgets:{max_turns:9,max_new_tokens:128}}};
 let posted:Record<string,unknown>|null=null;
 globalThis.fetch=async(url,init)=>{
  const path=new URL(String(url),"http://localhost").pathname;
  if(path.endsWith("/capabilities"))return response(caps);
  if(init?.method==="POST"&&path.endsWith("/runs")){posted=JSON.parse(String(init.body));return response({run:game,created:true},202);}
  if(path.endsWith("/events"))return response({events:[],last_seq:0});
  if(path.endsWith("/runs/r1"))return response({run:game});
  return response({runs:[]});
 };
 const box=document.createElement("div");document.body.append(box);const root=createRoot(box);
 try{
  await act(async()=>root.render(<CooperationLabPage/>));await settle();
  const selector=[...box.querySelectorAll("select")].find(s=>s.parentElement?.textContent?.startsWith("Scenariusz"))!;
  const variants=[...box.querySelectorAll("select")].find(s=>s.parentElement?.textContent?.startsWith("Wariant"))!;
  await act(async()=>{selector.value="peer_review";selector.dispatchEvent(new dom.window.Event("change",{bubbles:true}));});
  assert.equal(selector.value,"peer_review");
  assert.equal(variants.value,"operator_review");assert.equal(variants.options.length,1);assert.equal(variants.disabled,true);
  assert.ok([...selector.options].some(option=>option.value==="tic_tac_toe"));
  await act(async()=>{selector.value="operator_conversation";selector.dispatchEvent(new dom.window.Event("change",{bubbles:true}));});
  assert.equal(variants.value,"operator_chat");
  await act(async()=>{selector.value="split_facts";selector.dispatchEvent(new dom.window.Event("change",{bubbles:true}));});
  assert.equal(variants.value,"dialog_encouraged");
  await act(async()=>{selector.value="tic_tac_toe";selector.dispatchEvent(new dom.window.Event("change",{bubbles:true}));});
  const mode=[...box.querySelectorAll("select")].find(s=>s.parentElement?.textContent?.startsWith("Wariant"))!;
  assert.equal(mode.value,"dialog");assert.equal(mode.options.length,5);assert.equal(mode.options[0].textContent,"Gra naprzemienna");
  assert.equal(mode.options[1].textContent,"Gra, aby wygrać");
  await act(async()=>{mode.value="game_competitive";mode.dispatchEvent(new dom.window.Event("change",{bubbles:true}));});
  const turns=box.querySelector<HTMLInputElement>('input[type="number"]')!;
  assert.equal(turns.value,"9");assert.equal(turns.max,"9");assert.equal(posted,null);
  assert.equal(box.querySelectorAll(".coop-game-board tbody td").length,9);
  await act(async()=>findButton(box,"Rozpocznij eksperyment").click());await settle();
  assert.equal((posted as unknown as Record<string,unknown>).scenario_id,"tic_tac_toe");
  assert.equal((posted as unknown as Record<string,unknown>).mode,"game_competitive");
  assert.equal((posted as unknown as Record<string,unknown>).max_turns,9);
  assert.ok(Stream.instances[0].listeners.has("game"));
  await act(async()=>Stream.instances[0].emit({run_id:"r1",seq:1,kind:"game",timestamp:1,payload:{board:["X","X","X","O","O","","","",""],winner:"A",finished:true,draw:false,next_player:null}}));
  assert.match(box.querySelector(".coop-game-state")?.textContent??"",/Wygrywa: A/);
  assert.equal(box.querySelector('[aria-label="A1"]')?.textContent,"X");
 }finally{await act(async()=>root.unmount());box.remove();globalThis.fetch=old;localStorage.clear();}
});


test("game series controls submit count and memory policy without changing other scenarios",async()=>{
 const old=globalThis.fetch;localStorage.clear();Stream.instances=[];
 let body:Record<string,unknown>|null=null;
 globalThis.fetch=async(url,init)=>{
  const path=new URL(String(url),"http://localhost").pathname;
  if(path.endsWith("/capabilities"))return response(caps);
  if(init?.method==="POST") {body=JSON.parse(String(init.body));return response({run:aRun("completed"),created:true},202);}
  if(path.endsWith("/events"))return response({events:[]});
  if(path.endsWith("/runs/r1"))return response({run:aRun("completed")});
  return response({runs:[]});
 };
 const box=document.createElement("div");document.body.append(box);const root=createRoot(box);
 try{
  await act(async()=>root.render(<CooperationLabPage/>));await settle();
  assert.ok(!box.textContent?.includes("Liczba gier"));
  const scenario=[...box.querySelectorAll("select")].find(s=>s.parentElement?.textContent?.startsWith("Scenariusz"))!;
  await act(async()=>{scenario.value="tic_tac_toe";scenario.dispatchEvent(new dom.window.Event("change",{bubbles:true}));});
  const count=[...box.querySelectorAll("input")].find(i=>i.parentElement?.textContent?.startsWith("Liczba gier"))!;
  assert.equal(count.min,"1");assert.equal(count.max,"10");
  const set=Object.getOwnPropertyDescriptor(dom.window.HTMLInputElement.prototype,"value")!.set!;
  await act(async()=>{set.call(count,"2");count.dispatchEvent(new dom.window.Event("input",{bubbles:true}));});
  const memory=box.querySelector('input[type="checkbox"]')! as HTMLInputElement;
  assert.equal(memory.disabled,false);assert.equal(memory.checked,true);
  await act(async()=>memory.click());
  await act(async()=>findButton(box,"Rozpocznij eksperyment").click());await settle();
  assert.equal(body?.["game_count"],2);assert.equal(body?.["remember_games"],false);
 }finally{await act(async()=>root.unmount());box.remove();globalThis.fetch=old;localStorage.clear();}
});


test("conversation reflection variant starts from the existing form and streams notes beside the board",async()=>{
 const old=globalThis.fetch;localStorage.clear();Stream.instances=[];
 let posted:Record<string,unknown>|null=null;
 const game:Run={...aRun(),config:{scenario_id:"tic_tac_toe",mode:"game_reflection",game_count:3,remember_games:true,communication_language:"pl",budgets:{max_turns:9,max_new_tokens:128}}};
 globalThis.fetch=async(url,init)=>{
  const path=new URL(String(url),"http://localhost").pathname;
  if(path.endsWith("/capabilities"))return response(caps);
  if(init?.method==="POST"&&path.endsWith("/runs")){posted=JSON.parse(String(init.body));return response({run:game,created:true},202);}
  if(path.endsWith("/events"))return response({events:[],last_seq:0});
  if(path.endsWith("/runs/r1"))return response({run:game});
  return response({runs:[]});
 };
 const box=document.createElement("div");document.body.append(box);const root=createRoot(box);
 const pick=(label:string)=>[...box.querySelectorAll("select")].find(n=>n.parentElement?.textContent?.startsWith(label))!;
 try{
  await act(async()=>root.render(<CooperationLabPage/>));await settle();
  await act(async()=>{const n=pick("Scenariusz");n.value="tic_tac_toe";n.dispatchEvent(new dom.window.Event("change",{bubbles:true}));});
  assert.deepEqual([...pick("Wariant").options].slice(2).map(o=>o.textContent),["Samodzielna strategia","Strategia z refleksją","Strategia ze wsparciem solvera"]);
  for(const mode of ["game_strategic","game_assisted"]){
    await act(async()=>{const n=pick("Wariant");n.value=mode;n.dispatchEvent(new dom.window.Event("change",{bubbles:true}));});
    assert.match(box.textContent??"",/Pamięć obejmuje tylko wyniki poprzednich partii/);
    assert.doesNotMatch(box.textContent??"",/Pamięć: ruchy i wyniki/);
  }
  await act(async()=>{const n=pick("Wariant");n.value="game_reflection";n.dispatchEvent(new dom.window.Event("change",{bubbles:true}));});
  const count=[...box.querySelectorAll<HTMLInputElement>('input[type="number"]')].find(n=>n.parentElement?.textContent?.startsWith("Liczba gier"))!;
  assert.equal(count.value,"3");assert.equal(count.min,"2");
  const memory=[...box.querySelectorAll<HTMLInputElement>('input[type="checkbox"]')].find(n=>n.parentElement?.textContent?.includes("Pamięć poprzednich gier"))!;
  assert.equal(memory.checked,true);assert.equal(memory.disabled,true);assert.equal(posted,null);
  assert.match(box.textContent??"",/Pamięć jest wymagana w tym wariancie/);
  assert.doesNotMatch(box.textContent??"",/Wyłącz, aby porównać/);
  assert.equal(pick("Pamięć refleksji").value,"rule_only");
  await act(async()=>{const n=pick("Pamięć refleksji");n.value="grounded_example";n.dispatchEvent(new dom.window.Event("change",{bubbles:true}));});
  assert.equal(posted,null);
  await act(async()=>findButton(box,"Rozpocznij eksperyment").click());await settle();
  assert.equal((posted as unknown as Record<string,unknown>).mode,"game_reflection");
  assert.equal((posted as unknown as Record<string,unknown>).game_count,3);
  assert.equal((posted as unknown as Record<string,unknown>).reflection_max_new_tokens,128);
  assert.equal((posted as unknown as Record<string,unknown>).reflection_context,"grounded_example");
  const stream=Stream.instances[0];assert.ok(stream.listeners.has("reflection"));
  await act(async()=>stream.emit({run_id:"r1",seq:1,kind:"game",timestamp:1,payload:{board:["X","","","","O","","","",""],moves:2,next_player:"A",strategy:{model_moves:2,worse_moves:1,missed_wins:0,solver_interventions:0,result_scope:"model"}}}));
  await act(async()=>stream.emit({run_id:"r1",seq:2,kind:"reflection",timestamp:2,payload:{player:"B",content:"Następnym razem zablokuję wygraną.",game_number:1,feedback:{lessons:[{model_action:{square:"B3"},better_action:{square:"A3"}}]}}}));
  await act(async()=>stream.emit({run_id:"r1",seq:3,kind:"message",timestamp:3,payload:{sender:"A",recipient:"B",kind:"message",content:"OLD-GAME-ONLY",game_number:1,delivered_to:["B"]}}));
  await act(async()=>stream.emit({run_id:"r1",seq:4,kind:"game",timestamp:4,payload:{board:["X","","","","","","","",""],moves:1,next_player:"B",series:{number:2,total:3,remember_games:true,results:[{number:1,winner:"A",draw:false,moves:["A:A1","B:B1","A:A2","B:B2","A:A3"]}]},strategy:{model_moves:6,worse_moves:1,missed_wins:0,solver_interventions:0,result_scope:"model"}}}));
  await act(async()=>stream.emit({run_id:"r1",seq:5,kind:"message",timestamp:5,payload:{sender:"A",recipient:"B",kind:"message",content:"CURRENT-GAME-ONLY",delivered_to:["B"]}}));
  const left=box.querySelector(".coop-main > .coop-column")!;
  const right=box.querySelector(".coop-main > aside")!;
  assert.match(left.textContent??"",/CURRENT-GAME-ONLY/);
  assert.doesNotMatch(left.textContent??"",/OLD-GAME-ONLY|Następnym razem zablokuję/);
  assert.doesNotMatch(right.textContent??"",/OLD-GAME-ONLY/);
  assert.doesNotMatch(left.textContent??"",/Pogorszenia pozycji/);
  assert.equal(right.querySelector(".coop-game-metrics tr:nth-child(2) td")?.textContent,"1");
  assert.doesNotMatch(right.textContent??"",/CURRENT-GAME-ONLY/);
  assert.ok(right.querySelector(".coop-history"));
  assert.ok(!left.querySelector('[aria-label="Wyniki serii"]'));
  assert.ok(right.querySelector('[aria-label="Propozycje organizacji"]')!.compareDocumentPosition(right.querySelector('[aria-label="Wyniki serii"]')!)&dom.window.Node.DOCUMENT_POSITION_FOLLOWING);
  await act(async()=>stream.emit({run_id:"r1",seq:6,kind:"reflection",timestamp:6,payload:{player:"B",content:"CURRENT-NOTE",game_number:2,feedback:{lessons:[{model_action:{square:"B3"},better_action:{square:"A3"}}]}}}));
  await act(async()=>stream.emit({run_id:"r1",seq:7,kind:"game",timestamp:7,payload:{board:["X","X","X","O","O","","","",""],finished:true,winner:"A",draw:false,moves:5,series:{number:2,total:3,remember_games:true,results:[{number:1,winner:"A",draw:false,moves:["A:A1"]},{number:2,winner:"A",draw:false,moves:["A:A1","B:B1","A:A2","B:B2","A:A3"]}]}}}));
  assert.match(left.textContent??"",/CURRENT-GAME-ONLY/);
  assert.match(left.textContent??"",/CURRENT-NOTE/);
  assert.match(left.textContent??"",/Lepszy ruch: A3/);
  assert.doesNotMatch(right.textContent??"",/CURRENT-GAME-ONLY|CURRENT-NOTE/);
  assert.equal(right.querySelectorAll(".coop-game-results-table tbody tr").length,2);
  assert.ok(!right.querySelector(".coop-messages"));
  assert.ok(!right.querySelector(".coop-game-results details"));
  assert.equal(box.querySelector('[aria-label="A1"]')?.textContent,"X");
 }finally{await act(async()=>root.unmount());box.remove();globalThis.fetch=old;localStorage.clear();}
});
