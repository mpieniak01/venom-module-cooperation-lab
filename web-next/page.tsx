"use client";
import { useRef, useState, useSyncExternalStore } from "react";
import { FlaskConical, MessageSquare, Gamepad2, Languages } from "lucide-react";
import { SectionHeading } from "@/components/ui/section-heading";
import { Button } from "@/components/ui/button";
import { THEME_TAB_BAR_CLASS, getThemeTabClass } from "@/lib/theme-ui";
import { EvaluationWorkspace } from "./lib/evaluation";
import { evaluationTexts } from "./lib/evaluation-i18n";
import { useLanguage } from "@/lib/i18n";
import { messageKindLabel, gameModeLabel, modeLabel, scenarioLabel, statusLabel, texts } from "./lib/i18n";
import { modelId, terminal, type Json, type LabEvent, type Run, type Model } from "./lib/protocol";
import { useLab } from "./lib/use-lab";
import { scenarioPolicy, selectScenario, selectMode } from "./lib/experiment-settings";
import { computationLabel, noticePresentation } from "./lib/presentation";
import { savedSettings, useWorkspaceViewport, workspaceStyles, type SavedSettings } from "./lib/workspace";

import { Conversation } from "./lib/chat";
import { OperatorComposer } from "./lib/operator-composer";
import { GameBoard, GameSeriesResults, GameReflections, eventsForGame } from "./lib/game-board";
import { outputTokenLimit } from "./lib/model-limits";
import { engineId, modelState } from "./lib/model-selection";

import { LanguageWorkspace } from "./lib/language";
import { languageLabels } from "./lib/language-i18n";

