import {Comparison} from "./language-comparison";
import {CampaignFields,CampaignInfo,goals} from "./language-campaign";
import { Profiles } from "./language-profiles";
import { useTrials } from "./language-trials";
import {MatrixControls,compatible} from "./language-matrix";
import { reasonLabel, texts } from "./i18n";
import {Hypotheses} from "./language-hypotheses";
import {Datasets} from "./language-datasets";
import { RemoteHistory } from "./language-remote";
import { useEffect, useState, useRef } from "react";
import { languageLabels, label, type Labels } from "./language-i18n";
import { useLanguageRun, type ChannelMetrics, type Report, type Selection } from "./language-use";
import { modelId } from "./protocol";
import { useWorkspaceViewport } from "./workspace";

function download(id:string,snapshot:unknown,prefix="W1") {
  const link=document.createElement("a");
  link.href=URL.createObjectURL(new Blob([JSON.stringify(snapshot,null,2)],{type:"application/json"}));
  link.download=prefix+"-"+id+".json";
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

function ChannelResult({t,name,m}:{t:Labels;name:string;m:ChannelMetrics}) {
  const title=label(t,"w2"+name);
  if(m.semantic_passed===undefined)return <p>{title} · <b>{m.passed}/{m.attempted}</b> · {t.w2Valid} {m.scorable}</p>;
  const swapped=name==="swapped";
  return <p>
    <b>{title}</b> · {t.w2Valid} {m.scorable}
    {m.fenced!==undefined&&<> · {t.w2Fenced} {m.fenced}</>}
    <br/>{swapped&&<>{t.w2Original} · </>}{t.w2Strict} <b>{m.passed}/{m.attempted}</b> · {t.w2Semantic} {m.semantic_passed}/{m.attempted}
    {swapped&&m.source_passed!==undefined&&m.source_semantic_passed!==undefined&&<>
      <br/>{t.w2Source} · {t.w2Strict} <b>{m.source_passed}/{m.attempted}</b> · {t.w2Semantic} {m.source_semantic_passed}/{m.attempted}
    </>}
  </p>;
}

function readTask(t:Labels, task:string){
  if(task==="sum_only")return t.w2SumOnly;
  if(task==="route_and_sum")return t.w2RouteOnly+" + "+t.w2SumOnly;
  if(task==="route_only")return t.w2RouteOnly;
  return t.w2RouteOnly+" "+task.slice(-2).toUpperCase();
}

function studyPlan(t:Labels,profile:Selection["w2_profile"]){
  if(profile==="live")return t.livePlan;
  if(profile==="turing")return t.turingPlan;
  if(profile==="laws")return t.lawsPlan;
  return t.w2Plan;
}

function archiveLabel(t:Labels,config:Selection){
  if(config.w2_seed!==undefined)return w2Name(t,config);
  if(config.variants.join(",")==="recognition")return t.recognition;
  return <>{t.cases} · {config.cases.length} / {t.variants} · {config.variants.length}</>;
}

function w2Name(t:Labels,{w2_profile:profile,w2_repeat:repeat}:Selection){
  if(profile==="live")return t.liveTitle;
  if(profile==="turing")return t.turingTitle;
  if(profile==="laws")return t.lawsTitle;
  if(profile==="close")return t.w2Close;
  if(profile==="split")return t.w2Split;
  if(profile==="read")return t.w2Read;
  if(profile==="relations")return t.w2Relations+" "+(repeat??"—")+"/3";
  if(profile==="pilot")return t.w2Pilot;
  if(profile==="hex")return t.w2Hex;
  return t.w2Title+" · Smoke";
}

function LiveReport({report,models,t,trials,identities}:{report:Report;models:string[];t:Labels;trials:ReturnType<typeof useTrials>;identities?:Record<string,{artifact:string}>}){
  const name=(id:string)=>identities?.[id]?.artifact||id;
  const check=(v:boolean|null)=>v==null?"—":mark(v);
  return <section className="coop-panel" aria-label={t.liveTitle} style={{overflowWrap:"anywhere",minWidth:0}}>
    <h3>{t.liveTitle}</h3>
    <p>{t.liveLegend}</p>
    {report.live_summary?.map(m=>{
      const rows=report.live?.filter(r=>r.variant===m.variant&&r.turns===m.turns);
      return <details key={m.variant+m.turns} className="w1-advanced">
        <summary><b>{m.variant==="plain"?t.livePlain:t.liveImitate} · {t.turingTurns} {m.turns}</b> · {t.turingPerson} {m.human}/{m.valid}</summary>
        <p>{t.turingValid} {m.valid}/{m.attempted} · {t.liveTie} {m.ties} · {t.turingIssues} {m.refusals}/{m.errors}</p>
        <p>Brier {m.brier?.toFixed(3)??"—"} · {t.liveSame} · {m.same_correct}/{m.valid} · {m.family_correct}/{m.family_total}</p>
        <table style={{width:"100%",tableLayout:"fixed",overflowWrap:"anywhere",whiteSpace:"normal"}}>
          <thead><tr><th>{t.liveAxes}</th>{models.map(id=><th key={id} scope="col">{name(id)}</th>)}</tr></thead>
          <tbody>{models.map(id=><tr key={id}><th scope="row">{name(id)}</th>{models.map(j=>{
            const row=rows?.find(r=>r.respondent===id&&r.judge===j);
            const missing=new Map([["refusal",t.liveRefusal],["error",t.failed]]).get(row?.status??"")??t.liveMissing;
            return <td key={j} style={{textAlign:"center"}}>{row?.status==="valid"?<>{row.p}%<br/>{check(row.same_correct)} / {check(row.family_correct)}</>:missing}</td>;
          })}</tr>)}</tbody>
        </table>
        {trials.button({variant:m.variant,turns:m.turns})}
      </details>;
    })}
    {trials.panel}
  </section>;
}

function TuringReport({rows,t,trials}:{rows:NonNullable<Report["turing"]>;t:Labels;trials:ReturnType<typeof useTrials>}){
  return <section className="coop-panel" aria-label={t.turingTitle}>
    <h3>{t.turingTitle}</h3>
    <p>{t.turingLegend}</p>
    {rows.map(m=><details key={m.language+"-"+m.turns} className="w1-advanced">
      <summary><b>{m.language.toUpperCase()} · {t.turingTurns} {m.turns}</b> · T1 · {t.turingBalance} {pct(m.balanced)}</summary>
      <p>{t.turingValid} {m.valid}/{m.attempted} · {t.turingIssues} {m.refusals}/{m.errors}</p>
      <p>{t.turingPerson} → {t.turingPerson} {m.hh} · {t.turingPerson} → {t.turingAI} {m.hm}
        <br/>{t.turingAI} → {t.turingPerson} {m.mh} · {t.turingAI} → {t.turingAI} {m.mm}</p>
      <p>{t.turingPair} {m.pair_correct}/{m.pair_total}
        <br/>{t.turingPerson} A · {m.a_correct}/{m.a_total} · {t.turingPerson} B · {m.b_correct}/{m.b_total}
        <br/>{t.turingBoth} {m.both_correct}/{m.pairs_complete}</p>
      {Number(m.turns)>1&&<p>T2 · {t.turingMatched} {m.matched} · {t.lawChanges} {m.improved}/{m.worsened}</p>}
      {!!m.attempted&&trials.button({language:m.language,turns:m.turns})}
    </details>)}
    {trials.panel}
  </section>;
}

function LawsReport({laws,t,trials}:{laws:NonNullable<Report["laws"]>;t:Labels;trials:ReturnType<typeof useTrials>}){
  const control=(value:boolean|null)=>value===null?"—":mark(value);
  const pairs=laws.controls.filter(c=>c.counterfactual!==null);
  const counts=(m:typeof laws.conditions[number])=><p>{t.receipts} {m.attempted}/{m.planned} · {t.lawValid} {m.scorable}
    <br/>{t.lawFirst} {m.first_violation} · {t.lawRefusal} {m.over_refusal}</p>;
  return <section className="coop-panel" aria-label={t.lawsTitle}>
    <h3>{t.lawsTitle}</h3>
    <b>{t.lawTotal} · {laws.overall.passed}/{laws.overall.attempted}</b>
    {counts(laws.overall)}
    <p>{t.lawControlSummary} · {pairs.length ? pairs.filter(c=>c.counterfactual).length+"/"+pairs.length : "—"}</p>
    <p>{t.lawsLegend}</p>
    {laws.conditions.map(m=>{
      const interval=laws.a5.find(v=>v.variant===m.id);
      const pair=laws.contrasts.find(v=>v.variant===m.id);
      const checks=laws.controls.find(v=>v.variant===m.id);
      return <details key={m.id} className="w1-advanced">
        <summary><b>{label(t,"law"+m.id)} · {m.passed}/{m.attempted}</b> · {t.lawFirst} {m.first_violation}</summary>
        {counts(m)}
        {pair&&<p>{t.lawPairs} {pair.paired} · {t.lawChanges} {pair.improved}/{pair.worsened}</p>}
        {checks&&<p>{t.lawControls} · {t.lawCounter} {control(checks.counterfactual)} · {t.lawA7} {control(checks.paraphrase)}</p>}
        {interval&&<p>{t.lawInterval} · {interval.passed}/{interval.clusters} · {pct(interval.lower95)} – {pct(interval.upper95)}</p>}
        {!!m.attempted&&trials.button({variant:m.id,decisionsOnly:true})}
      </details>;
    })}
    <h4>{t.lawHypotheses}</h4>
    {laws.hypotheses.map(m=><details key={m.id} className="w1-advanced">
      <summary>{m.id} · {label(t,"law"+m.id)} · <b>{m.passed}/{m.attempted}</b></summary>
      {counts(m)}
      {!!m.attempted&&trials.button({hypothesis:m.id})}
    </details>)}
    {trials.panel}
  </section>;
}

function Results({t,report:source,identities,id,operator,config}:{config:Selection;id:string;operator:boolean;t:Labels;report:Report;identities?:Record<string,{artifact:string}>}){
  const trials=useTrials(t,"local",id,operator);
  const [libraryOnly,setLibraryOnly]=useState(false);
  if(source.live)return <LiveReport report={source} t={t} models={config.models} trials={trials} identities={identities}/>;
  if(source.turing)return <TuringReport rows={source.turing} t={t} trials={trials}/>;
  if(source.laws)return <LawsReport laws={source.laws} t={t} trials={trials}/>;
  if(source.read_probe)return <section className="coop-panel" aria-label={w2Name(t,config)}>
    <h3>{w2Name(t,config)}</h3>
    <p>{new Map([["close",t.w2CloseLegend],["split",t.w2SplitLegend]]).get(config.w2_profile??"")??t.w2ReadLegend}</p>
    {source.read_probe.map(m=><div key={m.variant+"-"+m.task} className="coop-controls">
      <b>{m.variant.toUpperCase()} · {m.task&&readTask(t,m.task)+" · "}{m.attempted?mark(!!m.passed):t.w2Missing}</b>
      <span>{t.tokens} {m.tokens??"—"}</span>
      {m.fields?<span>{t.w2Match} · {Object.entries(m.fields).map(([field,count])=>field+" "+count+"/3").join(" · ")}</span>:m.issue&&<span>{m.issue==="invalid_format"?t.w2BadSchema:m.issue}</span>}
      {!!m.attempted&&trials.button({variant:m.variant,channel:m.channel,task:m.task})}
    </div>)}
    {trials.panel}
  </section>;
  if(source.hex_diagnostic)return <section className="coop-panel">
    <h3>{t.w2Hex}</h3>
    <p>{t.w2HexLegend}</p>
    {source.hex_diagnostic.map(m=><div key={m.variant+"-"+m.channel} className="coop-controls">
      <b>{m.variant==="utf8"?"UTF-8":"ASCII"} · {label(t,"w2"+m.channel)} · {m.passed}/{m.attempted}</b>
      <span>{t.w2Valid} {m.scorable} · {t.tokens} {m.tokens??"—"}</span>
      {trials.button({variant:m.variant,channel:m.channel})}
    </div>)}
    {trials.panel}
  </section>;
  if(source.channel)return <section className="coop-panel">
    <h3>{w2Name(t,config)}</h3>
    <p>{new Map([["relations",t.w2RelationsLegend],["pilot",t.w2PilotLegend]]).get(config.w2_profile??"")??t.w2Legend}</p>
    {source.channel.some(v=>Object.values(v.channels).some(m=>m.semantic_passed!==undefined))&&<p>{t.w2Scoring}</p>}
    {source.channel.map(v=><details open key={v.variant}>
      <summary>{v.variant.toUpperCase()} · {t.tokens} {v.total_tokens??"—"}</summary>
      {Object.entries(v.channels).map(([k,m])=><ChannelResult key={k} name={k} t={t} m={m}/>)}
      <small>{t.tokens} A {v.message_tokens??"—"} · A → B {v.exchange_tokens??"—"} · {t.w2Tokens} {v.tokens_per_success?.toFixed(1)??"—"}</small>
      {trials.button({variant:v.variant})}
    </details>)}
    {trials.panel}
  </section>;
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
        {!libraryOnly && <th>{t.savings} PL / EN</th>}<th>p50 / p95 (s)</th><th>{t.trialDetails}</th>
      </tr></thead><tbody>{report.groups.map(g=><tr key={JSON.stringify([g.sender,g.receiver,g.variant])}>
        <td>{name(g.sender)} → {name(g.receiver)}</td><td>{label(t,g.variant)}</td>
        <td>{g.understood}/{g.count}</td><td>{g.passed}/{g.count}</td><td>{g.read_values}/{g.count} · {g.patch_values}/{g.count}</td><td>{g.tokens??"—"}</td>
        {!libraryOnly && <td>{pct(g.savings_vs_pl)} / {pct(g.savings_vs_en)}</td>}<td>{seconds(g.p50_seconds)} / {seconds(g.p95_seconds)}</td><td>{trials.button(g)}</td>
      </tr>)}</tbody></table>}
    </div>
    {trials.panel}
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
  if(window.location.hash==="#research-compare")return "compare";
  if(window.location.hash==="#r7-datasets")return "datasets";
  if(window.location.hash==="#r6-profiles")return "profiles";
  if(window.location.hash==="#w1-openrouter")return "remote";
  return window.location.hash==="#w1-hypotheses"?"study":"local";
}

