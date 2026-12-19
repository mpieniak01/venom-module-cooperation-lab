import {useEffect,useRef,useState} from "react";
import {failureCode,request} from "./api";
import {reasonLabel,texts} from "./i18n";
import {label,type Labels} from "./language-i18n";
import {prices,routerCatalog} from "./language-router-picker";
import {modelId,type Model} from "./protocol";

type Scores=Record<string,{read:boolean;patch:boolean}>;
type Round={case:string;local_tokens?:number;remote_tokens?:number;cost?:string;local:Scores;remote:Scores;ids:string[];source:string|null;providers:string[]};
type Result={
  request:{local:string;remote:string;remote_limit?:number;calls:number;usd:string};rounds:Round[];
  decision:{paired:number;recommendation:"local"|"remote"|"insufficient"|"stop_quality"|"neither";formats:Record<string,string[]>};
  calls:number;maximum_usd:string;
};
const budgets={formats:32,exchange:28,channel:90,laws:68,turing:64,live:64};
type Goal=keyof typeof budgets;
function titles(t:Labels){
  return {formats:t.autoFormats,exchange:t.autoExchange,channel:t.w2Title,laws:t.lawsTitle,turing:t.turingTitle,live:t.liveTitle};
}
type Study={
  request:{local:string;peer:string;goal:Exclude<Goal,"formats">|"cross";backend:"local"|"openrouter"};
  calls:number;maximum_usd:string;reused:number;peer_name?:string;local_name?:string;
  decision:{recommendation:"first"|"second"|"tie"|"insufficient"|"descriptive";limitation:string;
    metrics:{key:string;first:number|null;second:number|null}[]};
};
type LegacyPlan=Result&{can_finalize?:boolean;digest:string;reason:string;selected:{case:string;offers:{provider:string}[]}[]};
type Plan=LegacyPlan|(Study&{digest:string;reason:string});
type Saved=(Result|Study)&{held_usd?:string;total_usd?:string;holds?:Record<string,Record<string,string>>;local_name?:string;approval:string;created:number;spent_usd:string;used:number};
type Props={t:Labels;language:string;operator:boolean;ready:boolean;models:Model[];busy:boolean;onBusy:(busy:boolean)=>void;refresh:()=>void;download:(id:string,data:unknown,prefix:string)=>void};
const path="/language/comparisons";
const sides=["local","remote"] as const;
function score(item?:{read:boolean;patch:boolean}){
  return item?[item.read,item.patch].map(ok=>ok?"✓":"×").join(" / "):"—";
}

function Report({data,t}:{data:Result;t:Labels}){
  const messages={local:t.compareLocal,remote:t.compareRemote,insufficient:t.compareWait,stop_quality:t.compareStop,neither:t.compareNeither};
  return <>
    <p>{t.researchLocal} ≤ 192 tok. · OpenRouter ≤ {data.request.remote_limit??192} tok.</p>
    <p>{t.autoCoverage} · {data.decision.paired}/2</p>
    <p>{messages[data.decision.recommendation]}</p>
    <small>{t.compareRule}</small>
    {data.decision.paired===2&&<><b>{t.compareStable}</b>
      {sides.map(s=><p key={s}>{s==="local"?t.researchLocal:"OpenRouter"} · {data.decision.formats[s].map(k=>label(t,k)).join(", ")||"—"}</p>)}</>}
    {data.rounds.map(r=>Object.keys(r.local).length||Object.keys(r.remote).length?
      <details key={r.case}><summary>{label(t,r.case)} · {r.providers.join(", ")}</summary>
        <p>{t.researchLocal} · {r.local_tokens??"—"} tok. · OpenRouter · {r.remote_tokens??"—"} tok. · {r.cost??"—"} USD</p>
        <small>{t.autoSuccess}</small>
        <table style={{width:"100%"}}><thead><tr><th>W1</th><th>{t.researchLocal}</th><th>OpenRouter</th></tr></thead>
          <tbody>{["bench_en","bench_json","bench_toon","bench_csv"].map(k=><tr key={k}>
            <th>{k.slice(6).toUpperCase()}</th>{sides.map(s=><td key={s} style={{textAlign:"center"}}>{score(r[s][k])}</td>)}
          </tr>)}</tbody></table>
      </details>:null)}
  </>;
}

function studyTitle(t:Labels,goal:Study["request"]["goal"]){
  return goal==="cross"?"R11 · CSV":titles(t)[goal];
}

