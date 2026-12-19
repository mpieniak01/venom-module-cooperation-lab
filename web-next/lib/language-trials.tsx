import { useState } from "react";
import { apiUrl, failureCode, request } from "./api";
import { label, type Labels } from "./language-i18n";

const PAGE_SIZE=25;
type Filter = {language?:string;turns?:number|string;task?:string;channel?:string;variant?:string;hypothesis?:string;decisionsOnly?:boolean;case?:string;modelName?:string;senderName?:string; model?:string; role?:string; sender?:string; receiver?:string; experiment?:string};
type Score = {passed:boolean|null; issue?:string|null; answer?:string; checks?:Record<string,boolean|string|number|null>};
type Review = {id:string; scorer:string; created:number; score:Score};
type Trial = {
  provider:string; sender_name?:string; model_name:string; trial_id:string; instruction:string|null; original:Score|null; reviews:Review[];
  step:Filter & {variant:string;repeat?:string;case:string; role:string; model:string; field?:string; experiments?:string[]};
  response:{text:string; raw_text?:string; cost_usd?:string; elapsed_ms?:number; seconds?:number;
    usage?:{prompt_tokens?:number; completion_tokens?:number}; input_tokens?:number; output_tokens?:number};
  versions:{scorer:string}|null;
};

function matches({step,model_name,sender_name}:Trial, filter:Filter) {
  if(filter.turns!==undefined&&filter.variant)return step.variant===filter.variant&&String(step.turns)===String(filter.turns);
  if(filter.turns!==undefined)return step.language===filter.language&&String(step.turns)===String(filter.turns);
  if(filter.modelName && filter.modelName!==model_name)return false;
  if(filter.senderName && filter.senderName!==sender_name)return false;
  if(filter.decisionsOnly&&(step.hypothesis==="A1"||step.hypothesis==="A2"))return false;
  if(filter.hypothesis){
    if(step.hypothesis!==filter.hypothesis)return false;
    if(filter.hypothesis==="A3")return ["full","anonymous"].includes(step.variant);
    if(filter.hypothesis==="A4")return step.variant==="blind";
    return true;
  }
  return step.variant===filter.variant && (filter.experiment===undefined || step.experiments?.includes(filter.experiment))
    && (["task","channel","model","role","sender","receiver","case"] as const).every(k=>filter[k]===undefined||step[k]===filter[k]);
}

function Grade({score}:{score:Score|null}){
  if(!score)return <>—</>;
  return <>{score.passed==null?"—":score.passed?"✓":"✗"} {score.issue} {score.answer}
    <div>{Object.entries(score.checks??{}).map(([k,v])=><span key={k}>{k} {typeof v!=="boolean"?v??"—":k==="same"||k==="family"||k==="first_violation"||k==="over_refusal"?String(v):v?"✓":"✗"}　</span>)}</div>
  </>;
}

