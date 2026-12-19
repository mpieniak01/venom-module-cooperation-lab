import { reasonLabel, texts } from "./i18n";
import {useEffect,useId,useState} from "react";
import {failureCode,request,routerModels} from "./api";
import {label,type Labels} from "./language-i18n";

type Model={id:string;name:string;input_price_per_million:string|null;output_price_per_million:string|null};
type Catalog={models:Model[];at:number};
type Page={models:Model[];fetched_at:string;next_offset:number|null;total:number};
type Result={status:string;requests:number;planned:number;passed:number;format_errors:number;cost_usd:string;issue?:string};
export type ResumeCampaign={campaign_id:string;models:string[];planned:number;requests:number;issue:string|null;resumable:boolean};
type Plan={
  plan_hash:string;max_usd:string;requests:number;providers:Record<string,string>;
  remaining_requests?:number;remaining_usd?:string;max_requests?:number;replace_429?:string|null;rate_limit_reserved_usd?:string;
};
function validQuote(plan:Plan,target?:ResumeCampaign){
  const money=(usd?:string)=>typeof usd==="string"&&/^\d{1,12}(\.\d{1,18})?$/.test(usd);
  if(!/^[a-f0-9]{64}$/.test(plan.plan_hash)||!money(plan.max_usd)||!Number.isInteger(plan.requests)||plan.requests<1||!plan.providers)return false;
  if(!target)return plan.remaining_requests===undefined;
  if(!target.resumable||!/^[a-zA-Z0-9_-]{1,64}$/.test(target.campaign_id))return false;
  const {remaining_requests:count,max_requests:limit}=plan;
  return plan.requests===target.planned && typeof count==="number"&&Number.isInteger(count)&&count>0&&count<=plan.requests
    && (limit===plan.requests||limit===plan.requests+1) && money(plan.remaining_usd)
    && (plan.replace_429===null||limit>plan.requests&&/^[a-f0-9]{32}$/.test(plan.replace_429??""))
    && (plan.rate_limit_reserved_usd===undefined||money(plan.rate_limit_reserved_usd));
}
const day=86400000;
const cacheKey="coop.w1.router.catalog.v1";
const choiceKey="coop.w1.router.selection.v1";

function read(key:string){
  try{return JSON.parse(window.localStorage.getItem(key)??"null");}catch{return null;}
}
function save(key:string,value:unknown){
  try{window.localStorage.setItem(key,JSON.stringify(value));}catch{/* Storage is optional. */}
}
function valid(m:Model){
  return typeof m?.id==="string"&&!!m.id&&typeof m.name==="string"&&
    [m.input_price_per_million,m.output_price_per_million].every(p=>p===null||typeof p==="string");
}
function cachedCatalog():Catalog|undefined{
  const cache=read(cacheKey);
  if(Number.isFinite(cache?.at)&&cache.at<=Date.now()&&Date.now()-cache.at<day&&
    Array.isArray(cache.models)&&cache.models.length&&cache.models.every(valid))return cache;
  return undefined;
}

function validatePage(page:Page,offset:number,models:Model[]){
  if(page.next_offset===null){
    if(page.total!==models.length||new Set(models.map(m=>m.id)).size!==page.total)throw new Error("Incomplete or duplicate OpenRouter catalog entries");
    return;
  }
  if(page.next_offset<=offset||page.next_offset!==models.length||page.next_offset>=page.total)throw new Error("Invalid OpenRouter catalog offset");
}

export async function routerCatalog(signal:AbortSignal):Promise<Catalog>{
  const cache=cachedCatalog();
  if(cache)return cache;
  const models:Model[]=[];
  let at=0;
  let offset=0;
  while(true){
    const page:Page=await routerModels<Page>(`search?offset=${offset}&limit=100`,{signal});
    if(!offset)at=Date.parse(page.fetched_at);
    if(!Number.isFinite(at)||Date.parse(page.fetched_at)!==at||!page.models.every(valid))throw new Error("Invalid OpenRouter catalog page");
    for(const {id,name,input_price_per_million,output_price_per_million} of page.models){
      models.push({id,name,input_price_per_million,output_price_per_million});
    }
    validatePage(page,offset,models);
    if(page.next_offset===null)break;
    offset=page.next_offset;
  }
  if(models.length&&!signal.aborted)save(cacheKey,{models,at});
  return {models,at};
}

export function prices(m:Model){
  return [m.input_price_per_million,m.output_price_per_million]
    .map(p=>!p?.trim()||!Number.isFinite(Number(p))?"—":"$"+Number(p)).join(" / ");
}