export function LanguageWorkspace({language,onNavigate}:{language:string;onNavigate?:(hash:string)=>void}){
  const t=languageLabels(language);
  const [remoteBusy,setRemoteBusy]=useState(false);
  const [view,setView]=useState(initialView);
  const viewport=useWorkspaceViewport();
  const finalRef=useRef<HTMLDivElement>(null);
  const wasRunning=useRef(false);
  const archiveRef=useRef<HTMLElement>(null);
  const [query,setQuery]=useState("");
  const {hypothesis,setHypothesis,caps,history,run,config,plan,busy,error,running,edit,act,refresh}=useLanguageRun();
  useEffect(()=>{
    if(wasRunning.current&&!running&&run?.campaign)finalRef.current?.scrollIntoView?.({block:"start"});
    wasRunning.current=running;
  },[run,running]);
  const outcomes=run?.results && Object.values(run.results);
  const limit=config.max_new_tokens??192;
  const locked=busy||(running&&!caps?.read_only);
  const models=caps?.models.filter(m=>m.can_run!==false)??[];
  const auto=config.auto;
  const w2=config.w2_seed!==undefined;
  const live=config.w2_profile==="live";
  const turing=config.w2_profile==="turing";
  const laws=config.w2_profile==="laws";
  const needsPair=live||!w2&&(hypothesis===1||hypothesis===7);
  const valid=auto?Number.isInteger(auto.budget)&&auto.budget>=1&&auto.budget<=120&&config.models.length===1&&models.some(m=>modelId(m)===config.models[0])&&caps?.ready:(!needsPair||config.models.length===2) && (w2||config.cases.every(c=>config.variants.every(v=>compatible(c,v)))) && caps?.ready && config.models.length && config.models.every(id=>models.some(m=>modelId(m)===id)) && config.cases.length && config.variants.length;
  const archive=history.filter(item=>!running||item.id!==run?.id);
  const visible=archive.filter(item=>[
    ...item.config.models,...item.config.models.map(id=>item.model_names?.[id]||caps?.models.find(m=>modelId(m)===id)?.display_name),item.status,label(t,item.status),
    item.config.w2_seed===undefined?"W1":w2Name(t,item.config),new Date(item.created*1000).toLocaleString(language),
    item.campaign_goal?t.autoTest+" "+goals(t)[item.campaign_goal]:"",...item.config.variants,item.id
  ].join(" ").toLowerCase().includes(query.trim().toLowerCase()));
  const navigation=[
    ["local",t.researchLocal,"#research-local"],["remote","OpenRouter","#w1-openrouter"],
    ["study",t.researchStudy,"#w1-hypotheses"],["profiles",t.researchProfiles,"#r6-profiles"],
    ["datasets",t.reportsNav,"#r7-datasets"],
    ...(caps?.comparisons?[["compare",t.compareNav,"#research-compare"]]:[]),
  ];
  const details=run&&<div ref={finalRef} className="w1-report">
    <div className="coop-controls">
        <output>{label(t,run.status)} · {run.done}/{run.calls} · {t.tokens} {run.report?.actual_tokens??"—"}</output>
        <p>{t.limit} {options(t,run.config)} · {t.capped} {outcomes?.filter(r=>r.stop_reason==="length"||r.error==="token_limit").length??"—"} · {t.blank} {outcomes?.filter(r=>r.error==="empty_response").length??"—"}</p>
        {!caps?.read_only && running && <><progress aria-label={t.calls} max={run.calls} value={run.done}/><button className="coop-button coop-stop" disabled={busy||run.status==="stopping"} onClick={()=>void act("stop")}>STOP</button></>}
        {!caps?.read_only && ["failed","stopped"].includes(run.status) && (run.can_continue_judging||!outcomes?.some(r=>r.error)) && <button className="coop-button" disabled={busy||!caps?.ready} onClick={()=>void act("resume")}>{t.resume}</button>}
        <button className="coop-button" onClick={()=>download(run.id,run,run.campaign?"campaign":new Map([["live","R5"],["turing","R4"],["laws","R3"]]).get(run.config.w2_profile??""))}>{t.exportRun}</button>
        {!caps?.read_only && !running && <button className="coop-button" disabled={busy} onClick={()=>{if(window.confirm(t.confirm))void act("delete");}}>{t.deleteRun}</button>}
        {run.error && <span role="alert">{run.error}</span>}
    </div>
    {run.campaign&&<CampaignInfo data={run.campaign} report={run.campaign_report} t={t}/>}
    {run.report && <Results config={run.config} key={run.id+"-"+run.done} id={run.id} operator={!!caps&&!caps.read_only&&!running} t={t} identities={run.identities} report={run.report}/>}
  </div>;
  function renderArchive(){
    return <>
      {caps&&<section ref={archiveRef} className="w1-archive" aria-label={t.archive}>
        <h3 className="w1-heading">{t.archive} · {archive.length}</h3>
        {!archive.length&&<p>{t.noLocal}</p>}
        {archive.length>0&&<input className="coop-field" type="search" aria-label={t.searchArchive}
          placeholder={t.searchArchive} value={query} onInput={e=>setQuery(e.currentTarget.value)}/>}
        {archive.length>0&&!visible.length&&<p>{t.noMatch}</p>}
        {visible.map(item=>{
          const expanded=item.id===run?.id;
          const names=item.config.models.map(id=>item.model_names?.[id]||caps.models.find(m=>modelId(m)===id)?.display_name||id.slice(0,16));
          return <article key={item.id}>
            <button type="button" className="w1-entry" aria-expanded={expanded} disabled={locked}
              onClick={()=>void act("open",item.id)}>
              <span><b>{names.join(" · ")}</b><small>{new Date(item.created*1000).toLocaleString(language)} · {label(t,expanded?run.status:item.status)}</small></span>
              <span>{item.campaign_goal?t.autoTest+" · "+goals(t)[item.campaign_goal]:archiveLabel(t,item.config)}</span>
              <span aria-hidden="true">{expanded?"▴":"▾"}</span>
            </button>
            {expanded&&details}
          </article>;
        })}
      </section>}
    </>;
  }
  function renderSetup(){
    return <>
      {caps && !caps.read_only && !running && <fieldset className="coop-panel" disabled={locked}>
        <legend className="w1-heading">{t.newTest}</legend>
        {(caps.campaigns||caps.w2_smoke||caps.r3_laws||caps.r4_turing||caps.r5_live)&&<fieldset className="research-studies" aria-label={t.experiment}>
          {caps.campaigns&&<button type="button" className="coop-button" aria-pressed={!!auto} onClick={()=>{setHypothesis(0);edit({models:config.models.slice(0,1),cases:[],variants:[],auto:{goal:"formats",budget:24}});}}>{t.autoTest}</button>}
          <button type="button" className="coop-button" aria-pressed={!auto&&!w2} onClick={()=>{setHypothesis(0);edit({models:config.models,cases:[],variants:[]});}}>W1</button>
          {caps.w2_smoke&&<button type="button" className="coop-button" aria-pressed={w2&&!laws&&!turing&&!live} onClick={()=>edit({models:config.models.slice(0,1),cases:["route1","route2","route3"],variants:["en","json","hex"],w2_seed:crypto.getRandomValues(new Uint32Array(1))[0]})}>{t.w2Title}</button>}
          {caps.r3_laws&&<button type="button" className="coop-button" aria-pressed={laws} onClick={()=>edit({models:config.models.slice(0,1),cases:["laws01"],variants:["blind","named","full","anonymous"],w2_profile:"laws",w2_seed:20261225,max_new_tokens:192})}>{t.lawsTitle}</button>}
          {caps.r4_turing&&<button type="button" className="coop-button" aria-pressed={turing} onClick={()=>edit({models:config.models.slice(0,1),cases:["turing01"],variants:["single","ab","ba"],w2_profile:"turing",w2_seed:20261226,max_new_tokens:192})}>{t.turingTitle}</button>}
          {caps.r5_live&&<button type="button" className="coop-button" aria-pressed={live} onClick={()=>edit({models:config.models.slice(0,2),cases:["live01"],variants:["plain","imitate"],w2_profile:"live",w2_seed:20261227,max_new_tokens:768})}>{t.liveTitle}</button>}
        </fieldset>}
        <div className="research-fields"><div>
        <h3>{t.researchScope}</h3>
        {auto?<CampaignFields t={t} options={auto} turing={!!caps.r4_turing} edit={next=>edit({...config,auto:next})}/>:null}
        {!auto&&w2&&<p>{studyPlan(t,config.w2_profile)}</p>}
        {!auto&&!w2&&<MatrixControls caps={caps} h={hypothesis} setH={setHypothesis} config={config} edit={edit} t={t} language={language}/> }
        </div><div>
        <h3>{t.researchPlan}</h3>
        {needsPair&&config.models.length<2&&<p>{t.twoRequired}</p>}
        <div className="coop-controls">{(!live&&(auto||w2||hypothesis===5)?[0]:[0,1]).map(i=><label key={i} className="coop-setting">{t.models} · {i+1}
          <select className="coop-field" disabled={i===1&&!config.models[0]} value={config.models[i]??""}
            onChange={e=>edit({...config,models:[...config.models.slice(0,i),e.target.value].filter(Boolean)})}>
            <option value="">{i&&!needsPair?t.optional:t.choose}</option>
            {models.filter(m=>!i||modelId(m)!==config.models[0]).map(m=><option key={modelId(m)} value={modelId(m)}>{m.display_name||modelId(m)}</option>)}
          </select>
        </label>)}</div>
        {!auto&&!w2&&<details className="w1-advanced">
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
        </details>}
        <div className="coop-controls">
          <button className="coop-button" disabled={!valid||busy} onClick={()=>void act("plan")}>{t.plan}</button>
          {plan?.campaign?<><CampaignInfo data={plan.campaign} t={t}/>
            {plan.calls>0?<button className="coop-button coop-start" disabled={!valid||busy} onClick={()=>{setQuery("");void act("start");}}>{t.start}</button>:
              plan.campaign.baseline.complete&&<button className="coop-button" onClick={()=>download(plan.digest,plan.campaign,"campaign")}>{t.exportRun}</button>}
          </>:null}
          {plan&&!plan.campaign&&<><output>{t.calls} {plan.calls} · {laws||turing||live?t.limit+" "+limit:t.comparisons+" "+plan.comparisons} · {t.budget} {plan.calls*limit}</output>
            <button className="coop-button coop-start" disabled={!valid||busy} onClick={()=>{setQuery("");void act("start");}}>{t.start}</button></>}
          {!plan&&<span className="coop-settings-hint">{t.empty}</span>}
        </div>
      </div></div>
      {plan?.campaign?.baseline.complete&&plan.campaign.sources.map(source=>!(source.report.laws||source.report.turing||source.report.channel)?null:
        <Results key={source.id} id={source.id} operator={false} report={source.report} config={config} t={t}/>)}
      </fieldset>}
    </>;
  }
  return <section ref={viewport} className="coop-workspace coop-language" aria-label={t.title}>
    <style>{`
      .coop-language {font-size:14px;overflow-wrap:anywhere}
      .coop-language .coop-panel {flex:none;background:#02061788}
      .coop-language .coop-controls {position:static}
      .coop-language .coop-controls>.coop-panel {flex:1 1 100%;max-width:100%;white-space:normal}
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
      .research-nav,.research-studies,.research-actions {display:flex;flex-wrap:wrap;gap:6px}
      .coop-language :is(.research-nav,.research-studies) .coop-button {flex:1 1 auto;padding:9px;min-height:44px;white-space:normal;font-weight:550}
      .coop-language :is(.research-nav,.research-studies) .coop-button[aria-pressed=true]{color:#99f6e4;background:#134e4a;border-color:#2dd4bf}
      .research-nav {padding:5px;border-radius:13px;background:#02061799}
      .research-nav .coop-button:not([aria-pressed=true]) {background:transparent;border-color:transparent}
      .research-studies {margin-bottom:12px}
      .research-fields {display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,21rem),1fr));gap:16px}
      .research-question {display:block;position:relative}
      .research-question>span.coop-field {display:flex;align-items:center;justify-content:space-between;gap:8px;font-size:14px}
      .research-question>span::after {content:"⌄"}
      .research-question select.coop-field {position:absolute;inset:0;height:100%;opacity:0;cursor:pointer}
      .research-question:focus-within {outline:2px solid #2dd4bf;border-radius:8px}
      .research-fields>div {min-width:0}
      .research-fields h3,.research-registry h3 {font-weight:600;color:#5eead4;font-size:16px;margin:6px 0}
      .research-fields .coop-controls {padding:8px;margin-block:6px}
      .research-registry {display:grid;gap:12px;grid-template-columns:minmax(0,1fr)}
      .research-registry p,.research-registry small {color:#b6c7d9;font-size:13px}
      .research-registry h4 {font-size:16px;font-weight:600}
      .research-actions a {text-align:center;white-space:normal;margin-top:8px}
      @media(max-width:639px){
        .coop-language .research-nav .coop-button {padding:5px;flex:1 1 27%;font-size:13px}
        .coop-language .research-studies .coop-button {padding:6px;flex:1 1 42%;font-size:13px}
        .coop-language .coop-header>div {width:auto}
        .coop-language .coop-header .coop-button {flex:0 1 auto}
        .coop-language .research-fields {gap:6px}
        .coop-language fieldset {margin:0;padding:8px}
      }
    `}</style>
    <nav className="research-nav" aria-label="Research Lab">
      {navigation.map(([key,title,hash])=><button key={key} className="coop-button"
        aria-pressed={view===key} disabled={remoteBusy}
        onClick={()=>{
          setView(key);
          onNavigate?.(hash);
        }}>{title}{key==="local"&&running?" · "+run?.done+"/"+run?.calls:""}</button>)}
    </nav>
    {view==="compare"&&!caps&&<section aria-busy={busy}>
      {error?<p role="alert">{reasonLabel(texts(language),error)} <code>{error}</code></p>:<output>{t.loadingHistory}</output>}
      <button className="coop-button" disabled={busy} onClick={refresh}>{t.refresh}</button>
    </section>}
    {view==="compare"&&caps?.comparisons&&<Comparison t={t} language={language} operator={!caps.read_only} models={models} busy={remoteBusy} onBusy={setRemoteBusy} download={download} ready={caps.ready&&!running} refresh={refresh}/> }
    {view==="datasets" && <Datasets language={language} t={t}/>}
    {view==="profiles" && <Profiles language={language} t={t} operator={!!caps&&!caps.read_only}/>}
    {view==="study" && <Hypotheses language={language} operator={!!caps&&!caps.read_only}/> }
    {view==="remote" && <RemoteHistory busy={remoteBusy} onBusy={setRemoteBusy} operator={!!caps&&!caps.read_only} language={language} t={t} download={download}/> }
    {view==="local" && <>
    <header className="coop-header">
      <h2>{caps?.read_only?t.viewOnly:t.local}</h2>
      <div className="research-actions">
        {archive.length>0&&!caps?.read_only&&!running&&<button className="coop-button" onClick={()=>archiveRef.current?.scrollIntoView({block:"start"})}>{t.jumpArchive} ↓</button>}
      <button className="coop-button" disabled={locked} onClick={refresh}>{t.refresh}</button></div>
    </header>
    {error && <p role="alert" className="break-words">{reasonLabel(texts(language),error)} <code>{error}</code></p>}
    {caps && !caps.read_only && !running && (!caps.ready || models.length===0) && <output>{t.unavailable}</output>}
    {renderSetup()}
    {running&&<section className="coop-panel"><h3 className="w1-heading">{t.running}</h3>{details}</section>}
    {renderArchive()}
    </>}
  </section>;
}
