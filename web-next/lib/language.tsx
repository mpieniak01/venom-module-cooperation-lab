import {MatrixControls,compatible} from "./language-matrix";
import { reasonLabel, texts } from "./i18n";
import {Hypotheses} from "./language-hypotheses";
import {hypothesisCopy} from "./language-hypotheses-i18n";
import { RemoteHistory } from "./language-remote";
import { useState } from "react";
import { languageLabels, label, type Labels } from "./language-i18n";
import { useLanguageRun, type Report, type Selection } from "./language-use";
import { modelId } from "./protocol";
import { useWorkspaceViewport } from "./workspace";

function download(id:string,snapshot:unknown) {
  const link=document.createElement("a");
  link.href=URL.createObjectURL(new Blob([JSON.stringify(snapshot,null,2)],{type:"application/json"}));
  link.download="W1-"+id+".json";
  link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),1000);
}
const seconds=(v:number|null)=>v==null?"—":v.toFixed(2);
const pct=(v:number|null)=>v==null?"—":(v*100).toFixed(1)+"%";
const mark=(value:boolean)=>value?"✓":"✗";

function options(t:Labels,config:Selection) {
  return [config.max_new_tokens??192,config.single_field?t.single:t.allFields].join(" · ");
}

const paired=(key:string)=>key.startsWith("paired_");

function libraryVariant(key:string) {
  return ["lib_toon","lib_json","lib_toon_flip","lib_json_flip"].includes(key);
}

function Results({t,report:source,identities}:{t:Labels;report:Report;identities?:Record<string,{artifact:string}>}){
  const [libraryOnly,setLibraryOnly]=useState(false);
  const libraryRow=(item:{variant:string})=>libraryVariant(item.variant);
  const report=libraryOnly ? {
    rows:source.rows.filter(libraryRow),
    groups:source.groups.filter(libraryRow),
    pairs:source.pairs?.filter(libraryRow),
    recognition:[]
  } : source;
  const name=(id:string)=>id?(identities?.[id]?.artifact||id):t.reference;
  return <section className="coop-panel">
    <h2>{report.rows.length ? t.comparisons+" · "+report.rows.length : t.recognition}</h2>
    {source.groups.some(libraryRow) && <label><input type="checkbox" checked={libraryOnly} onChange={e=>setLibraryOnly(e.target.checked)}/> {t.libraryOnly}</label>}
    <p>{t.diagnostic}</p>
    {!!report.pairs?.length && <details><summary>{t.pairs} · B1 {report.pairs.filter(p=>p.understood).length}/{report.pairs.length} · B2 {report.pairs.filter(p=>p.passed).length}/{report.pairs.length}</summary>
      {report.pairs.map(p=><p key={JSON.stringify([p.receiver,p.variant,p.case])}>{name(p.receiver)} · {p.case} · {label(t,p.variant)} · B1 {mark(p.understood)} · B2 {mark(p.passed)} · {t.values} {mark(p.read_values)} / {mark(p.patch_values)}</p>)}
    </details>}
    {report.recognition.map(r=><details open={!report.rows.length} key={name(r.model)}><summary>{t.recognition} · {name(r.model)}</summary><pre>{r.error||r.text}</pre></details>)}
    <div style={{overflowX:"auto"}}>
      {report.groups.length>0 && <table><thead><tr>
        <th>A → B</th><th>{t.variants}</th><th>{t.understood}</th><th>{t.patch}</th><th>{t.values}</th><th>{t.tokens}</th>
        {!libraryOnly && <th>{t.savings} PL / EN</th>}<th>p50 / p95 (s)</th>
      </tr></thead><tbody>{report.groups.map(g=><tr key={JSON.stringify([g.sender,g.receiver,g.variant])}>
        <td>{name(g.sender)} → {name(g.receiver)}</td><td>{label(t,g.variant)}</td>
        <td>{g.understood}/{g.count}</td><td>{g.passed}/{g.count}</td><td>{g.read_values}/{g.count} · {g.patch_values}/{g.count}</td><td>{g.tokens??"—"}</td>
        {!libraryOnly && <td>{pct(g.savings_vs_pl)} / {pct(g.savings_vs_en)}</td>}<td>{seconds(g.p50_seconds)} / {seconds(g.p95_seconds)}</td>
      </tr>)}</tbody></table>}
    </div>
    {report.rows.length>0 && <h3>{t.details}</h3>}
    {report.rows.map(r=><details key={JSON.stringify([r.sender,r.receiver,r.case,r.variant])}>
      <summary>{r.case} · {label(t,r.variant)} · {name(r.sender)} → {name(r.receiver)} · {t.understood} {mark(r.understood)} · {t.patch} {mark(r.passed)}{paired(r.variant) && typeof r.map_exact==="boolean" && <> · {t.mapExact} {mark(r.map_exact)}</>}</summary>
      {r.error && <p role="alert">{r.error}</p>}
      <p>{t.tokens} {r.tokens??"—"} · {seconds(r.seconds)} s</p>
      <b>{r.sender?"A":t.reference} · {t.message}</b><pre>{r.message||"∅"}</pre>
      <b>B1 · {t.interpretation}</b><pre>{r.interpretation}</pre>
      {Object.entries(r.interpret_checks).map(([k,v])=><span key={k}>{mark(v)} {k}　</span>)}
      <p><b>B2 · {t.patch}</b></p><pre>{r.patch}</pre>
      {Object.entries(r.patch_checks).map(([k,v])=><span key={k}>{mark(v)} {k}　</span>)}
    </details>)}
  </section>;
}

