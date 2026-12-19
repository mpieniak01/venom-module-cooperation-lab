import { useState,useEffect } from "react";
import { ApiError,apiUrl,request,failureCode } from "./api";
import { reasonLabel,texts } from "./i18n";
import type { Labels } from "./language-i18n";

type Entry={
  name:string; version:string; sha256:string; records:number; created:number;
  split:string; adapted:boolean; license:string; language:string; downloadable:boolean;
};
type Inventory={items:Entry[];skipped:number};

function Downloads({path,t}:{path:string;t:Labels}) {
  return <div className="research-actions">
    <a className="coop-button coop-start" download href={apiUrl(path+"/report.md")}>{t.profileReport}</a>
    <a className="coop-button" download href={apiUrl(path+"/dataset.json")}>{t.profileDataset}</a>
  </div>;
}

export function Datasets({language,t}:{language:string;t:Labels}) {
  const [inventory,setInventory]=useState<Inventory>();
  const [error,setError]=useState("");
  const [refresh,setRefresh]=useState(0);
  useEffect(()=>{
    const controller=new AbortController();
    const {signal}=controller;
    request<Inventory>("/language/datasets",{signal}).then(data=>{
      if(!Array.isArray(data.items)||!data.items.every(item=>
        typeof item?.name==="string"&&typeof item.version==="string"&&
        /^[a-f0-9]{64}$/.test(item.sha256)&&Number.isFinite(item.created)&&
        (!item.downloadable||item.version==="v1-"+item.sha256)))throw new ApiError("invalid_response",200);
      if(!signal.aborted)setInventory(data);
    }).catch(e=>{if(!signal.aborted)setError(failureCode(e));});
    return ()=>controller.abort();
  },[refresh]);
  return <section className="research-registry">
    <header className="coop-header">
      <h2>{t.datasets}</h2>
      <button className="coop-button" disabled={!inventory&&!error} onClick={()=>{
        setInventory(undefined);setError("");setRefresh(v=>v+1);
      }}>{t.refresh}</button>
    </header>
    <article className="coop-panel">
      <h3>{t.currentReport}</h3>
      <p>{t.profileSnapshot}</p>
      <Downloads path="/language/profiles" t={t}/>
    </article>
    <h3>{t.frozen} {inventory&&"· "+inventory.items.length}</h3>
    {error&&<p role="alert">{reasonLabel(texts(language),error)}</p>}
    {!inventory&&!error&&<output>{t.loadingHistory}</output>}
    {inventory&&<>
      {inventory.skipped>0&&<output>{t.profileSkipped} · {inventory.skipped}</output>}
      {!inventory.items.length&&<p>{t.profileMissing}</p>}
      <div className="coop-remote-grid">{inventory.items.map(item=>
        <article className="coop-panel" key={item.name+"@"+item.version}>
          <small>{new Date(item.created*1000).toLocaleString(language)}</small>
          <h4>{item.downloadable?t.profileTitle:item.name} · {item.records} {item.downloadable?t.configCount:t.records}</h4>
          <p>{item.adapted&&t.adaptation+" · "}{item.version.slice(0,15)}{item.version.length>15?"…":""}</p>
          {item.downloadable?<Downloads path={"/language/datasets/"+encodeURIComponent(item.version)} t={t}/>:<p>{t.metadataOnly}</p>}
          <details><summary>{t.details}</summary>
            {item.name} · {item.version}<br/>{item.language} · {item.split} · {item.license}
            <p>SHA-256 · <code>{item.sha256}</code></p>
          </details>
        </article>)}</div>
    </>}
  </section>;
}