function StudyReport({data,t}:{data:Study;t:Labels}){
  const messages={first:t.studyFirst,second:t.studySecond,tie:t.studyTie,insufficient:t.compareWait,descriptive:t.studyDescription};
  const {metrics,recommendation,limitation}=data.decision;
  return <>
    <p>{messages[recommendation]}</p>
    <small>{label(t,"study_"+limitation)}</small>
    {metrics.length>0&&<table style={{width:"100%",tableLayout:"fixed",textAlign:"center"}}>
      <thead><tr><th style={{width:"44%"}}>{studyTitle(t,data.request.goal)}</th>
        <th>{data.local_name??data.request.local}</th><th>{data.peer_name??data.request.peer}</th>
      </tr></thead>
      <tbody>{metrics.map(m=><tr key={m.key}>
        <th style={{textAlign:"left"}}>{m.key==="tokens"?t.tokens:label(t,"metric_"+m.key)}</th>
        <td>{m.first??"—"}</td><td>{m.second??"—"}</td>
      </tr>)}</tbody>
    </table>}
  </>;
}

type EscalationReport={
  format_only?:EscalationReport["rows"];
  cascade?:EscalationReport["rows"];
  version:"r12-v1";digest:string;excluded:number;
  rows:{source:string;target:string;source_limit:number;limit:number;kind:"semantic"|"format"|"technical";
    errors:number;paired:number;recovered:number;cost_usd:string;per_recovery_usd:string|null}[];
};

function Escalation({t,language,download}:Pick<Props,"t"|"language"|"download">){
  const [report,setReport]=useState<EscalationReport>();
  const [loading,setLoading]=useState(false);
  const [error,setError]=useState("");
  const kinds={semantic:t.escalationSemantic,format:t.escalationFormat,technical:t.escalationTechnical};
  async function load(){
    setLoading(true);setError("");setReport(undefined);
    try{setReport(await request<EscalationReport>("/language/escalation",{cache:"no-store"}));}
    catch(e){setError(failureCode(e));}
    finally{setLoading(false);}
  }
  return <section className="coop-panel" aria-busy={loading}>
    <button className="coop-button" style={{whiteSpace:"normal"}} disabled={loading} onClick={()=>void load()}>
      {t.escalationLoad}{loading?"…":""}
    </button>
    {error&&<p role="alert">{reasonLabel(texts(language),error)} · {error}</p>}
    {report&&<>
      <output>{t.escalationExcluded} · {report.excluded}</output>
      {!report.rows.length?<p>{t.compareEmpty}</p>:<>
        <p>{t.escalationHint}</p>
        {!!report.cascade?.length&&<p>{t.escalationChain}</p>}
        {report.format_only?.map(r=><p key={r.source} style={{overflowWrap:"anywhere"}}>
          {r.source} · {t.escalationSyntax} · {r.recovered}/{r.paired} · {r.cost_usd} USD
        </p>)}
        <div style={{display:"grid",gridTemplateColumns:"repeat(auto-fit,minmax(min(100%,17rem),1fr))",gap:8}}>
          {[...report.rows,...(report.cascade??[])].map(r=><article className="coop-panel" key={JSON.stringify([r.source,r.target,r.source_limit,r.limit,r.kind])}>
            <strong style={{overflowWrap:"anywhere"}}>{r.source} → {r.target}</strong>
            <p>{kinds[r.kind]} · {r.source_limit} → {r.limit}</p>
            <div>{t.escalationErrors} · {r.errors}</div>
            <div>{t.escalationRecovered} · {r.recovered} / {r.paired}</div>
            <div>{t.escalationCost} · {r.cost_usd} USD</div>
            <b>{t.escalationThreshold} · {r.per_recovery_usd===null?"—":r.per_recovery_usd+" USD"}</b>
          </article>)}
        </div>
      </>}
      <button className="coop-button" onClick={()=>download(report.digest,report,"R12")}>R12 · {t.exportRun}</button>
    </>}
  </section>;
}