function initialView():string {
  if(typeof window==="undefined")return "local";
  if(window.location.hash==="#w1-openrouter")return "remote";
  return window.location.hash==="#w1-hypotheses"?"study":"local";
}

export function LanguageWorkspace({language}:{language:string}){
  const t=languageLabels(language);
  const [remoteBusy,setRemoteBusy]=useState(false);
  const [view,setView]=useState(initialView);
  const viewport=useWorkspaceViewport();
  const {hypothesis,setHypothesis,caps,history,run,config,plan,busy,error,running,edit,act,refresh}=useLanguageRun();
  const outcomes=run?.results && Object.values(run.results);
  const limit=config.max_new_tokens??192;
  const locked=busy||(running&&!caps?.read_only);
  const models=caps?.models.filter(m=>m.can_run!==false)??[];
  const needsPair=hypothesis===1||hypothesis===7;
  const valid=(!needsPair||config.models.length===2) && config.cases.every(c=>config.variants.every(v=>compatible(c,v))) && caps?.ready && config.models.length && config.models.every(id=>models.some(m=>modelId(m)===id)) && config.cases.length && config.variants.length;
  const archive=history.filter(item=>!running||item.id!==run?.id);
  const details=run&&<div className="w1-report">
    <div className="coop-controls">
        <output>{label(t,run.status)} · {run.done}/{run.calls} · {t.tokens} {run.report?.actual_tokens??"—"}</output>
        <p>{t.limit} {options(t,run.config)} · {t.capped} {outcomes?.filter(r=>r.stop_reason==="length"||r.error==="token_limit").length??"—"} · {t.blank} {outcomes?.filter(r=>r.error==="empty_response").length??"—"}</p>
        {!caps?.read_only && running && <><progress aria-label={t.calls} max={run.calls} value={run.done}/><button className="coop-button coop-stop" disabled={busy||run.status==="stopping"} onClick={()=>void act("stop")}>STOP</button></>}
        {!caps?.read_only && ["failed","stopped"].includes(run.status) && !outcomes?.some(r=>r.error) && <button className="coop-button" disabled={busy||!caps?.ready} onClick={()=>void act("resume")}>{t.resume}</button>}
        <button className="coop-button" onClick={()=>download(run.id,run)}>{t.exportRun}</button>
        {!caps?.read_only && !running && <button className="coop-button" disabled={busy} onClick={()=>{if(window.confirm(t.confirm))void act("delete");}}>{t.deleteRun}</button>}
        {run.error && <span role="alert">{run.error}</span>}
    </div>
    {run.report && <Results key={run.id} t={t} identities={run.identities} report={run.report}/>}
  </div>;
  return <section ref={viewport} className="coop-workspace coop-language" aria-label={t.title}>
    <style>{`
      .coop-language {font-size:14px;overflow-wrap:anywhere}
      .coop-language .coop-panel {flex:none;background:#02061788}
      .coop-language .coop-controls {position:static}
      .coop-language .coop-setting {flex:1 1 14rem}
      .coop-language fieldset {min-width:0}
      .w1-heading {font-size:1.15rem;font-weight:650;padding:4px 8px;color:#5eead4}
      .w1-archive {margin-top:16px;border-top:2px solid #94a3b855;padding-top:14px;display:grid;gap:8px;grid-template-columns:minmax(0,1fr)}
      .w1-archive .w1-heading {color:#e2e8f0}
      .w1-entry {display:grid;grid-template-columns:minmax(0,1fr) auto auto;gap:12px;align-items:center;width:100%;padding:12px 14px;text-align:left;background:#0f172a99;border:1px solid #ffffff26;border-radius:10px;cursor:pointer}
      .w1-entry small {display:block;margin-top:3px;color:#cbd5e1}
      .w1-entry:hover,.w1-entry[aria-expanded=true] {border-color:#5eead4;background:#134e4a55}
      .w1-report {display:grid;grid-template-columns:minmax(0,1fr);gap:10px;padding-block:10px}
      .w1-matrix {display:grid;grid-template-columns:minmax(0,1fr);gap:8px;margin-bottom:12px}
      .w1-matrix select {width:100%;min-width:0;text-overflow:ellipsis}
      .w1-matrix button[aria-pressed=true] {background:#064e3b;color:white}
      .w1-options {display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,15rem),1fr));gap:4px}
      .w1-options label {display:flex;align-items:center;gap:8px;cursor:pointer;min-height:42px}
      .w1-options label:first-child {grid-column:1/-1}
      .w1-options input {width:18px;height:18px;flex:none}
      .coop-language input,.coop-language progress {accent-color:#34d399}
      .coop-language summary {cursor:pointer;padding:10px 0}
      .coop-language details {border-top:1px solid #ffffff22}
      .coop-language > * {flex:none;min-width:0}
      .coop-language select {max-width:100%}
      .coop-remote-grid {display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,26rem),1fr));gap:12px}
      .coop-remote-grid button {display:grid;gap:6px;min-width:0;text-align:left;cursor:pointer;white-space:normal}
      .coop-remote-grid button:hover,.coop-remote-grid button:focus-visible,.coop-language button[aria-pressed=true] {outline:1px solid #5eead4}
      .coop-language pre {white-space:pre-wrap;overflow-wrap:anywhere;background:#020617;padding:12px;border-radius:8px}
      .coop-language table {width:100%;text-align:left;white-space:nowrap;margin:8px 0;font-size:13px}
      .coop-language td,.coop-language th {padding:8px;border-bottom:1px solid #ffffff22}
      .coop-language th,.coop-language b {color:#5eead4}
      .coop-language [role=alert] {color:#fda4af}
      @media(max-width:639px){
        .w1-entry {grid-template-columns:minmax(0,1fr) auto;gap:5px}
        .w1-entry span:last-child {grid-column:2;grid-row:1/3}
        .coop-workspace.coop-language {height:auto;overflow:visible}
        .coop-language .coop-button {flex:1 1 auto;min-height:44px;white-space:normal}
        .coop-language .coop-field {font-size:16px;min-height:44px}
        .coop-language summary {min-height:44px}
        .coop-language .coop-header>div {width:100%}
        .coop-language .coop-remote-grid {grid-template-columns:minmax(0,1fr)}
      }
    `}</style>
    <div className="coop-controls">
      <button className="coop-button" disabled={remoteBusy} aria-pressed={view==="local"} onClick={()=>setView("local")}>{t.local}</button>
      <button className="coop-button" disabled={remoteBusy} aria-pressed={view==="remote"} onClick={()=>setView("remote")}>{t.remote}</button>
      <button className="coop-button" disabled={remoteBusy} aria-pressed={view==="study"} onClick={()=>setView("study")}>{hypothesisCopy(language).title}</button>
    </div>
    {view==="study" && <Hypotheses language={language}/> }
    {view==="remote" && <RemoteHistory busy={remoteBusy} onBusy={setRemoteBusy} operator={!!caps&&!caps.read_only} language={language} t={t} download={download}/> }
    {view==="local" && <>
    <header className="coop-header"><div><h2>W1 · {t.local}</h2><p>{caps?.read_only?t.viewOnly:t.intro}</p></div>
      <button className="coop-button" disabled={locked} onClick={refresh}>{t.refresh}</button>
    </header>
    {error && <p role="alert" className="break-words">{reasonLabel(texts(language),error)} <code>{error}</code></p>}
    {caps && !caps.read_only && !running && (!caps.ready || models.length===0) && <output>{t.unavailable}</output>}
    {caps && !caps.read_only && !running && <fieldset className="coop-panel" disabled={locked}>
      <legend className="w1-heading">{t.newTest}</legend>
      <MatrixControls caps={caps} h={hypothesis} setH={setHypothesis} config={config} edit={edit} t={t} language={language}/>
      {needsPair&&config.models.length<2&&<p>{t.twoRequired}</p>}
      <div className="coop-controls">{(hypothesis===5?[0]:[0,1]).map(i=><label key={i} className="coop-setting">{t.models} · {i+1}
        <select className="coop-field" disabled={i===1&&!config.models[0]} value={config.models[i]??""}
          onChange={e=>edit({...config,models:[...config.models.slice(0,i),e.target.value].filter(Boolean)})}>
          <option value="">{i&&!needsPair?t.optional:t.choose}</option>
          {models.filter(m=>!i||modelId(m)!==config.models[0]).map(m=><option key={modelId(m)} value={modelId(m)}>{m.display_name||modelId(m)}</option>)}
        </select>
      </label>)}</div>
      <details className="w1-advanced">
      <summary>{t.advanced}</summary>
      <p className="coop-settings-hint">{t.directions}</p>
      <div className="coop-controls">
        <label className="coop-setting">{t.limit}
          <select className="coop-field" value={limit} onChange={e=>edit({...config,max_new_tokens:e.target.value==="768"?768:192})}>
            <option value="192">192</option><option value="768">768</option>
          </select>
        </label>
        <label><input type="checkbox" checked={config.single_field??false} onChange={e=>edit({...config,single_field:e.target.checked})}/> {t.single}</label>
      </div>
      <p className="coop-settings-hint">{t.cost}</p>
      </details>
      <div className="coop-controls">
        <button className="coop-button" disabled={!valid||busy} onClick={()=>void act("plan")}>{t.plan}</button>
        {plan?<><output>{t.calls} {plan.calls} · {t.comparisons} {plan.comparisons} · {t.budget} {plan.calls*limit}</output>
          <button className="coop-button coop-start" disabled={!valid||busy} onClick={()=>void act("start")}>{t.start}</button></>:<span className="coop-settings-hint">{t.empty}</span>}
      </div>
    </fieldset>}
    {running&&<section className="coop-panel"><h3 className="w1-heading">{t.running}</h3>{details}</section>}
    {caps&&<section className="w1-archive" aria-label={t.archive}>
      <h3 className="w1-heading">{t.archive} · {archive.length}</h3>
      {!archive.length&&<p>{t.noLocal}</p>}
      {archive.map(item=>{
        const expanded=item.id===run?.id;
        const names=item.config.models.map(id=>item.model_names?.[id]||caps.models.find(m=>modelId(m)===id)?.display_name||id.slice(0,16));
        return <article key={item.id}>
          <button type="button" className="w1-entry" aria-expanded={expanded} disabled={locked}
            onClick={()=>void act("open",item.id)}>
            <span><b>{names.join(" · ")}</b><small>{new Date(item.created*1000).toLocaleString(language)} · {label(t,expanded?run.status:item.status)}</small></span>
            <span>{item.config.variants.join(",")==="recognition"?t.recognition:
              <>{t.cases} · {item.config.cases.length} / {t.variants} · {item.config.variants.length}</>}</span>
            <span aria-hidden="true">{expanded?"▴":"▾"}</span>
          </button>
          {expanded&&details}
        </article>;
      })}
    </section>}
    </>}
  </section>;
}