type Tab = "conversation" | "evaluation" | "language";
const button = "coop-button";
const field = "coop-field";
function value(event: LabEvent, key: string) {
  const item = event.payload[key];
  return typeof item === "string" || typeof item === "number" ? String(item) : "";
}
function subscribeHash(update:()=>void) {
  window.addEventListener("hashchange",update);
  return ()=>window.removeEventListener("hashchange",update);
}
export default function CooperationLabPage() {
  const { language } = useLanguage();
  const t = evaluationTexts(language);
  const languageLink=useSyncExternalStore(subscribeHash,()=>["#research-compare","#w1-openrouter","#w1-hypotheses","#r6-profiles","#r7-datasets","#research-local"].includes(window.location.hash),()=>false);
  const [selectedTab,setTab]=useState<Tab>();
  const tab=selectedTab??(languageLink?"language":"conversation");
  const [languageOpened,setLanguageOpened]=useState(false);
  const [opened, setOpened] = useState(false);
  const page = texts(language);
  const lastResearch=useRef("");
  const navigate=(hash:string)=>{
    lastResearch.current=hash;
    window.history.replaceState(window.history.state,"",hash);
  };
  const selectTab = (value: Tab) => {
    if (value === "language" || tab === "language") setLanguageOpened(true);
    if (value === "evaluation") setOpened(true);
    if(value==="language")navigate(lastResearch.current||window.location.hash||"#research-local");
    else if(tab==="language"){
      lastResearch.current=window.location.hash;
      window.history.replaceState(window.history.state,"",window.location.pathname+window.location.search);
    }
    setTab(value);
  };
  const short=languageLabels(language);
  const tabs = [["conversation", t.conversationTab, MessageSquare], ["evaluation", t.evaluationTab, Gamepad2], ["language", "Research Lab", Languages]] as const;
  return <div className="space-y-6 pb-48 sm:pb-12">
    <style>{`
      .coop-short {display:none}
      @media(max-width:639px){
        .coop-heading .page-heading-title {font-size:22px;line-height:1.2}
        .coop-heading .page-heading-desc {display:none}
        .coop-tabs[role=tablist] {display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:4px;width:100%}
        .coop-tabs [role=tab] {min-height:44px;padding-inline:3px;white-space:normal;line-height:1.15}
        .coop-tabs .coop-long {display:none}
        .coop-tabs .coop-short {display:inline}
      }
    `}</style>
    <SectionHeading className="coop-heading" title={page.title} description={page.description} as="h1" size="lg" rightSlot={<FlaskConical className="page-heading-icon" />} />
    <div role="tablist" aria-label={page.title} className={THEME_TAB_BAR_CLASS + " coop-tabs flex-wrap md:flex-nowrap"}>
      {tabs.map(([value, label, Icon], index) => <Button key={value} id={`coop-tab-${value}`} role="tab" aria-selected={tab === value} aria-controls={`coop-panel-${value}`} tabIndex={tab === value ? 0 : -1}
        onClick={() => selectTab(value)} onKeyDown={event => {
          let next: Tab;
          if (event.key === "Home") next = "conversation";
          else if (event.key === "End") next = "language";
          else if (event.key === "ArrowLeft" || event.key === "ArrowRight") next = tabs[(index + (event.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length][0];
          else return;
          event.preventDefault(); selectTab(next); document.getElementById(`coop-tab-${next}`)?.focus();
        }} variant="ghost" size="sm" className={getThemeTabClass(tab === value)}><Icon className="h-4 w-4" /><span className="coop-long">{label}</span><span className="coop-short">{[short.researchChat,short.researchGame,short.researchTitle][index]}</span></Button>)}
    </div>
    <div id="coop-panel-conversation" role="tabpanel" aria-labelledby="coop-tab-conversation" hidden={tab !== "conversation"}><ConversationWorkspace title={t.conversationTab}/></div>
    <div id="coop-panel-evaluation" role="tabpanel" aria-labelledby="coop-tab-evaluation" hidden={tab !== "evaluation"}>{opened && <EvaluationWorkspace language={language}/>}</div>
    <div id="coop-panel-language" role="tabpanel" aria-labelledby="coop-tab-language" hidden={tab !== "language"}>{(languageOpened || tab === "language") && <LanguageWorkspace language={language} onNavigate={navigate}/>}</div>
  </div>;
}

type Lab = ReturnType<typeof useLab>;
type Draft = SavedSettings & { runId: string | null };
type EngineFilter = { runId: string | null; engine: string } | null;
function selectedModels(lab: Lab, selectedModel: string, runId: string | null, engineFilter: EngineFilter) {
  const models = lab.capabilities?.models ?? [];
  const fallback = selectedModel || modelId(models.find((m) => m.qualified) ?? models[0] ?? {});
  const stored = lab.run?.config.model;
  const storedProvider = stored && typeof stored==="object" && !Array.isArray(stored) && typeof stored.provider==="string" ? stored.provider : undefined;
  const selectedEngine = engineFilter?.runId===runId ? engineFilter.engine : engineId(models.find(m=>modelId(m)===fallback) ?? {provider:storedProvider});
  const engineModels = models.filter(m=>engineId(m)===selectedEngine);
  const missingSavedModel = !!selectedModel&&!models.some(m=>modelId(m)===selectedModel)&&engineFilter?.runId!==runId;
  const chosen = missingSavedModel?selectedModel:engineModels.some(m=>modelId(m)===fallback)?fallback:modelId(engineModels[0]??{});
  const selected = models.find(m=>modelId(m)===chosen);
  const engines = lab.capabilities?.engines ?? [...new Set(models.map(engineId))].map(engine_id=>({engine_id,name:engine_id,status:"unknown",supported:true}));
  return { models, selectedEngine, engineModels, missingSavedModel, chosen, selected, engines };
}
function restoredDraft(form: Draft, run: Run | null, runId: string | null): Draft {
  const restored = run ? savedSettings(run.config) : {};
  if (run?.config.scenario_id === "model_qualification") return { ...form, model: restored.model ?? form.model, runId };
  if (run) return { ...form, communicationLanguage: "en", ...restored, runId };
  return { ...form, runId };
}
function validGameSettings(form: SavedSettings, strategicGame: boolean): boolean {
  if (form.scenario !== "tic_tac_toe") return true;
  const { gameCount = 1, rememberGames = true, reflectionTokens = 128 } = form;
  if (!Number.isInteger(gameCount) || gameCount < 1 || gameCount > 10) return false;
  if ((gameCount > 1 || strategicGame) && form.turns !== 9) return false;
  if (form.mode !== "game_reflection") return true;
  return gameCount >= 2 && rememberGames && Number.isInteger(reflectionTokens) && reflectionTokens >= 32 && reflectionTokens <= 256;
}
function validExperimentSettings(form: SavedSettings, huginnTask: boolean, strategicGame: boolean): boolean {
  const { tokens, seed, scenario, mode, turns, numSteps = 8 } = form;
  const policy = scenarioPolicy(scenario);
  if (huginnTask && ![8, 16, 32, 64].includes(numSteps)) return false;
  if (!Number.isInteger(tokens) || tokens < 1 || tokens > 2147483647) return false;
  if (!Number.isInteger(seed) || seed < 0 || seed > 2147483647) return false;
  if (!policy?.modes.includes(mode)) return false;
  if (!Number.isInteger(turns) || turns < policy.min || turns > policy.max || turns % policy.step !== 0) return false;
  return validGameSettings(form, strategicGame);
}

function workspaceNotices(lab: Lab, t: ReturnType<typeof texts>, validSettings: boolean, canStart: boolean | undefined, selected: Model | undefined) {
  const lastFailure = lab.events.findLast(event=>event.kind==="error");
  const persistedError=typeof lastFailure?.payload.code==="string"?lastFailure.payload.code:"";
  const { code:noticeCode, text:notice } = noticePresentation(t, lab.capabilities, lab.error||persistedError);
  const blocked = !validSettings?t.problemSettings:!canStart && selected ? modelState(selected,t) : "";
  const adjusted = lab.run?.config.requested_max_new_tokens;
  const actualBudgets = lab.run?.config.budgets;
  const appliedNotice = adjusted && actualBudgets && typeof actualBudgets === "object" && !Array.isArray(actualBudgets) ? `${t.tokensApplied}: ${adjusted} → ${actualBudgets.max_new_tokens}` : "";
  return { noticeCode, notice, blocked, appliedNotice };
}
function workspaceGame(lab: Lab, isGame: boolean) {
  const messageEvents = lab.events.filter((event) => event.kind === "message");
  const gameEvent = lab.events.findLast(event => event.kind === "game");
  const gameSeries=gameEvent?.payload.series;
  const currentGame=gameSeries&&typeof gameSeries==="object"&&!Array.isArray(gameSeries)&&typeof gameSeries.number==="number"?gameSeries.number:1;
  const currentGameEvents=isGame?eventsForGame(lab.events,currentGame):[];
  const currentMessages=isGame?currentGameEvents.filter(event=>event.kind==="message"):messageEvents;
  return { gameEvent, currentGameEvents, currentMessages };
}

/** Keeps the live run and draft form stable while presentation sections render independently. */
function useConversationWorkspace() {
  const { language } = useLanguage();
  const t = texts(language);
  const lab = useLab();
  const viewport = useWorkspaceViewport();
  const [settings, setSettings] = useState(true);
  const [form, setForm] = useState<SavedSettings & { runId: string | null }>({
    model:"", scenario:"split_facts", mode:"dialog_encouraged", turns:8, tokens:128, seed:0, reflectionTokens:128, gameCount:1, rememberGames:true, communicationLanguage:language === "pl" ? "pl" : "en", runId:null,
  });
  const runId = lab.run?.id ?? null;
  // Adjust the draft when selection changes, before committing a render. An
  // effect would briefly display the previous run's model and require a second paint.
  if (form.runId !== runId) {
    setForm(restoredDraft(form, lab.run, runId));
  }
  const { model:selectedModel, scenario, mode, turns, tokens, seed, communicationLanguage, gameCount=1, rememberGames=true, reflectionTokens=128, numSteps=8 } = form;
  const [engineFilter, setEngineFilter] = useState<{runId:string|null; engine:string}|null>(null);
  const { models, selectedEngine, engineModels, missingSavedModel, chosen, selected, engines } = selectedModels(lab, selectedModel, runId, engineFilter);
  const qualifying = lab.run?.config.scenario_id==="model_qualification";
  const policy = scenarioPolicy(scenario);
  const availableModes = (lab.capabilities?.modes ?? []).filter(item=>policy?.modes.includes(item));
  const strategicGame = ["game_strategic","game_reflection","game_assisted"].includes(mode);
  const englishTask = strategicGame&&["hrm_text","huginn_raven"].includes(String(selected?.architecture));
  const huginnTask = strategicGame&&selected?.architecture==="huginn_raven";
  const validSettings = validExperimentSettings(form, huginnTask, strategicGame) && availableModes.includes(mode);
  const canStart = validSettings&&lab.capabilities?.ready && models.some((m) => modelId(m) === chosen && (m.can_run??m.qualified));
  const { noticeCode, notice, blocked, appliedNotice } = workspaceNotices(lab, t, validSettings, canStart, selected);
  const resultScenario = lab.run?.config.scenario_id??scenario;
  const resultMode = lab.run?.config.mode??mode;
  const organizations = lab.events.filter((event) => event.kind === "organization");
  const isGame = !qualifying && resultScenario === "tic_tac_toe";
  const { gameEvent, currentGameEvents, currentMessages } = workspaceGame(lab, isGame);
  const isReview = resultMode === "operator_review";
  const operatorChat = !qualifying && (resultMode === "operator_chat" || resultMode === "operator_relay" || isReview);
  const operatorEvent = lab.events.findLast(event=>event.kind==="operator"||event.kind==="message"&&event.payload.sender==="operator");
  const operatorWaiting = operatorEvent?.kind==="operator"&&operatorEvent.payload.waiting===true;
  const computation = computationLabel(t, lab.capabilities, lab.run, lab.stopQueued, operatorWaiting);
  const usage = lab.events.findLast((event) => event.kind === "usage");
  const start = () => {
    const input: Record<string, Json> = { model_id: chosen, scenario_id: scenario, mode, seed, max_turns: turns, max_new_tokens: tokens, communication_language:englishTask?"en":communicationLanguage };
    if(scenario==="tic_tac_toe") {input.game_count=gameCount;input.remember_games=rememberGames;if(mode==="game_reflection"){input.reflection_max_new_tokens=reflectionTokens;input.reflection_context=form.reflectionContext??"rule_only";}}
    if(huginnTask)input.num_steps=numSteps;
     setSettings(false); void lab.start(input);
  };
  const historyControl = (<div className="coop-history">
        <label className="coop-history-picker">{t.history}
          <select className={field + " coop-history-select"} disabled={lab.active || lab.starting || lab.pending} value={lab.run?.id ?? ""} onChange={(event) => { const found = lab.runs.find((r) => r.id === event.target.value); if (found) { lab.select(found); } }}>
            <option value="">{t.select}</option>
            {lab.runs.map((r) => <option key={r.id} value={r.id}>{new Date(r.created * 1000).toLocaleString(language)} · {statusLabel(t, r.id === lab.run?.id ? lab.run.status : r.status)}</option>)}
          </select>
        </label>
        {lab.run && <><button type="button" className={button} disabled={lab.pending} onClick={() => { void lab.exportRun(); }}>{t.export}</button>
          <button type="button" className={button+" coop-danger"} disabled={lab.active || lab.pending} onClick={() => { void lab.remove(); }}>{t.remove}</button></>}
      </div>);
  return { language, t, lab, viewport, settings, setSettings, form, setForm, runId, models, selectedEngine, engineModels, missingSavedModel, chosen, selected, engines, setEngineFilter, scenario, mode, turns, tokens, seed, communicationLanguage, gameCount, rememberGames, reflectionTokens, numSteps, qualifying, policy, availableModes, strategicGame, englishTask, huginnTask, canStart, noticeCode, notice, appliedNotice, blocked, isGame, gameEvent, currentGameEvents, currentMessages, isReview, operatorChat, operatorWaiting, resultMode, computation, usage, organizations, start, historyControl };
}
type WorkspaceView = ReturnType<typeof useConversationWorkspace>;
function ConversationWorkspace({ title }: Readonly<{ title: string }>) {
  const view = useConversationWorkspace();
  const { t, lab, viewport, settings, setSettings, form, setForm, models, chosen, setEngineFilter, canStart, notice, appliedNotice, blocked, operatorChat, computation, operatorWaiting, isGame, start, historyControl } = view;
  if (lab.capabilities?.read_only) return <section className="space-y-3">
    <h2>{title} · {t.history}</h2>
    <p>{t.readOnlyHistory}</p>
    <button type="button" className={button} onClick={lab.refresh} disabled={lab.refreshing}>{lab.refreshing?t.refreshing:t.refresh}</button>
    {lab.error && <p role="alert">{notice}</p>}
    {!lab.runs.length && <p>{t.noRuns}</p>}
    <ul className="divide-y divide-slate-500/30">{lab.runs.map(run =>
      <li key={run.id} className="py-2 break-words">
        <strong>{statusLabel(t,run.status)}</strong> · {new Date(run.created*1000).toLocaleString(view.language)}
        <div>{scenarioLabel(t,typeof run.config.scenario_id==="string"?run.config.scenario_id:"")} · {modeLabel(t,typeof run.config.mode==="string"?run.config.mode:"")}</div>
      </li>)}</ul>
  </section>;
  return <section aria-labelledby="cooperation-conversation-title" className="coop-workspace" data-operator={operatorChat} ref={viewport}>
    <style>{workspaceStyles}</style>
    <header className="coop-header">
      <h2 id="cooperation-conversation-title">{title}</h2>
      <button type="button" className={button} onClick={lab.refresh} disabled={lab.refreshing}>{lab.refreshing?t.refreshing:t.refresh}</button>
    </header>
    <fieldset className="coop-controls" aria-label={t.title}>
      <button type="button" className={button + " coop-start"} disabled={!canStart || lab.active || lab.pending} onClick={start}>{t.start}</button>
      <button type="button" className={button + " coop-stop"} disabled={!lab.active && !lab.starting} onClick={() => { void lab.stop(); }}>{t.stop}</button>
      <button type="button" className={button} aria-expanded={settings} onClick={() => setSettings((v) => !v)}>{t.settings}</button>
      {!lab.active && lab.run && <button type="button" className={button} onClick={() => {
        const next=models.find(m=>modelId(m)===chosen&&(m.can_run??m.qualified))??models.find(m=>m.can_run??m.qualified);
        setForm({...form,model:next?modelId(next):chosen,runId:null});
        setEngineFilter(null);setSettings(true);lab.select(null);
      }}>{t.newRun}</button>}
      <div className="coop-run-state" aria-live="polite">
        <span>{t.runStatus}: <strong>{computation}</strong></span>
        <span className="ml-3">{t.connection}: {statusLabel(t, lab.connection)}</span>
      </div>
      {lab.connection === "disconnected" && lab.run && <button type="button" className={button} onClick={lab.reconnect}>{t.reconnect}</button>}
    </fieldset>
    <output aria-live="polite" className="coop-notice h-5" title={notice || undefined}>
      {lab.capabilities?.catalog_error?t.catalogError:notice || appliedNotice || (!lab.active?blocked:"") || (lab.active&&operatorWaiting ? t.operatorInputHint : "")}
    </output>
    <div className="coop-body">
      {settings && <WorkspaceSettings view={view} />}
      {!isGame&&historyControl}
      <WorkspaceMain view={view} />
    </div>
  </section>;
}

function WorkspaceSettings({ view }: Readonly<{ view: WorkspaceView }>) {
  const { t, lab } = view;
  return <fieldset disabled={lab.active || lab.pending} className="coop-settings">
        <legend className="px-1 text-sm">{t.settings}</legend>
        <TaskSettings view={view} />
        <RuntimeSettings view={view} />
        <LimitSettings view={view} />
      </fieldset>;

}

function TaskSettings({ view }: Readonly<{ view: WorkspaceView }>) {
  const { t, lab, form, setForm, scenario, mode, policy, availableModes, strategicGame } = view;
  return <div className="coop-settings-group">
          <h3>{t.setupTask}</h3>
          <label className="coop-setting">{t.scenario}
            <select className={field} value={scenario} onChange={event=>setForm(selectScenario(form,event.target.value))}>
              {(lab.capabilities?.scenarios ?? []).map(item=><option value={item.scenario_id} key={item.scenario_id}>{scenarioLabel(t,item.scenario_id,item.title)}</option>)}
            </select>
          </label>
          <label className="coop-setting">{t.mode}
            <select className={field} value={mode} disabled={availableModes.length===1} onChange={event=>setForm(selectMode(form,event.target.value))}>
              {availableModes.map(item=><option value={item} key={item}>{scenario==="tic_tac_toe"?gameModeLabel(t,item):modeLabel(t,item)}</option>)}
            </select>
          </label>
          {scenario==="tic_tac_toe"&&strategicGame&&<p className="coop-settings-hint">{mode==="game_reflection"?t.liveReflectionHint:mode==="game_assisted"?t.liveAssistedHint:t.liveStrategyHint}</p>}
          {availableModes.length===1&&<p className="coop-message-meta">{t.fixedWorkflow}</p>}
          <p className="coop-settings-hint">{policy?.entry==="operator"?t.startsWithInput:t.startsAutomatic}</p>
        </div>;
}

function RuntimeSettings({ view }: Readonly<{ view: WorkspaceView }>) {
  const { t, lab, setSettings, form, setForm, runId, models, selectedEngine, engineModels, missingSavedModel, chosen, selected, engines, setEngineFilter, communicationLanguage, numSteps, englishTask, huginnTask } = view;
  return <div className="coop-settings-group">
          <h3>{t.setupRuntime}</h3>
          <label className="coop-setting">{t.engine}
            <select className={field} value={selectedEngine} onChange={event=>{setEngineFilter({runId,engine:event.target.value});setForm({...form,model:modelId(models.find(m=>engineId(m)===event.target.value)??{})});}}>
              {engines.map(engine=><option key={engine.engine_id} value={engine.engine_id}>{engine.name}</option>)}
            </select>
          </label>
          <label className="coop-setting">{t.model}
            <select className={field} value={chosen} onChange={event=>setForm({...form,model:event.target.value})}>
              {missingSavedModel&&<option value={chosen}>{chosen} — {t.modelOffline}</option>}
              {!engineModels.length&&!missingSavedModel&&<option value="">{t.modelOffline}</option>}
              {engineModels.map(model=><option value={modelId(model)} key={modelId(model)}>{model.display_name??modelId(model)} — {modelState(model,t)}</option>)}
            </select>
          </label>
          {selected&&<p className="coop-message-meta" role="status">{modelState(selected,t)}</p>}
          {selected?.can_qualify&&<><button type="button" className={button} onClick={()=>{setSettings(true);void lab.qualify(chosen);}}>{t.qualify}</button><p className="coop-message-meta">{t.qualificationHint}</p></>}
          <label className="coop-setting">{t.communicationLanguage}
            <select className={field} disabled={englishTask} value={englishTask?"en":communicationLanguage} onChange={event=>setForm({...form,communicationLanguage:event.target.value==="pl"?"pl":"en"})}>
              <option value="pl">{t.polish}</option><option value="en">{t.english}</option>
            </select>
          </label>
          {englishTask&&<p className="coop-message-meta" role="status">{t.gameEnglishTask}</p>}
          {huginnTask&&<label className="coop-setting">{t.gameComputeSteps}<select className={field} value={numSteps} onChange={event=>setForm({...form,numSteps:Number(event.target.value)})}>{[8,16,32,64].map(step=><option key={step} value={step}>{step}</option>)}</select></label>}
          <p className="coop-message-meta">{t.sameWeights}</p>
        </div>;
}

function LimitSettings({ view }: Readonly<{ view: WorkspaceView }>) {
  const { t, form, setForm, selected, scenario, mode, turns, tokens, seed, gameCount, rememberGames, reflectionTokens, policy, strategicGame, isGame, operatorChat } = view;
  return <div className="coop-settings-group">
          <h3>{t.setupLimits}</h3>
          <label className="coop-setting">{t.turns}<input className={field} type="number" disabled={scenario==="tic_tac_toe"&&(gameCount>1||strategicGame)} min={policy?.min??1} step={policy?.step??1} max={policy?.max??8} value={turns} onChange={event=>setForm({...form,turns:Number(event.target.value)})}/></label>
          {policy&&<p className="coop-message-meta">{operatorChat?t.roundsCount+": "+Math.floor(turns/policy.step):isGame?t.gameMoves+": "+turns:""}</p>}
          {scenario==="tic_tac_toe"&&<>
            <label className="coop-setting">{t.gameCount}<input className={field} type="number" min={mode==="game_reflection"?2:1} max={10} value={gameCount} onInput={event=>setForm({...form,gameCount:Number(event.currentTarget.value),turns:9})}/></label>
            <label><input type="checkbox" checked={rememberGames} disabled={gameCount===1||mode==="game_reflection"} onChange={event=>setForm({...form,rememberGames:event.target.checked})}/> {t.gameMemory}</label>
            <p className="coop-message-meta">{mode==="game_reflection"?t.liveReflectionMemory:strategicGame?t.liveOutcomeMemory:t.gameMemoryHint}</p>
          </>}
          <label className="coop-setting">{t.tokens}<input className={field} type="number" min={1} max={outputTokenLimit(selected)} value={tokens} onInput={event=>setForm({...form,tokens:Number(event.currentTarget.value)})}/></label>
          {scenario==="tic_tac_toe"&&mode==="game_reflection"&&<label className="coop-setting">{t.gameReflectionContext}<select className={field} value={form.reflectionContext??"rule_only"} onChange={event=>setForm({...form,reflectionContext:event.target.value as "rule_only" | "grounded_example"})}><option value="rule_only">{t.gameRuleOnly}</option><option value="grounded_example">{t.gameGroundedExample}</option></select></label>}
          {scenario==="tic_tac_toe"&&mode==="game_reflection"&&<label className="coop-setting">{t.gameReflectionTokens}<input className={field} type="number" min={32} max={256} value={reflectionTokens} onInput={event=>setForm({...form,reflectionTokens:Number(event.currentTarget.value)})}/></label>}
          <label className="coop-setting">{t.seed}<input className={field} type="number" min={0} max={2147483647} value={seed} onChange={event=>setForm({...form,seed:Number(event.target.value)})}/></label>
        </div>;
}

function WorkspaceMain({ view }: Readonly<{ view: WorkspaceView }>) {
  const { language, t, lab, runId, qualifying, noticeCode, isGame, gameEvent, currentGameEvents, currentMessages, isReview, operatorChat, operatorWaiting, resultMode, usage, organizations, historyControl } = view;
  return <div className="coop-main">
        <div className="coop-column">
          <fieldset className="coop-participants" aria-label={t.participants}>
            {(operatorChat ? ["A", "B", "operator"] : ["A", "B"]).map((participant) => {
              const last = currentMessages.findLast((event) => value(event, "sender") === participant);
              return <div key={participant} className="coop-panel">
                <strong className="text-lg">{participant === "operator" ? t.operator : participant}</strong><span className="ml-2 text-xs text-slate-400">{participant === "operator" ? "" : t.local}</span>
                <p className="mt-1 truncate text-xs">{last ? messageKindLabel(t, value(last, "kind")) : t.waiting}</p>
              </div>;
            })}
          </fieldset>
          {isGame && <GameBoard event={gameEvent} ended={!!lab.run && terminal(lab.run.status)} language={language} />}
          <section className="coop-panel coop-dialog" aria-label={t.dialog}>
            <h2 className="mb-2 font-semibold">{qualifying?t.qualification:t.dialog}</h2>
            {!currentMessages.length && <p className="text-sm text-slate-400">{lab.run ? t.noMessages : t.noRuns}</p>}
            <Conversation events={currentMessages} language={language} />
            {operatorChat ? <OperatorComposer key={runId ?? "draft"} runId={runId} active={lab.active} waiting={operatorWaiting&&lab.connection==="connected"} sending={lab.sending} relay={resultMode==="operator_relay"} review={isReview} language={language} onSend={lab.sendMessage} /> : <p className="coop-message-meta">{t.operatorSetup}</p>}
          </section>
          {isGame&&<GameReflections events={currentGameEvents} language={language}/>}
        </div>
        <aside className="coop-column">
          <section className="coop-panel" aria-label={t.organization}>
            <h2 className="mb-2 font-semibold">{t.organization}</h2>
            {!organizations.length && <p className="text-sm text-slate-400">{t.noProposals}</p>}
            {organizations.map((event) => <p key={event.seq} className="mb-2 whitespace-pre-wrap break-words text-sm"><strong>{value(event, "sender")}</strong> · {value(event, "content")}</p>)}
          </section>
          {isGame&&<>{historyControl}<GameSeriesResults event={gameEvent} events={lab.events} language={language}/></>}
          <section className="coop-panel" aria-label={t.usage}><h2 className="font-semibold">{t.usage}</h2>
            <dl className="coop-usage">
              <dt>{t.input}</dt><dd>{usage ? value(usage, "input_tokens") || t.unknown : t.unknown}</dd>
              <dt>{t.output}</dt><dd>{usage ? value(usage, "output_tokens") || t.unknown : t.unknown}</dd>
              <dt>{t.charged}</dt><dd>{usage ? value(usage, "charged_input_tokens") + " / " + value(usage, "charged_output_tokens") : t.unknown}</dd>
            </dl>
          </section>
          <p className="text-xs text-slate-400">{t.shared}</p>
          <details className="coop-panel"><summary className="cursor-pointer text-sm">{t.details}</summary>
            {noticeCode && <p className="mt-2 text-xs">{t.diagnosticCode}: <code>{noticeCode}</code></p>}
            <pre className="mt-2 max-h-80 overflow-auto whitespace-pre-wrap break-all text-xs">{JSON.stringify(lab.run?.config ?? {}, null, 2)}</pre>
          </details>
        </aside>
      </div>;
}
