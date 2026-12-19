import { reasonLabel, texts } from "./i18n";
import { RouterPicker, type ResumeCampaign } from "./language-router-picker";
import { useEffect, useState } from "react";
import { ApiError, failureCode, request } from "./api";
import { label, type Labels } from "./language-i18n";

type Metrics = {usage: {total_tokens:number} | null; cost_usd:string; elapsed_ms?:number};
type Aggregate = Metrics & {requests:number; passed:number};
type Campaign = Aggregate & ResumeCampaign & {
  discovery:boolean; status:string; format_errors:number;
};
type History = {items:(Campaign & {updated:number})[]; skipped:number};
type Entry = {model:string; role:string; variant:string};
type Evidence = Campaign & {
  by_variant:(Aggregate & Entry & {experiment:string})[];
  rows:(Metrics & Entry & {key:string; case:string; text:string; passed:boolean; issue:string|null; checks:Record<string,boolean>})[];
};

function metrics(t:Labels,r:Metrics) {
  return [t.tokens+" "+(r.usage?.total_tokens??"—"),"$"+r.cost_usd,r.elapsed_ms==null?"":r.elapsed_ms+" ms"].filter(Boolean).join(" · ");
}
function Overview({t,item}:{t:Labels;item:Campaign}) {
  return <>
    <strong>{item.discovery?"H6":"B1 / B2"} · {item.models.join(", ")}</strong>
    <div>{item.campaign_id} · {label(t,item.status)} {item.issue && <span style={{color:"#fda4af"}}>· {label(t,item.issue)}</span>}</div>
    {item.format_errors>0&&<div>{t.formatErrors} · {item.format_errors}</div>}
    <div>{t.receipts} {item.requests}/{item.planned} {!item.discovery && <>· {t.success} {item.passed}</>} · {metrics(t,item)}</div>
  </>;
}

function Details({t,data}:{t:Labels;data:Evidence}) {
  return <section className="coop-panel">
    <Overview t={t} item={data}/>
    {data.discovery && <p>{t.declaration}</p>}
    {!data.rows.length && <p>{t.noReceipt}</p>}
    {!data.discovery && data.by_variant.length>0 && <div style={{overflowX:"auto"}}>
      <table><thead><tr><th>{t.variants}</th><th>{t.success}</th><th>{t.tokens}</th><th>USD</th></tr></thead>
        <tbody>{data.by_variant.map(v=><tr key={JSON.stringify([v.experiment,v.model,v.role,v.variant])}>
          <td>{data.models.length>1 && v.model+" · "}{v.experiment} · {v.role} · {label(t,v.variant)}</td>
          <td>{v.passed}/{v.requests}</td><td>{v.usage?.total_tokens??"—"}</td><td>{v.cost_usd}</td>
        </tr>)}</tbody>
      </table>
    </div>}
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
        if(!(id ? "rows" in result && Array.isArray(result.rows) : "items" in result && Array.isArray(result.items))) throw new ApiError("invalid_response",200);
        if(!controller.signal.aborted){setData(result);setError("");}
      })
      .catch(e=>{if(!controller.signal.aborted)setError(failureCode(e));});
    return ()=>controller.abort();
  },[id,revision]);
  function load(next:string) {
    resetForm(n=>n+1); setData(undefined); setError(""); select(next); reload(n=>n+1);
  }
  const selected=data&&"rows" in data&&data.resumable ? data : undefined;
  const history=data&&"items" in data ? data.items : [];
  return <>
    <header className="coop-header">
      <div><h2>W1 · OpenRouter</h2></div>
      {id && <button className="coop-button" disabled={busy} onClick={()=>load("")}>← {t.history}</button>}
      {data && "rows" in data && <button className="coop-button" onClick={()=>download(id,data)}>{t.exportRun}</button>}
      <button className="coop-button" disabled={busy} onClick={()=>load(id)}>{t.refresh}</button>
    </header>
    {operator && (!id||selected) && <RouterPicker key={formKey} t={t} language={language} onBusy={onBusy}
      history={history} resumeOnly={selected} refresh={()=>reload(n=>n+1)}/>}
    <div className="w1-archive"><h3 className="w1-heading">{t.archive}</h3><p>{t.readOnly}</p></div>
    {error && <p role="alert" className="break-words">{reasonLabel(texts(language),error)} <code>{error}</code></p>}
    {!data && !error && <p role="status">{t.loadingHistory}</p>}
    {data && ("rows" in data ? <Details t={t} data={data}/> : <>
      {data.skipped>0 && <p role="alert">{t.skippedRuns} {data.skipped}</p>}
      {!data.items.length && <p>{t.noRuns}</p>}
      <div className="coop-remote-grid">{data.items.map(item=>
        <button disabled={busy} key={item.campaign_id} className="coop-panel" onClick={()=>load(item.campaign_id)}>
          <b>{new Date(item.updated*1000).toLocaleString(language)} ↗</b>
          <Overview t={t} item={item}/>
          {operator&&item.resumable&&<b>{t.routerIncomplete} · {t.routerResumeQuote} ↗</b>}
        </button>)}</div>
    </>)}
  </>;
}
