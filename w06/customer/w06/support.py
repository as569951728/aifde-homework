"""Threshold evidence from the bound W05 batch. Never exported as a business measure."""
from collections import Counter, defaultdict
import csv
from datetime import date
import hashlib
import json
from pathlib import Path

import duckdb

SMALL='少于5人，精确结果受限'
UNKNOWN='支持人数口径待核，暂不提供精确细分值'
ORDER_RULE={'net_sales_cents':'o.status=\'paid\' and o.paid_cents-o.refund_cents<>0',
            'buyer_count':'o.status=\'paid\' and o.paid_cents-o.refund_cents>0',
            'refund_cents':'o.status=\'paid\' and o.refund_cents>0',
            'refund_buyer_count':'o.status=\'paid\' and o.refund_cents>0'}
REGISTRATION='new_member_count'
RATIO='avg_buyer_value'
STORE_DIMENSIONS={'store','home_store','store__store_name','home_store__store_name'}
DIMENSIONS={'store':'o.store_id','store__region':'s.region','store__store_name':'s.store_name','order__channel':'o.channel',
            'order__status':'o.status','home_store':'m.home_store_id','home_store__region':'h.region',
            'home_store__store_name':'h.store_name','member__tier':'m.tier'}
COVERED_FILES={'crm_member_export.csv','pos_member_export.csv'}


def decision(lower,upper):
    if type(lower) is not int or lower<0 or upper is not None and (type(upper) is not int or upper<lower):return UNKNOWN
    if lower>=5:return None
    return SMALL if upper is not None and upper<5 else UNKNOWN


def read(path):
    return json.loads(path.read_text())