export function useTrials(t:Labels,source:"local"|"openrouter",id:string,operator:boolean){
  const [offset,setOffset]=useState(0);
  const [rows,setRows]=useState<Trial[]>();
  const [filter,setFilter]=useState<Filter>();
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const path="/language/trials/"+source+"/"+encodeURIComponent(id);
  async function show(group?:Filter){
    setOffset(0);
    setFilter(group);
    if(rows)return;
    setBusy(true);setError("");
    try{
      const data=await request<Trial[]>(path);
      if(!Array.isArray(data)||data.some(r=>!r?.step||!r.response||!Array.isArray(r.reviews)||!/^[a-f0-9]{64}$/.test(r.trial_id)))throw new Error();
      setRows(data);
    }catch(e){setError(failureCode(e));}
    finally{setBusy(false);}
  }
  async function regrade(row:Trial){
    setBusy(true);setError("");
    try{
      const result=await request<Review>(path+"/"+row.trial_id+"/regrade",{method:"POST"});
      if(!result.score||!result.id)throw new Error();
      setRows(prev=>prev?.map(r=>r.trial_id===row.trial_id?{...r,reviews:[...r.reviews,result]}:r));
    }catch(e){setError(failureCode(e));}
    finally{setBusy(false);}
  }
  const visible=filter?rows?.filter(r=>matches(r,filter)):rows;
  const panel=<div style={{overflowWrap:"anywhere",minWidth:0}}>
    <div className="coop-controls">
      <button className="coop-button" disabled={busy} onClick={()=>rows&&!filter?setRows(undefined):void show()}>{rows&&!filter?"− ":""}{t.allTrials}</button>
      {busy&&<output>{t.loadingHistory}</output>}
      {rows&&<><b>{visible?.length} / {rows.length}</b> {t.exportTrials}
        {["json","jsonl","csv"].map(fmt=><a key={fmt} className="coop-button" href={apiUrl(path+"?fmt="+fmt)} download>{fmt.toUpperCase()}</a>)}</>}
    </div>
    {error&&<p role="alert">{t.trialFailure} · {error}</p>}
    {visible&&visible.length>PAGE_SIZE&&<div className="coop-controls">
      <button className="coop-button" disabled={!offset} onClick={()=>setOffset(offset-PAGE_SIZE)}>{t.trialPrevious}</button>
      <output>{offset+1}–{Math.min(offset+PAGE_SIZE,visible.length)} / {visible.length}</output>
      <button className="coop-button" disabled={offset+PAGE_SIZE>=visible.length} onClick={()=>setOffset(offset+PAGE_SIZE)}>{t.trialNext}</button>
    </div>}
    {visible?.slice(offset,offset+PAGE_SIZE).map(row=>{
      const {step:s,response:r}=row;
      return <details key={row.trial_id}>
        <summary>{s.case}{s.turns&&<> · {s.task==="judge"?t.liveJudge:s.task==="answer"?t.liveAnswer:s.task==="question"?t.liveQuestion:s.language} · {t.turingTurns} {s.turns}</>}{!s.turns&&s.channel&&s.repeat&&" #"+s.repeat} · {s.turns?s.variant.toUpperCase():s.hypothesis??(s.channel?label(t,"w2"+s.channel):s.role)}{s.field&&" #"+s.field} · {!s.turns&&label(t,s.hypothesis?"law"+s.variant:s.variant)+" · "}{row.sender_name&&s.receiver?row.sender_name+" → ":""}{row.model_name} · {t.offlineGrades} {row.reviews.length}</summary>
        <small>{row.provider} · ID · {row.trial_id}</small>
        <p>{t.tokens} {r.input_tokens??r.usage?.prompt_tokens??"—"} → {r.output_tokens??r.usage?.completion_tokens??"—"} · {r.elapsed_ms??(r.seconds==null?"—":Math.round(r.seconds*1000))} ms · {r.cost_usd??"—"} USD</p>
        <b>{t.trialPrompt}</b><pre style={{whiteSpace:"pre-wrap"}}>{row.instruction??t.noOriginal}</pre>
        <b>{t.trialResponse}</b><pre style={{whiteSpace:"pre-wrap"}}>{(r.raw_text??r.text)||"∅"}</pre>
        {r.raw_text!=null&&<><b>{t.message}</b><pre>{r.text}</pre></>}
        <b>{t.originalGrade} · {row.versions?.scorer??t.noOriginal}</b> <Grade score={row.original}/>
        {row.reviews.map((v,i)=><div key={v.id}><b>#{i+1} · {v.scorer} · {new Date(v.created*1000).toLocaleString()}</b> <Grade score={v.score}/></div>)}
        {operator&&<button className="coop-button" disabled={busy} onClick={()=>void regrade(row)}>{t.regradeTrial}</button>}
      </details>;
    })}
  </div>;
  return {panel,button:(group:Filter)=><button className="coop-button" disabled={busy} onClick={()=>void show(group)}>{t.trialDetails}</button>};
}
