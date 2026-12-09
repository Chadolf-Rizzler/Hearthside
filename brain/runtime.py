"""The brain's runtime assembly: memory, roles, controls, tools and persona on AppContext, one named step each.
The wiring decorates the context, so `runtime.<name>` stays the one place the rest of the stack reaches."""


import contextlib
import math
import re
import threading
from datetime import datetime

from brain.llm import abort_streams
from memory.service import MemoryRuntime
from brain.inflight import InflightMeter
from contract import templates as contract_templates
from hearthside import config


APP_NAME='Hearthside'
# Heading above the retrieved evidence in the deep and reflection prompts (the surface gets none). It states
# the caveats once; an empty cfg['memory_block_header'] switches it off.
DEFAULT_MEMORY_HEADER=('[Memory records] Below are the conversations I remember having with him, in his own words and mine, '
    'and the points I noted down from them, each marked with roughly how long ago it was. '
    'What I said back then only shows how I talked at the time; it proves nothing about him. '
    'Where a note says it was later corrected, the corrected version is the one that counts. '
    'When he asks whether I remember something, whether he ever said something, or why he said it back then, '
    'I check these records before answering: what the records have, I say as recorded; what neither the records '
    'nor the conversation have, I honestly do not remember — I do not guess and I do not make things up.')
# Recall-style follow-ups that reach back to the last substantive user turn (word-bounded
# English and Japanese; the "have heard of" form is excluded).
_FOLLOWUP_CUE=re.compile(r"(?:\b(?:remember|recall|forg[eo]t(?:ten)?|told you|i (?:said|told|mentioned)|did i (?:say|tell|mention)|what did i (?:say|tell))\b"
    r"|覚えて|言った|話した|忘れ)",re.I)


