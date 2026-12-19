import { useEffect, useState } from "react";
import { apiUrl, failureCode, request } from "./api";
import { reasonLabel, texts } from "./i18n";
import { type Labels } from "./language-i18n";

const areas = {
  communication:"profileCommunication",
  rules:"profileRules",
  recognition:"profileRecognition",
  games:"profileGames",
} as const;

type Evidence = {
  source:"local"|"openrouter"|"game"|"r2e"; run:string; created:number; protocol:string;
  dimension:keyof typeof areas; metric:string; value:number|null; total:number;
  sensitivity?:[number,number]; condition?:string; status?:string; common?:{value:number;total:number;peer:string;other:number}[];
  planned:number; units:number; tokens:number|null; cost_usd:number|null;
};
type Profile = {
  model:string; revision:string|null; backend:string; configuration:string; evidence:Evidence[];
};
type Archive = {profiles:Profile[];skipped:number};

function metricName(t:Labels, metric:string) {
  const key="profile_"+metric;
  return Object.hasOwn(t,key)?t[key as keyof Labels]:metric;
}

type Match = {
  names:[string,string];
  protocol:string;
  dimension:keyof typeof areas;
  rows:{metric:string; condition?:string; scores:[number,number]; total:number}[];
};

// Use only matched samples supplied by R6. The reciprocal record describes
// the same intersection, so present it once, in the first profile's order.
function matches(profiles:Profile[]) {
  const groups=new Map<string,Match>();
  for(const p of profiles) for(const row of p.evidence) {
    const name=[p.model,p.backend,p.configuration,row.run.slice(0,10)].join(" · ");
    for(const c of row.common??[]) {
      const key=JSON.stringify([row.dimension,row.protocol,[name,c.peer].sort((a,b)=>a.localeCompare(b)||Number(a>b)-Number(a<b))]);
      let group=groups.get(key);
      if(!group){
        group={names:[name,c.peer],protocol:row.protocol,dimension:row.dimension,rows:[]};
        groups.set(key,group);
      }
      if(group.names[0]===name)group.rows.push({
        metric:row.metric,condition:row.condition,scores:[c.value,c.other],total:c.total,
      });
    }
  }
  return [...groups.values()];
}

function Comparison({match,t}:{match:Match;t:Labels}) {
  return <article className="coop-panel">
    <strong>{t[areas[match.dimension]]}</strong> · {match.protocol}
    <table>
      <thead><tr>
        <th scope="col">{t.profileCommon}</th>
        {match.names.map(name=><th key={name} scope="col">
          {name.split(" · ")[0]}
        </th>)}
      </tr></thead>
      <tbody>{match.rows.map(r=><tr key={JSON.stringify([r.metric,r.condition])}>
        <th scope="row">{metricName(t,r.metric)} {r.condition}</th>
        {r.scores.map((value,j)=><td key={match.names[j]}>{value}/{r.total}</td>)}
      </tr>)}</tbody>
    </table>
    <details>
      <summary>{t.profileConfig}</summary>
      {match.names.map((name,i)=><p key={name}>{i+1}. {name}</p>)}
    </details>
  </article>;
}

function EvidenceSeries({rows,t,language,operator}:{rows:Evidence[];t:Labels;language:string;operator:boolean}){
  const first=rows[0];
  const id=encodeURIComponent(first.run);
  const gamePath=first.protocol.startsWith("live/")?"/runs/"+id+"/export":"/evaluations/"+id+"/export?format=json";
  const remote=first.source==="r2e";
  const path=first.source==="game"?gamePath:"/language/trials/"+first.source+"/"+id+"?fmt=json";
  return <article className="coop-panel">
    <strong>{first.protocol}</strong> · {first.created?new Date(first.created*1000).toLocaleString(language):'—'} · {first.status}
    {rows.map(row=>{
      const receipts=row.metric==="w1_receipts";
      const title=metricName(t,row.metric);
      return <div key={row.metric+"/"+row.condition} style={{paddingBlock:6}}>
        {title} {row.condition} · <b>{row.value==null||!row.total?"—":row.value+"/"+row.total}</b>
        <div><small>{receipts?t.profileRecorded:t.profileCoverage} {receipts?row.value??"—":row.total}/{row.planned} · {t.profileUnits} {row.units}</small></div>
        {row.sensitivity&&<div>{t.profileSensitivity} · {row.sensitivity.map(v=>(v*100).toFixed(1)+"%").join(" – ")}</div>}
        <small>{t.tokens} {row.tokens??"—"} · {row.cost_usd??"—"} USD</small>
        {row.common?.map(c=><p key={c.peer}>{t.profileCommon} · {c.value}/{c.total} · {c.peer} {c.other}/{c.total}</p>)}
      </div>;
    })}
    {!operator&&(first.source==="r2e"||first.source==="game")?<small>{t.profileOperator}</small>:<a className="coop-button" href={apiUrl(remote?"/language/openrouter/r2e":path)} download>{t.profileEvidence} · JSON{remote&&" · "+t.profileOperator}</a>}
    <small style={{display:"block"}}>{first.run}</small>
  </article>;
}

