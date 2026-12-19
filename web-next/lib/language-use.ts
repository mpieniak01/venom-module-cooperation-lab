import { useEffect, useRef, useState } from "react";
import { ApiError, failureCode, request } from "./api";
import type { Model } from "./protocol";

export type Selection = {max_new_tokens?:192|768;single_field?:boolean;models:string[];cases:string[];variants:string[]};
type Item = {model_names?:Record<string,string>;id:string;status:string;config:Selection;created:number};
type Capabilities = {read_only?:boolean;ready:boolean;models:Model[];cases:{id:string;title:string}[];variants:string[];runs:Item[]};
type Plan = {digest:string;calls:number;comparisons:number;key:string};
type Direction = {sender:string;receiver:string;variant:string;tokens:number|null};
type Group = Direction & {read_values:number;patch_values:number;count:number;understood:number;passed:number;p50_seconds:number|null;p95_seconds:number|null;savings_vs_pl:number|null;savings_vs_en:number|null};
type Row = Direction & {map_exact?:boolean|null;case:string;message:string;interpretation:string;patch:string;understood:boolean;passed:boolean;interpret_checks:Record<string,boolean>;patch_checks:Record<string,boolean>;seconds:number|null;error:string|null};
export type Report = {pairs?:{receiver:string;variant:string;case:string;understood:boolean;passed:boolean;read_values:boolean;patch_values:boolean}[];groups:Group[];rows:Row[];recognition:{model:string;text:string;error:string|null}[];actual_tokens:number|null};
type Run = Item & {results?:Record<string,{stop_reason?:string|null;error?:string|null}>;identities?:Record<string,{artifact:string}>;done:number;calls:number;report:Report;error:string|null};
const base = "/language";
const runPath = (id:string) => base+"/runs/"+encodeURIComponent(id);
const active = (status:string) => ["running","stopping"].includes(status);
const read = (id:string,signal?:AbortSignal) => request<Run>(runPath(id),{signal});

// LAN HTTP can lack crypto.randomUUID even though getRandomValues is available.
function uniqueKey() {
  const b = crypto.getRandomValues(new Uint8Array(16));
  b[6]=(b[6]&15)|64;
  b[8]=(b[8]&63)|128;
  return Array.from(b,(n,i)=>([4,6,8,10].includes(i)?"-":"")+n.toString(16).padStart(2,"0")).join("");
}

export function useLanguageRun() {
  const [caps,setCaps]=useState<Capabilities>();
  const initialized=useRef(false);
  const [config,setConfig]=useState<Selection>({models:[],cases:[],variants:[]});
  const [run,storeRun]=useState<Run>();
  const refreshSelection=useRef(false);
  const selected=useRef<string|undefined>(undefined);
  const revision=useRef(0);
  const loadingActive=useRef(false);
  const [plan,setPlan]=useState<Plan>();
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  function setRun(snapshot?:Run){
    revision.current++;
    selected.current=snapshot?.id;
    storeRun(snapshot);
    if(snapshot)setCaps(prev=>{
      if(!prev)return prev;
      const {id,created,status,config,model_names}=snapshot;
      const item={id,created,status,config,model_names};
      const runs=prev.runs.some(r=>r.id===id)
        ?prev.runs.map(r=>r.id===id?{...item,model_names:model_names??r.model_names}:r)
        :[item,...prev.runs];
      return {...prev,runs};
    });
  }
  const running=!!run && active(run.status);
  const [hypothesis,setHypothesis]=useState(0);
  const [version,setVersion]=useState(0);

  useEffect(()=>{
    const controller=new AbortController();
    const {signal}=controller;
    async function loadSnapshot(id:string,isActive:boolean){
      const token=++revision.current;
      loadingActive.current=isActive;
      try{
        const snapshot=await read(id,signal);
        if(!signal.aborted&&token===revision.current)setRun(snapshot);
      }finally{if(!signal.aborted)loadingActive.current=false;}
    }
    async function load() {
      const data=await request<Capabilities>(base+"/capabilities",{signal});
      if(signal.aborted)return;
      if (![data.runs,data.models,data.cases,data.variants].every(Array.isArray)) throw new ApiError("invalid_response",200);
      setCaps(data);
      if(!initialized.current && !data.read_only){
        initialized.current=true;
        const task=data.cases.find(c=>c.id.startsWith("paired_"));
        const variants=["paired_map","paired_toon","paired_json"];
        if(task && variants.every(v=>data.variants.includes(v))){
          setHypothesis(5);
          setConfig({models:[],cases:[task.id],variants});
        }
      }
      const current=!data.read_only && data.runs.find(item=>active(item.status));
      const fallback=refreshSelection.current?selected.current:undefined;
      refreshSelection.current=false;
      const id=current?current.id:fallback;
      if(id)await loadSnapshot(id,!!current);
    }
    load().catch(e=>{if(!signal.aborted)setError(failureCode(e));});
    return ()=>{controller.abort();loadingActive.current=false;};
  },[version]);

  useEffect(()=>{
    if(!run || !running || busy)return;
    const controller=new AbortController();
    const timer=setInterval(()=>{
      if(controller.signal.aborted)return;
      void read(run.id,controller.signal).then(data=>{
        if(!controller.signal.aborted){setRun(data);setError("");if(!active(data.status))setVersion(v=>v+1);}
      }).catch(e=>{if(!controller.signal.aborted)setError(failureCode(e));});
    },2500);
    return ()=>{clearInterval(timer);controller.abort();};
  },[run,running,busy]);

  function edit(next:Selection){setConfig(next);setPlan(undefined);setError("");}
  async function openRun(id:string){
    if(loadingActive.current || (running&&!caps?.read_only))return;
    const token=++revision.current;
    const snapshot=run?.id===id?undefined:await read(id);
    if(token===revision.current)setRun(snapshot);
  }
  async function act(action:"start"|"plan"|"stop"|"resume"|"delete"|"open",id=run?.id){
    if(busy||((!caps||caps.read_only)&&action!=="open"))return;
    setBusy(true);
    setError("");
    try {
      const headers={"Content-Type":"application/json"};
      if(action==="plan"){
        const data=await request<Plan>(base+"/plans",{method:"POST",headers,body:JSON.stringify(config)});
        setPlan({...data,key:uniqueKey()});
        return;
      }
      if(action==="start" && plan){
        setRun(await request<Run>(base+"/runs",{method:"POST",headers:{...headers,"Idempotency-Key":plan.key},body:JSON.stringify({...config,digest:plan.digest})}));
      } else if(id) {
        if(action==="delete"){
          await request(runPath(id),{method:"DELETE"});
          setRun();
          setCaps(prev=>prev && {...prev,runs:prev.runs.filter(r=>r.id!==id)});
        }else if(action==="open"){
          await openRun(id);
          return;
        }else setRun(await request<Run>(runPath(id)+"/"+action,{method:"POST"}));
      }
      setPlan(undefined);
    }catch(e){setError(failureCode(e));}
    finally{setBusy(false);}
  }
  function refresh(){refreshSelection.current=true;setError("");setCaps(prev=>prev&&{...prev,read_only:true});setPlan(undefined);setVersion(v=>v+1);}
  const saved=caps?.runs??[];
  const history=run&&!saved.some(r=>r.id===run.id)?[run,...saved]:saved;
  return {hypothesis,setHypothesis,caps,history,run,config,plan,busy,error,running,edit,act,refresh};
}