type ProbeArm={limit:number;final:number;algorithm:number;local_calls:number;extra_probes:number;missed:number;rejected:number};
type ProbeDecision={limit:number;passed:boolean;remaining:number;probes:number;local:boolean};
type CodingResult={
  approval:string;local_name:string;spent_usd:string;used:number;
  strategies:{name:"baseline"|"local"|"repair"|"escalate";passed:number;total:number;seconds:number;calls:number;usd:string}[];
  rows:{task:string;path:string;passed:boolean;validation?:"partial"|"full";comparison?:ProbeDecision[];search?:{total?:number;initial:number;remaining:number;probe?:unknown[]}}[];
};
type RoutingResult=Omit<CodingResult,"strategies">&{
  arms?:ProbeArm[];final:number;missed:number;algorithm:number;local_calls:number;repairs:number;raw:number;version:string;
};
type Policy="base"|"empty"|"checked";
type AnswerFormat="ops"|"id";
type PoolResult=Pick<RoutingResult,"approval"|"local_name"|"spent_usd"|"used"|"algorithm"|"local_calls">&{
  pools:{policy:Policy;solved:number;correct:number;wrong:number;expanded:number}[];
  formats:{format:AnswerFormat;calls:number;valid:number;passed:number;final:number;input_tokens:number;output_tokens:number}[];
  rows:{task:string;policies:{policy:Policy;remaining:number;expanded:boolean;passed:boolean|null}[];
    answers:{format:AnswerFormat;valid:boolean;passed:boolean}[]}[];
};
type OrderVariant="original"|"position"|"label";
type OrderResult=Pick<RoutingResult,"approval"|"local_name"|"spent_usd"|"used"|"local_calls">&{
  reused:number;
  conditions:{variant:OrderVariant;total:number;valid:number;passed:number;first:number;letter_a:number;same_pair:number}[];
  rows:{task:string;answers:{variant:OrderVariant;code:string|null;pair:string|null;position:number|null;passed:boolean}[]}[];
};
type PilotResult=OrderResult|ValidationResult|CodingResult|RoutingResult|PoolResult;
type ValidationPlan={report?:PilotResult;digest:string;local_calls:number;calls:number;maximum_usd:string};
type ValidationResult={
  approval:string;local_name:string;spent_usd:string;used:number;raw:number;final:number;
  repairs:number;missed:number;unnecessary:number;
  rows:{case:string;role:string;path:string;passed:boolean;seconds:number}[];
};

function OrderScores({t,result}:{t:Labels;result:OrderResult}){
  const names={original:t.orderOriginal,position:t.orderPosition,label:t.orderLabel};
  return <div style={{overflowWrap:"anywhere"}}>
    <p>{t.orderOriginal} × {result.reused} · {t.researchLocal} × {result.local_calls}</p>
    {result.conditions.map(c=><article key={c.variant}>
      <strong>{names[c.variant]} · {t.metric_passed} · {c.passed}/{c.total}</strong>
      <p>{t.poolValid} · {c.valid}/{c.total}
        <br/>{t.orderFirst} · {c.first}/{c.total}
        <br/>{t.orderA} · {c.letter_a}/{c.total}
        {c.variant!=="original"&&<><br/>{t.orderSame} · {c.same_pair}/{c.total}</>}</p>
    </article>)}
    <details><summary>{t.codingPaths}</summary>
      {result.rows.map(r=><p key={r.task}><strong>{r.task}</strong>
        {r.answers.map(a=><span key={a.variant}>
          <br/>{names[a.variant]} · {a.code?<>{a.code} → {a.pair} · {t.orderIndex} {a.position}</>:t.poolInvalid} · {a.passed?t.metric_passed:t.failed}
        </span>)}
      </p>)}
    </details>
  </div>;
}

function PoolScores({t,result}:{t:Labels;result:PoolResult}){
  const policies={base:t.poolBase,empty:t.poolEmpty,checked:t.poolChecked};
  const formats={ops:t.poolOps,id:t.poolId};
  return <div style={{overflowWrap:"anywhere"}}>
    <p>{t.routingSkipped} · {result.algorithm} · {t.researchLocal} × {result.local_calls}</p>
    {result.formats.map(f=><article key={f.format}>
      <strong>{formats[f.format]} · {t.poolFinal} · {f.final}/{result.rows.length}</strong>
      <p>{t.poolValid} · {f.valid}/{f.calls} · {t.poolPassed} · {f.passed}/{f.calls}
        <br/>{t.poolTokens} · {f.input_tokens} / {f.output_tokens}</p>
    </article>)}
    {result.pools.map(p=><p key={p.policy}>
      <strong>{policies[p.policy]}</strong>
      <br/>{t.poolSolved} · {p.solved} · {t.poolExpanded} · {p.expanded}
      <br/>{t.metric_passed} · {p.correct} · {t.failed} · {p.wrong}
    </p>)}
    <details><summary>{t.codingPaths}</summary>
      {result.rows.map(r=><p key={r.task}>
        <strong>{r.task}</strong>
        {r.policies.map(p=><span key={p.policy}>
          <br/>{policies[p.policy]} · {t.searchCount} · {p.remaining}
          {p.expanded&&<> · {t.poolAdded}</>} · {verdict(p.passed,t.metric_passed,t.failed,t.poolUnresolved)}
        </span>)}
        {r.answers.map(a=><span key={a.format}>
          <br/>{formats[a.format]} · {a.valid?t.poolValid:t.poolInvalid} · {a.passed?t.metric_passed:t.failed}
        </span>)}
      </p>)}
    </details>
  </div>;
}

