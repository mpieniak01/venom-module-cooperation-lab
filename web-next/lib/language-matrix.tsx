import {hypothesisCopy} from "./language-hypotheses-i18n";
import {label, type Labels} from "./language-i18n";
import type {Selection} from "./language-use";

type Task={id:string;title:string};
type Matrix={cases:Task[];variants:string[]};
const paired=["paired_map","paired_toon","paired_json"];
const benchmark=["bench_en","bench_json","bench_toon","bench_tron","bench_csv"];
const formats:Record<number,string[]>={
  1:[...benchmark,"bench_map"], 2:[...benchmark,"bench_map"], 3:["lib_json","lib_toon"],
  4:[...benchmark,"bench_map","lib_json","lib_toon"], 5:paired,
  6:["recognition"], 7:[...paired,"free","json","toon"]
};

export function compatible(task:string,variant:string){
  if(variant==="hybrid_toon")return task.startsWith("scale_");
  if(variant.startsWith("bench_") && /_[39]$/.test(variant))return task.startsWith("paired_retention_");
  return !/^(paired|bench)_/.test(variant)||task.startsWith("paired_");
}

export function scopeFor(caps:Matrix,h:number){
  const variants=h?formats[h].filter(v=>caps.variants.includes(v)):caps.variants.filter(v=>!v.endsWith("_flip"));
  const cases=h?caps.cases.filter(c=>variants.every(v=>compatible(c.id,v))):caps.cases;
  return {variants,cases:h===6?cases.slice(0,1):cases};
}

function Checklist({title,items,values,update,t}:{title:string;items:Task[];values:string[];update:(ids:string[])=>void;t:Labels}){
  const all=items.length>0&&items.every(i=>values.includes(i.id));
  return <details className="w1-list">
    <summary>{title} · {values.length}/{items.length}</summary>
    <div className="w1-options">
      <label><input type="checkbox" checked={all} disabled={!items.length}
        ref={el=>{if(el)el.indeterminate=!all&&values.length>0;}}
        onChange={()=>update(all?[]:items.map(i=>i.id))}/> <b>{t.selectAll}</b></label>
      {items.map(({id,title})=><label key={id}><input type="checkbox" data-choice={id}
        checked={values.includes(id)} onChange={()=>update(values.includes(id)?values.filter(v=>v!==id):[...values,id])}/> {title}</label>)}
    </div>
  </details>;
}

function setLabel(count:number,total:number,t:Labels){
  return count===total?t.fullSet:t.extended;
}

export function MatrixControls({caps,h,setH,config,edit,t,language}:{
  caps:Matrix;h:number;setH:(value:number)=>void;config:Selection;edit:(next:Selection)=>void;t:Labels;language:string;
}){
  const scope=scopeFor(caps,h);
  const tasks=scope.cases.filter(c=>config.variants.every(v=>compatible(c.id,v)));
  const variants=scope.variants.filter(v=>config.cases.every(c=>compatible(c,v))&&tasks.some(c=>compatible(c.id,v)));
  const ids=tasks.map(c=>c.id);
  const levels=[1,3,ids.length].filter((n,i,a)=>n<=ids.length&&a.indexOf(n)===i);
  function choose(next:number){
    const group=scopeFor(caps,next);
    setH(next);
    edit({...config,models:next===5?config.models.slice(0,1):config.models,
      cases:next?group.cases.slice(0,1).map(c=>c.id):[],variants:next?group.variants:[]});
  }
  return <div className="w1-matrix" key={h}>
    <label className="coop-setting">{t.studyQuestion}
      <span className="research-question">
      <span aria-hidden="true" className="coop-field">{h?"H"+h+" · "+hypothesisCopy(language).titles[h-1]:t.manualMatrix}</span>
      <select className="coop-field" data-hypothesis value={h} onChange={e=>choose(Number(e.target.value))}>
        {hypothesisCopy(language).titles.map((title,i)=>{
          const group=scopeFor(caps,i+1);
          return <option key={title} value={i+1} disabled={!group.cases.length||!group.variants.length}>H{i+1} · {title}</option>;
        })}
        <option value={0}>{t.manualMatrix}</option>
      </select>
      </span>
    </label>
    {h===6?<p>{t.discoveryTask}</p>:<>
      {h!==0&&<div className="coop-controls">{levels.map(n=>{
        const cases=ids.slice(0,n);
        return <button key={n} type="button" className="coop-button"
          aria-pressed={config.cases.length===n&&cases.every(c=>config.cases.includes(c))}
          onClick={()=>edit({...config,cases})}>
          {n===1?t.sample:setLabel(n,ids.length,t)} · {n}
        </button>;
      })}</div>}
      <small>{h?t.localProbe:t.compatible}</small>
      <Checklist title={t.cases} items={tasks} values={config.cases} update={cases=>edit({...config,cases})} t={t}/>
      {(h!==0||config.cases.length>0||config.variants.length>0)&&<Checklist title={t.variants} items={variants.map(id=>({id,title:label(t,id)}))} values={config.variants} update={variants=>edit({...config,variants})} t={t}/> }
    </>}
  </div>;
}