def history_window(all_turns,endpoint,keep=15,step=5,max_chars=20000):
    """Turns shown as recent history, ending at `endpoint` (exclusive index of the current turn). The window moves
    only every `step` turns so consecutive prompts share a byte-identical prefix; the newest turn is always kept."""
    keep=max(1,int(keep));step=max(1,int(step));n=min(len(all_turns),max(0,int(endpoint)))
    start=0 if n<=keep+step else step*(-(-(n-keep-step)//step))
    chosen=list(all_turns[start:n])
    def size(t):return len(t.get('user',''))+len(t.get('surface_reply',''))+len(t.get('deep_raw',''))+len(t.get('think_hint',''))
    while len(chosen)>1 and sum(size(t) for t in chosen)>max_chars:
        chosen=chosen[min(step,len(chosen)-1):]
    return chosen


class _Wiring:
    """What every step of the assembly reads: the context, settings.json → app, and what the earlier steps built."""

    def __init__(self,ctx):
        self.ctx=ctx
        self.app_name=APP_NAME
        self.cfg={}
        self.meter=None
        self.local=threading.local()
        self.scope=None
        self.memory=None
        self.surface_budget=2000
        self.user_name='User'
        self.memory_language='en'
        self.brain_now=None
        self.recent_for=None
        self.reflections=set()
        self.reflections_lock=threading.Lock()


def register(ctx):
    wiring=_Wiring(ctx)
    _configure(wiring)
    _install_usage(wiring)
    wiring.scope=_make_scope(wiring.local)
    _install_embedding(wiring)
    _install_memory(wiring)
    _install_prompts(wiring)
    _install_history(wiring)
    _install_generation(wiring)
    _install_reflection(wiring)
    _install_stop_work(wiring)
    _install_idle(wiring)
    _install_layers(wiring)
    return wiring.meter


def _configure(wiring):
    ctx=wiring.ctx
    cfg=config.read_section('app',ctx.root)
    if cfg is None:
        raise RuntimeError('config/settings.json has no "app" section: copy config/settings.example.json to config/settings.json')
    wiring.cfg=cfg
    ctx.app_name=wiring.app_name=cfg.get('app',APP_NAME)
    # the writer prompt, the embedded-document label and speaker_name follow the character.
    persona=str(cfg.get('persona_name',config.DEFAULT_PERSONA_NAME) or config.DEFAULT_PERSONA_NAME)
    from memory import extraction as _f_extract
    from memory import service as _f_memory
    from memory import method as _f_method
    for _mod in (_f_extract,_f_memory,_f_method,contract_templates):_mod.PERSONA_NAME=persona
    ctx.persona_name=persona
    ctx.history_thought_turns=int(cfg.get('history_thought_turns',3))
    ctx.user_name=cfg.get('user_name','User') or 'User'
    ctx.city=str(cfg.get('city','') or '').strip()   # {city} in her prompts (config/settings.json → app)
    ctx.user_language=config.user_language(cfg)  # config/settings.json → app "Language you speak"
    ctx.reply_language=config.reply_language(cfg)  # config/settings.json → app "reply_language" (follow|fixed)
    ctx.history_gap_minutes=int(cfg.get('history_gap_minutes',20))
    # a speculative turn's deep waits for the speech server's commit (brain/turn.py's _await_commit).
    ctx.deep_waits_for_commit=bool(cfg.get('deep_waits_for_commit',True))
    ctx.speculative_deep_wait_s=float(cfg.get('speculative_deep_wait_s',2.0))


def _install_usage(wiring):
    ctx=wiring.ctx
    # Which model calls run right now, held in memory only: nothing survives a restart, so a crashed
    # brain cannot leave a request behind that refuses the model switch ("Model selection is busy").
    ctx.meter=wiring.meter=InflightMeter()


def _make_scope(local):
    @contextlib.contextmanager
    def scope(phase,turn_id='',memory=None,cancel=None,memory_surface=None):
        old=local.__dict__.copy()
        local.phase,local.turn_id=phase,turn_id
        if memory is not None:local.memory=memory
        if memory_surface is not None:local.memory_surface=memory_surface
        if cancel is not None:local.cancel=cancel
        try:yield
        finally:local.__dict__.clear();local.__dict__.update(old)
    return scope


def _install_embedding(wiring):
    """The local bge-m3 service (memory/embed_server.py, BAAI/bge-m3 cut to 768 dimensions)."""
    ctx,cfg,meter,local,scope=wiring.ctx,wiring.cfg,wiring.meter,wiring.local,wiring.scope
    embedding_model=cfg.get('embedding_model') or 'bge-m3-d768'
    embedding_url=(config.get('EMBEDDING_URL') or cfg.get('embedding_url') or 'http://127.0.0.1:8011').rstrip('/')
    def _unit_vectors(raw,batch):
        if len(raw)!=len(batch):raise ValueError('Embedding count mismatch')
        output=[]
        for item in raw:
            v=item.get('values',[]) if isinstance(item,dict) else item
            if not isinstance(v,list) or len(v)!=768 or any(isinstance(x,bool) or not isinstance(x,(int,float)) or not math.isfinite(x) for x in v):raise ValueError('Invalid vector')
            norm=math.sqrt(sum(x*x for x in v))
            if not norm:raise ValueError('Zero vector')
            output.append([x/norm for x in v])
        return output
    def embed(texts,task_type):
        """The local embedder: POST {url}/embed, recorded as provider "local"."""
        if not texts:return []
        phase='query_embedding' if task_type=='query' else 'memory_embedding'
        output=[]
        for offset in range(0,len(texts),32):
            batch=texts[offset:offset+32]
            with scope(phase,getattr(local,'turn_id','')):
                ident=meter.begin('local',embedding_model,phase,turn_id=getattr(local,'turn_id',''))
                response=None;error=None;data={}
                try:
                    response=ctx.http.post(embedding_url+'/embed',json={'texts':batch,'task_type':task_type},timeout=90)
                    response.raise_for_status()
                    data=response.json()
                except BaseException as exc:
                    error=exc
                    raise
                finally:
                    if response is not None:
                        with contextlib.suppress(Exception):response.close()
                    meter.finish(ident,usage=data.get('usage') or None,
                                 status='complete' if error is None else 'unknown',error=error)
            output.extend(_unit_vectors(data.get('embeddings',[]),batch))
        return output
    ctx.embed=embed


def _install_memory(wiring):
    ctx,cfg,meter=wiring.ctx,wiring.cfg,wiring.meter
    def extract(events,chunk_id):
        """No model is configured yet: a memory write waits instead of inventing facts."""
        raise RuntimeError('No model server is configured (config/settings.json → llm): memory writes wait')
    profile=cfg.get('memory_profile','live')
    if profile not in ('live','validation'):raise ValueError('Invalid memory profile')
    embedding_model=cfg.get('embedding_model') or 'bge-m3-d768'
    # memory_auto_retry absent = on (memory.AUTO_RETRY_DEFAULTS): transiently failed jobs wait in
    # "retry_wait" and the retry timer below resumes them through flush; false = block.
    folder=config.memory_root(ctx.root)
    memory=wiring.memory=MemoryRuntime(folder/profile,extract,ctx.embed,
                                        budget_chars=cfg.get('memory_budget_chars',3600),
                                        fact_packets=int(cfg.get('memory_fact_packets',4)),
                                        event_candidates=int(cfg.get('memory_event_candidates',5)),
                                        embedding_model=embedding_model,auto_retry=cfg.get('memory_auto_retry',True),
                                        persist_delay_s=float(cfg.get('memory_persist_delay_s',120)))
    for note in memory.startup_notes:print(f'[{wiring.app_name}] memory: {note}',flush=True)
    ctx.meter,ctx.memory=meter,memory
    # The memory writer runs on a flush thread with no turn: attribute its metered calls to the
    # archived turn ('live-<turn_id>').
    def job_context(event_id):
        tid=event_id[5:] if isinstance(event_id,str) and event_id.startswith('live-') else ''
        return wiring.scope('memory_write',tid)
    memory.job_context=job_context


def _install_prompts(wiring):
    ctx,cfg,local=wiring.ctx,wiring.cfg,wiring.local
    # One retrieval per turn, rendered twice: the deep/reflection budget and a smaller surface
    # budget. Perceived times use the brain's clock (a benchmark may freeze it) in its time zone.
    wiring.surface_budget=int(cfg.get('surface_memory_chars',2000))
    wiring.user_name=cfg.get('user_name','User')
    # The memory block has one rendering language (English) for every language she speaks.
    wiring.memory_language='en'
    def brain_now():
        clock=ctx.clock or datetime
        zone=ctx.local_tz
        return clock.now(zone) if zone is not None else clock.now()
    wiring.brain_now=brain_now
    fill=ctx.fill_deep_defaults
    # Tells the model what the block is: answer recall questions from it, or admit not remembering
    # rather than guess. Kept in the persona's prompt language.
    memory_header=cfg.get('memory_block_header',DEFAULT_MEMORY_HEADER) or ''
    def framed(text):
        text=(text or '').strip()
        if not text or not memory_header:return text
        return memory_header+'\n'+text
    def memory_block():
        # The surface gets its own (smaller) rendering and no heading; deep and
        # reflection get the deep-budget rendering under the heading.
        if getattr(local,'role','')=='surface':
            surface=getattr(local,'memory_surface',None)
            return (getattr(local,'memory','') if surface is None else surface or '').strip()
        return framed(getattr(local,'memory',''))
    def fill_memory(template,**kwargs):
        if kwargs.get('memories_override') is None:kwargs['memories_override']=memory_block()
        return fill(template,**kwargs)
    ctx.fill_deep_defaults=fill_memory
    ctx.memory_block=memory_block


def _install_history(wiring):
    ctx,cfg,local=wiring.ctx,wiring.cfg,wiring.local
    def recent_for(current):
        with ctx.history_lock:
            all_turns=ctx.history
            endpoint=next((i+1 for i,t in enumerate(all_turns) if t['turn_id']==current),len(all_turns))
            return history_window(all_turns,endpoint,keep=cfg.get('recent_turns',15),step=cfg.get('history_window_step',5),
                                   max_chars=cfg.get('recent_chars',20000))
    def recent():
        return recent_for(getattr(local,'turn_id',''))
    wiring.recent_for=recent_for
    ctx.unconsolidated_turns=recent
    for name,phase in [('build_surface_messages','surface'),('build_messages','deep'),('build_thinking_messages','reflection')]:
        original=getattr(ctx,name)
        def builder(*args,_original=original,_phase=phase,**kwargs):
            # The role is visible to the memory framing while the prompt is built.
            had=hasattr(local,'role');previous=getattr(local,'role',None);local.role=_phase
            try:parts=_original(*args,**kwargs)
            finally:
                if had:local.role=previous
                else:
                    with contextlib.suppress(AttributeError):del local.role
            parts['_f_phase'],parts['_f_turn_id']=_phase,getattr(local,'turn_id','')
            return parts
        setattr(ctx,name,builder)


def _install_generation(wiring):
    ctx,cfg=wiring.ctx,wiring.cfg
    memory,scope=wiring.memory,wiring.scope
    run=ctx.run_generation
    def generation(sid,turn_id,text,model_key,deep_model_key,entry):
        try:
            if entry['cancel'].is_set():return
            query=_turn_query(ctx,cfg,turn_id,text,entry)
            if query is None:return
            # events still visible in the recent history window are not retrieved again (no backfill from lower ranks).
            window={'live-'+t['turn_id'] for t in wiring.recent_for(turn_id)}
            with scope('query_embedding',turn_id,cancel=entry['cancel']):
                result=memory.retrieve(query,exclude_ids=window,now=wiring.brain_now(),user_name=wiring.user_name,
                                       lang=wiring.memory_language) if query else {'text':'','source_ids':[],'diagnostics':{}}
            if entry['cancel'].is_set():return
            surface=memory.render(result['packets'],wiring.surface_budget) if result.get('packets') else {'text':''}
            diagnostics=dict(result.get('diagnostics',{}))
            diagnostics['memory_limits']={'memory_budget_chars':memory.budget_chars,'surface_memory_chars':wiring.surface_budget,
                                          'memory_fact_packets':memory.fact_packets,'memory_event_candidates':memory.event_candidates}
            if result.get('packets'):
                diagnostics['surface_render']={k:surface.get(k) for k in ('budget_chars','returned_chars','selected_record_ids','skipped_oversize_packet_ids')}
            if not _store_retrieval(ctx,turn_id,result,diagnostics):return
            with scope('conversation',turn_id,result['text'],entry['cancel'],memory_surface=surface['text']):
                return run(sid,turn_id,text,model_key,deep_model_key,entry)
        except Exception as exc:
            ctx.socketio.emit('error',{'turn_id':turn_id,'message':type(exc).__name__+': Hearthside could not prepare the turn.'},to=sid)
            ctx.socketio.emit('end',{'turn_id':turn_id},to=sid)
            ctx.discard_turn(turn_id)
        finally:
            with ctx.active_lock:ctx.active.pop(turn_id,None)
    ctx.run_generation=generation


def _turn_query(ctx,cfg,turn_id,text,entry):
    """What this turn searches her memory with: his words, or the cue a reflection opened it with
    (None when the turn is gone)."""
    with ctx.history_lock:
        turn=ctx.find_turn(turn_id)
        if turn is None:return None
        original_user=(turn or {}).get('f_user_text',text)
        prev=[t for t in ctx.history if t['turn_id']!=turn_id and t.get('protected') and t.get('f_user_text')]
        # A reflection-initiated (open) turn searches with its own cue.
        query=original_user or entry.get('inject_cue','') or entry.get('open_cue','')
        # A short follow-up ("I told you") anchors on the most recent substantive user turn plus the preceding
        # short one, so the topic survives a run of brief exchanges; it keeps his turns, not her claims.
        if len(query)>=cfg.get('followup_query_chars',160) or not prev:return query
        recent=prev[-max(1,cfg.get('followup_anchor_lookback',6)):]
        anchor=recent[-1]
        # Only a recall-style follow-up reaches back: other short inputs keep the one-turn rule, so a topic
        # change is not pulled toward an older subject.
        if original_user and len(query.strip())<cfg.get('followup_reachback_max_chars',100) and _FOLLOWUP_CUE.search(query):
            min_chars=cfg.get('followup_anchor_min_chars',40)
            anchor=next((t for t in reversed(recent) if len(t['f_user_text'].strip())>=min_chars),recent[-1])
        parts=[anchor['f_user_text']]
        if recent[-1] is not anchor:parts.append(recent[-1]['f_user_text'])
        return '\n'.join(parts+[query])


def _store_retrieval(ctx,turn_id,result,diagnostics):
    """What she retrieved for this turn, kept on it for the next prompt and for the diagnostics page."""
    with ctx.history_lock:
        turn=ctx.find_turn(turn_id)
        if turn is None:return False
        turn['f_memory_text']=result['text'];turn['f_sources']=result.get('source_ids',[])
        turn['f_retrieval']=diagnostics
    return True


def _install_reflection(wiring):
    ctx,local,scope=wiring.ctx,wiring.local,wiring.scope
    thinking=ctx.run_reflection
    # Unlock stops her reflections too (stop_work below): each runs with its own cancel flag, so its
    # model stream stops at once (roles reads local.cancel), and a stopped one brings nothing back.
    reflections,reflections_lock=wiring.reflections,wiring.reflections_lock
    class ReflectionStopped(RuntimeError):
        """A reflection stopped by Unlock: its result is dropped."""
    def stale_reflection():
        mine=getattr(local,'reflection',None)
        return mine is not None and mine.is_set()
    def reflection(deep_request='',on_guidance=None,target_turn_id=None):
        with ctx.history_lock:
            if target_turn_id is None:
                # Idle rhythm: no triggering turn; look back from the latest turn.
                history=ctx.history
                turn=history[-1] if history else None
                scope_turn=turn['turn_id'] if turn else ''
            else:
                turn=ctx.find_turn(target_turn_id)
                if not turn:return {}
                scope_turn=target_turn_id
            text=(turn or {}).get('f_memory_text','')
        cancel=threading.Event()
        with reflections_lock:reflections.add(cancel)
        try:
            with scope('reflection',scope_turn,text,cancel):
                local.reflection=cancel
                return thinking(deep_request,on_guidance,target_turn_id)
        finally:
            with reflections_lock:reflections.discard(cancel)
    ctx.run_reflection=reflection
    # run_thinking_once logs the thought, hangs its hint on the turn and may open a turn: a stopped
    # reflection ends at the parse instead, and the two writes refuse it as well.
    for name in ('parse_thinking_response','add_thinking_entry','maybe_fire_open'):
        original=getattr(ctx,name)
        if not callable(original):continue
        def guarded(*args,_original=original,_name=name,**kwargs):
            if stale_reflection():
                if _name=='parse_thinking_response':raise ReflectionStopped('reflection stopped (Unlock)')
                return False if _name=='maybe_fire_open' else None
            return _original(*args,**kwargs)
        setattr(ctx,name,guarded)


def _install_stop_work(wiring):
    ctx=wiring.ctx
    reflections,reflections_lock=wiring.reflections,wiring.reflections_lock
    def stop_work(reason='interrupt'):
        """Unlock: cancels every turn in flight (reason 'interrupt' keeps what she said, 'discard' drops it) and every
        reflection, and closes the model streams being read, a hung local model's too. Returns what it stopped."""
        turns=stopped=0
        with ctx.active_lock:
            for entry in list(ctx.active.values()):
                event=entry.get('cancel') if isinstance(entry,dict) else None
                if event is not None and not event.is_set():
                    entry['reason']=entry.get('reason') or reason
                    event.set();turns+=1
        with reflections_lock:
            for event in list(reflections):
                if not event.is_set():event.set();stopped+=1
        streams=abort_streams()
        # the page stops her audio too: her voice has stopped, so the silence clock starts over
        voice_stopped=ctx.voice_stopped
        if callable(voice_stopped):
            with contextlib.suppress(Exception):voice_stopped(None)
        return {'turns':turns,'reflections':stopped,'streams':streams}
    ctx.stop_work=stop_work


def _install_idle(wiring):
    """The reflection's speak channel (a proactive spoken turn) and the idle rhythm, when settings.json → app enables them."""
    ctx,cfg=wiring.ctx,wiring.cfg
    # Open turns are metered as deep calls and archived as evidence; self-continuation and startup
    # catch-up stay off.
    auto_open=bool(cfg.get('auto_open_from_reflection',False))
    idle_reflection=bool(cfg.get('idle_reflection',False))
    ctx.auto_open,ctx.idle_reflection=auto_open,idle_reflection
    # "normal": every IDLE_TRIGGER_SECONDS of silence after her voice stops; "rare": three times
    # that; "off": never.
    from brain.model_controls import silence_remarks_value
    ctx.silence_remarks=silence_remarks_value(cfg.get('silence_remarks'))
    if not auto_open:ctx.start_open=lambda *args,**kwargs:None
    if not idle_reflection:ctx.idle_watch_loop=lambda:None
    idle_started=threading.Event()
    def start_idle_reflection():
        if not idle_reflection or idle_started.is_set():return False
        idle_started.set()
        threading.Thread(target=lambda:ctx.idle_watch_loop(),daemon=True,name='idle-reflection').start()
        return True
    ctx.start_idle_reflection=start_idle_reflection


def _install_layers(wiring):
    """The layers beside the turn: the memory writer, the reset and controls, the roles, and the optional tools."""
    ctx=wiring.ctx
    from memory.service import register_memory_worker
    register_memory_worker(ctx,app_name=wiring.app_name,surface_budget=wiring.surface_budget)
    _install_roles(wiring)
    from brain.model_controls import register_controls
    register_controls(ctx)
    try:
        from tools.routes import register_tools
        register_tools(ctx)
    except Exception as tools_error:
        # The tool layer is optional (needs the `mcp` package only when actually used); a failure
        # here must never block the brain from starting.
        print(f"[tools] not installed: {tools_error}")
    try:
        from brain.messengers import register_messengers
        register_messengers(ctx)
    except Exception as messenger_error:
        # Text her is optional: a failure here must never keep the brain from starting.
        print(f"[messengers] not installed: {messenger_error}")
    try:
        from scheduler.routes import register_scheduler
        register_scheduler(ctx)
    except Exception as scheduler_error:
        # Reminders are optional too: a failure here must never keep the brain from starting.
        print(f"[scheduler] not installed: {scheduler_error}")
    try:
        from brain.persona import register_persona
        register_persona(ctx)
    except Exception as persona_error:
        print(f"[persona] not installed: {persona_error}")
    try:
        from brain.knowledge import register_knowledge
        register_knowledge(ctx)
    except Exception as knowledge_error:
        # Her documents are optional: a failure here must never keep the brain from starting.
        print(f"[knowledge] not installed: {knowledge_error}")
    try:
        from brain.servers_builder import register_builder
        register_builder(ctx)
    except Exception as builder_error:
        # My tools is optional: the builder needs a model to write with, and must never block the brain.
        print(f"[mcp-builder] not installed: {builder_error}")


def _install_roles(wiring):
    ctx=wiring.ctx
    from brain.roles import register_llm, register_roles
    # The model-server routes answer before config/settings.json → llm exists (the welcome creates that section);
    # a 404 there reaches the page as "The action's result is unconfirmed".
    register_llm(ctx)
    if not config.read_section('llm',ctx.root):
        # No model server yet: memory still searches and writes with the local embedder, and the wiring is kept so
        # roles adds the model calls once the first detect has written that section.
        ctx.roles_wiring=wiring
        wiring.memory.embed_fn=ctx.embed
        print('[llm] no "llm" section in config/settings.json yet: the welcome or Settings → Model server sets it up')
        return
    register_roles(ctx,wiring.memory,wiring.meter,wiring.scope,wiring.local)