function ProbeScores({t,result,arms}:{t:Labels;result:RoutingResult;arms:ProbeArm[]}){
  return <div style={{overflowWrap:"anywhere"}}>
    <p>{t.probeShared} · {result.local_calls}</p>
    {arms.map(a=><article key={a.limit}>
      <strong>{t.probeLimit} · {a.limit} — {t.metric_passed} · {a.final}/{result.rows.length}</strong>
      <p>{t.probeTotal} · {a.extra_probes}<br/>{t.routingSkipped} · {a.algorithm} · {t.codingLocal} × {a.local_calls}
        <br/>{t.validationMissed} · {a.missed} · {t.probeRejected} · {a.rejected}</p>
    </article>)}
    <details><summary>{t.codingPaths}</summary>
      {result.rows.map(r=><p key={r.task}>
        <strong>{r.task}</strong>
        {r.comparison?.map(c=><span key={c.limit}>
          <br/>{t.probeLimit} · {c.limit} — {c.passed?t.metric_passed:t.failed}
          <br/>{t.probeTotal} · {c.probes} · {t.searchCount} · {c.remaining} · {c.local?t.codingLocal:t.codingBaseline}
        </span>)}
      </p>)}
    </details>
  </div>;
}

function CodingScores({t,language,result}:{t:Labels;language:string;result:CodingResult|RoutingResult|PoolResult}){
  if("pools" in result)return <PoolScores {...{t,result}}/>;
  if("arms" in result&&result.arms)return <ProbeScores t={t} result={result} arms={result.arms}/>;
  const names={baseline:t.codingBaseline,local:t.codingLocal,repair:t.codingRepair,escalate:t.codingEscalate};
  return <div style={{overflowWrap:"anywhere"}}>
    {"algorithm" in result?<div>
      {["r16-direct-v1","r17-search-v1"].includes(result.version)?<>
        <strong>{t.validationScore} · {result.raw}/{result.rows.length} → {result.final}/{result.rows.length}</strong>
        <p>{t.validationRepairs} · {result.repairs}</p>
      </>:<strong>{t.metric_passed} · {result.final}/{result.rows.length}</strong>}
      <p>{t.routingSkipped} · {result.algorithm} · {t.researchLocal} × {result.local_calls}</p>
      <p>{t.validationMissed} · {result.missed}</p>
    </div>:result.strategies.map(s=><p key={s.name}>
      <strong>{names[s.name]} · {s.passed}/{s.total}</strong><br/>
      {t.calls} × {s.calls} · {s.usd} USD · {s.seconds.toLocaleString(language,{maximumSignificantDigits:4})} s
    </p>)}
    <details><summary>{t.codingPaths}</summary>
      {result.rows.map(r=><p key={r.task}>
        <strong>{r.task} · {r.passed?t.metric_passed:t.failed}</strong>
        {r.validation&&<> · {r.validation==="partial"?t.directPartial:t.directFull}</>}
        {r.search?.total&&<><br/>{t.searchCount} · {r.search.total} → {r.search.initial}
          {r.search.probe&&<> · {t.searchProbe} → {r.search.remaining}</>}</>}
        <br/>{r.path}
      </p>)}
    </details>
  </div>;
}

type BoundaryReport={
  version:string;local_name:string;historical:number;
  rows:{task:string;stage:number;historical:boolean;arms:{answer:string|null;passed:boolean|null}[]}[];
  arms:{limit:number;continuation:boolean;original_pool:boolean;adaptive:boolean;correct:number;wrong:number;unresolved:number;probes:number}[];
};

function armName(t:Labels,arm:BoundaryReport["arms"][number]){
  if(arm.continuation)return arm.original_pool?t.boundaryOld:t.boundaryFull;
  return arm.adaptive?t.boundaryAdaptive:t.boundaryFixed;
}

function verdict(passed:boolean|null,yes:string,no:string,unknown=""){
  if(passed===null)return unknown;
  return passed?yes:no;
}