def digest(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
    return h.hexdigest()


def require(condition):
    if not condition:raise ValueError('W06_SUPPORT_BINDING_MISMATCH')


def is_applicable(intent):
    fields=set(intent['group_by'])|{f['field'] for f in intent['filters']}
    # Owner, transaction store and unique home-store names denote store-level disclosure.
    # Other catalog dimensions on their own keep the original company aggregate contract.
    coarse={'store__region','home_store__region','member__tier','order__status','order__channel','metric_time__month','metric_time__day'}
    return bool(fields & STORE_DIMENSIONS or fields-coarse-STORE_DIMENSIONS)


class SupportEvidence:
    def __init__(self,context):
        self.context=context
        self.ready=False
        self.checked={}

    def check_file(self,path,expected):
        stat=path.stat()
        signature=(stat.st_dev,stat.st_ino,stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns)
        cached=self.checked.get(path)
        if cached and cached!=(signature,expected):raise ValueError('W06_SUPPORT_VERSION_CHANGED')
        if not cached:
            require(digest(path)==expected)
            self.checked[path]=(signature,expected)

    def initialize(self):
        home=Path(self.context['home'])
        project=Path(self.context['project'])
        prepared=project.parent
        state=Path(self.context['configuration']['state'])
        root=Path(self.context['customer_dir']).parent.parent
        require(state==prepared/'state' and project.is_relative_to(root/'work'))
        binding_path=home/'member-binding.json'
        self.check_file(binding_path,self.context['member_binding_sha256'])
        binding=read(binding_path)
        deps={(home/k).resolve():v for k,v in binding['module_dependencies'].items()}
        require((home/binding['project']).resolve()==project and (home/binding['configuration']['state']).resolve()==state)
        def bound(path):
            require(path.is_relative_to(root))
            self.check_file(path,deps[path])
            return path
        manifest=read(bound(state/'manifest.json'))
        inputs=read(bound(prepared/'prepared-inputs.json'))['files']
        raw_files={(prepared/k).resolve():v for k,v in inputs.items() if '/raw/' in k}
        coverage_files=[k for k in raw_files if k.name=='coverage.json']
        require(len(coverage_files)==1)
        raw=coverage_files[0].parent
        data=read(bound(project/'dataset.json'))
        for filename,sha256 in data['source_sha256'].items():
            path=raw/filename
            require(raw_files.get(path)==sha256 and deps.get(path)==sha256)
            bound(path)
        self.db=bound(project/'data.duckdb')
        self.dimensions=read(bound(project/'dimensions.json'))
        for f in ['catalog.json','models/metrics.yml','target/semantic_manifest.json','models/orders_enriched.sql']:
            bound(project/f)
        require(read(bound(project/'validation.json'))['passed'] is True)
        cleaned=prepared/'cleaned'
        clean_manifest=read(cleaned/'manifest.json')
        require(all(data[k]==v for k,v in clean_manifest.items()))
        self.check_file(cleaned/'manifest.json',digest(cleaned/'manifest.json'))
        for f,sha256 in data['sha256'].items():self.check_file(cleaned/f,sha256)
        self.data=data
        self.data_hash=hashlib.sha256(json.dumps({k:v for k,v in data.items() if k!='library_sha256'},sort_keys=True).encode()).hexdigest()
        version=data['identity_rule_version']
        require((manifest['data_version'],manifest['grain_version'],manifest['rules_version'])==(data['id'],data['grain_version'],version))
        for f in ['sources.jsonl','members.jsonl','mapping.json','identity_findings.json','unresolved_buckets.json','order_sources.csv']:
            require(manifest['files'][f]==deps.get(state/f));bound(state/f)
        cov=read(raw/'coverage.json')
        review=cov['account_review']
        require(cov['reference_date']==data['reference_date'] and date.fromisoformat(review['reviewed_at'])<=date.fromisoformat(cov['reference_date']))
        require(set(review['scope_files'])==COVERED_FILES and review['exceptions_file']=='operational_verification.csv'
                and '其他未列关联的来源为独立开户对象' in review['statement'])
        require(all(review['file_sha256'][f]==data['source_sha256'][f] for f in COVERED_FILES))
        require(all(v['complete'] and [v['start'],v['end_exclusive']]==data['coverage'] for v in cov['orders'].values()) and set(cov['orders'])=={'CRM','POS'})
        findings=read(state/'identity_findings.json')
        checks=[x for x in findings if x.get('reason')=='ACCOUNT_REVIEW_COVERAGE_CHECK']
        require(len(checks)==2 and {x['source_file'] for x in checks}==COVERED_FILES)
        excluded={sid for x in findings for sid in x.get('source_ids',[])}
        sources={}
        count=Counter()
        with (state/'sources.jsonl').open() as f:
            for line in f:
                row=json.loads(line);file=row['source_file'];sid=row['source_id']
                require(file in COVERED_FILES and sid not in sources and type(row['source_row']) is int and row['source_row']>0)
                sources[sid]=(file,row['source_row']);count[file]+=1
        for c in checks:
            require(all(c[key] is True for key in ('covered','source_rows_match','exceptions_verified'))
                    and c['rule_version']==version and c['coverage_file']=='coverage.json' and c['reviewed_at']==review['reviewed_at']
                    and c['expected_sha256']==review['file_sha256'][c['source_file']] and c['source_count']==count[c['source_file']])
        mapping=read(state/'mapping.json')
        by_source={r['source_id']:r for r in mapping}
        require(len(mapping)==len(by_source) and by_source.keys()==sources.keys() and all(r['mapping_version']==version for r in mapping))
        by_member=Counter(r['member_id'] for r in mapping)
        trusted=set()
        with (state/'members.jsonl').open() as f:
            for line in f:
                m=json.loads(line)
                if m['identity_status']!='verified' or len(m['source_ids'])!=1 or len(m['sources'])!=1:continue
                mid=m['member_id'];sid=m['source_ids'][0];s=m['sources'][0];r=by_source[sid]
                if (r['status']=='singleton' and r['member_id']==mid and by_member[mid]==1 and sid not in excluded
                        and s['source_id']==sid and sources[sid]==(s['source_file'],s['source_row'])):trusted.add(mid)
        unresolved=read(state/'unresolved_buckets.json')
        provenance={}
        with (state/'order_sources.csv').open() as f:
            for row in csv.DictReader(f):
                sid=row['source_id'];oid=row['order_id'];mid=row['member_id']
                require(oid not in provenance and mid==(by_source[sid]['member_id'] or unresolved.get(sid)) and int(row['source_row'])>0)
                provenance[oid]=mid
        with duckdb.connect(str(self.db),read_only=True) as db:
            require(dict(db.execute('select order_id, member_id from raw_orders').fetchall())==provenance)
        self.trusted=trusted
        self.ready=True

    def bounds(self,intent,result):
        if not self.ready:self.initialize()
        for path,(_,expected) in self.checked.items():self.check_file(path,expected)
        require(result.get('data_version')==self.data['id'] and result.get('data_sha256')==self.data_hash and result.get('catalog_sha256')==self.data['library_sha256'])
        start,end=intent['start'],intent['end']
        require(self.data['coverage'][0]<=start<end<=self.data['coverage'][1] and date.fromisoformat(start)<date.fromisoformat(end))
        group=intent['group_by'];filters=intent['filters'];metrics=intent['metrics']
        fields=set(group)|{f['field'] for f in filters}
        paths=self.dimensions['per_metric']
        require(len(set(group))==len(group) and all(len({paths[m][f] for m in metrics})==1 for f in fields))
        for f in filters:
            vals=f['value'] if f['op']=='in' else [f['value']]
            require(set(f)=={'field','op','value'} and f['op'] in ('eq','in') and isinstance(vals,list) and 1<=len(vals)<=50
                    and set(vals)<=set(self.dimensions['dimensions'][f['field']]['values']))
        dependencies=set(metrics)
        if RATIO in metrics:dependencies.update(('buyer_count','net_sales_cents'))
        output={}
        with duckdb.connect(str(self.db),read_only=True) as db:
            for metric in dependencies:
                if metric in ORDER_RULE or metric==REGISTRATION:
                    output[metric]=self.population(db,metric,start,end,group,filters)
        return output

    def population(self,db,metric,start,end,group,filters):
        registration=metric==REGISTRATION
        day='m.registered_at' if registration else 'o.ordered_at'
        dims={**DIMENSIONS,'metric_time__day':'cast('+day+' as date)','metric_time__month':"date_trunc('month',"+day+")"}
        source='raw_members m' if registration else ('raw_orders o left join raw_members m on m.member_id=o.member_id '
                                                     'left join raw_stores s on s.store_id=o.store_id')
        source+=' left join raw_stores h on h.store_id=m.home_store_id'
        keys=[dims[k] for k in group]
        params=[start,end]
        where=[day+'>=cast(? as date)',day+'<cast(? as date)']
        for f in filters:
            vals=f['value'] if f['op']=='in' else [f['value']]
            where.append(dims[f['field']]+' in ('+','.join('?' for _ in vals)+')')
            params.extend(vals)
        condition='true' if registration else ORDER_RULE[metric]
        # Include every group in the original population, even if no row contributes.
        sql='select distinct '+','.join(keys+['m.member_id',condition])+' from '+source+' where '+' and '.join(where)
        people=defaultdict(set)
        for *group_values,mid,contributes in db.execute(sql,params).fetchall():
            key=tuple(str(x) if isinstance(x,date) else x for x in group_values)
            bucket=people[key]
            if contributes:bucket.add(mid)
        if not group:people.setdefault((),set())
        return {key:(len(mids & self.trusted),len(mids) if mids<=self.trusted else None) for key,mids in people.items()}


def protect(identity,result,provider):
    intent=result.get('intent',{})
    if identity['role']=='hq_member_ops' or 'rows' not in result:return result
    require(result.get('status') in ('ok','partial','conflict','unknown') and isinstance(intent,dict))
    if not is_applicable(intent):return result
    groups=intent['group_by'];metrics=intent['metrics'];cols=result['columns']
    require(len(cols)==len(set(cols)) and set(cols)==set(groups)|set(metrics) and not set(groups)&set(metrics))
    try:bounds=provider.bounds(intent,result)
    except (ValueError,KeyError,TypeError,OSError,duckdb.Error):bounds={}
    notices=set();rows=[]
    for raw in result['rows']:
        require(isinstance(raw,list) and len(raw)==len(cols))
        key=tuple(str(raw[cols.index(g)])[:10] if g.startswith('metric_time__') and raw[cols.index(g)] is not None else raw[cols.index(g)] for g in groups)
        row=list(raw)
        for m in metrics:
            dependencies=('net_sales_cents','buyer_count') if m==RATIO else (m,)
            judgments=[decision(*bounds.get(d,{}).get(key,(None,None))) for d in dependencies]
            notice=UNKNOWN if UNKNOWN in judgments else SMALL if SMALL in judgments else None
            if notice:
                row[cols.index(m)]=notice
                notices.add(notice)
        rows.append(row)
    # Build only from documented result fields; opaque metadata or a stale answer may encode suppressed cells.
    allowed={'status','intent','columns','units','data_version','data_sha256','catalog_sha256','entity_semantics',
             'precise_person_total_acceptance','trace_id','evidence_id','elapsed_seconds','seconds','model_usage','model_calls_with_usage'}
    out={k:v for k,v in result.items() if k in allowed}
    out['rows']=rows
    if result.get('rows_truncated') is True:
        total,shown=result.get('rows_total'),result.get('rows_shown')
        require(type(total) is int and type(shown) is int and total>shown==len(rows))
        out.update(rows_total=total,rows_shown=shown,rows_truncated=True,rows_order='group_columns_ascending',
                   truncation_note=f'本次共 {total} 行，仅展示按分组升序的前 {shown} 行；不能据此给出全体排名或合计。')
    coverage=result.get('coverage_notes')
    if isinstance(coverage,dict):
        if notices:
            safe={'source':'CRM 与旧 POS 来源；沿用财务隔离决定，未决来源独立计入财务桶，不能当作已确认自然人。'}
            window=coverage.get('time_range',{})
            if isinstance(window,dict):safe['time_range']={k:v for k,v in window.items() if k in ('start','end_exclusive')}
            if coverage.get('precise_person_total_acceptance')=='pending':safe['precise_person_total_acceptance']='pending'
            out['coverage_notes']=safe
        else:
            out['coverage_notes']={k:v for k,v in coverage.items() if k in ('source','time_range','quarantined','identity_unresolved_sources','precise_person_total_acceptance')}

    if notices:
        out['status']='partial' if result['status']=='ok' else result['status']
        out['reason']='；'.join(sorted(notices))+'。'+('购买等人数沿财务实体口径，含未决来源，精确自然人数仍待核。' if result.get('precise_person_total_acceptance')=='pending' else '')
    else:
        for k in ('reason','answer'):
            if k in result:out[k]=result[k]
    return out
