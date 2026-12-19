import { useTrials } from "./language-trials";
import { reasonLabel, texts } from "./i18n";
import { RouterPicker, type ResumeCampaign } from "./language-router-picker";
import { useEffect, useState } from "react";
import { ApiError, failureCode, request } from "./api";
import { label, type Labels } from "./language-i18n";

type Metrics = {usage?: {total_tokens?:number|null} | null; cost_usd:string; elapsed_ms?:number|null};
type Aggregate = Metrics & {requests:number; passed:number};
type Campaign = Aggregate & ResumeCampaign & {
  roles?:string[]; by_role?:Record<string,Aggregate>; discovery:boolean; status:string; format_errors:number;
};
type History = {items:(Campaign & {updated:number})[]; skipped:number};
type Entry = {model:string; role:string; variant:string};
type Evidence = Campaign & {
  by_variant:(Aggregate & Entry & {experiment:string})[];
  rows:(Metrics & Entry & {key:string; case:string; text:string; passed:boolean; issue:string|null; checks:Record<string,boolean>})[];
};

const strings=(value:unknown)=>Array.isArray(value)&&value.every(v=>typeof v==="string");
const issueCode=(value:unknown)=>value===null||typeof value==="string";
function validMetrics(m:Metrics){
  return typeof m?.cost_usd==="string"&&(m.elapsed_ms==null||Number.isFinite(m.elapsed_ms))&&
    (m.usage==null||typeof m.usage==="object"&&!Array.isArray(m.usage)&&
     (m.usage.total_tokens==null||Number.isFinite(m.usage.total_tokens)));
}
function validAggregate(a:Aggregate){
  return validMetrics(a)&&Number.isInteger(a.requests)&&Number.isInteger(a.passed);
}
function validCampaign(c:Campaign){
  return validAggregate(c)&&strings(c.models)&&typeof c.status==="string"&&typeof c.campaign_id==="string"&&
    Number.isInteger(c.planned)&&Number.isInteger(c.format_errors)&&typeof c.discovery==="boolean"&&
    typeof c.resumable==="boolean"&&issueCode(c.issue)&&
    (c.roles===undefined||strings(c.roles))&&(c.by_role===undefined||typeof c.by_role==="object"&&c.by_role!==null);
}
function validEntry(e:Entry){
  return typeof e?.model==="string"&&typeof e.variant==="string"&&typeof e.role==="string";
}
function validRow(r:Evidence["rows"][number]){
  return validEntry(r)&&validMetrics(r)&&typeof r.key==="string"&&typeof r.case==="string"&&
    typeof r.text==="string"&&typeof r.passed==="boolean"&&issueCode(r.issue)&&
    !!r.checks&&typeof r.checks==="object"&&!Array.isArray(r.checks)&&Object.values(r.checks).every(v=>typeof v==="boolean");
}
function validArchive(result:History|Evidence,id:string){
  if(id)return "rows" in result&&validCampaign(result)&&result.campaign_id===id&&Array.isArray(result.rows)&&
    result.rows.every(validRow)&&Array.isArray(result.by_variant)&&
    result.by_variant.every(v=>validEntry(v)&&validAggregate(v)&&typeof v.experiment==="string");
  return "items" in result&&!("rows" in result)&&Number.isInteger(result.skipped)&&Array.isArray(result.items)&&
    result.items.every(item=>validCampaign(item)&&Number.isFinite(item.updated));
}

function metrics(t:Labels,r:Metrics) {
  return [t.tokens+" "+(r.usage?.total_tokens??"—"),"$"+r.cost_usd,r.elapsed_ms==null?"":r.elapsed_ms+" ms"].filter(Boolean).join(" · ");
}
function Overview({t,item}:{t:Labels;item:Campaign}) {
  const roles=item.roles??Object.keys(item.by_role??{});
  return <>
    <strong>{item.discovery?"H6":roles.join(" / ")||"—"} · {item.models.join(", ")}</strong>
    <div>{item.campaign_id} · {label(t,item.status)} {item.issue && <span style={{color:"#fda4af"}}>· {label(t,item.issue)}</span>}</div>
    {item.format_errors>0&&<div>{t.formatErrors} · {item.format_errors}</div>}
    <div>{t.receipts} {item.requests}/{item.planned} {!item.discovery && <>· {t.success} {item.passed}</>} · {metrics(t,item)}</div>
  </>;
}