function pilotScores(t:Labels,language:string,result:PilotResult){
  if("conditions" in result)return <OrderScores {...{t,result}}/>;
  if("strategies" in result||"algorithm" in result)return <CodingScores {...{t,language,result}}/>;
  return validationSummary(t,language,result);
}

function Boundary({t,download}:Pick<Props,"t"|"download">){
  const [data,setData]=useState<BoundaryReport|null>();
  const [loading,setLoading]=useState(false);
  const [error,setError]=useState("");
  async function load(){
    setLoading(true);
    setError("");
    try{
      const report=await request<BoundaryReport>("/language/boundary",{cache:"no-store"});
      setData(report.version?report:null);
    }catch(e){setError(failureCode(e));}
    finally{setLoading(false);}
  }
  return <section style={{overflowWrap:"anywhere",minWidth:0}}>
    <button className="coop-button" disabled={loading} onClick={()=>void load()}>{t.boundaryTitle}</button>
    {error&&<p role="alert">{error}</p>}
    {loading&&<output>{t.loadingHistory}</output>}
    {data===null&&!loading&&!error&&<p>{t.boundaryMissing}</p>}
    {data&&<div aria-live="polite">
      <p>{t.boundaryHint}</p>
      <b>{data.local_name} · {t.boundaryPast} · {data.historical}/{data.rows.length}</b>
      {data.arms.map((arm,i)=><details key={JSON.stringify([arm.limit,arm.continuation,arm.original_pool,arm.adaptive])} style={{marginBlock:10}}>
        <summary style={{cursor:"pointer"}}>
          {armName(t,arm)}
          {" · "}{t.boundaryCap} {arm.limit} · {t.metric_passed} {arm.correct}/{data.rows.length}
        </summary>
        <p>{t.boundaryTests} {arm.probes} · {t.failed} {arm.wrong} · {t.boundaryWait} {arm.unresolved}</p>
        {data.rows.map(r=><p key={r.task}>R{r.stage} · {r.task} · {r.historical?"✓":"×"} → {r.arms[i].answer??t.boundaryWait} {verdict(r.arms[i].passed,"✓","×")}</p>)}
      </details>)}
      <button className="coop-button" onClick={()=>download(data.version,data,"R21")}>R21 · {t.exportRun}</button>
    </div>}
  </section>;
}

function pilotAction(t:Labels,pilot:string,quote:ValidationPlan){
  if(quote.calls+quote.local_calls===0&&!["probe","pool","order"].includes(pilot))return t.finalizeReport;
  return ["direct","search","probe","pool","order"].includes(pilot)?t.start:t.compareApprove;
}

