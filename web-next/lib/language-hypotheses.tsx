import {useTrials} from "./language-trials";
import { reasonLabel, texts } from "./i18n";
import {useEffect,useState} from "react";
import {ApiError,failureCode,request} from "./api";
import {languageLabels} from "./language-i18n";
import {hypothesisCopy} from "./language-hypotheses-i18n";

type Trial = {
  model:string;sender?:string;role:"A"|"B1"|"B2"|"H5"|"H6"|"H7";variant:string;case:string;
  passed?:boolean;values?:boolean;read?:boolean;tokens:number|null;cost_usd?:string;
  control?:string;fallback?:"markdown_json"|"plain_json";checks?:Record<string,boolean>;
  issue?:string;answer?:"tak"|"nie"|"unknown";text?:string;
};
type Series={id:string;date:number;remote:boolean;rows:Trial[]};
type Dataset={groups:Series[];skipped:number;pending:{id:string;date:number;models:string[];issue:string}[]};
type Copy=ReturnType<typeof hypothesisCopy>;
const score=(rows:Trial[])=>rows.filter(r=>r.passed).length+"/"+rows.length;
const role=(rows:Trial[],kind:string)=>rows.filter(r=>r.role===kind);
const name=(id:string)=>id.replace(/^(qwen|mistralai)\//,"");
const format=(v:string)=>v.replace(/^bench_/,"").toUpperCase();
const stamp=(date:number,lang:string)=>new Date(date*1000).toLocaleString(lang,{dateStyle:"short",timeStyle:"short"});
const tokens=(rows:Trial[])=>rows.some(r=>r.tokens==null)?null:rows.reduce((s,r)=>s+(r.tokens??0),0);
function decision(r:Trial,c:Copy){
  if(r.answer==="tak")return c.yes;
  return r.answer==="nie"?c.no:c.unknown;
}

function relevant(role:Trial["role"],h:number){
  if(h>=5)return role==="H"+h;
  if(h===3)return role==="B1";
  if(h===1)return role==="B1"||role==="B2";
  return role==="B2";
}

function seriesSize(h:number){
  if(h===1)return 24;
  return h===3?9:15;
}

function seriesPlan(h:number){
  if(h===1)return "B1 × 9 · B2 × 15";
  return h===3?"B1 × 9":"B2 × 15";
}
function variants(rows:Trial[]){
  return Array.from(new Set(rows.map(r=>r.variant)),v=>rows.filter(r=>r.variant===v));
}
function summary(rows:Trial[],h:number,c:Copy){
  if(h===6)return decision(rows[0],c);
  if(h===5||h===7)return "B1 "+rows.filter(r=>r.read).length+"/"+rows.length+" · B2 "+score(rows);
  if(h===1)return ["B1","B2"].map(k=>k+" "+(role(rows,k).length?score(role(rows,k)):"—")).join(" · ");
  if(h===2)return score(rows)+" · "+(tokens(rows)??"—")+" tok.";
  return score(rows)+(rows.every(r=>r.values!=null)?" · "+c.values+" "+rows.filter(r=>r.values).length+"/"+rows.length:"");
}
function splitSeries(groups:Series[],h:number,filter:string){
  return groups.flatMap(g=>{
    const selected=g.rows.filter(r=>!r.control&&(!filter||r.model===filter)&&relevant(r.role,h));
    const buckets=new Map<string,Trial[]>();
    for(const row of selected){
      const key=JSON.stringify([row.sender,row.model]);
      const rows=buckets.get(key)??[];
      rows.push(row);
      buckets.set(key,rows);
    }
    return Array.from(buckets.values(),rows=>({...g,rows}));
  });
}

function complete(group:Series,size:number){
  return group.rows.length===size&&new Set(group.rows.map(r=>[r.case,r.variant,r.role].join("/"))).size===size;
}

function savingsVerdict(series:Series[]){
  const results=series.filter(g=>complete(g,15)).flatMap(g=>{
    const comparable=variants(g.rows).filter(v=>v.length===3&&v.every(r=>r.passed&&r.tokens!=null));
    const en=comparable.find(v=>v[0].variant==="bench_en");
    const others=comparable.filter(v=>v[0].variant!=="bench_en");
    if(!en||!others.length)return [];
    return [others.some(v=>Number(tokens(v))<Number(tokens(en)))];
  });
  if(!results.length||new Set(results).size>1)return "partial";
  return results[0]?"pass":"fail";
}

function verdict(series:Series[],h:number){
  const rows=series.flatMap(g=>g.rows);
  if(!rows.length)return "missing";
  if(h===6){
    const answers=new Set(rows.map(r=>r.answer));
    if(answers.size!==1)return "partial";
    if(answers.has("tak"))return "pass";
    return answers.has("nie")?"fail":"partial";
  }
  if(h===2){
    return savingsVerdict(series);
  }
  if(rows.some(r=>r.passed===false||r.read===false))return "fail";
  if(h<=4&&!series.some(g=>complete(g,seriesSize(h))))return "partial";
  return rows.every(r=>r.passed&&((h!==5&&h!==7)||r.read))?"pass":"partial";
}

function ModelTable({models,groups,c,lang,operator}:{operator:boolean;models:string[];groups:Series[];c:Copy;lang:string}){
  const [picked,pick]=useState<{model:string;h:number}>();
  const current=picked&&models.includes(picked.model)?picked:undefined;
  const symbols={pass:"✓",fail:"✗",missing:"—",partial:"…"};
  return <div className="w1-grid">
    <table aria-label={c.tests}>
      <thead><tr><th scope="col">{c.model}</th>
        {c.titles.map((title,i)=><th key={title} scope="col" title={title}>H{i+1}</th>)}
        <th scope="col">{c.other}</th>
      </tr></thead>
      <tbody>{models.map(model=>{
        const entries=groups.filter(g=>g.rows.some(r=>r.model===model));
        const latest=Math.max(...entries.map(g=>g.date));
        const extra=entries.flatMap(g=>g.rows.filter(r=>r.model===model&&(r.control||r.role==="A")));
        return <tr key={model}>
          <th scope="row">{model}<small>{stamp(latest,lang)}</small></th>
          {c.titles.map((title,i)=>{
            const series=splitSeries(entries,i+1,model);
            const state=verdict(series,i+1);
            const label=title+" · "+c.states[state];
            return <td key={title} title={label}><small>H{i+1}</small>
              <button type="button" disabled={!series.length} aria-label={model+" · H"+(i+1)+" · "+label}
                aria-expanded={current?.model===model&&current.h===i+1}
                onClick={()=>pick(current?.model===model&&current.h===i+1?undefined:{model,h:i+1})}>
                <span className={"w1-mark "+state} role="img" aria-label={label}>{symbols[state]}</span>
              </button>
            </td>;
          })}
          <td><small>{c.other}</small>{extra.length?score(extra):"—"}</td>
        </tr>;
      })}</tbody>
    </table>
    {current&&<div className="coop-panel">
      <b>{current.model} · H{current.h} · {c.titles[current.h-1]}</b>
      {splitSeries(groups,current.h,current.model).map(g=><SeriesDetails key={JSON.stringify([current.h,current.model,g.remote,g.id,g.rows[0].sender])} group={g} c={c} h={current.h} lang={lang} operator={operator}/>)}
    </div>}
  </div>;
}

function conclusion(data:Series[],h:number,c:Copy){
  if(!data.length)return c.noData;
  if(h===6){
    const rows=data.flatMap(g=>g.rows);
    return [c.yes,c.no,c.unknown].map(a=>a+" "+rows.filter(r=>decision(r,c)===a).length).join(" · ");
  }
  if(h===5||h===7)return summary(data.flatMap(g=>g.rows),h,c);
  const size=seriesSize(h);
  const full=data.filter(g=>complete(g,size));
  if(h===2){
    return full.flatMap(({rows})=>{
      const best=variants(rows).filter(v=>v.length===3&&v.every(r=>r.passed&&r.tokens!=null))
        .sort((a,b)=>Number(tokens(a))-Number(tokens(b)))[0];
      if(!best)return [];
      const en=rows.filter(r=>r.variant==="bench_en");
      const baseline=en.length===3&&en.every(r=>r.passed)?tokens(en):null;
      const delta=baseline?((Number(tokens(best))/baseline-1)*100).toFixed(1)+"%":"—";
      return [c.cheaper+" · "+name(best[0].model)+" · "+format(best[0].variant)+" "+tokens(best)+" / EN "+(baseline??"—")+" ("+delta+")"];
    }).join(" · ")||c.cheaper+" · —";
  }
  const perfect=full.filter(g=>g.rows.every(r=>r.passed)).map(g=>name(g.rows[0].model));
  return score(data.flatMap(g=>g.rows))+" · "+(h===1?c.complete+" · "+full.length+"/"+data.length+" · ":"")+c.all+" · "+(perfect.join(", ")||"0");
}

function trialLabel(r:Trial){
  if(r.role!=="H5"&&r.role!=="H7")return r.role;
  return "B1 "+(r.read?"✓":"✗")+" · B2";
}

function controlLabel(control:string,label:string,c:Copy){
  if(label===c.control)return control==="control_plain"?c.plain:c.example;
  return control.endsWith("_aligned")?c.aligned:c.reversed;
}

function checkSummary(r:Trial){
  return Object.entries(r.checks??{}).map(([field,ok])=>field+" "+(ok?"✓":"✗")).join(" · ");
}

function SeriesDetails({group,h,c,lang,operator}:{operator:boolean;group:Series;h:number;c:Copy;lang:string}){
  const trials=useTrials(languageLabels(lang),group.remote?"openrouter":"local",group.id,operator);
  const {rows}=group;
  const first=rows[0];
  return <details className="w1-series">
    <summary>
      <strong>{first.sender && name(first.sender)+" → "}{name(first.model)}</strong>
      <b>{summary(rows,h,c)}</b>
      <small>{group.remote?"OpenRouter":c.local} · {stamp(group.date,lang)}</small>
    </summary>
    {h===6?<pre>{first.text}</pre>:variants(rows).map(items=>
      <div key={items[0].variant} className="w1-variant">
        <b>{format(items[0].variant)} · {score(items)} · {tokens(items)??"—"} tok.
          {items.every(x=>x.cost_usd!=null) && " · $"+items.reduce((s,x)=>s+Number(x.cost_usd),0).toFixed(8)}</b>
        {items.map(r=><div key={JSON.stringify([r.role,r.case,r.control])}>
          {trials.button({variant:r.variant,case:r.case,modelName:r.model,senderName:r.sender,role:h===5||h===7?undefined:r.role})}
          {trialLabel(r)} {r.passed?"✓":"✗"} · {r.case.replace(/^paired_/,"")} · {r.tokens??"—"} tok. {r.issue}
        </div>)}
      </div>)}
    <small>{group.id}</small>
    {trials.panel}
  </details>;
}

export function Hypotheses({language,operator}:{language:string;operator:boolean}){
  const c=hypothesisCopy(language);
  const t=languageLabels(language);
  const [data,setData]=useState<Dataset>();
  const [error,setError]=useState("");
  const [filter,setFilter]=useState("");
  const [revision,reload]=useState(0);
  useEffect(()=>{
    const controller=new AbortController();
    const {signal}=controller;
    void request<Dataset>("/language/hypotheses",{signal})
      .then(result=>{
        if(!Array.isArray(result.groups)||!result.groups.every(g=>Array.isArray(g?.rows))) throw new ApiError("invalid_response",200);
        if(!signal.aborted)setData(result);
      })
      .catch(e=>{if(!signal.aborted)setError(failureCode(e));});
    return ()=>controller.abort();
  },[revision]);
  const probes=data?.groups.flatMap(g=>g.rows.filter(r=>(r.control||r.role==="A")&&(!filter||r.model===filter))
    .map(r=>({...g,trial:r})))??[];
  const models=Array.from(new Set(data?.groups.flatMap(g=>g.rows.map(r=>r.model)))).sort((a,b)=>a.localeCompare(b));
  return <div className="w1-study">
    <style>{`
      .w1-study {display:grid;grid-template-columns:minmax(0,1fr);gap:12px}
      .w1-study .coop-field {width:auto;max-width:100%}
      .w1-study .coop-panel {display:grid;grid-template-columns:minmax(0,1fr);gap:7px}
      .w1-study .coop-panel h2 {margin:0;font-size:16px}
      .w1-study small {color:#b4c3d9;font-size:12px}
      .w1-study summary {min-height:44px;cursor:pointer;overflow-wrap:anywhere}
      .w1-study .w1-series {border-top:1px solid #334155;padding:8px 0;overflow-wrap:anywhere}
      .w1-study pre {white-space:pre-wrap;overflow-wrap:anywhere}
      .w1-study dl {display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,290px),1fr));gap:14px;margin:0}
      .w1-study dt {font-weight:700;color:#88ddcc;overflow-wrap:anywhere}
      .w1-study dd {margin:3px 0 0;line-height:1.5}
      .w1-study summary:hover {background:#0f2239}
      .w1-study .w1-series summary b {float:right}
      .w1-study .w1-series small {display:block;clear:both}
      .w1-study .w1-variant {margin:8px 0;padding:10px;border-radius:8px;background:#0f172a}
      .w1-study .w1-variant div {line-height:1.75}
      .w1-grid {container-type:inline-size}
      .w1-grid td button {padding:0;width:100%;min-height:44px;background:transparent;border:none}
      .w1-grid td button:enabled {cursor:pointer}
      .w1-grid td button[aria-expanded=true] .w1-mark {outline:2px solid #5eead4}
      .w1-grid table {width:100%;border-collapse:collapse;table-layout:fixed;font-size:14px}
      .w1-grid th,.w1-grid td {padding:8px 2px;text-align:center;border-bottom:1px solid #334155;vertical-align:middle}
      .w1-grid th:first-child {width:35%;text-align:left;overflow-wrap:anywhere}
      .w1-grid th:last-child {width:12%}
      .w1-grid th small {display:block;font-weight:400}
      .w1-grid td small {display:none}
      .w1-mark {display:inline-grid;place-items:center;width:26px;height:26px;border-radius:7px;font-size:17px;font-weight:bold;color:#aabbd0}
      .w1-mark.pass {background:#123d32;color:#65f5ac}
      .w1-mark.fail {background:#491f2c;color:#ff919b}
      @container (max-width:620px){
        .w1-grid table,.w1-grid tbody {display:block}
        .w1-grid thead {position:absolute;clip-path:inset(50%);width:1px;height:1px;overflow:hidden}
        .w1-grid tr {display:grid;grid-template-columns:repeat(7,minmax(0,1fr)) minmax(43px,1.45fr);border-bottom:1px solid #334155;padding:6px 0}
        .w1-grid th:first-child {grid-column:1/-1;width:auto}
        .w1-grid td,.w1-grid th {padding:3px 0;border:none}
        .w1-grid td small {display:block;margin-bottom:3px}
        .w1-grid td:last-child {font-size:12px}
        .w1-mark {max-width:100%}
      }
      @media(max-width:639px){.w1-study .w1-series summary b {float:none;display:block}.w1-study .coop-field {width:100%}}
    `}</style>
    <header className="coop-header">
      <h2>W1 · {c.title}</h2>
      <button className="coop-button" onClick={()=>{setData(undefined);setError("");setFilter("");reload(n=>n+1);}}>{t.refresh}</button>

    </header>
    {error && <p role="alert" className="break-words">{reasonLabel(texts(language),error)} <code>{error}</code></p>}
    {!data&&!error && <output>{t.loadingHistory}</output>}
    {data && <>
      <select aria-label={c.filter} className="coop-field" value={filter} onChange={e=>setFilter(e.target.value)}>
        <option value="">{c.filter}</option>
        {models.map(m=><option key={m} value={m}>{m}</option>)}
      </select>
      {data.skipped>0 && <p role="alert">{t.skippedRuns} {data.skipped}</p>}
      <ModelTable operator={operator} models={filter?[filter]:models} groups={data.groups} c={c} lang={language}/>
      <details>
      <summary><strong>{c.more}</strong></summary>
      <p>{c.intro} {c.dates}</p>
      {c.titles.map((title,i)=>{
        const h=i+1;
        const series=splitSeries(data.groups,h,filter);
        const extra=probes.filter(({trial:r})=>h===3?!!r.control:h===5&&r.role==="A");
        const batches=h===3?[
          {title:c.order,info:c.orderInfo,items:extra.filter(({trial:r})=>r.control!=="control_example")},
          {title:c.control,info:c.separate,items:extra.filter(({trial:r})=>r.control==="control_example"||r.control==="control_plain")}
        ]:[{title:c.writer,info:c.writerInfo,items:extra}];
        const finding=h===6?c.declarations:c.partial;
        return <section className="coop-panel" key={h}>
          <small>H{h} · {series.length||(h===3&&extra.length)?finding:c.noData}</small>
          <h2>{title}</h2>
          {series.length>0 && <><b>{conclusion(series,h,c)}</b><p>{c.findings[i]}</p></>}
          <p><strong>{c.missing}</strong> · {c.gaps[i]}</p>
          {series.length>0 && <details open={h===1||h===6}>
            <summary>{c.tests} · {series.length}</summary>
            {h<=4 && <small>{c.plan} · {seriesPlan(h)}</small>}
            {h===7 && <small>{c.transfer}</small>}
            {series.map(g=><SeriesDetails operator={operator} key={JSON.stringify([g.id,g.rows[0].model,g.rows[0].sender])} group={g} c={c} h={h} lang={language}/>)}
          </details>}
          {batches.map(({title:label,info,items})=>items.length>0&&<div key={label}>
            <h3>{label}</h3>
            <small>{info}</small>
            {Array.from(new Set(items.map(x=>x.trial.model)),model=>{
              const results=items.filter(x=>x.trial.model===model);
              return <div key={model}>
                <p><strong>{name(model)}</strong> · {variants(results.map(x=>x.trial)).map(v=>format(v[0].variant)+" "+score(v)).join(" · ")}</p>
                {results.map(({trial:r,id,date})=><details key={JSON.stringify([id,r.variant,r.role,r.case,r.control])} className="w1-series">
                  <summary>
                    <strong>{format(r.variant)} · {r.case.replace(/^paired_/,"")} · {r.role} {r.passed?"✓":"✗"}</strong>
                    {r.control&&<div>{controlLabel(r.control,label,c)}</div>}
                    <small>OpenRouter · {stamp(date,language)} · {r.tokens??"—"} tok.</small>
                    <div>{checkSummary(r)}</div>
                    {r.fallback&&<small>{c[r.fallback]}</small>}
                  </summary>
                  <pre>{r.text}</pre>
                  <small>{r.issue} {r.cost_usd!=null&&"$"+r.cost_usd} · {id}</small>
                </details>)}
              </div>;
            })}
          </div>)}
        </section>;
      })}
      </details>
      {!filter && data.pending.length>0 && <details><summary>{c.pending} · {data.pending.length}</summary>
        {data.pending.map(p=><p key={p.id}>{stamp(p.date,language)} · {p.models.join(", ")} · {p.issue} · {p.id}</p>)}
      </details>}
    </>}
    <footer className="coop-panel">
      <h2>{c.legend}</h2>
      <dl>{c.terms.map(([term,meaning])=><div key={term}><dt>{term}</dt><dd>{meaning}</dd></div>)}</dl>
    </footer>
  </div>;
}