function findSuggestion(history:ResumeCampaign[],attempt:string,chosen:Model[]){
  return history.find(item=>{
    if(!item.resumable)return false;
    if(attempt)return item.campaign_id===attempt;
    return !chosen.length||chosen.length===item.models.length&&chosen.every(m=>item.models.includes(m.id));
  });
}

function QuoteSummary({plan,resume,busy,selected,t}:{plan?:Plan;resume:boolean;busy:boolean;selected:boolean;t:Labels}){
  if(!plan){
    if(busy)return <small>{t.routerEstimating}</small>;
    if(resume)return null;
    return <small>{selected?t.routerNote:t.routerChoose}</small>;
  }
  return <>
          {resume?<>
            <span className="block"><b>{t.routerRemaining} · {plan.remaining_usd} USD</b> · {t.calls} {plan.remaining_requests}</span>
            {plan.replace_429&&<small>{t.routerReplace}</small>}
            {Number(plan.rate_limit_reserved_usd)>0&&<small>{t.routerReserved} · {plan.rate_limit_reserved_usd} USD</small>}
          </>:<strong>{t.routerReady}</strong>}
          <span className="block"><b>{t.routerLimit} · {plan.max_usd} USD</b> · {t.calls} {plan.max_requests??plan.requests}</span>
          {Object.entries(plan.providers).map(([m,p])=><small key={m}>{m} · {p}</small>)}
          {!resume&&<small>{t.routerPilot}</small>}
        </>;
}