function ProfileCard({profile:p,t,language,operator}:{profile:Profile;t:Labels;language:string;operator:boolean}){
  return <details className="coop-panel">
    <summary>
      <strong>{p.model}</strong> · {p.backend}
      <small style={{display:"block"}}>{p.configuration} · {t.profileRevision} {p.revision?.slice(0,12)??t.profileMissing}</small>
      <small style={{color:"#5eead4"}}>{[...new Set(p.evidence.map(row=>t[areas[row.dimension]]))].join(" · ")}</small>
    </summary>
    <p>{t.profileRevision} · {p.revision??t.profileMissing}<br/>{t.profileConfig} · {p.configuration}</p>
    {Object.entries(areas).map(([dimension,title])=>{
      const series=new Map<string,Evidence[]>();
      for(const row of p.evidence){
        if(row.dimension!==dimension)continue;
        const key=row.source+"/"+row.run+"/"+row.protocol;
        const rows=series.get(key)??[];
        rows.push(row);
        series.set(key,rows);
      }
      if(!series.size)return <p key={dimension}>{t[title]} · {t.profileMissing}</p>;
      return <details key={dimension}>
        <summary><b>{t[title]}</b> ({series.size})</summary>
        {[...series].map(([key,rows])=><EvidenceSeries operator={operator} key={key} rows={rows} t={t} language={language}/>)}
      </details>;
    })}
  </details>;
}

const copy={
  pl:{cards:"Konfiguracje",compare:"Porównaj",all:"Wszystkie obszary",prev:"Poprzednia",next:"Następna",empty:"Brak wspólnych przypadków dla tego wyboru.",hint:"Każdy wiersz obejmuje te same przypadki dla obu modeli. Wskazanie człowieka w R5 oznacza błąd sędziego."},
  en:{cards:"Configurations",compare:"Compare",all:"All areas",prev:"Previous",next:"Next",empty:"No matched cases for this selection.",hint:"Each row covers the same cases for both models. In R5, a human vote is a judge error."},
  de:{cards:"Konfigurationen",compare:"Vergleichen",all:"Alle Bereiche",prev:"Zurück",next:"Weiter",empty:"Keine gemeinsamen Fälle für diese Auswahl.",hint:"Jede Zeile enthält dieselben Fälle für beide Modelle. In R5 ist das Urteil Mensch ein Fehler."},
};

const pageSize=8;

