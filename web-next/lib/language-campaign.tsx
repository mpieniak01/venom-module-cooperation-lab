import type { Campaign,Goal,Summary } from "./language-use";
import {label,type Labels} from "./language-i18n";

export function goals(t:Labels){
  return {formats:t.autoFormats,exchange:t.autoExchange,channel:t.w2Title,laws:t.lawsTitle,turing:t.turingTitle};
}

type Options=Pick<Campaign["request"],"budget"|"goal">;
export function CampaignFields({t,options,turing,edit}:{t:Labels;options:Options;turing:boolean;edit:(options:Options)=>void}){
  return <div className="coop-controls">
    <label className="coop-setting">{t.autoGoal}
      <select className="coop-field" value={options.goal} onChange={e=>edit({...options,goal:e.target.value as Goal})}>
        {Object.entries(goals(t)).map(([key,title])=>key==="turing"&&!turing?null:<option key={key} value={key}>{title}</option>)}
      </select>
    </label>
    <label className="coop-setting">{t.autoBudget}
      <input className="coop-field" type="number" min={1} max={120} step={1} value={options.budget||""}
        onChange={e=>edit({...options,budget:e.currentTarget.valueAsNumber||0})}/>
    </label>
    <p className="coop-settings-hint">{t.autoHint}</p>
  </div>;
}

export function CampaignInfo({t,data,report}:{t:Labels;data:Campaign;report?:Summary}){
  const summary=report??data.baseline;
  function status(){
    if(summary.complete)return <b>{t.autoDone}</b>;
    if(report)return <p>{t.autoPartial}</p>;
    if(data.calls===0)return <p role="alert">{t.autoMinimum} · {data.minimum}</p>;
    return <p>{t.autoMissing} · {data.remaining.length}</p>;
  }
  return <section className="coop-panel">
    <h3>{report||summary.complete?t.autoSummary:t.autoTest} · {goals(t)[data.request.goal]}</h3>
    <p>{t.autoCoverage} {summary.covered}/{summary.total} · {t.autoReuse} {data.reused}</p>
    <p>{t.autoNew} {data.calls}/{data.request.budget} · 0 USD</p>
    {data.calls>0&&<p>{t.budget} {data.output_tokens_max}</p>}
    {status()}
    {!!Object.keys(summary.groups).length&&<>
      <small>{t.autoSuccess}</small>
      {Object.entries(summary.groups).map(([key,row])=><p key={key}>{label(t,key)} · {row.understood}/{row.count} · {row.passed}/{row.count}</p>)}
    </>}
    <details><summary>{t.details}</summary>
      <p>{data.variants.map(v=>label(t,v)).join(" · ")}</p>
      {data.config&&<p>{t.cases} · {data.config.cases.join(", ")}</p>}
      {data.sources.map(source=><p key={source.id}>{source.id} · {source.calls}</p>)}
    </details>
  </section>;
}