function Validation({t,language,operator,ready,models,busy,onBusy,download,refresh,pilot}:Props&{pilot:"validation"|"coding"|"routing"|"direct"|"search"|"probe"|"pool"|"order"}){
  const stage={validation:"R13",coding:"R14",routing:"R15",direct:"R16",search:"R17",probe:"R18",pool:"R19",order:"R20"}[pilot];
  const [local,setLocal]=useState("");
  const [quote,setQuote]=useState<ValidationPlan>();
  const [result,setResult]=useState<PilotResult|null>();
  const [pending,setPending]=useState("");
  const [error,setError]=useState("");
  const selected=models.some(m=>modelId(m)===local);
  const endpoint=`/language/${pilot}`;
  async function submit(action:"latest"|"plan"|"start"){
    setError("");setPending(action);
    if(action!=="latest"){onBusy(true);setQuote(undefined);}
    try{
      if(action==="latest"){
        const latest=await request<PilotResult>(endpoint,{cache:"no-store"});
        setResult(latest.approval?latest:null);
        return;
      }
      const init={method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({local,digest:action==="start"?quote?.digest:undefined})};
      if(action==="plan"){
        const plan=await request<ValidationPlan>(endpoint+"/plan",init);
        if(plan.report)setResult(plan.report);else setQuote(plan);
      }
      else setResult(await request<PilotResult>(endpoint+"/start",init));
    }catch(e){setError(failureCode(e));}
    finally{
      setPending("");
      if(action!=="latest")onBusy(false);
      if(action==="start")refresh();
    }
  }
  async function stop(){
    try{await request(`/language/openrouter/runs/${stage.toLowerCase()}/stop`,{method:"POST"});}
    catch(e){setError(failureCode(e));}
  }
  return <section className="coop-panel" style={{minWidth:0}}>
    <h3>{t[`${pilot}Title`]}</h3>
    {operator&&<fieldset style={{minWidth:0,border:0,padding:0}} disabled={busy||!!pending}>
      <p>{t[`${pilot}Hint`]}</p>
      <label className="coop-setting">{t.researchLocal}
        <select className="coop-field" style={{maxWidth:"100%"}} value={local} onChange={e=>{
          setLocal(e.target.value);setQuote(undefined);setError("");
        }}>
          <option value="">{t.choose}</option>
          {models.map(m=><option key={modelId(m)} value={modelId(m)}>{m.display_name||modelId(m)}</option>)}
        </select>
      </label>
      <button className="coop-button" disabled={!selected} onClick={()=>void submit("plan")}>{t[`${pilot}Plan`]}</button>
      {quote&&selected&&<div aria-live="polite">
        <p>{t.researchLocal} × {quote.local_calls} · OpenRouter ≤ {quote.calls} · ≤ {quote.maximum_usd} USD</p>
        {quote.digest?<button className="coop-button coop-start" style={{whiteSpace:"normal"}} disabled={!ready} onClick={()=>void submit("start")}>{stage} · {pilotAction(t,pilot,quote)}</button>:<p>{t.autoDone}</p>}
      </div>}
    </fieldset>}
    {pending==="start"&&<output>{t.compareRunning} <button className="coop-button" onClick={()=>void stop()}>STOP</button></output>}
    {error&&<p role="alert">{error==="pool_evidence_required"?t.orderMissing:reasonLabel(texts(language),error)} · {error}</p>}
    <button className="coop-button" disabled={!!pending} onClick={()=>void submit("latest")}>{t[`${pilot}Latest`]}</button>
    {pending==="latest"&&<output>{t.loadingHistory}</output>}
    {result===null&&!pending&&!error&&<p>{t.compareEmpty}</p>}
    {result&&<div aria-live="polite">
      <p>{result.local_name} · OpenRouter × {result.used} · {result.spent_usd} USD</p>
      {pilotScores(t,language,result)}
      <button className="coop-button" onClick={()=>download(result.approval,result,stage)}>{stage} · {t.exportRun}</button>
    </div>}
  </section>;
}

function isComparison(row:Saved){
  if(!row?.request||typeof row.request!=="object")return false;
  return "rounds" in row?Array.isArray(row.rounds):"goal" in row.request;
}

function studyStage(r:Saved){
  if("rounds" in r)return "R9";
  return r.request.goal==="cross"?"R11":"R10";
}