export function Profiles({language,t,operator}:{language:string;t:Labels;operator:boolean}){
  const [data,setData]=useState<Archive>();
  const [error,setError]=useState("");
  const [query,setQuery]=useState("");
  const [page,setPage]=useState(0);
  const [area,setArea]=useState("");
  const [compare,setCompare]=useState(false);
  const ui=language==="pl"||language==="de"?copy[language]:copy.en;
  const [version,setVersion]=useState(0);
  useEffect(()=>{
    const controller=new AbortController();
    const {signal}=controller;
    request<Archive>("/language/profiles",{signal}).then(result=>{
      if(!Array.isArray(result.profiles)||result.profiles.some(p=>!Array.isArray(p?.evidence)))throw new Error("Invalid profile evidence");
      if(!signal.aborted)setData(result);
    }).catch(e=>{if(!signal.aborted)setError(failureCode(e));});
    return ()=>controller.abort();
  },[version]);
  const loading=!data&&!error;
  const filter=query.trim().toLowerCase();
  const all=data?.profiles??[];
  const pairs=matches(all);
  const profiles=all.filter(p=>
    (!area||p.evidence.some(r=>r.dimension===area))&&
    [p.model,p.backend,p.configuration,p.revision].join(" ").toLowerCase().includes(filter)
  );
  const filtered=pairs.filter(m=>(!area||m.dimension===area)&&m.names.some(n=>n.toLowerCase().includes(filter)));
  const count=compare?filtered.length:profiles.length;
  const start=page*pageSize;
  return <section className="r6-profiles">
    <style>{`
      .r6-profiles {min-width:0;overflow-wrap:anywhere;display:grid;grid-template-columns:minmax(0,1fr);gap:10px}
      .r6-profiles .r6-tools {display:flex;gap:8px;align-items:center;flex-wrap:wrap}
      .r6-profiles .r6-tools .coop-field {flex:1 1 13rem;min-width:0}
      .r6-profiles .coop-button,.r6-profiles .coop-field {min-height:44px;max-width:100%;white-space:normal}
      .r6-profiles .coop-button[aria-pressed=true] {border-color:#5eead4;background:#134e4a;color:white}
      .r6-profiles summary {cursor:pointer;min-height:44px;padding-block:10px}
      .r6-profiles table {table-layout:fixed;width:100%;margin-top:8px;border-collapse:collapse}
      .r6-profiles :is(td,th) {white-space:normal;padding:8px 4px;border-top:1px solid #ffffff22;text-align:center}
      .r6-profiles th:first-child {text-align:left;width:44%;font-weight:500}
      .r6-profiles td {font-weight:650;font-variant-numeric:tabular-nums;color:#5eead4}
    `}</style>
    <header className="coop-header">
      <h2>{t.profileTitle}</h2>
      <button className="coop-button" disabled={loading} onClick={()=>{setPage(0);setData(undefined);setError("");setVersion(v=>v+1);}}>{t.refresh}</button>
    </header>

    {loading&&<output>{t.loadingHistory}</output>}
    {error&&<p role="alert">{reasonLabel(texts(language),error)}</p>}
    {data&&<>
      {data.skipped>0&&<p>{t.profileSkipped} · {data.skipped}</p>}
      {data.profiles.length>0&&<>
      <div className="r6-tools">
        <button className="coop-button" aria-pressed={!compare} onClick={()=>{setCompare(false);setPage(0);}}>{ui.cards} ({all.length})</button>
        <button className="coop-button" aria-pressed={compare} onClick={()=>{setCompare(true);setPage(0);}}>{ui.compare} ({pairs.length})</button>
      </div>
      <div className="r6-tools">
        <input type="search" className="coop-field" aria-label={t.profileSearch} placeholder={t.profileSearch}
          value={query} onInput={e=>{setQuery(e.currentTarget.value);setPage(0);}}/>
        <select className="coop-field" aria-label={ui.all} value={area}
          onChange={e=>{setArea(e.currentTarget.value);setPage(0);}}>
          <option value="">{ui.all}</option>
          {Object.entries(areas).map(([id,title])=><option key={id} value={id}>{t[title]}</option>)}
        </select>
      </div>
      <small>{compare?ui.hint:t.profileIntro}</small>
      <div className="r6-tools">
        {count>pageSize&&<button className="coop-button" disabled={!page} onClick={()=>setPage(page-1)}>{ui.prev}</button>}
        <output>{count?start+1:0}–{Math.min(start+pageSize,count)} / {count}</output>
        {count>pageSize&&<button className="coop-button" disabled={start+pageSize>=count} onClick={()=>setPage(page+1)}>{ui.next}</button>}
      </div>
      </>}
      {!count&&<p>{compare?ui.empty:t.profileMissing}</p>}
      {compare
        ?filtered.slice(start,start+pageSize).map(m=><Comparison key={pairs.indexOf(m)} match={m} t={t}/>)
        :profiles.slice(start,start+pageSize).map(profile=><ProfileCard operator={operator} key={all.indexOf(profile)} profile={profile} language={language} t={t}/>)}
      {all.length>0&&<footer className="coop-panel">
        <p>{t.profileSnapshot} {t.profileCosts}</p>
        <div className="r6-tools">
          <a className="coop-button" href={apiUrl("/language/profiles/report.md")} download>{t.profileReport}</a>
          <a className="coop-button" href={apiUrl("/language/profiles/dataset.json")} download>{t.profileDataset}</a>
        </div>
      </footer>}
    </>}
  </section>;
}