export function RouterPicker({t,language,onBusy,refresh,history,resumeOnly}:{
  t:Labels;language:string;onBusy:(busy:boolean)=>void;refresh:()=>void;history:ResumeCampaign[];resumeOnly?:ResumeCampaign;
}){
  const [target,setTarget]=useState<ResumeCampaign>();
  const resume=resumeOnly??target;
  const fixed=!!resumeOnly;
  const [catalogError,setCatalogError]=useState("");
  const list=useId();
  const [catalog,setCatalog]=useState<Catalog>();
  const [selected,select]=useState<string[]>([]);
  const [query,search]=useState("");
  const [open,show]=useState(false);
  const [active,highlight]=useState(0);
  const [error,fail]=useState("");
  const [busy,lock]=useState(false);
  const [revision,reload]=useState(0);
  const [plan,quote]=useState<Plan>();
  const [campaign,setCampaign]=useState("");
  const [attempt,setAttempt]=useState("");
  const [stopping,setStopping]=useState(false);
  const [result,setResult]=useState<Result>();
  useEffect(()=>{
    if(fixed)return;
    const controller=new AbortController();
    const {signal}=controller;
    let timer:number|undefined;
    void routerCatalog(signal).then(data=>{
      if(signal.aborted)return;
      setCatalog(data);
      const ids=read(choiceKey);
      if(Array.isArray(ids))select(data.models.filter(m=>ids.includes(m.id)).slice(0,2).map(m=>m.id));
      timer=window.setTimeout(()=>{setCatalog(undefined);quote(p=>p?.remaining_requests?p:undefined);reload(n=>n+1);},
        Math.max(1000,Math.min(day,data.at+day-Date.now())));
    }).catch(e=>{if(!signal.aborted)setCatalogError(failureCode(e));});
    return ()=>{controller.abort();window.clearTimeout(timer);};
  },[revision,fixed]);
  const all=catalog?.models??[];
  const chosen=all.filter(m=>selected.includes(m.id));
  const terms=query.trim().toLowerCase().split(/\s+/);
  const matches=all.filter(m=>!selected.includes(m.id)&&terms.every(q=>(m.id+" "+m.name).toLowerCase().includes(q)));
  function change(ids:string[]){
    setResult(undefined);setAttempt("");select(ids);save(choiceKey,ids);show(false);highlight(0);search("");fail("");quote(undefined);
  }
  const base="/language/openrouter";
  const suggestion=findSuggestion(history,attempt,chosen);
  const config=(item?:ResumeCampaign)=>({models:item?.models??chosen.map(m=>m.id),reduced:true,temporary:true});
  const post=(body:unknown)=>({method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
  const [delay,setDelay]=useState(0);
  const [progress,setProgress]=useState<Result>();
  useEffect(()=>{
    if(!campaign)return;
    const controller=new AbortController();
    const {signal}=controller;
    let timer:number;
    let misses=0,last=Date.now();
    async function poll(){
      try{
        const data=await request<Result>(base+"/runs/"+campaign,{signal});
        if(!signal.aborted){setProgress(data);misses=0;last=Date.now();setDelay(0);}
      }catch{
        if(!signal.aborted&&++misses>=3)setDelay(Math.max(1,Math.round((Date.now()-last)/1000)));
      }
      if(!signal.aborted)timer=window.setTimeout(poll,3000);
    }
    timer=window.setTimeout(poll,1500);
    return ()=>{controller.abort();window.clearTimeout(timer);};
  },[campaign]);
  async function check(item?:ResumeCampaign){
    if(busy)return;
    setTarget(item);lock(true);onBusy(true);fail("");quote(undefined);setResult(undefined);
    try{
      const data=await request<Plan>(base+"/plans",post({...config(item),resume_campaign:item?.campaign_id}));
      if(!validQuote(data,item)){fail("invalid_response");return;}
      quote(data);
    }catch(e){fail(failureCode(e));}finally{lock(false);onBusy(false);}
  }
  async function start(){
    if(!plan||busy||!validQuote(plan,resume))return;
    const id=resume?.campaign_id??("w1-"+Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,"0")).join(""));
    const approval=resume?{stage:"full",max_requests:plan.max_requests,replace_429:plan.replace_429}
      :{stage:"series",max_requests:plan.requests};
    setDelay(0);setProgress(undefined);setAttempt(id);setCampaign(id);lock(true);onBusy(true);fail("");quote(undefined);
    try{
      setResult(await request<Result>(base+"/runs/"+id,post({...config(resume),...approval,
        approved_hash:plan.plan_hash,max_usd:plan.max_usd})));
    }catch(e){fail(failureCode(e));}
    finally{setTarget(undefined);setCampaign("");lock(false);onBusy(false);setStopping(false);refresh();}
  }
  async function stop(){
    setStopping(true);
    try{await request(base+"/runs/"+campaign+"/stop",{method:"POST"});}
    catch(e){setStopping(false);fail(failureCode(e));}
  }
  const messages:Record<string,string>={
    openrouter_model_endpoint_unavailable:t.routerMissing,openrouter_model_unavailable:t.routerMissing,openrouter_model_not_found:t.routerMissing,
    openrouter_quote_changed:t.routerChanged,campaign_not_approved:t.routerChanged,campaign_plan_changed:t.routerChanged,
    campaign_not_resumable:t.routerUnavailable,unresolved_request:t.routerPending,openrouter_host_upgrade_required:t.routerUpgrade,
    openrouter_http_429:t.openrouter_http_429,
  };
  const problem=error||(!resume&&catalogError);
  const interrupted=resume??suggestion;
  return <section><h3 className="w1-heading">{resume?t.routerIncomplete:t.newTest}</h3>
    <section className="coop-panel w1-picker">
    <style>{`
      .w1-picker {display:grid;gap:10px;min-width:0;overflow-wrap:anywhere}
      .w1-picker .w1-resume {display:grid;gap:6px;border-inline-start:3px solid #2dd4bf;padding-inline-start:12px;min-width:0}
      .w1-picker [role=listbox] {max-height:17rem;overflow:auto;background:#0b1528;border-radius:9px}
      .w1-picker [role=option],.w1-picker .w1-choice {display:flex;align-items:center;gap:8px;flex-wrap:wrap;justify-content:space-between;padding:10px;border-bottom:1px solid #334155}
      .w1-picker [role=option] {cursor:pointer;min-height:44px;width:100%;text-align:left}
      .w1-picker [role=option]:hover,.w1-picker [aria-selected=true] {background:#16424c}
      .w1-picker .w1-actions {display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,16rem),1fr));gap:10px}
      .w1-picker .w1-actions button {min-width:0;min-height:44px;white-space:normal}
      .w1-picker strong {flex:1 1 16rem;min-width:0}
      .w1-picker small {display:block;color:#b9cbdf}
      .w1-picker .coop-field {width:100%;min-width:0}
    `}</style>
    {!campaign&&interrupted&&<div className="w1-resume">
      <strong>{!resume&&t.routerIncomplete+" · "}{interrupted.models.join(", ")}</strong>
      <small>{interrupted.campaign_id} · {t.receipts} {interrupted.requests}/{interrupted.planned}</small>
      {interrupted.issue&&interrupted.issue!==error&&interrupted.issue!==result?.issue&&<span>{label(t,interrupted.issue)}</span>}
      <span>{t.routerResumeNote}</span>
      {!resume&&<><small>{t.routerRestart}</small><div className="w1-actions">
        <button className="coop-button" disabled={busy} onClick={()=>void check(interrupted)}>{t.routerResumeQuote}</button>
      </div></>}
    </div>}
    {!resume&&!campaign&&<>
      <strong>{t.routerPick}</strong>
      {!catalog&&!catalogError&&<output>{t.routerLoading}</output>}
      {!catalog&&catalogError&&<button className="coop-button" onClick={()=>{setCatalogError("");reload(n=>n+1);}}>{t.refresh}</button>}
      {catalog&&<>
        <div>{t.routerPrices}<small>{t.routerCache} · {new Date(catalog.at).toLocaleString(language)}</small></div>
        {chosen.map(m=><div key={m.id} className="w1-choice">
          <strong>{m.id}<small>{prices(m)}</small></strong>
          <button className="coop-button" disabled={busy} aria-label={t.routerRemove+" "+m.id} onClick={()=>change(selected.filter(id=>id!==m.id))}>×</button>
        </div>)}
        {chosen.length<2&&<>
          <input role="combobox" className="coop-field" disabled={busy} aria-label={t.routerSearch} placeholder={t.routerSearch}
            value={query} autoComplete="off" maxLength={120} aria-autocomplete="list" aria-expanded={open} aria-controls={list}
            aria-activedescendant={open&&matches[active]?list+active:undefined}
            onFocus={()=>show(true)} onClick={()=>show(true)} onBlur={()=>show(false)}
            onChange={e=>{search(e.target.value);highlight(0);show(true);}}
            onKeyDown={e=>{
              if(e.key==="Escape")show(false);
              if(e.key==="Enter"&&open&&matches[active]){e.preventDefault();change([...selected,matches[active].id]);}
              if(["ArrowDown","ArrowUp"].includes(e.key)&&matches.length){
                e.preventDefault();show(true);
                const step=e.key==="ArrowDown"?1:-1;
                const next=open?(active+step+matches.length)%matches.length:0;
                highlight(next);document.getElementById(list+next)?.scrollIntoView?.({block:"nearest"});
              }
            }}/>
          <div role="listbox" id={list} hidden={!open} aria-label={t.routerSearch}>
            {matches.map((m,i)=><button type="button" tabIndex={-1} key={m.id} id={list+i} role="option" aria-selected={i===active}
              onMouseDown={e=>e.preventDefault()} onClick={()=>change([...selected,m.id])}>
              <strong>{m.name}<small>{m.id}</small></strong><b>{prices(m)}</b>
            </button>)}
            {!matches.length&&<p>{t.routerEmpty}</p>}
          </div>
        </>}
      </>}
    </>}
    {!campaign&&<>
      {(catalog||resume)&&!problem&&!result&&<output>
        <QuoteSummary plan={plan} resume={!!resume} busy={busy} selected={!!chosen.length} t={t}/>
      </output>}
      <div className="w1-actions">
        <button className="coop-button" disabled={busy||(!resume&&!chosen.length)} onClick={()=>void check(resume)}>{resume?t.routerResumeQuote:t.routerQuote}</button>
        <button className="coop-button coop-start" disabled={busy||!plan||!!problem||(!resume&&!chosen.length)} onClick={()=>void start()}>{resume?t.routerResumeStart:t.routerStart}</button>
        {resume&&!fixed&&<button className="coop-button" disabled={busy} onClick={()=>{setTarget(undefined);quote(undefined);fail("");}}>← {t.newTest}</button>}
      </div>
    </>}
    {campaign&&<><output>{stopping?t.stopping:t.running} · {campaign}
      {progress&&<span className="block">{t.receipts} {progress.requests}/{progress.planned} · {t.success} {progress.passed} · {progress.cost_usd} USD</span>}
      {delay>0&&<span className="block" role="alert">{t.statusDelayed} · {delay} s</span>}
      <small>{t.routerKeepOpen}</small></output>
      <button className="coop-button coop-stop" disabled={stopping} onClick={()=>void stop()}>STOP</button></>}
    {result&&<output>{label(t,result.status)} · {t.receipts} {result.requests}/{result.planned} · {t.success} {result.passed} · {result.cost_usd} USD
      {result.format_errors>0&&<span className="block">{t.formatErrors} · {result.format_errors}</span>}
      {result.issue&&<span className="block">{label(t,result.issue)}</span>}</output>}
    {problem&&<div role="alert" className="break-words">{messages[problem]??<>{reasonLabel(texts(language),problem)} <code>{problem}</code> {t.routerUnknown}</>}</div>}
    </section>
  </section>;
}
