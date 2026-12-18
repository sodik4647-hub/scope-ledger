(() => {
  'use strict';
  const get=id=>document.getElementById(id);
  const el={
    status:get('status-bar'),reload:get('reload-state'),project:get('project-heading'),
    name:get('project-name'),currency:get('project-currency'),baselineForm:get('baseline-form'),
    baselineItems:get('baseline-items'),baselineAdd:get('baseline-add'),baselineSave:get('baseline-save'),
    baselineFreeze:get('baseline-freeze'),baselineState:get('baseline-state'),baselineFeedback:get('baseline-feedback'),
    baselineReview:get('baseline-recheck'),baselineDiscard:get('baseline-discard'),
    totalBaseline:get('total-baseline'),totalApproved:get('total-approved'),totalCurrent:get('total-current'),
    totalPending:get('total-pending'),totalRejected:get('total-rejected'),summary:get('summary-note'),
    changeOpen:get('change-open'),changeDialog:get('change-dialog'),changeForm:get('change-form'),
    changeTitle:get('change-title'),changeReason:get('change-reason'),changeItems:get('change-items'),
    changeAdd:get('change-add'),changeSave:get('change-save'),changeCancel:get('change-cancel'),
    changeFeedback:get('change-feedback'),changes:get('changes-list'),changesEmpty:get('changes-empty'),
    changesFilterForm:get('changes-filter-form'),changesFilter:get('changes-filter'),changesCount:get('changes-count'),
    changesFilterEmpty:get('changes-filter-empty'),
    confirmDialog:get('confirm-dialog'),confirmForm:get('confirm-form'),confirmTitle:get('confirm-title'),
    confirmSummary:get('confirm-summary'),confirmCancel:get('confirm-cancel'),confirmApply:get('confirm-apply'),
    confirmFeedback:get('confirm-feedback'),confirmPreview:get('confirm-preview'),confirmRefresh:get('confirm-refresh'),timeline:get('timeline-list'),timelineEmpty:get('timeline-empty'),
    compareForm:get('compare-form'),compareFrom:get('compare-from'),compareTo:get('compare-to'),
    compareSubmit:get('compare-submit'),compareFeedback:get('compare-feedback'),compareResult:get('compare-result'),
    currentScopeForm:get('current-scope-form'),currentScopePreview:get('current-scope-preview'),
    currentScopeDownload:get('current-scope-download'),currentScopeFeedback:get('current-scope-feedback'),
    currentScopeResult:get('current-scope-result'),
    timelineDetail:get('timeline-detail'),timelineFeedback:get('timeline-feedback'),
    export:get('export-md'),download:get('download-backup'),backupForm:get('backup-form'),
    backupFile:get('backup-file'),backupPreview:get('backup-preview'),backupClear:get('backup-clear'),
    backupFilename:get('backup-filename'),backupFeedback:get('backup-feedback'),backupResult:get('backup-result')
  };
  const STATUSES={proposed:'Предложено',approved:'Согласовано',rejected:'Отклонено'};
  const UNITS={item:'шт.',hour:'ч',fixed:'пакет'};
  const NUMBER_FORMAT=new Intl.NumberFormat('ru-RU');
  const app={
    live:null, epoch:0, busy:null, baseline:null, baselineDirty:false, baselineConflict:false,
    change:null, parkedChange:null, sequence:0, pending:null, downloading:new Set(),
    inspected:null, backupController:null, backupEpoch:0, compareController:null,compareEpoch:0,compareFound:false,
    scopeController:null,scopeEpoch:0,scopePreview:null,scopePage:0,sources:new Map()
  };

  function node(tag,className='',text){
    const value=document.createElement(tag);
    if(className)value.className=className;
    if(text!==undefined)value.textContent=text;
    return value;
  }
  function button(className,text){
    const value=node('button',className,text);
    value.type='button';
    return value;
  }
  function message(target,text,state=''){
    if(!target)return;
    if(target.textContent!==text)target.textContent=text;
    if(target.dataset.state!==state)target.dataset.state=state;
  }
  function disabled(target,disabled){if(target)target.disabled=Boolean(disabled);}
  function visible(target,visible){if(target)target.hidden=!visible;}
  function focus(target,fallback){
    const destination=target?.isConnected&&!target.disabled&&!target.hidden?target:fallback;
    destination?.focus();
  }
  function canonical(value){return String(value??'').normalize('NFC').trim();}
  const statusText=key=>STATUSES[key]||key;
  const titleOf=item=>item?.label??item?.title??'';
  const currencyOf=()=>app.live?.project.currency||el.currency?.value||'RUB';

  class LocalError extends Error{
    constructor(status,data){
      super(data?.message||(typeof data?.error==='string'&&data.error.includes(' ')?data.error:null)||`Локальная операция не выполнена (${status}).`);
      this.status=status;this.code=data?.error;this.data=data;
    }
  }
  function errorText(error){
    return error instanceof TypeError?'Нет связи с локальной программой. Проверьте запуск и повторите.':error.message;
  }
  async function request(path,method='GET',body,signal){
    const headers={Accept:'application/json'};
    const options={method,headers,signal,credentials:'same-origin',cache:'no-store',redirect:'error'};
    if(body!==undefined){
      headers['Content-Type']='application/json';
      options.body=JSON.stringify(body);
    }
    const response=await fetch(path,options);
    const data=await response.json().catch(()=>null);
    if(!response.ok)throw new LocalError(response.status,data);
    if(!data)throw new Error('Сервер не вернул данные.');
    return data;
  }

  function fixedMinor(value,signed=false){
    const raw=String(value??'').trim();
    if(raw.length>32||!(signed?/^-?[0-9]+(?:[.,][0-9]{1,2})?$/:/^[0-9]+(?:[.,][0-9]{1,2})?$/).test(raw))return null;
    const sign=raw.startsWith('-')?-1n:1n;
    const [whole,fraction='']=raw.replace(/^-/,'').replace(',','.').split('.');
    return sign*(BigInt(whole)*100n+BigInt(fraction.padEnd(2,'0')));
  }
  function decimal(value){
    const absolute=value<0n?-value:value;
    return `${value<0n?'-':''}${absolute/100n}.${String(absolute%100n).padStart(2,'0')}`;
  }
  function formatMinor(minor,currency=currencyOf(),showSign=false){
    if(minor===null)return '—';
    const absolute=minor<0n?-minor:minor;
    const sign=minor<0n?'−':showSign&&minor>0n?'+':'';
    return `${sign}${NUMBER_FORMAT.format(absolute/100n)},${String(absolute%100n).padStart(2,'0')} ${currency}`;
  }
  function amountFor(item){
    const minor=item?.amount_minor??item?.amount_cents??item?.total_minor;
    if(minor!==undefined && /^-?[0-9]+$/.test(String(minor)))return BigInt(minor);
    if(item?.amount!==undefined)return fixedMinor(item.amount,true);
    const quantity=fixedMinor(item?.quantity),rate=fixedMinor(item?.rate);
    if(quantity===null||rate===null)return null;
    return ((quantity*rate+50n)/100n)*(item.direction==='remove'?-1n:1n);
  }
  function dataToLine(item={}){
    return {
      id:item.id||'',label:titleOf(item),quantity:item.quantity??'1',rate:item.rate??'0.00',
      unit:item.unit||'item',direction:item.direction||'add',sourceId:item.sourceId||item.addedItemId||item.baselineId||''
    };
  }
  function normalizeState(data){
    const state=data.state||data;
    const revision=data.revision??state.revision;
    if(!state.project||!state.baseline||!Array.isArray(state.baseline.items)
      ||!Array.isArray(state.changes)||!Number.isInteger(revision))throw new Error('Сервер не вернул рабочую смету и ревизию.');
    return {...state,revision,summary:data.summary??state.summary??data.totals??state.totals,
      timeline:data.timeline??state.timeline??data.events??state.events??[],
      effective:data.effective??state.effective??state.effective_items??state.baseline.items};
  }
  function keyBaseline(snapshot){
    return JSON.stringify(snapshot);
  }
  function baselineSnapshot(state){
    return {name:state.project.name||state.project.title||'',currency:state.project.currency||'RUB',items:state.baseline.items.map(dataToLine)};
  }
  function release(){app.busy=null;updateControls();}
  function start(action){app.busy=action;updateControls();}

  function renderStatus(){
    const state=app.live;
    if(!state)return;
    message(el.project,state.project.name||state.project.title||'Новая смета');
    const frozen=state.baseline.frozen;
    const phase=frozen?'Базовая смета зафиксирована':state.revision===0&&!state.baseline.items.length
      ?'Начните с первой позиции. Учебная смета открывается отдельно, по инструкции в README.'
      :'Черновик базовой сметы';
    message(el.baselineState,phase,frozen?'success':'');
    if(el.baselineState)el.baselineState.dataset.frozen=String(frozen);
    const totals=state.summary||{};
    const mapping=[
      [el.totalBaseline,['baseline','baseline_total']],
      [el.totalApproved,['approved','approved_delta','approved_adjustments']],
      [el.totalCurrent,['total']],
      [el.totalPending,['proposed','pending','proposed_delta','pending_delta']],
      [el.totalRejected,['rejected','rejected_delta']]
    ];
    for(const [target,keys] of mapping){
      let value=null;
      for(const key of keys){
        const minor=totals[`${key}_minor`]??totals[`${key}_cents`];
        if(minor!==undefined&&/^-?[0-9]+$/.test(String(minor))) {value=BigInt(minor);break;}
        const decimalValue=totals[key];
        if(typeof decimalValue==='string'){value=fixedMinor(decimalValue,true);break;}
      }
      message(target,formatMinor(value,state.project.currency,target===el.totalApproved||target===el.totalPending||target===el.totalRejected));
    }
    message(el.summary,'Текущая смета включает только согласованные изменения. Это локальная оценка, не подписанный договор.');
  }

  function acceptedSources(state){
    const sources=new Map();
    for(const line of state.baseline.items)sources.set(line.id,{line,kind:'baseline',
      remaining:state.summary?.removable?.[line.id]??line.quantity});
    for(const change of state.changes){
      if(change.status!=='approved')continue;
      for(const [index,line] of change.items.entries()){
        if(line.direction==='add')sources.set(line.id,{line,kind:'addition',
          remaining:state.summary?.removableAdditions?.[line.id],request:change.title,index:index+1});
      }
    }
    return sources;
  }
  function sourceAvailable(source){
    const remaining=fixedMinor(source?.remaining);
    return remaining!==null&&remaining>0n;
  }
  function sourceDescription(source){
    const label=titleOf(source.line);
    return source.kind==='baseline'?`${label} · исходная база`:
      `${label} · «${source.request}», поз. ${source.index}`;
  }
  function sourceOptions(selected=''){
    const baseline=node('optgroup'),additions=node('optgroup');
    baseline.label='Исходная база';additions.label='Принятые добавления';
    const options=[new Option('Выберите позицию действующей сметы','')];
    let hasSelected=false;
    for(const [id,source] of app.sources){
      if(!sourceAvailable(source))continue;
      const description=`Осталось ${source.remaining} ${UNITS[source.line.unit]||''} · ${sourceDescription(source)}`;
      (source.kind==='baseline'?baseline:additions).append(new Option(description,id));
      if(id===selected)hasSelected=true;
    }
    if(selected&&!hasSelected){
      const source=app.sources.get(selected);
      const historical=new Option(source?`Недоступно · ${sourceDescription(source)}`:'Выбранная позиция недоступна',selected);
      historical.disabled=true;options.push(historical);
    }
    if(baseline.childElementCount)options.push(baseline);
    if(additions.childElementCount)options.push(additions);
    return options;
  }
  function field(row,caption,control){
    control.id=`scope-line-${++app.sequence}`;
    const wrap=node('label','line-field');
    wrap.htmlFor=control.id;
    wrap.append(node('span','line-caption',caption),control);
    row.append(wrap);
    return wrap;
  }
  function textField(className,value,max=240,decimalInput=false){
    const control=node('input',className);
    control.type='text';
    control.value=value;
    control.maxLength=max;
    if(decimalInput)control.inputMode='decimal';
    return control;
  }
  function selectField(className,options,value){
    const control=node('select',className);
    control.replaceChildren(...options);
    control.value=value;
    return control;
  }
  function makeLine(data={},change=false){
    const values=dataToLine(data),row=node('div','line-editor'+(change?' change-line':''));
    row.dataset.lineId=values.id;
    if(change){
      field(row,'Действие',selectField('line-direction',[new Option('Добавить','add'),new Option('Убрать','remove')],values.direction));
      const source=selectField('line-source',sourceOptions(values.sourceId),values.sourceId);
      const sourceField=field(row,'Позиция для снятия',source);
      sourceField.classList.add('line-source-wrap');
      sourceField.firstElementChild.id=`${source.id}-caption`;
      const detail=node('span','line-source-detail');
      detail.id=`${source.id}-detail`;
      source.setAttribute('aria-labelledby',sourceField.firstElementChild.id);
      source.setAttribute('aria-describedby',detail.id);
      sourceField.append(detail);
    }
    const name=field(row,'Работа',textField('line-label',values.label));
    if(!change)name.append(node('span','frozen-line-name',values.label));
    const unit=selectField('line-unit',Object.entries(UNITS).map(([key,title])=>new Option(title,key)),values.unit);
    field(row,'Единица',unit);
    field(row,'Количество',textField('line-quantity',values.quantity,32,true));
    field(row,'Ставка',textField('line-rate',values.rate,32,true));
    const amount=node('output','line-amount');
    amount.setAttribute('aria-label','Предварительный итог строки');
    row.append(amount);
    row.append(button('button button-quiet line-remove','Убрать строку'));
    updateLine(row,change);
    return row;
  }

  function rowData(row){
    return {
      id:row.dataset.lineId||'',label:row.querySelector('.line-label').value,
      unit:row.querySelector('.line-unit').value,quantity:row.querySelector('.line-quantity').value,
      rate:row.querySelector('.line-rate').value,direction:row.querySelector('.line-direction')?.value||'add',
      sourceId:row.querySelector('.line-source')?.value||''
    };
  }
  function readLines(container){
    return [...(container?.querySelectorAll('.line-editor')||[])].map(rowData);
  }
  function updateLine(row,change){
    if(!row)return;
    const reading=rowData(row);
    const remove=change&&reading.direction==='remove';
    const source=remove&&app.sources.get(reading.sourceId);
    const selected=source?.line;
    const detail=row.querySelector('.line-source-detail');
    if(detail){
      const description=!remove||!reading.sourceId?'':sourceAvailable(source)
        ?`${sourceDescription(source)}. Остаток: ${source.remaining} ${UNITS[selected.unit]||''}.`
        :source?`Недоступно: ${sourceDescription(source)}. Выберите другую позицию.`:'Выбранная позиция больше недоступна.';
      message(detail,description,description&&!sourceAvailable(source)?'error':'');
    }
    visible(row.querySelector('.line-source-wrap'),remove);
    for(const name of ['label','unit','rate']){
      const input=row.querySelector(`.line-${name}`);
      if(input)input.disabled=remove;
    }
    if(selected){
      row.querySelector('.line-label').value=titleOf(selected);
      row.querySelector('.line-unit').value=selected.unit||'item';
      row.querySelector('.line-rate').value=selected.rate;
    }
    const name=row.querySelector('.frozen-line-name');
    if(name&&name.textContent!==reading.label)name.textContent=reading.label;
    const amount=remove&&!sourceAvailable(source)?null:amountFor(rowData(row));
    const display=formatMinor(amount,change?currencyOf():el.currency?.value||currencyOf(),change);
    message(row.querySelector('.line-amount'),change?display:display.replace(/[\u00a0\u202f]/g,'\u2009'));
  }
  function setBaseline(snapshot){
    app.baseline=snapshot;
    app.baselineDirty=false;
    app.baselineConflict=false;
    if(el.name)el.name.value=snapshot.name;
    if(el.currency)el.currency.value=snapshot.currency;
    el.baselineItems?.replaceChildren(...snapshot.items.map(item=>makeLine(item,false)));
  }
  function readBaseline(){return {name:el.name.value,currency:el.currency.value,items:readLines(el.baselineItems)};}
  function readChange(){return {title:el.changeTitle.value,reason:el.changeReason.value,items:readLines(el.changeItems)};}
  function fieldProblem(data){
    if(!canonical(data.label))return 'Введите название работы.';
    if(Array.from(canonical(data.label)).length>120)return 'Название работы — до 120 символов.';
    const quantity=fixedMinor(data.quantity), rate=fixedMinor(data.rate);
    if(quantity===null||quantity<=0n)return 'Количество должно быть больше нуля. Допустимо до двух цифр после точки или запятой.';
    if(rate===null)return 'Ставка должна быть неотрицательной, не более двух цифр после точки или запятой.';
    if(quantity>10_000_000n||rate>1_000_000_000n)return 'Количество до 100 000; ставка до 10 000 000.';
    if(data.unit==='item'&&quantity%100n!==0n)return 'Количество штук должно быть целым.';
    if(data.unit==='fixed'&&quantity!==100n)return 'Для фиксированного пакета количество должно быть равно 1.';
    return '';
  }
  function wireLine(item,change){
    const quantity=decimal(fixedMinor(item.quantity));
    if(change&&item.direction==='remove'){
      const key=app.sources.get(item.sourceId)?.kind==='addition'?'addedItemId':'baselineId';
      return {direction:'remove',[key]:item.sourceId,quantity};
    }
    return {
      ...(!change&&item.id?{id:item.id}:{}),label:canonical(item.label),unit:item.unit,quantity,
      rate:decimal(fixedMinor(item.rate)),...(change?{direction:'add'}:{})
    };
  }
  function baselineProblem(draft){
    if(!canonical(draft.name))return 'Введите название проекта.';
    if(Array.from(canonical(draft.name)).length>100)return 'Название проекта — до 100 символов.';
    if(!['RUB','USD','EUR'].includes(draft.currency))return 'Выберите рубли, доллары или евро.';
    if(draft.items.length>100)return 'В базовой смете не более 100 строк.';
    return draft.items.map(fieldProblem).find(Boolean)||'';
  }
  function changeProblem(draft,requireAvailable=true){
    if(!canonical(draft.title))return 'Введите название запроса.';
    if(!canonical(draft.reason))return 'Опишите причину изменения.';
    if(Array.from(canonical(draft.title)).length>120||Array.from(canonical(draft.reason)).length>1000)return 'Название — до 120 символов, причина — до 1000.';
    if(!draft.items.length||draft.items.length>20)return 'Запрос должен содержать от 1 до 20 строк.';
    const removed=new Set();
    for(const line of draft.items){
      if(line.direction==='remove'){
        if(!line.sourceId)return 'Выберите, какую позицию действующей сметы нужно убрать.';
        if(removed.has(line.sourceId))return 'Одну позицию можно снять только один раз в запросе.';
        removed.add(line.sourceId);
        const source=app.sources.get(line.sourceId);
        const quantity=fixedMinor(line.quantity);
        if(requireAvailable&&!sourceAvailable(source))return 'Выбранная позиция больше недоступна. Другие поля сохранены.';
        if(requireAvailable&&quantity!==null&&quantity>fixedMinor(source?.remaining))return `Для снятия осталось ${source.remaining} ${UNITS[source.line.unit]||''}. Уменьшите количество.`;
      }
      const issue=fieldProblem(line);
      if(issue)return issue;
    }
    return '';
  }

  function displayLines(change){
    const rows=node('ul','change-line-list');
    for(const original of change.items||[]){
      const source=original.direction==='remove'&&app.sources.get(original.addedItemId||original.baselineId);
      const item=source?{...source.line,...original}:original;
      const line=node('li','change-line-summary');
      const settled=app.live?.summary?.byChangeItems?.[change.id]?.[original.id];
      const actual=typeof settled==='string'?fixedMinor(settled,true):null;
      const amount=change.status==='approved'&&item.direction==='remove'&&actual===null
        ?'См. итог запроса'
        :formatMinor(actual??amountFor(item),currencyOf(),true);
      line.append(node('span','change-line-title',`${item.direction==='remove'?'Убрать · ':'Добавить · '}${titleOf(item)}${original.addedItemId&&source?' · принятое добавление':''}`),
        node('span','change-line-meta',`${item.quantity} ${UNITS[item.unit]||''} × ${item.rate}`),
        node('strong','change-line-total',amount));
      rows.append(line);
    }
    return rows;
  }
  function renderChanges(){
    if(!el.changes)return;
    const entries=new DocumentFragment();
    const all=app.live?.changes||[];
    if(!all.length&&el.changesFilter)el.changesFilter.value='';
    const status=el.changesFilter?.value||'';
    const matching=status?all.filter(change=>change.status===status):all;
    for(const change of matching){
      const card=node('li','change-card');
      const heading=node('h3','change-title',change.title);
      const badge=node('span','change-status',statusText(change.status));
      badge.dataset.status=change.status;
      const title=node('div','change-header');
      title.append(heading,badge);
      card.append(title);
      if(change.reason)card.append(node('p','change-reason',change.reason));
      card.append(displayLines(change));
      const delta=fixedMinor(app.live?.summary?.byChange?.[change.id],true);
      card.append(node('p','change-delta',`Изменение сметы: ${formatMinor(delta,currencyOf(),true)}`));
      if(change.status==='proposed'){
        const actions=node('div','change-actions');
        for(const [next,label] of [['approved','Согласовать'],['rejected','Отклонить']]){
          const trigger=button(`button button-secondary change-${next==='approved'?'approve':'reject'}`,label);
          trigger.dataset.changeId=change.id;
          trigger.dataset.decision=next;
          actions.append(trigger);
        }
        card.append(actions);
      }
      entries.append(card);
    }
    el.changes.replaceChildren(entries);
    visible(el.changesFilterForm,all.length>0);
    if(all.length)message(el.changesCount,`Показано ${matching.length} из ${all.length}`);
    visible(el.changesEmpty,!all.length);
    visible(el.changesFilterEmpty,Boolean(all.length&&!matching.length));
  }
  function displayTime(value){
    const date=new Date(value);
    return Number.isFinite(date.getTime())?date.toISOString().slice(0,19).replace('T',' ')+' UTC':'';
  }
  function renderTimeline(){
    if(!el.timeline)return;
    const entries=new DocumentFragment();
    const words={'baseline-updated':'Черновик базы сохранён','baseline-frozen':'База зафиксирована',
      'change-proposed':'Запрос предложен','change-approved':'Изменение согласовано','change-rejected':'Изменение отклонено'};
    for(const item of [...(app.live?.timeline||[])].reverse()){
      const row=node('li','timeline-row');
      const key=item.action||item.kind||item.type||item.status;
      row.append(node('strong','timeline-title',words[key]||'Изменение сметы'));
      const stamp=displayTime(item.at||item.timestamp);
      row.append(node('span','timeline-meta',[`Ревизия ${item.revision??'—'}`,stamp].filter(Boolean).join(' · ')));
      const subject=app.live.changes.find(change=>change.id===item.changeId)?.title || item.title;
      if(subject)row.append(node('p','timeline-subject',subject));
      entries.append(row);
    }
    el.timeline.replaceChildren(entries);
    visible(el.timelineEmpty,!el.timeline.childElementCount);
  }

  function updateCurrentScopeControls(){
    const available=Boolean(app.live?.baseline.frozen),loading=Boolean(app.scopeController);
    disabled(el.currentScopePreview,!available||loading);
    disabled(el.currentScopeDownload,!available||loading||!app.scopePreview||app.scopePreview.revision!==app.live.revision);
    el.currentScopeForm?.setAttribute('aria-busy',String(loading));
  }
  function invalidateCurrentScope(note=''){
    app.scopeEpoch++;
    app.scopeController?.abort();
    app.scopeController=null;
    app.scopePreview=null;
    app.scopePage=0;
    el.currentScopeResult?.replaceChildren();
    visible(el.currentScopeResult,false);
    message(el.currentScopeFeedback,note,note?'busy':'');
    updateCurrentScopeControls();
  }
  function renderCurrentScope(composition){
    if(!el.currentScopeResult)return;
    const {items,currency,total,baselineCount,additionCount}=composition;
    const heading=node('h3','','Текущий согласованный объём');
    const summary=node('p','current-scope-summary',
      `Итог: ${formatMinor(fixedMinor(total,true),currency)}. Строк исходного остатка: ${baselineCount}. Согласованных добавлений: ${additionCount}.`);
    const scope=node('ol','current-scope-items');
    const pageSize=30;
    app.scopePage=Math.min(app.scopePage,Math.max(0,Math.ceil(items.length/pageSize)-1));
    const offset=app.scopePage*pageSize;
    for(const item of items.slice(offset,offset+pageSize)){
      const row=node('li','current-scope-row');
      row.dataset.source=item.source;
      const body=node('div','current-scope-item');
      body.append(node('strong','current-scope-title',item.label),
        node('p','current-scope-meta',`${item.source==='baseline'?'Остаток базового объёма':'Согласованное добавление'} · ${item.quantity} ${UNITS[item.unit]||''} × ${formatMinor(fixedMinor(item.rate),currency)}`));
      row.append(body,node('strong','current-scope-amount',formatMinor(fixedMinor(item.amount,true),currency)));
      scope.append(row);
    }
    const note=node('p','','Предложения, отклонённые запросы и причины изменений исключены. Это локальная смета, не подписанный договор.');
    el.currentScopeResult.replaceChildren(heading,summary,
      ...(scope.childElementCount?[scope]:[node('p','','В текущем согласованном объёме нет строк.')]),note);
    if(items.length>pageSize){
      const nav=node('nav','current-scope-pagination');
      nav.setAttribute('aria-label','Страницы текущего объёма');
      const previous=button('button button-secondary','Назад'),next=button('button button-secondary','Далее');
      previous.dataset.scopeStep='-1';next.dataset.scopeStep='1';
      disabled(previous,offset===0);
      disabled(next,offset+pageSize>=items.length);
      nav.append(previous,node('span','current-scope-page-count',`${offset+1}–${Math.min(offset+pageSize,items.length)} из ${items.length}`),next);
      el.currentScopeResult.append(nav);
    }
    visible(el.currentScopeResult,true);
  }
  async function prepareCurrentScope(event){
    event?.preventDefault();
    if(!app.live?.baseline.frozen||app.scopeController)return;
    invalidateCurrentScope();
    const epoch=app.scopeEpoch,revision=app.live.revision,controller=new AbortController();
    app.scopeController=controller;
    updateCurrentScopeControls();
    message(el.currentScopeFeedback,'Собираем текущий объём без записи…','busy');
    try{
      const data=await request('/api/scope/current','POST',{revision,format:'json'},controller.signal);
      if(epoch!==app.scopeEpoch)return;
      if(data.revision!==app.live.revision||!Array.isArray(data.composition?.items)||fixedMinor(data.composition.total,true)===null){
        throw new Error('Сервер не подтвердил текущий согласованный объём.');
      }
      app.scopePreview={revision,composition:data.composition};
      renderCurrentScope(data.composition);
      message(el.currentScopeFeedback,'Объём готов. Markdown с этими позициями скачивается отдельным действием.','success');
      const active=document.activeElement;
      if(el.currentScopeResult&&(active===document.body||active===el.currentScopePreview))el.currentScopeResult.focus();
    }catch(error){
      if(epoch!==app.scopeEpoch)return;
      if(error.status===409&&error.code==='stale'){
        try{await readState();message(el.currentScopeFeedback,'Смета обновилась. Сформируйте текущий объём заново.','error');}
        catch(loadError){message(el.currentScopeFeedback,errorText(loadError),'error');}
      }else message(el.currentScopeFeedback,errorText(error),'error');
    }finally{
      if(epoch===app.scopeEpoch){app.scopeController=null;updateCurrentScopeControls();}
    }
  }
  async function downloadCurrentScope(event){
    event?.preventDefault();
    const preview=app.scopePreview;
    if(!preview||preview.revision!==app.live?.revision||app.scopeController)return;
    const epoch=app.scopeEpoch,controller=new AbortController();
    app.scopeController=controller;
    updateCurrentScopeControls();
    message(el.currentScopeFeedback,'Готовим отдельный Markdown текущего объёма…','busy');
    try{
      const response=await fetch('/api/scope/current',{
        method:'POST',credentials:'same-origin',cache:'no-store',redirect:'error',
        signal:controller.signal,headers:{Accept:'text/markdown','Content-Type':'application/json'},
        body:JSON.stringify({revision:preview.revision,format:'markdown'})
      });
      if(!response.ok)throw new LocalError(response.status,await response.json().catch(()=>null));
      if(!/^text\/markdown(?:;|$)/i.test(response.headers.get('Content-Type')||''))throw new Error('Сервер не вернул Markdown.');
      const blob=await response.blob();
      if(epoch!==app.scopeEpoch||preview.revision!==app.live.revision)return;
      saveFile(blob,'scope-ledger-current-scope.md');
      message(el.currentScopeFeedback,'Markdown передан браузеру для скачивания. Рабочая смета не изменена.','success');
    }catch(error){
      if(epoch!==app.scopeEpoch)return;
      if(error.status===409&&error.code==='stale'){
        invalidateCurrentScope();
        try{await readState();message(el.currentScopeFeedback,'Файл не создан: смета обновилась. Сформируйте объём заново.','error');}
        catch(loadError){message(el.currentScopeFeedback,errorText(loadError),'error');}
      }else message(el.currentScopeFeedback,errorText(error),'error');
    }finally{
      if(epoch===app.scopeEpoch){app.scopeController=null;updateCurrentScopeControls();}
    }
  }

  function renderComparisonChoices(){
    if(!el.compareForm)return;
    const entries=(app.live?.timeline||[]).filter(entry=>['baseline-frozen','change-approved'].includes(entry.action));
    const valid=new Set(entries.map(entry=>String(entry.revision)));
    for(const [select,index] of [[el.compareFrom,0],[el.compareTo,entries.length-1]]){
      const previous=select.value;
      select.replaceChildren(...entries.map(entry=>new Option(
        `№ ${entry.revision} · ${entry.action==='baseline-frozen'?'База зафиксирована':'Изменение согласовано'}`,String(entry.revision))));
      if(select.dataset.userSelected==='true'&&valid.has(previous))select.value=previous;
      else if(entries.length)select.selectedIndex=index;
      disabled(select,!entries.length);
    }
    if(!entries.length)message(el.compareFeedback,'Сравнение доступно после фиксации базовой сметы.');
    updateComparisonControls();
  }
  function comparisonSelection(){
    const from=el.compareFrom?.value,to=el.compareTo?.value;
    if(!from||!to)return null;
    const fromRevision=Number(from),toRevision=Number(to);
    return Number.isInteger(fromRevision)&&Number.isInteger(toRevision)&&fromRevision<=toRevision
      ?{fromRevision,toRevision}:null;
  }
  function updateComparisonControls(){
    disabled(el.compareSubmit,!app.live||!comparisonSelection()||Boolean(app.compareController));
    el.compareForm?.setAttribute('aria-busy',String(Boolean(app.compareController)));
  }
  function invalidateComparison(note=''){
    app.compareEpoch++;
    app.compareController?.abort();
    app.compareController=null;
    app.compareFound=false;
    el.compareResult?.replaceChildren();
    visible(el.compareResult,false);
    message(el.compareFeedback,note,note?'busy':'');
    updateComparisonControls();
  }
  function renderComparison(result){
    if(!result?.from||!result.to||!Array.isArray(result.added))throw new Error('Сервер не подтвердил сравнение.');
    const data=node('dl','compare-summary'), currency=result.currency||currencyOf();
    const pair=(label,value,sign)=>data.append(node('dt','',label),node('dd','',formatMinor(fixedMinor(value,true),currency,sign)));
    pair('Зафиксированная база',result.baseline,false);
    pair(`Смета на ревизии № ${result.from.revision}`,result.from.total,false);
    pair(`Смета на ревизии № ${result.to.revision}`,result.to.total,false);
    pair('Разница',result.delta,true);
    const changes=node('ol','compare-changes');
    for(const item of result.added){
      const row=node('li','compare-entry');
      row.append(node('strong','',item.title),
        node('span','',`Ревизия № ${item.decidedRevision} · ${formatMinor(fixedMinor(item.amount,true),currency,true)}`));
      changes.append(row);
    }
    el.compareResult?.replaceChildren(node('h3','','Сравнение согласованных смет'),data,
      node('p','',`Принятых запросов: ${result.from.approvedCount} → ${result.to.approvedCount}.`),
      ...(changes.childElementCount?[changes]:[node('p','','Между этими ревизиями новых согласованных изменений нет.')]));
    app.compareFound=true;
    visible(el.compareResult,true);
  }
  async function compareRevisions(event){
    event.preventDefault();
    const choices=comparisonSelection();
    if(!choices||!app.live||app.compareController)return;
    invalidateComparison();
    const controller=new AbortController(),epoch=app.compareEpoch,revision=app.live.revision;
    app.compareController=controller;
    updateComparisonControls();
    message(el.compareFeedback,'Сверяем согласованные ревизии без записи в журнал…','busy');
    try{
      const data=await request('/api/history/compare','POST',{revision,...choices},controller.signal);
      if(epoch!==app.compareEpoch)return;
      if(data.revision!==app.live.revision)throw new Error('План изменился при сравнении. Запустите его повторно.');
      renderComparison(data.comparison);
      message(el.compareFeedback,'Ревизии сопоставлены. Рабочая смета не изменена.','success');
      if(el.compareResult&&(document.activeElement===document.body||document.activeElement===el.compareSubmit))el.compareResult.focus();
    }catch(error){
      if(epoch!==app.compareEpoch)return;
      if(error.status===409&&error.code==='stale'){
        try{await readState();message(el.compareFeedback,'Смета обновилась. Проверьте выбранные ревизии и повторите сравнение.','error');}
        catch(loadError){message(el.compareFeedback,errorText(loadError),'error');}
      }else message(el.compareFeedback,errorText(error),'error');
    }finally{
      if(epoch===app.compareEpoch){app.compareController=null;updateComparisonControls();}
    }
  }

  function applyState(data,acceptBaseline=false,allowRollback=false){
    const state=normalizeState(data);
    if(!allowRollback&&app.live&&state.revision<app.live.revision)return;
    const changed=!app.live||app.live.revision!==state.revision;
    if(changed){
      app.epoch++;
      if(app.compareController||app.compareFound)invalidateComparison('Смета обновилась. Сравните ревизии заново.');
      if(app.scopeController||app.scopePreview)invalidateCurrentScope('Смета обновилась. Сформируйте текущий объём заново.');
    }
    const preferred=baselineSnapshot(state);
    if(!app.baselineDirty||acceptBaseline||!app.baseline){
      setBaseline(preferred);
    }else if(changed&&keyBaseline(preferred)!==keyBaseline(app.baseline)){
      app.baselineConflict=true;
      message(el.baselineFeedback,state.baseline.frozen
        ?'В другой вкладке база уже зафиксирована. Несохранённые поля оставлены для просмотра, но применить их нельзя.'
        :'База изменилась в другой вкладке. Ваши поля не потеряны. Сравните их с сохранённой версией.','error');
    }
    app.live=state;
    app.sources=acceptedSources(state);
    if(app.change&&changed){
      app.change.revision=state.revision;
      refreshChangeSources();
    }
    renderStatus();renderChanges();renderTimeline();renderComparisonChoices();
    for(const row of el.baselineItems?.querySelectorAll('.line-editor')||[])updateLine(row,false);
    updateControls();
  }
  async function readState({notice=false,explicit=false}={}){
    const before=app.epoch;
    const data=await request('/api/state');
    applyState(data,false,explicit&&before===app.epoch);
    if(notice)message(el.status,`Смета открыта. Ревизия ${app.live.revision}.`,'success');
    return app.live;
  }
  async function reload(){
    if(app.busy)return;
    start('load');message(el.status,'Открываем локальную смету…','busy');
    try{await readState({notice:true,explicit:true});}
    catch(error){message(el.status,errorText(error),'error');}
    finally{release();}
  }

  function updateControls(){
    const state=app.live,busy=Boolean(app.busy),frozen=Boolean(state?.baseline.frozen);
    visible(el.reload,true);
    disabled(el.reload,busy);
    const baseLocked=!state||frozen||app.busy==='baseline';
    for(const control of el.baselineForm?.querySelectorAll('input,select,.line-remove')||[])disabled(control,baseLocked);
    disabled(el.baselineAdd,baseLocked||busy);
    disabled(el.baselineSave,baseLocked||busy||!app.baselineDirty||app.baselineConflict);
    disabled(el.baselineFreeze,baseLocked||busy||app.baselineDirty||!state?.baseline.items.length);
    visible(el.baselineReview,app.baselineConflict&&!frozen);
    visible(el.baselineDiscard,app.baselineConflict||app.baselineDirty);
    disabled(el.baselineReview,busy);
    disabled(el.baselineDiscard,busy);
    el.baselineForm?.setAttribute('aria-busy',String(app.busy==='baseline'));
    disabled(el.changeOpen,busy||!frozen);
    disabled(el.changeAdd,busy);
    disabled(el.changeSave,busy||!app.change);
    message(el.changeSave,app.change?.uncertain?'Проверить сохранение':'Сохранить запрос');
    disabled(el.changeCancel,app.busy==='change');
    const changeLock=app.busy==='change';
    for(const input of el.changeForm?.querySelectorAll('input,select,textarea,.line-remove')||[])disabled(input,changeLock);
    if(!changeLock)for(const row of el.changeItems?.querySelectorAll('.line-editor')||[])updateLine(row,true);
    el.changeForm?.setAttribute('aria-busy',String(app.busy==='change'));
    const compare=app.pending?.kind==='decision'&&app.pending.status==='approved';
    disabled(el.confirmApply,busy||!app.pending||(compare&&(!app.pending.preview||app.pending.revision!==state?.revision)));
    visible(el.confirmRefresh,Boolean(compare&&app.pending.retryPreview));
    disabled(el.confirmRefresh,busy||Boolean(app.pending?.previewController));
    disabled(el.confirmCancel,app.busy==='confirm');
    el.confirmForm?.setAttribute('aria-busy',String(app.busy==='confirm'));
    updateComparisonControls();updateCurrentScopeControls();
    for(const action of el.changes?.querySelectorAll('button[data-decision]')||[])disabled(action,busy);
    for(const [link,key] of [[el.export,'markdown'],[el.download,'backup']]){
      link?.setAttribute('aria-disabled',String(!state||app.downloading.has(key)));
    }
  }
  function baselineEdited(){
    if(!app.live||app.live.baseline.frozen)return;
    app.baselineDirty=keyBaseline(readBaseline())!==keyBaseline(app.baseline);
    if(!app.baselineConflict)message(el.baselineFeedback,app.baselineDirty?'Есть несохранённые изменения.':'',app.baselineDirty?'busy':'');
    updateControls();
  }
  function addLine(container,change){
    if(app.busy||!app.live||(!change&&app.live.baseline.frozen))return;
    if(container.childElementCount>=(change?20:100)){
      message(change?el.changeFeedback:el.baselineFeedback,change?'Не более 20 строк в запросе.':'Не более 100 строк в базе.','error');
      return;
    }
    const row=makeLine({},change);
    container.append(row);
    if(!change)baselineEdited();
    row.querySelector('.line-label').focus();
  }
  function discardBaseline(){
    if(!app.live||app.busy)return;
    setBaseline(baselineSnapshot(app.live));
    message(el.baselineFeedback,'Показана последняя сохранённая версия.','success');
    updateControls();
  }
  function reviewBaseline(){
    if(!app.baselineConflict||app.live?.baseline.frozen||app.busy)return;
    const local=readBaseline(),base=app.baseline,latest=baselineSnapshot(app.live);
    const byId=new Map(latest.items.map(line=>[line.id,line]));
    const oldById=new Map(base.items.map(line=>[line.id,line]));
    const merged=local.items.map(line=>{
      const prior=oldById.get(line.id), current=byId.get(line.id);
      if(!prior)return line;
      if(!current)return keyBaseline(line)===keyBaseline(prior)?null:{...line,id:''};
      const combined={...line};
      for(const key of ['label','unit','quantity','rate'])if(line[key]===prior[key])combined[key]=current[key];
      return combined;
    }).filter(Boolean);
    for(const remote of latest.items)if(!oldById.has(remote.id))merged.push(remote);
    if(local.name===base.name)local.name=latest.name;
    if(local.currency===base.currency)local.currency=latest.currency;
    setBaseline({...local,items:merged});
    app.baseline=latest;
    baselineEdited();
    message(el.baselineFeedback,'Неизменённые поля обновлены из сметы. Проверьте итоговый черновик перед сохранением.','busy');
  }
  async function saveBaseline(event){
    event.preventDefault();
    if(!app.live||app.busy||app.live.baseline.frozen||app.baselineConflict)return;
    const draft=readBaseline(),problem=baselineProblem(draft);
    if(problem){message(el.baselineFeedback,problem,'error');return;}
    start('baseline');message(el.baselineFeedback,'Сохраняем черновик базы…','busy');
    try{
      const data=await request('/api/baseline','PUT',{revision:app.live.revision,name:canonical(draft.name),currency:draft.currency,
        items:draft.items.map(item=>wireLine(item,false))});
      applyState(data,true);
      message(el.baselineFeedback,'Черновик базы сохранён. Чтобы согласовать объём, зафиксируйте его отдельно.','success');
      message(el.status,`Черновик сохранён. Ревизия ${app.live.revision}.`,'success');
    }catch(error){
      if(error.status===409){
        try{
          await readState();
          if(!app.baselineConflict)message(el.baselineFeedback,'Смета обновилась. Ввод сохранён; проверьте его и повторите сохранение.','error');
        }catch(loadError){message(el.baselineFeedback,`Ввод сохранился. ${errorText(loadError)}`,'error');}
      }else message(el.baselineFeedback,errorText(error),'error');
    }finally{release();}
  }

  function openChange(opener){
    if(app.busy||!app.live?.baseline.frozen||el.changeDialog?.open)return;
    const pending=app.parkedChange;
    app.change={revision:app.live.revision,opener,uncertain:pending?.uncertain||null};
    el.changeTitle.value=pending?.draft.title||'';
    el.changeReason.value=pending?.draft.reason||'';
    const items=pending?.draft.items||[{}];
    el.changeItems.replaceChildren(...items.map(item=>makeLine(item,true)));
    message(el.changeFeedback,pending?'Несохранённый запрос возвращён в форму.':'',pending?'busy':'');
    updateControls();
    el.changeDialog.showModal();
    el.changeTitle.focus();
  }
  function closeChange(saved=false){
    const current=app.change;
    if(!current)return;
    const draft=readChange();
    app.parkedChange=saved||!draft.title.trim()&&!draft.reason.trim()&&!draft.items.some(item=>item.label.trim())
      ?null:{draft,uncertain:current.uncertain};
    app.change=null;
    if(el.changeDialog.open)el.changeDialog.close();
    updateControls();
    if(saved){
      const heading=get('changes-heading')||get('changes-title');
      if(heading){heading.tabIndex=-1;heading.focus();}
      else focus(current.opener,el.changeOpen);
    }else focus(current.opener,el.changeOpen);
  }
  function refreshChangeSources(){
    if(!app.change)return;
    for(const row of el.changeItems.querySelectorAll('.line-editor')){
      const select=row.querySelector('.line-source');
      const value=select.value;
      select.replaceChildren(...sourceOptions(value));
      select.value=value;
      updateLine(row,true);
    }
  }
  function changeFingerprint(change){
    const lines=(change.items||[]).map(item=>item.direction==='remove'
      ?['remove',item.addedItemId?'addition':'baseline',item.addedItemId||item.baselineId,decimal(fixedMinor(item.quantity))]
      :['add',canonical(item.label),item.unit,decimal(fixedMinor(item.quantity)),decimal(fixedMinor(item.rate))]);
    return JSON.stringify([canonical(change.title),canonical(change.reason),lines]);
  }
  async function checkUncertainChange(change){
    const pending=change.uncertain;
    start('change-check');
    message(el.changeFeedback,'Сверяем журнал без повторной записи…','busy');
    try{
      await readState();
      if(app.change!==change)return;
      const matches=app.live.changes.filter(item=>!pending.ids.has(item.id)&&changeFingerprint(item)===pending.signature);
      const draft=readChange();
      const unchanged=!changeProblem(draft,false)&&changeFingerprint({...draft,items:draft.items.map(item=>wireLine(item,true))})===pending.signature;
      if(matches.length===1&&unchanged){
        closeChange(true);
        message(el.status,'В журнале уже есть этот запрос. Повторно не добавлял.','success');
      }else{
        change.uncertain=null;
        message(el.changeFeedback,`Новых точных совпадений: ${matches.length}. Ваш запрос остался в форме. Сверьте его с журналом перед новым нажатием «Сохранить».`,'error');
      }
    }catch(error){message(el.changeFeedback,errorText(error),'error');}
    finally{release();}
  }
  async function saveChange(event){
    event.preventDefault();
    if(!app.change||app.busy||!app.live?.baseline.frozen)return;
    const editor=app.change;
    if(editor.uncertain){await checkUncertainChange(editor);return;}
    const draft=readChange(),problem=changeProblem(draft);
    if(problem){message(el.changeFeedback,problem,'error');return;}
    const payload={title:canonical(draft.title),reason:canonical(draft.reason),items:draft.items.map(item=>wireLine(item,true))};
    const attempted={ids:new Set(app.live.changes.map(item=>item.id)),signature:changeFingerprint(payload)};
    start('change');
    message(el.changeFeedback,'Сохраняем предложенное изменение…','busy');
    try{
      const data=await request('/api/changes','POST',{revision:editor.revision,...payload});
      applyState(data);
      closeChange(true);
      message(el.status,'Запрос сохранён как предложенный. Текущая смета пока не изменена.','success');
    }catch(error){
      if(!(error instanceof LocalError)||error.status>=500){
        editor.uncertain=attempted;
        message(el.changeFeedback,'Ответ сервера потерян. Сначала сверьте журнал, чтобы не создать запрос повторно.','error');
      }else if(error.status===409){
        try{
          await readState();
          message(el.changeFeedback,'Смета обновилась. Ввод сохранён; проверьте доступные строки перед повтором.','error');
        }catch(loadError){message(el.changeFeedback,`Ваш ввод сохранён. ${errorText(loadError)}`,'error');}
      }else message(el.changeFeedback,errorText(error),'error');
    }finally{release();}
  }

  function drawDecisionPreview(details,change){
    if(!el.confirmPreview)return;
    const totals=node('dl','decision-preview-totals');
    for(const [label,value,sign] of [
      ['Текущая смета',details.currentTotal,false],['Точное изменение',details.changeAmount,true],
      ['После согласования',details.nextTotal,false]
    ])totals.append(node('dt','',label),node('dd','',formatMinor(fixedMinor(value,true),currencyOf(),sign)));
    const parts=node('ul','decision-preview-lines');
    const residual=node('ul','decision-preview-residual');
    for(const line of change.items){
      const source=line.direction==='remove'&&app.sources.get(line.addedItemId||line.baselineId);
      const label=source?titleOf(source.line):titleOf(line);
      const remaining=source&&(source.kind==='addition'?details.removableAdditions:details.removable)?.[source.line.id];
      const delta=fixedMinor(details.items?.[line.id],true);
      if(delta!==null)parts.append(node('li','',`${label}: ${formatMinor(delta,currencyOf(),true)}`));
      if(remaining!==undefined&&remaining!==false){
        residual.append(node('li','',`${label}: ${remaining} ${UNITS[source.line.unit]||''}`));
      }
    }
    el.confirmPreview.replaceChildren(totals);
    if(parts.childElementCount)el.confirmPreview.append(node('p','','Суммы по строкам'),parts);
    if(residual.childElementCount)el.confirmPreview.append(node('p','','Доступный остаток после согласования'),residual);
    visible(el.confirmPreview,true);
  }

  async function prepareDecisionPreview(){
    const operation=app.pending;
    if(!operation||operation.kind!=='decision'||operation.status!=='approved'||operation.previewController||app.busy)return;
    const change=app.live.changes.find(row=>row.id===operation.id);
    if(change?.status!=='proposed')return;
    const revision=app.live.revision,controller=new AbortController();
    operation.revision=revision;
    operation.preview=null;
    operation.retryPreview=false;
    operation.previewController=controller;
    visible(el.confirmPreview,false);
    updateControls();
    message(el.confirmFeedback,'Считаем точное изменение без записи решения…','busy');
    try{
      const data=await request('/api/decision/preview','POST',{revision,id:operation.id},controller.signal);
      if(app.pending!==operation||controller.signal.aborted)return;
      if(data.revision!==app.live.revision||data.preview?.id!==operation.id
        ||[data.preview.changeAmount,data.preview.currentTotal,data.preview.nextTotal].some(value=>fixedMinor(value,true)===null)){
        throw new Error('Сервер не подтвердил точный расчёт для текущей ревизии.');
      }
      operation.preview=data.preview;
      drawDecisionPreview(data.preview,change);
      message(el.confirmFeedback,'Точный расчёт готов. Подтвердите отдельно, чтобы записать решение.','success');
    }catch(error){
      if(app.pending!==operation||controller.signal.aborted)return;
      if(error.status===409&&error.code==='stale'){
        try{
          await readState();
          if(app.pending!==operation)return;
          operation.retryPreview=app.live.changes.find(row=>row.id===operation.id)?.status==='proposed';
          message(el.confirmSummary,confirmText(operation));
          message(el.confirmFeedback,operation.retryPreview
            ?'Смета обновилась. Запросите новый расчёт перед согласованием.'
            :'Запрос больше не находится на рассмотрении. Закройте окно.','error');
        }catch(loadError){
          operation.retryPreview=true;
          message(el.confirmFeedback,errorText(loadError),'error');
        }
      }else{
        operation.retryPreview=error.status!==409 || !['overdraw','already-decided'].includes(error.code);
        message(el.confirmFeedback,errorText(error),'error');
      }
    }finally{
      if(app.pending===operation){operation.previewController=null;updateControls();}
    }
  }

  function confirmText(pending){
    if(pending.kind==='freeze')return `Ревизия ${app.live.revision}. Позиций: ${app.live.baseline.items.length}. Базовая сумма: ${formatMinor(fixedMinor(app.live.summary?.baseline,true))}. После подтверждения работы, количество, ставки и валюту нельзя изменить. Это не подписание договора.`;
    const change=app.live?.changes.find(item=>item.id===pending.id);
    const delta=formatMinor(fixedMinor(app.live.summary?.byChange?.[pending.id],true),currencyOf(),true);
    return pending.status==='approved'
      ?`Согласовать «${change?.title||''}»? Предварительная оценка: ${delta}. В текущую смету войдёт точное изменение из расчёта ниже. Решение нельзя переключить.`
      :`Отклонить «${change?.title||''}»? Запрос с предварительным изменением ${delta} останется в журнале, но не повлияет на текущую смету.`;
  }
  function openConfirm(kind,opener,id,status){
    if(app.busy||!app.live||!el.confirmDialog||el.confirmDialog.open)return;
    if(kind==='freeze'&&(app.live.baseline.frozen||app.baselineDirty||!app.live.baseline.items.length))return;
    if(kind==='decision'&&app.live.changes.find(change=>change.id===id)?.status!=='proposed')return;
    const operation={kind,opener,id,status,revision:app.live.revision,preview:null,previewController:null,retryPreview:false};
    app.pending=operation;
    el.confirmPreview?.replaceChildren();
    visible(el.confirmPreview,false);
    message(el.confirmTitle,kind==='freeze'?'Зафиксировать базовую смету?':status==='approved'?'Согласовать изменение?':'Отклонить изменение?');
    message(el.confirmSummary,confirmText(operation));
    message(el.confirmApply,kind==='freeze'?'Зафиксировать':status==='approved'?'Согласовать':'Отклонить');
    message(el.confirmFeedback,'');
    updateControls();
    el.confirmDialog.showModal();
    el.confirmCancel?.focus();
    if(kind==='decision'&&status==='approved')prepareDecisionPreview();
  }
  function closeConfirm(saved=false){
    const pending=app.pending;
    if(!pending)return;
    app.pending=null;
    pending.previewController?.abort();
    visible(el.confirmPreview,false);
    if(el.confirmDialog.open)el.confirmDialog.close();
    updateControls();
    if(pending.kind==='decision'){
      const equivalent=pending.opener?.isConnected?pending.opener:
        Array.from(el.changes?.querySelectorAll('button[data-decision]')||[]).find(trigger=>
          trigger.dataset.changeId===pending.id&&trigger.dataset.decision===pending.status);
      const fallback=el.changesFilter?.value&&!el.changesFilterForm?.hidden?el.changesFilter:get('changes-heading');
      focus(equivalent,fallback||el.changeOpen);
    }else if(saved&&el.baselineState){
      el.baselineState.tabIndex=-1;el.baselineState.focus();
    }else focus(pending.opener,get('baseline-heading'));
  }
  async function commitConfirm(event){
    event.preventDefault();
    const planned=app.pending;
    if(!planned||app.busy)return;
    const freeze=planned.kind==='freeze';
    const approval=!freeze&&planned.status==='approved';
    if(approval&&(!planned.preview||planned.revision!==app.live.revision))return;
    start('confirm');message(el.confirmFeedback,'Сохраняем подтверждённое решение…','busy');
    try{
      const data=await request(freeze?'/api/freeze':'/api/decision','POST',
        freeze?{revision:planned.revision}:{revision:planned.revision,id:planned.id,status:planned.status});
      applyState(data,freeze);
      if(freeze)message(el.baselineFeedback,'База зафиксирована. Корректировки оформляйте отдельными запросами.','success');
      closeConfirm(true);
      message(el.status,freeze?'Базовая смета зафиксирована.':planned.status==='approved'
        ?'Изменение согласовано и включено в текущую смету.':'Запрос отклонён, итоговая смета не изменена.','success');
    }catch(error){
      if(error.status===409 || !(error instanceof LocalError) || error.status>=500){
        try{
          await readState();
          const item=app.live.changes.find(change=>change.id===planned.id);
          const already=freeze?app.live.baseline.frozen:item?.status===planned.status;
          if(already){
            if(freeze)message(el.baselineFeedback,'База уже зафиксирована.','success');
            closeConfirm(true);
            message(el.status,freeze?'В журнале база уже зафиксирована.':'В журнале уже записано это решение.','success');
          }else if(!freeze&&item?.status!=='proposed'){
            closeConfirm();
            message(el.status,'Запрос уже изменился. Откройте актуальный журнал.','error');
          }else{
            planned.revision=app.live.revision;
            planned.preview=null;
            planned.retryPreview=approval&&error.code!=='overdraw';
            visible(el.confirmPreview,false);
            message(el.confirmSummary,confirmText(planned));
            message(el.confirmFeedback,approval
              ?`${errorText(error)} Требуется новый точный расчёт.`
              :`${errorText(error)} Сверьте актуальный объём перед повторным подтверждением.`,'error');
          }
        }catch(loadError){message(el.confirmFeedback,errorText(loadError),'error');}
      }else message(el.confirmFeedback,errorText(error),'error');
    }finally{release();}
  }
  function saveFile(blob,name){
    const url=URL.createObjectURL(blob),anchor=node('a');
    anchor.href=url;anchor.download=name;
    try{document.body.append(anchor);anchor.click();}
    finally{anchor.remove();setTimeout(()=>URL.revokeObjectURL(url),30_000);}
  }
  async function download(event,type){
    event.preventDefault();
    if(!app.live||app.downloading.has(type))return;
    const backup=type==='backup';
    app.downloading.add(type);updateControls();
    try{
      const response=await fetch(backup?'/api/backup':'/api/export.md',{
        credentials:'same-origin',cache:'no-store',redirect:'error',
        headers:{Accept:backup?'application/json':'text/markdown,text/plain'}
      });
      if(!response.ok)throw new LocalError(response.status,await response.json().catch(()=>null));
      const content=response.headers.get('Content-Type')||'';
      if(!(backup?/^application\/json(?:;|$)/i:/^text\/(?:plain|markdown)(?:;|$)/i).test(content))throw new Error('Сервер не вернул ожидаемый тип файла.');
      saveFile(await response.blob(),backup?'scope-ledger-workspace.json':'scope-ledger-estimate.md');
      message(el.status,backup?'JSON передан браузеру для скачивания.':'Markdown передан браузеру для скачивания. Это смета, не подписанный договор.','success');
    }catch(error){message(el.status,errorText(error),'error');}
    finally{app.downloading.delete(type);updateControls();}
  }

  function controlsFor(container,change){
    container?.addEventListener('input',event=>{
      const row=event.target.closest('.line-editor');
      if(row)updateLine(row,change);
      if(!change)baselineEdited();
    });
    container?.addEventListener('change',event=>{
      const row=event.target.closest('.line-editor');
      if(row)updateLine(row,change);
      if(!change)baselineEdited();
    });
    container?.addEventListener('click',event=>{
      const remove=event.target.closest('.line-remove');
      if(!remove||app.busy||(!change&&app.live?.baseline.frozen))return;
      const row=remove.closest('.line-editor'),next=row.nextElementSibling||row.previousElementSibling;
      row.remove();
      if(!change)baselineEdited();
      focus(next?.querySelector('.line-label'),change?el.changeAdd:el.baselineAdd);
    });
  }
  function baselineToolkit(){
    if(!el.baselineFeedback)return;
    const toolbar=node('div','baseline-revision-tools');
    if(!el.baselineReview){
      const review=button('button button-secondary','Сверить и продолжить');
      review.id='baseline-recheck';
      el.baselineReview=review;toolbar.append(review);
    }
    if(!el.baselineDiscard){
      const discard=button('button button-quiet','Показать сохранённую версию');
      discard.id='baseline-discard';
      el.baselineDiscard=discard;toolbar.append(discard);
    }
    if(toolbar.childElementCount)el.baselineFeedback.after(toolbar);
    visible(el.baselineReview,false);visible(el.baselineDiscard,false);
  }
  baselineToolkit();
  controlsFor(el.baselineItems,false);
  controlsFor(el.changeItems,true);
  el.reload?.addEventListener('click',reload);
  el.name?.addEventListener('input',baselineEdited);
  el.currency?.addEventListener('change',()=>{
    for(const row of el.baselineItems.querySelectorAll('.line-editor'))updateLine(row,false);
    baselineEdited();
  });
  el.baselineAdd?.addEventListener('click',()=>addLine(el.baselineItems,false));
  el.baselineForm?.addEventListener('submit',saveBaseline);
  el.baselineReview?.addEventListener('click',reviewBaseline);
  el.baselineDiscard?.addEventListener('click',discardBaseline);
  el.baselineFreeze?.addEventListener('click',event=>openConfirm('freeze',event.currentTarget));
  el.changeOpen?.addEventListener('click',event=>openChange(event.currentTarget));
  el.changeAdd?.addEventListener('click',()=>addLine(el.changeItems,true));
  el.changeForm?.addEventListener('submit',saveChange);
  el.changeCancel?.addEventListener('click',()=>{if(app.busy!=='change')closeChange();});
  el.changeDialog?.addEventListener('cancel',event=>{
    event.preventDefault();if(app.busy!=='change')closeChange();
  });
  el.changeDialog?.addEventListener('close',()=>{if(!el.changeDialog.open&&app.change)closeChange();});
  el.changesFilterForm?.addEventListener('submit',event=>event.preventDefault());
  el.changesFilter?.addEventListener('change',()=>{renderChanges();updateControls();});
  el.changes?.addEventListener('click',event=>{
    const trigger=event.target.closest('button[data-decision]');
    if(trigger)openConfirm('decision',trigger,trigger.dataset.changeId,trigger.dataset.decision);
  });
  el.compareForm?.addEventListener('submit',compareRevisions);
  el.currentScopeForm?.addEventListener('submit',prepareCurrentScope);
  el.currentScopePreview?.addEventListener('click',prepareCurrentScope);
  el.currentScopeDownload?.addEventListener('click',downloadCurrentScope);
  el.currentScopeResult?.addEventListener('click',event=>{
    const jump=event.target.closest('button[data-scope-step]');
    if(!jump||!app.scopePreview)return;
    const step=Number(jump.dataset.scopeStep);
    app.scopePage=Math.max(0,app.scopePage+step);
    renderCurrentScope(app.scopePreview.composition);
    const target=el.currentScopeResult.querySelector(`button[data-scope-step="${step}"]`);
    focus(target,el.currentScopeResult);
  });
  for(const field of [el.compareFrom,el.compareTo])field?.addEventListener('change',()=>{
    field.dataset.userSelected='true';
    const had=app.compareController||app.compareFound;
    invalidateComparison(had?'Выбор изменился. Запустите сравнение снова.':'');
    if(el.compareFrom.value&&el.compareTo.value&&!comparisonSelection()){
      message(el.compareFeedback,'Начальная ревизия не должна быть позже конечной.','error');
    }
  });
  el.confirmForm?.addEventListener('submit',commitConfirm);
  el.confirmRefresh?.addEventListener('click',prepareDecisionPreview);
  el.confirmCancel?.addEventListener('click',()=>{if(app.busy!=='confirm')closeConfirm();});
  el.confirmDialog?.addEventListener('cancel',event=>{
    event.preventDefault();if(app.busy!=='confirm')closeConfirm();
  });
  el.confirmDialog?.addEventListener('close',()=>{if(!el.confirmDialog.open&&app.pending)closeConfirm();});
  el.export?.addEventListener('click',event=>download(event,'markdown'));
  el.download?.addEventListener('click',event=>download(event,'backup'));
  const localPanels=new Set(['timeline-panel','current-scope-panel','files-panel']);
  function revealPanel(panel,moveFocus){
    if(!panel||!localPanels.has(panel.id))return;
    panel.open=true;
    if(moveFocus)panel.querySelector(':scope > summary')?.focus({preventScroll:true});
  }
  document.addEventListener('click',event=>{
    const jump=event.target.closest('a[data-open-panel]');
    if(!jump||event.defaultPrevented||event.button!==0||event.ctrlKey||event.metaKey||event.shiftKey||event.altKey)return;
    const panel=get(jump.dataset.openPanel);
    const summary=panel?.querySelector(':scope > summary');
    if(summary?.id&&jump.getAttribute('href')===`#${summary.id}`)revealPanel(panel,true);
  });
  function revealHash(){
    const target=get(location.hash.slice(1));
    if(target?.tagName==='SUMMARY')revealPanel(target.parentElement,false);
  }
  window.addEventListener('hashchange',revealHash);
  window.addEventListener('beforeunload',event=>{
    if(app.baselineDirty||app.parkedChange||app.change){event.preventDefault();event.returnValue=true;}
  });
  revealHash();
  reload();
})();