function Details({t,data,operator}:{operator:boolean;t:Labels;data:Evidence}) {
  const trials=useTrials(t,"openrouter",data.campaign_id,operator);
  return <section className="coop-panel">
    <Overview t={t} item={data}/>
    {data.discovery && <p>{t.declaration}</p>}
    {!data.rows.length && <p>{t.noReceipt}</p>}
    {!data.discovery && data.by_variant.length>0 && <div style={{overflowX:"auto"}}>
      <table><thead><tr><th>{t.variants}</th><th>{t.success}</th><th>{t.tokens}</th><th>USD</th><th>{t.trialDetails}</th></tr></thead>
        <tbody>{data.by_variant.map(v=><tr key={JSON.stringify([v.experiment,v.model,v.role,v.variant])}>
          <td>{data.models.length>1 && v.model+" · "}{v.experiment} · {v.role} · {label(t,v.variant)}</td>
          <td>{v.passed}/{v.requests}</td><td>{v.usage?.total_tokens??"—"}</td><td>{v.cost_usd}</td><td>{trials.button(v)}</td>
        </tr>)}</tbody>
      </table>
    </div>}
    {trials.panel}
    {data.rows.map(r=><details key={r.key} open={data.discovery || !r.passed}>
      <summary>{data.discovery?r.model:[r.model,r.case,r.role,label(t,r.variant),r.passed?"✓":"✗"].join(" · ")} {r.issue&&label(t,r.issue)}</summary>
      {r.role==="B1"&&r.issue==="invalid_response_format"&&<p>{t.routerB1}</p>}
      <p>{metrics(t,r)}</p>
      <pre>{r.text || "∅"}</pre>
      {!data.discovery && Object.entries(r.checks).map(([key,value])=><span key={key}>{value?"✓":"✗"} {key}　</span>)}
    </details>)}
  </section>;
}

export function RemoteHistory({t,language,download,operator,onBusy,busy}:{busy:boolean;onBusy:(busy:boolean)=>void;operator:boolean;t:Labels;language:string;download:(id:string,data:unknown)=>void}) {
  const [query,setQuery]=useState("");
  const [id,select]=useState("");
  const [revision,reload]=useState(0);
  const [formKey,resetForm]=useState(0);
  const [data,setData]=useState<History|Evidence>();
  const [error,setError]=useState("");
  useEffect(()=>{
    const controller=new AbortController();
    const path="/language/openrouter/runs"+(id?"/"+encodeURIComponent(id)+"/evidence":"");
    void request<History|Evidence>(path,{signal:controller.signal})
      .then(result=>{
        if(!validArchive(result,id)) throw new ApiError("invalid_response",200);
        if(!controller.signal.aborted){setData(result);setError("");}
      })
      .catch(e=>{if(!controller.signal.aborted)setError(failureCode(e));});
    return ()=>controller.abort();
  },[id,revision]);
  function load(next:string) {
    resetForm(n=>n+1); setData(undefined); setError(""); select(next); reload(n=>n+1);
  }
  const selected=data&&"rows" in data&&data.resumable ? data : undefined;
  const [pinned,pin]=useState<ResumeCampaign>();
  function trackBusy(active:boolean){
    pin(active?selected:undefined);
    onBusy(active);
  }
  const target=pinned??selected;
  const history=data&&"items" in data ? data.items : [];
  const visible=history.filter(item=>[
    ...item.models,item.campaign_id,item.issue,item.status,label(t,item.status),
    new Date(item.updated*1000).toLocaleString(language)
  ].join(" ").toLowerCase().includes(query.trim().toLowerCase()));
  return <>
    <header className="coop-header">
      <div><h2>W1 · OpenRouter</h2></div>
      {id && <button className="coop-button" disabled={busy} onClick={()=>load("")}>← {t.history}</button>}
      {data && "rows" in data && <button className="coop-button" onClick={()=>download(id,data)}>{t.exportRun}</button>}
      <button className="coop-button" disabled={busy} onClick={()=>load(id)}>{t.refresh}</button>
    </header>
    {(operator||busy) && (!id||target) && <RouterPicker key={formKey} t={t} language={language} onBusy={trackBusy}
      history={history} resumeOnly={target} refresh={()=>reload(n=>n+1)}/>}
    <div className="w1-archive"><h3 className="w1-heading">{t.archive}</h3><p>{t.readOnly}</p></div>
    {error && <p role="alert" className="break-words">{reasonLabel(texts(language),error)} <code>{error}</code></p>}
    {!data && !error && <output>{t.loadingHistory}</output>}
    {data && ("rows" in data ? <Details key={id+"-"+revision} t={t} data={data} operator={operator&&!busy}/> : <>
      {data.skipped>0 && <p role="alert">{t.skippedRuns} {data.skipped}</p>}
      {!data.items.length && <p>{t.noRuns}</p>}
      {history.length>0&&<input className="coop-field" type="search" aria-label={t.searchArchive}
        placeholder={t.searchArchive} value={query} onInput={e=>setQuery(e.currentTarget.value)}/>}
      {history.length>0&&!visible.length&&<p>{t.noMatch}</p>}
      <div className="coop-remote-grid">{visible.map(item=>
        <button disabled={busy} key={item.campaign_id} className="coop-panel" onClick={()=>load(item.campaign_id)}>
          <b>{new Date(item.updated*1000).toLocaleString(language)} ↗</b>
          <Overview t={t} item={item}/>
          {operator&&item.resumable&&<b>{t.routerIncomplete} · {t.routerResumeQuote} ↗</b>}
        </button>)}</div>
    </>)}
  </>;
}