export function Comparison({t,language,operator,ready,models,busy,onBusy,download,refresh}:Props){
  const [form,setForm]=useState({goal:"formats" as Goal,local:"",peer:"",remote:"",online:true,extended:false,calls:32,usd:"0.01"});
  const legacy=form.goal==="formats";
  const studyHint=form.online?t.study_remote_subset:label(t,"study_"+form.goal);
  const maxCalls=legacy?32:512;
  const endpoint=legacy?path:"/language/studies";
  const [catalog,setCatalog]=useState<Awaited<ReturnType<typeof routerCatalog>>["models"]>([]);
  const [history,setHistory]=useState<Saved[]>([]);
  const [historyLoaded,setHistoryLoaded]=useState(false);
  const [plan,setPlan]=useState<Plan>();
  const preview=useRef<HTMLDivElement>(null);
  useEffect(()=>{if(plan)preview.current?.scrollIntoView?.({block:"nearest"});},[plan]);
  const [running,setRunning]=useState(false);
  const [error,setError]=useState("");
  useEffect(()=>{
    const c=new AbortController();
    function fail(e:unknown){if(!c.signal.aborted)setError(failureCode(e));}
    request<Saved[]>(path,{signal:c.signal}).then(rows=>{
      if(c.signal.aborted)return;
      setHistory(rows.filter(isComparison));
      setHistoryLoaded(true);
    }).catch(fail);

    return ()=>c.abort();
  },[]);
  useEffect(()=>{
    if(!operator||!form.online)return;
    const c=new AbortController();
    routerCatalog(c.signal).then(data=>{if(!c.signal.aborted)setCatalog(data.models);}).catch(e=>{if(!c.signal.aborted)setError(failureCode(e));});
    return ()=>c.abort();
  },[operator,form.online]);
  function edit(changes:Partial<typeof form>){setForm({...form,...changes});setPlan(undefined);setError("");}
  async function submit(approved?:Plan){
    setError("");onBusy(true);setRunning(!!approved);setPlan(undefined);
    try{
      const {local,remote,calls,usd,goal,online,peer}=form;
      const body=legacy?{local,remote,calls,usd,...(form.extended?{remote_limit:768}:{})}:{goal,local,peer:online?remote:peer,backend:online?"openrouter":"local",calls,usd:online?usd:"0"};
      const init={method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({...body,digest:approved?.digest})};
      if(approved){
        const result=await request<Saved>(endpoint+"/start",init);
        setHistory(old=>[result,...old.filter(r=>r.approval!==result.approval)]);
      }else setPlan(await request<Plan>(endpoint+"/plan",init));
    }catch(e){setError(failureCode(e));}
    finally{onBusy(false);setRunning(false);if(approved)refresh();}
  }
  async function stop(){
    try{await request("/language/openrouter/runs/"+(legacy?"r9":"r10")+"/stop",{method:"POST"});}
    catch(e){setError(failureCode(e));}
  }
  const picked=catalog.find(m=>m.id===form.remote);
  const matches=catalog.filter(m=>(m.id+" "+m.name).toLowerCase().includes(form.remote.toLowerCase())).slice(0,5);
  const peerReady=form.online?picked&&/^0(?:\.(?:0\d{0,11}|10{0,11}))?$/.test(form.usd):form.peer&&form.peer!==form.local;
  function renderQuote(){
    return <>
        {plan&&<div ref={preview} aria-live="polite" style={{marginTop:12,scrollMarginTop:80}}>
          <p>{t.autoReuse} · {"reused" in plan?plan.reused:plan.rounds.reduce((n,r)=>n+r.ids.length+(r.source?8:0),0)}</p>
          <b>{t.autoNew} ≤ {plan.calls} · ≤ {plan.maximum_usd} USD</b>
          {"selected" in plan&&plan.selected.map(row=><p key={row.case}>{label(t,row.case)} · OpenRouter × {row.offers.length} {row.offers[0]?.provider}</p>)}
          {["calls","usd"].includes(plan.reason)&&<p>{t.compareLow}</p>}
          {plan.reason==="receipt_missing"&&<p>{t.studyReceipt}</p>}
          {plan.reason==="route_or_limit"&&<p>{t.compareRoute}</p>}
          {plan.reason==="complete"&&<p>{t.autoDone}</p>}
          {"can_finalize" in plan&&plan.can_finalize&&<button className="coop-button coop-start" disabled={!ready} onClick={()=>void submit(plan)}>{t.finalizeReport}</button>}
          {plan.calls>0&&<button style={{width:"100%",marginTop:10}} className="coop-button coop-start" disabled={!ready} onClick={()=>void submit(plan)}>{form.online?t.compareApprove:t.start}</button>}
          {plan.calls>0&&!ready&&<p>{t.unavailable}</p>}
          {"rounds" in plan?plan.decision.paired>0&&<Report data={plan} t={t}/>:plan.reused>0&&<StudyReport data={plan} t={t}/>}
        </div>}
    </>;
  }
  function renderModels(){
    return <div className="coop-controls">
          <label className="coop-setting">{t.researchLocal}
            <select className="coop-field" value={form.local} onChange={e=>edit({local:e.target.value,peer:form.peer===e.target.value?"":form.peer})}>
              <option value="">{t.choose}</option>
              {models.map(m=><option key={modelId(m)} value={modelId(m)}>{m.display_name||modelId(m)}</option>)}
            </select>
          </label>
          {(form.goal==="channel"||form.goal==="laws")&&<label className="coop-setting">{t.studyPeer}
            <select className="coop-field" value={form.online?"openrouter":"local"} onChange={e=>edit({online:e.target.value==="openrouter"})}>
              <option value="local">{t.researchLocal}</option>
              <option value="openrouter">OpenRouter</option>
            </select>
          </label>}
          {!form.online?<label className="coop-setting">{t.studyPeer} · {t.researchLocal}
            <select className="coop-field" value={form.peer} onChange={e=>edit({peer:e.target.value})}>
              <option value="">{t.choose}</option>
              {models.filter(m=>modelId(m)!==form.local).map(m=><option key={modelId(m)} value={modelId(m)}>{m.display_name||modelId(m)}</option>)}
            </select>
          </label>:<>
          <label className="coop-setting">{"OpenRouter "}
            <input className="coop-field" value={form.remote} placeholder={t.choose} onInput={e=>edit({remote:e.currentTarget.value})}/>
          </label>
          {picked?<small>{t.routerPrices}<br/>{prices(picked)}</small>:form.remote&&matches.map(m=>
            <button type="button" className="coop-button" style={{whiteSpace:"normal"}} key={m.id} onClick={()=>edit({remote:m.id})}>{m.id} · {prices(m)} USD / 1M</button>)}
          </>}
          <label className="coop-setting">{t.autoNew} (1–{maxCalls})
            <input type="number" className="coop-field" min={1} max={maxCalls} value={form.calls||""} onInput={e=>edit({calls:Number(e.currentTarget.value)})}/>
          </label>
          {legacy&&<label className="coop-setting"><input type="checkbox" checked={form.extended} onChange={e=>edit({extended:e.currentTarget.checked})}/>{t.studyOutput} · 192 → 768 tok.</label>}
          {form.online&&<label className="coop-setting">{t.compareUsd}
            <input inputMode="decimal" className="coop-field" value={form.usd} onInput={e=>edit({usd:e.currentTarget.value.replace(",",".")})}/>
          </label>}
        </div>;
  }
  return <section style={{overflowWrap:"anywhere",minWidth:0}}>
    <h2>{t.compareNav}</h2>
    <Boundary {...{t,download}}/>
    {operator&&<fieldset style={{minWidth:0}} className="coop-panel" disabled={busy}>
      <legend>{t.newTest}</legend>
      <label className="coop-setting">{t.autoGoal}
        <select className="coop-field" style={{maxWidth:"100%"}} value={form.goal} onChange={e=>{
          const goal=e.currentTarget.value as Goal;
          edit({goal,online:goal==="formats",calls:budgets[goal]});
        }}>
          {Object.entries(titles(t)).map(([key,title])=><option key={key} value={key}>{title}</option>)}
        </select>
      </label>
      <p>{legacy?t.compareHint:studyHint}</p>
    {renderModels()}
      <button style={{width:"100%",marginTop:10}} className="coop-button" disabled={!form.local||!peerReady||!Number.isInteger(form.calls)||form.calls<1||form.calls>maxCalls} onClick={()=>void submit()}>{t.plan}</button>
    {renderQuote()}
    </fieldset>}
    {running&&<output>{t.compareRunning} <button className="coop-button" onClick={()=>void stop()}>STOP</button></output>}
    {error&&<p role="alert">{reasonLabel(texts(language),error)} · {error}</p>}
    {(["validation","coding","routing","direct","search","probe","pool","order"] as const).map(pilot=>
      <Validation key={pilot} pilot={pilot} {...{t,language,operator,ready,models,busy,onBusy,download,refresh}}/>
    )}
    <h3>{t.archive}</h3>
    <Escalation t={t} language={language} download={download}/>
    {!historyLoaded&&!error&&<output>{t.loadingHistory}</output>}
    {historyLoaded&&!history.length&&!error&&<p>{t.compareEmpty}</p>}
    {history.map((r,i)=><details className="coop-panel" key={r.approval} open={i===0}>
      <summary>{new Date(r.created*1000).toLocaleString(language)} · {"rounds" in r?t.autoFormats:studyTitle(t,r.request.goal)} · {r.local_name??r.request.local} / {"rounds" in r?r.request.remote:r.peer_name??r.request.peer}</summary>
      <p>{t.autoNew} {r.used}/{r.calls} · {r.spent_usd} USD</p>
      {r.total_usd&&<p>{t.metric_total} · {r.total_usd} USD</p>}
      {Object.entries(r.holds??{}).flatMap(([model,items])=>Object.entries(items).map(([ticket,cost])=>
        <p key={model+ticket} style={{overflowWrap:"anywhere"}}>{t.crossHold} · {model} · {ticket} · {cost} USD</p>))}
      {"rounds" in r?<Report data={r} t={t}/>:<><p>{t.autoReuse} · {r.reused}</p><StudyReport data={r} t={t}/></>}
      <button className="coop-button" onClick={()=>download(r.approval,r,studyStage(r))}>{t.exportRun}</button>
    </details>)}
  </section>;
}

function validationSummary(t:Labels,language:string,result:ValidationResult){
  return <>
      <b>{t.validationScore} · {result.raw}/{result.rows.length} → {result.final}/{result.rows.length}</b>
      <p>{t.validationRepairs} · {result.repairs} · {t.validationMissed} · {result.missed} · {t.validationRedundant} · {result.unnecessary}</p>
      {result.rows.map(r=><p key={r.case+r.role}>
        <strong>{label(t,r.case)} · {r.role} · {r.passed?t.metric_passed:t.failed}</strong>
        <br/>{r.path} · {r.seconds.toLocaleString(language)} s
      </p>)}
      </>;
}
