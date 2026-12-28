"""Build evidence-linked timelines from the two recorded migrations; no Azure access.

Relative time uses logged elapsed_s, rebased at environment verification. UTC is
preserved verbatim. Bars describe observation windows unless explicitly timed.
"""
from __future__ import annotations
import argparse,csv,hashlib,json,os,pathlib
from datetime import datetime,timezone
# Keep plotting caches beside generated assets, outside the user's global profile.
CASE=pathlib.Path(__file__).resolve().parents[2]
os.environ.setdefault('MPLCONFIGDIR',str(CASE/'timeline'/'.mpl-cache'))
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
from matplotlib.ticker import MultipleLocator

OUT=CASE/'timeline'
COLORS={'copy':'#2563a6','writer':'#137c70','long':'#bb7614','cdc':'#7561a8','fault':'#bc4669','maintenance':'#c7664b','validation':'#456476','app':'#317343','ink':'#263746','grid':'#dce5ec'}

def read(path):return json.loads(path.read_text(encoding='utf-8-sig'))
def utc_seconds(a,b):return (datetime.fromisoformat(b.replace('Z','+00:00'))-datetime.fromisoformat(a.replace('Z','+00:00'))).total_seconds()
def utc_time(row):return datetime.fromisoformat(row['utc']).astimezone(timezone.utc).strftime('%H:%M:%S.%f')[:-3]

class Run:
    def __init__(self,version):
        self.version=version
        self.path=CASE/'evidence'/version/'timeline.jsonl'
        self.rows=[json.loads(line) for line in self.path.read_text(encoding='utf-8').splitlines() if line.strip()]
        for index,row in enumerate(self.rows,1):row['line']=index
        self.origin=self.rows[0]
        self.start=float(self.origin['elapsed_s'])
        self.result=read(CASE/'evidence'/version/'result.json')
        self.closeout=read(CASE/'evidence'/version/'closeout.json')
        self.intervals=[];self.milestones=[];self.details={}
        self.build()

    def t(self,row):return round(float(row['elapsed_s'])-self.start,6)
    def event(self,name,last=False):
        rows=[x for x in self.rows if x['event']==name]
        if not rows:raise ValueError(f'Missing {self.version} {name}')
        return rows[-1] if last else rows[0]
    def assertion(self,name):
        return next(x for x in self.rows if x['event']=='assertion' and x['name']==name)
    def add(self,key,label,lane,start,end,kind,meaning='observation_window'):
        assert self.t(end)>=self.t(start),(key,start,end)
        row=dict(key=key,label=label,lane=lane,kind=kind,meaning=meaning,start_s=self.t(start),end_s=self.t(end),duration_s=round(float(end['elapsed_s'])-float(start['elapsed_s']),6),start_utc=start['utc'],end_utc=end['utc'],start_line=start['line'],end_line=end['line'],start_event=start['event'],end_event=end['event'])
        self.intervals.append(row);return row
    def mark(self,key,label,lane,event,kind='validation'):
        row=dict(key=key,label=label,lane=lane,kind=kind,t_s=self.t(event),utc=event['utc'],source_line=event['line'],source_event=event['event'])
        self.milestones.append(row);return row
    def build(self):
        v1=self.version=='v1'
        source_event='short_transaction_committed' if v1 else 'source_commit'
        source=[x for x in self.rows if x['event']==source_event]
        applied_name='cdc_target_committed' if v1 else 'cdc_commit'
        applied=[x for x in self.rows if x['event']==applied_name and x.get('applied',True)]
        rollback=self.event('source_transaction_rolled_back' if v1 else 'source_rollback')
        copy_start=self.event('slot_created_before_initial_copy' if v1 else 'initial_copy_started')
        copy_end=self.event('initial_copy_complete' if v1 else 'initial_copy_finished')
        long_start=self.event('long_transaction_open' if v1 else 'long_open')
        long_end=self.event('long_transaction_committed' if v1 else 'long_commit')
        fault_start=self.event('fault_injected_after_target_commit_before_source_ack' if v1 else 'fault_after_target_commit_before_ack')
        fault_end=self.event('cdc_duplicate_skipped' if v1 else 'fault_reconnected')
        maintenance=self.event('maintenance_started_new_source_writes_disabled' if v1 else 'maintenance_started')
        barrier=self.event('source_fenced_and_barrier_committed' if v1 else 'final_barrier_committed')
        received=self.assertion('target_barrier_received' if v1 else 'cdc_stopped_cleanly')
        fence=self.assertion('source_app_permissions_fenced' if v1 else 'source_permissions_fenced')
        route=self.event('application_route_switched_to_azure_sql' if v1 else 'route_switched')
        app=self.event('application_process_result' if v1 else 'app_result')
        verified=self.assertion('azure_sql_post_cutover_business_write' if v1 else 'target_business_write_verified')
        passed=self.event('rehearsal_passed')
        no_go=self.assertion('cutover_gate_rejects_active_long_transaction' if v1 else 'no_go_for_long_transaction')
        ack=self.event('cdc_source_acknowledged' if v1 else 'cdc_ack',last=True)
        long_applied=next(x for x in applied if 900001 in x.get('journal_ids',[]) or (v1 and x.get('xid')==long_start['xid']))
        barrier_applied=next((x for x in applied if 999999 in x.get('journal_ids',[])),None)
        # V1 lacked journal_ids in some older versions; the final ACK is the barrier LSN.
        if v1:
            barrier_applied=next(x for x in applied if x['commit_lsn']==ack['commit_lsn'])
        copy_label='slot建立→初始複製核對完成' if v1 else '一致snapshot複製與核對'
        self.add('copy',copy_label,'初始載入',copy_start,copy_end,'copy')
        self.add('writer','短交易持續提交（首筆→rollback）','來源短交易',source[0],rollback,'writer')
        self.add('long','長交易未提交','來源長交易',long_start,long_end,'long','transaction_open_window')
        self.add('cdc','目標套用觀測視窗（含閒置）','CDC',applied[0],ack,'cdc')
        self.add('fault','故障→首次重送去重' if v1 else '故障→重連完成','故障／重送',fault_start,fault_end,'fault')
        self.add('maintenance','停新寫入→目標業務驗證','維護窗口',maintenance,verified,'maintenance')
        self.add('long_drain','停新寫入→長交易提交','等待舊交易',maintenance,long_end,'long')
        self.add('barrier','barrier提交→目標套用','最終追平',barrier,barrier_applied,'cdc')
        self.add('validation','barrier已確認→切換前檢查完成','切換驗證',received,fence,'validation')
        self.add('app','路由GO→目標業務寫入驗證','新應用驗證',route,verified,'app')
        self.mark('no_go','NO-GO','來源長交易',no_go,'fault')
        self.mark('go','GO','新應用驗證',route,'app')
        self.mark('pass','PASS','新應用驗證',passed,'app')
        self.details=dict(source_count=len(source),first_source_commit=self.t(source[0]),last_source_commit=self.t(source[-1]),copy_start=self.t(copy_start),copy_end=self.t(copy_end),long_start=self.t(long_start),long_commit=self.t(long_end),long_applied=self.t(long_applied),maintenance=self.t(maintenance),barrier=self.t(barrier),barrier_applied=self.t(barrier_applied),barrier_confirmed=self.t(received),fence=self.t(fence),go=self.t(route),app_result=self.t(app),app_verified=self.t(verified),pass_s=self.t(passed),closeout_utc=self.closeout['utc'],closeout_after_pass_s=utc_seconds(passed['utc'],self.closeout['utc']),script_maintenance_timer_s=self.result['maintenance_until_target_write_verification_seconds'] if v1 else self.result['maintenance_to_target_verification_seconds'])
        overlap=[x for x in source if self.t(copy_start)<=self.t(x)<=self.t(copy_end)]
        self.details['source_commits_during_copy']=len(overlap)
        self.details['source_copy_overlap_s']=round(max(0,min(self.t(rollback),self.t(copy_end))-max(self.t(source[0]),self.t(copy_start))),6)
        self.details['long_copy_overlap_s']=round(max(0,min(self.t(long_end),self.t(copy_end))-max(self.t(long_start),self.t(copy_start))),6)
        self.details['long_uncommitted_at_go']=False
        self.observed_source=source
        self.observed_applied=applied
        self.special=[copy_start,copy_end,long_start,long_end,fault_start,fault_end,maintenance,barrier,barrier_applied,received,fence,route,app,verified,passed,no_go]
        if not v1:
            steady=self.event('steady_started')
            self.add('catchup','copy完成→追平標記確認','CDC追平',copy_end,steady,'cdc')
            self.add('steady','穩態觀測（直到維護）','穩態同步',steady,maintenance,'writer')
            self.special.extend([self.event('snapshot_exported'),steady])
        self.special.sort(key=lambda x:x['line'])

    def export(self):
        return dict(version=self.version,origin_utc=self.origin['utc'],origin_elapsed_s=self.start,source='evidence/'+self.version+'/timeline.jsonl',source_sha256=hashlib.sha256(self.path.read_bytes()).hexdigest(),intervals=self.intervals,milestones=self.milestones,details=self.details)

def font_setup(path=None):
    candidates=[path] if path else [r'C:\Windows\Fonts\msjh.ttc','/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc']
    chosen=next((pathlib.Path(x) for x in candidates if x and pathlib.Path(x).exists()),None)
    if chosen:
        font_manager.fontManager.addfont(str(chosen));plt.rcParams['font.family']=font_manager.FontProperties(fname=str(chosen)).get_name()
    else:
        installed={f.name for f in font_manager.fontManager.ttflist}
        name=next((n for n in ['Noto Sans CJK TC','Noto Sans CJK SC','Microsoft JhengHei'] if n in installed),None)
        if not name:raise RuntimeError('A CJK font is required. Supply --font /path/to/font.ttc')
        plt.rcParams['font.family']=name
    plt.rcParams.update({'font.size':10,'axes.unicode_minus':False,'svg.fonttype':'path','svg.hashsalt':'pg-azsql-golive-timeline','figure.facecolor':'white','savefig.facecolor':'white','axes.titleweight':'bold'})

def finish_axis(ax,lanes,maxx=142):
    ax.set_yticks(range(len(lanes)),lanes);ax.set_ylim(len(lanes)-.4,-.75)
    ax.set_xlim(0,maxx);ax.xaxis.set_major_locator(MultipleLocator(10));ax.xaxis.set_minor_locator(MultipleLocator(5))
    ax.grid(axis='x',color=COLORS['grid'],lw=.8);ax.set_axisbelow(True)
    ax.tick_params(axis='y',length=0,pad=9,labelsize=10)
    for side in ['top','right','left']:ax.spines[side].set_visible(False)
    ax.spines['bottom'].set_color(COLORS['grid'])
    ax.set_xlabel('相對秒數：各輪環境確認完成 = T+0；兩圖同尺度',labelpad=8)

def draw_overview(runs):
    lanes=['初始載入','來源短交易','來源長交易','CDC','故障／重送','維護窗口','等待舊交易','最終追平','切換驗證','新應用驗證']
    fig,axes=plt.subplots(2,1,figsize=(15.5,12.5),sharex=True)
    fig.subplots_adjust(left=.15,right=.97,top=.85,bottom=.07,hspace=.48)
    fig.suptitle('兩輪遷移事件時間圖｜哪些作業平行，切換又在等什麼？',x=.15,ha='left',fontsize=20,color=COLORS['ink'],y=.976)
    fig.text(.15,.942,'橫條顯示觀測起訖，細刻線是實際提交／套用事件；灰色空白不代表零延遲。',fontsize=11,color='#526574')
    for ax,run in zip(axes,runs):
        v1=run.version=='v1'
        title='第一輪｜先複製100筆，再啟動寫入；逐句套用' if v1 else '第二輪｜10,000筆基線在線複製；短交易、長交易同時存在'
        ax.set_title(title,loc='left',pad=24,fontsize=13,color=COLORS['ink'])
        finish_axis(ax,lanes)
        for item in run.intervals:
            if item['lane'] not in lanes:continue
            y=lanes.index(item['lane']);width=item['duration_s'];color=COLORS[item['kind']]
            if item['key']=='cdc':
                ax.barh(y,width,left=item['start_s'],height=.52,color=color,alpha=.09,edgecolor=color,linestyle='--',lw=1.4)
            else:ax.barh(y,width,left=item['start_s'],height=.52,color=color,alpha=.9,zorder=3)
            if width>=10:
                text=f"{width:.3f}s"+('（含等待）' if item['key']=='cdc' else '')
                over_ticks=item['key'] in ('cdc','writer')
                ax.text((item['start_s']+item['end_s'])/2,y,text,ha='center',va='center',color=COLORS['ink'] if over_ticks else 'white',fontsize=10,zorder=6,bbox={'facecolor':'white','edgecolor':'none','alpha':.95,'pad':2} if over_ticks else None)
            elif item['key']=='copy':ax.text(item['end_s']+1,y,f'{width:.3f}s',va='center',fontsize=10,color=color)
        for row in run.observed_source:ax.plot(run.t(row),lanes.index('來源短交易'),'|',color='#084d46',ms=12,mew=.7,zorder=5)
        for row in run.observed_applied:ax.plot(run.t(row),lanes.index('CDC'),'|',color=COLORS['cdc'],ms=12,mew=.8,zorder=5)
        for mark in run.milestones:
            if mark['key']=='pass':continue
            y=lanes.index(mark['lane']);ax.scatter(mark['t_s'],y,marker='D',s=40,color=COLORS[mark['kind']],edgecolor='white',linewidth=.6,zorder=8)
            ax.annotate(mark['label'],(mark['t_s'],y),xytext=(0,14),textcoords='offset points',ha='center',fontsize=9,color=COLORS[mark['kind']],fontweight='bold',arrowprops={'arrowstyle':'-','lw':.6,'color':COLORS[mark['kind']]})
        ax.axvline(run.details['long_commit'],color=COLORS['long'],ls=':',lw=1,zorder=2)
        ax.text(.995,1.03,f"UTC {utc_time(run.origin)} 起算；PASS T+{run.details['pass_s']:.3f}s",transform=ax.transAxes,ha='right',fontsize=9,color='#526574')
        ax.tick_params(axis='x',labelbottom=True)
    fig.text(.15,.018,'注意：第一輪 copy 起點是 slot 建立日誌，包含後續讀取／載入／核對；CDC 長條不是 CPU 忙碌時間。尾端短事件請看切換放大圖。',fontsize=10,color='#526574')
    save(fig,'migration-overview')

def draw_cutover(runs):
    fig,axes=plt.subplots(2,1,figsize=(15.5,10.5))
    fig.subplots_adjust(left=.16,right=.97,top=.84,bottom=.08,hspace=.55)
    fig.suptitle('切換最後幾秒｜以長交易提交作為 T+0',x=.16,ha='left',fontsize=20,color=COLORS['ink'],y=.97)
    fig.text(.16,.926,'共享10秒尺度；事件點為日誌的確認時刻，不等於資料庫內部動作的精確開始。',fontsize=11,color='#526574')
    lanes=['來源fence／barrier','長交易抵達目標','barrier抵達目標','切換前驗證','GO與新應用']
    for ax,run in zip(axes,runs):
        d=run.details;zero=d['long_commit'];v1=run.version=='v1'
        finish_axis(ax,lanes,maxx=10);ax.set_xlim(-.1,10);ax.xaxis.set_major_locator(MultipleLocator(1));ax.xaxis.set_minor_locator(MultipleLocator(.5))
        ax.set_xlabel('長交易提交後秒數（T+0）')
        ax.set_title(f"{'第一輪' if v1 else '第二輪'}｜從長交易提交到GO {d['go']-zero:.3f}s；到目標寫入驗證 {d['app_verified']-zero:.3f}s",loc='left',pad=24,fontsize=13)
        bars=[(0,zero,d['barrier'],'validation'),(1,zero,d['long_applied'],'long'),(2,d['barrier'],d['barrier_applied'],'cdc'),(3,d['barrier_confirmed'],d['fence'],'validation'),(4,d['go'],d['app_verified'],'app')]
        for y,start,end,kind in bars:
            ax.barh(y,end-start,left=start-zero,height=.45,color=COLORS[kind],alpha=.85,zorder=3)
            ax.text((start+end)/2-zero,y+.36,f'{end-start:.3f}s',ha='center',va='top',fontsize=9,color=COLORS[kind])
        marks=[(0,d['barrier'],'barrier已提交'),(1,d['long_applied'],'目標commit'),(2,d['barrier_applied'],'目標commit'),(3,d['barrier_confirmed'],'確認'),(3,d['fence'],'檢查完成'),(4,d['go'],'GO'),(4,d['app_verified'],'寫入已驗證')]
        for y,t,label in marks:
            ax.scatter(t-zero,y,marker='D',s=28,color=COLORS['ink'],zorder=5)
            if not (y==3 and label=='檢查完成'):
                ax.annotate(label,(t-zero,y),xytext=(3,12),textcoords='offset points',fontsize=9,color=COLORS['ink'])
        ax.axvline(d['go']-zero,color=COLORS['app'],ls=':',lw=1)
    fig.text(.16,.02,'barrier＝來源已停止新增業務寫入並排空後的最後標記。整體時間包含資料核對、應用啟動及連線，不能全歸為CDC延遲。',fontsize=10,color='#526574')
    save(fig,'cutover-detail')

def save(fig,name):
    fig.savefig(OUT/(name+'.png'),dpi=170)
    fig.savefig(OUT/(name+'.svg'),metadata={'Date':None})
    svg=OUT/(name+'.svg')
    svg.write_text('\n'.join(line.rstrip() for line in svg.read_text(encoding='utf-8').splitlines())+'\n',encoding='utf-8')
    plt.close(fig)

def write_csv(runs):
    with (OUT/'events.csv').open('w',encoding='utf-8-sig',newline='') as f:
        fields=['run','line','utc','relative_s','event','name','journal_id','journal_ids','xid','lsn','commit_lsn','applied','phase']
        w=csv.DictWriter(f,fieldnames=fields,lineterminator='\n');w.writeheader()
        for run in runs:
            for row in run.rows:
                entry={k:row.get(k,'') for k in fields};entry.update(run=run.version,relative_s=run.t(row))
                if isinstance(entry['journal_ids'],list):entry['journal_ids']=json.dumps(entry['journal_ids'])
                w.writerow(entry)
    with (OUT/'intervals.csv').open('w',encoding='utf-8-sig',newline='') as f:
        fields=['run','key','label','lane','kind','meaning','start_s','end_s','duration_s','start_utc','end_utc','start_line','end_line','start_event','end_event']
        w=csv.DictWriter(f,fieldnames=fields,lineterminator='\n');w.writeheader()
        for run in runs:
            for row in run.intervals:w.writerow({'run':run.version,**row})

def report(runs):
    lines=['# 兩輪遷移事件時間報告','',
        '**[互動時間圖：下載、操作與驗證](INTERACTIVE.md)** — 切換兩輪、放大切換階段，點選事件查看原始證據；紅線標出GO。','',
        '**結論（高信心）：** 兩輪都先等待來源長交易提交、確認最後barrier並核對資料，再切到Azure SQL。第一輪先完成初始複製才寫入；第二輪的初始複製與短交易、長交易重疊，之後用同一slot的WAL追平。','',
        '這份報告只重新整理既有證據，沒有重新執行遷移，也沒有改動資料庫。圖上的數字可由原始JSONL行號追溯。圖以日誌elapsed_s（毫秒精度）相減，與函式內部高精度timer可能相差約1毫秒。','',
        '## 怎麼讀圖','',
        '- 總覽兩圖共用秒數尺度，**各輪T+0＝環境確認完成**，不是程式啟動或Azure資源部署起點。橫向看先後，垂直對齊看平行。',
        '- 實心條是兩個事件點之間的窗口；來源短交易條上的細刻線是實際提交。這不表示每一秒都在執行SQL。',
        '- CDC虛線淡色條只表示「首次觀察到目標commit → 最後ACK」；細刻線才是目標提交批次。**整條不代表持續傳輸、CPU忙碌或交易被鎖住。**',
        '- 菱形是NO-GO／GO里程碑；NO-GO只在圖上該時刻被檢查，沒有假設每毫秒都執行切換檢查。',
        '- 複製期間來源寫入可持續；這不表示初始copy與CDC同時向同一目標表寫入。第二輪先copy，再套用WAL。','',
        '## 1. 同尺度總覽：事件順序與平行關係','',
        '![兩輪遷移總覽](timeline/migration-overview.png)','',
        '[向量SVG](timeline/migration-overview.svg) · [起訖資料CSV](timeline/intervals.csv)','',
        '**第一輪看這裡：** 初始載入在T+7.406s結束，首筆短交易在T+7.471s提交，沒有重疊。長交易尚未提交時，CDC刻線已顯示短交易陸續抵達目標；後面的大段空白是等待，不是一直搬資料。','',
        '**第二輪看這裡：** 初始載入T+4.054～15.699s；短交易從T+1.899s起已持續提交，長交易在T+4.066s開啟。copy窗口內有22筆成功提交，與長交易重疊11.633s。copy完成後才把累積WAL套到目標，接著進入穩態。','',
        '## 2. 切換放大：長交易提交後，還需要什麼？','',
        '![切換最後幾秒放大圖](timeline/cutover-detail.png)','',
        '[向量SVG](timeline/cutover-detail.svg)','',
        '共同依賴順序是：來源停止接受新業務寫入 → 既有長交易提交／排空 → 撤銷來源app寫入權限並取得表鎖 → 來源barrier提交 → 目標套用barrier且確認 → 全量與權限核對 → GO → 獨立應用連Azure SQL、寫入並驗證。',
        '來源barrier與目標套用長交易可以時間重疊：來源在長交易提交後即可提交barrier，consumer則依commit順序套用長交易與barrier。兩端平行，目標的交易順序仍不改變。','',
        '## 3. 主要窗口與持續時間','',
        '| 觀測指標 | 第一輪 | 第二輪 |','|---|---:|---:|']
    def row(label,key):lines.append(f"| {label} | {runs[0].details[key]:.3f}s | {runs[1].details[key]:.3f}s |")
    row('環境確認→PASS','pass_s')
    for key,label in [('copy','初始載入觀測窗¹'),('long','長交易開啟→提交'),('fault','故障復原觀測窗²'),('maintenance','停新寫入→目標業務驗證（日誌起訖）'),('long_drain','停新寫入→長交易提交'),('barrier','來源barrier提交→目標barrier commit'),('app','GO→目標業務驗證')]:
        items=[next(x for x in run.intervals if x['key']==key) for run in runs]
        lines.append(f"| {label} | {items[0]['duration_s']:.3f}s | {items[1]['duration_s']:.3f}s |")
    lines.append(f"| 初始載入期間成功提交的短交易 | {runs[0].details['source_commits_during_copy']}筆 | {runs[1].details['source_commits_during_copy']}筆 |")
    row('初始載入∩長交易重疊','long_copy_overlap_s')
    lines+=['','¹ 第一輪沒有獨立copy-start打點，採slot建立→copy與核對完成，不能稱為純bulk copy耗時。第二輪初始載入窗口亦包含連線、copy和核對，並非只計網路傳輸。',
        '² 第一輪沒有reconnected事件，採故障→首次去重；第二輪採故障→重連完成。這兩個窗口終點不同，不可直接解讀成故障復原速度提升倍數。','',
        '### 維護時間的計時邊界','',
        '| 定義 | 第一輪 | 第二輪 |','|---|---:|---:|']
    for key,label in [('maintenance','日誌：停新寫入事件→目標業務驗證事件')]:
        values=[next(x for x in run.intervals if x['key']==key)['duration_s'] for run in runs]
        lines.append(f'| {label} | {values[0]:.3f}s | {values[1]:.3f}s |')
    row('原result.json內腳本計時','script_maintenance_timer_s')
    lines+=['','這不是數據矛盾：第一輪timer在更新admission前啟動、日誌在更新後打點；第二輪result的timer讀值發生在資料／資源紀錄輸出後，稍晚於業務驗證事件。新圖統一使用明確日誌起訖，不修改歷史result。',
        '第二輪在長交易約100秒才進入維護，第一輪較早停寫；因此維護縮短同時受到排程策略影響，不能全部歸功於批次化。','',
        '## 4. 每輪事件明細（UTC）','']
    for run in runs:
        lines += [f"### {'第一輪' if run.version=='v1' else '第二輪'}：{run.origin['utc'][:10]}",'',
            f"原始證據：[完整時間線](evidence/{run.version}/timeline.jsonl)；T+0 = `{run.origin['utc']}`。",'',
            '| 相對秒數 | UTC時間 | 事件／確認點 | 原始行號 |','|---:|---|---|---:|']
        names={'slot_created_before_initial_copy':'建立slot','initial_copy_complete':'初始copy與核對完成','initial_copy_started':'開始一致snapshot載入','initial_copy_finished':'一致snapshot載入與核對完成','snapshot_exported':'匯出slot snapshot','long_transaction_open':'開啟長交易','long_open':'開啟長交易','long_transaction_committed':'長交易提交','long_commit':'長交易提交','fault_injected_after_target_commit_before_source_ack':'目標commit後、來源ACK前注入故障','fault_after_target_commit_before_ack':'目標commit後、來源ACK前注入故障','cdc_duplicate_skipped':'首次重送去重','fault_reconnected':'故障後重連完成','steady_started':'追平標記已確認，開始穩態觀測','maintenance_started_new_source_writes_disabled':'停止接受來源新寫入','maintenance_started':'停止接受來源新寫入','source_fenced_and_barrier_committed':'來源fence與barrier已提交','final_barrier_committed':'來源fence與barrier已提交','cdc_target_committed':'目標commit（barrier）','cdc_commit':'目標commit（barrier）','target_barrier_received':'已確認目標收到barrier','cdc_stopped_cleanly':'已確認barrier並停止CDC','source_app_permissions_fenced':'來源app寫入權限已fence','source_permissions_fenced':'來源app寫入權限已fence','application_route_switched_to_azure_sql':'GO：應用路由切換','route_switched':'GO：應用路由切換','application_process_result':'獨立應用程序已返回','app_result':'獨立應用程序已返回','azure_sql_post_cutover_business_write':'目標業務寫入驗證完成','target_business_write_verified':'目標業務寫入驗證完成','cutover_gate_rejects_active_long_transaction':'NO-GO：長交易仍未提交','no_go_for_long_transaction':'NO-GO：長交易仍未提交','rehearsal_passed':'演練PASS'}
        for event in run.special:
            name=event.get('name',event['event'])
            lines.append(f"| {run.t(event):.3f} | {utc_time(event)} | {names.get(name,name)}<br>`{name}` | {event['line']} |")
        lines+=['',f"PASS後，到收尾完成記錄 `{run.closeout['utc']}` 的間隔為 **{run.details['closeout_after_pass_s']:.3f}s**。這段包含證據保存、報告處理與收尾操作，不是單獨的防火牆刪除或容器停止耗時。",'']
    lines+=['## 5. 完整演練旅程與未量測區段','',
        '```mermaid','flowchart TD','  P[準備：資源／網路／來源容器] --> V1[第一輪成功演練]','  V1 --> C1[保存證據與收尾]','  C1 --> B[同Basic規格ABBA瓶頸實驗]','  B --> F1[第二輪attempt-01：replication connection問題]','  F1 --> F2[attempt-02：帳號替換問題]','  F2 --> V2[修正後第二輪成功演練]','  V2 --> C2[保存證據與收尾]','  C2 --> G[GitHub案例與本時間報告]','```','',
        '這張旅程圖只有先後順序，**不按比例**。部署準備、ABBA實驗的完整起訖、Docker復原與報告製作並未都有獨立時間打點，目前無法確認各自精確耗時；不能用檔案修改時間補成實測時間。',
        '兩次修正前嘗試沒有完成遷移，因此不混入成功輪次的總覽；其紀錄仍保留：[attempt-01](evidence/v2/failed-attempt-01/timeline.jsonl)、[attempt-02](evidence/v2/failed-attempt-02/failure.json)。','',
        '## 6. 事實、推論與建議','',
        '| 類別 | 判讀 |','|---|---|',
        '| 事實（高信心） | 第一輪copy完成後才出現首筆來源提交；第二輪在copy窗口內有22筆來源提交，長交易也在copy期間開啟。 |',
        '| 事實（高信心） | 長交易未提交時，短交易已在目標commit；長交易不是阻擋所有短交易同步的全域鎖。 |',
        '| 事實（高信心） | 兩輪GO都晚於長交易提交、barrier套用與資料／權限核對，且有獨立應用寫入證據。 |',
        '| 推論 | 停寫時間早晚會改變等待長交易的維護時間；評估改善時要把等待、最終追平、核對與新應用啟動拆開。 |',
        '| 建議 | 正式演練增加copy／CDC啟動、barrier-received、連線／應用啟動及每個收尾操作的begin/end打點，再比較同定義窗口。 |',
        '| 邊界 | 圖僅覆蓋兩輪合成lab；不證明production零停機、任意schema相容性或反向遷移能力。GO後無reverse CDC，不能直接切回來源。 |','',
        '## 7. 可追溯資料與重現','',
        '- [時間模型JSON](timeline/timeline-data.json)：每條bar的UTC、相對秒數、起訖原始行號。',
        '- [完整事件CSV](timeline/events.csv)：兩輪全部事件，不只圖上里程碑。',
        '- [窗口CSV](timeline/intervals.csv)：可自行在Excel／分析工具重畫Gantt。',
        '- [產圖程式](scripts/timeline/generate.py) · [繪圖套件](scripts/timeline/requirements.txt) · [離線檢查](scripts/timeline/verify.py)。',
        '- [原完整遷移與優化報告](README.md) · [操作手冊](RUNBOOK.md)。','',
        '```sh','python -m pip install -r scripts/timeline/requirements.txt','python scripts/timeline/generate.py --font /path/to/NotoSansCJK-Regular.ttc','python scripts/timeline/verify.py','```','',
        'Windows可自動選Microsoft JhengHei，Linux需有Noto Sans CJK或以--font指定。圖可重生，不需Azure權限。PNG供GitHub直接閱讀；SVG字形轉為path，避免閱讀者缺少中文字型。','',
        '## 可以放心轉貼的版本','',
        '兩輪遷移時間圖顯示：第一輪先複製再啟動寫入；第二輪的初始複製與來源持續寫入、長交易同時進行，複製後由WAL追平。兩輪都等待長交易提交，再確認最後barrier與全量資料，才切到Azure SQL並驗證新應用寫入。圖中明確區分作業窗口、實際提交點與未量測區段，避免把長交易等待誤認為CDC一直在傳輸。','']
    (CASE/'TIMELINE-REPORT.md').write_text('\n'.join(lines),encoding='utf-8')

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--font');args=parser.parse_args()
    OUT.mkdir(exist_ok=True);font_setup(args.font)
    runs=[Run('v1'),Run('v2')]
    (OUT/'timeline-data.json').write_text(json.dumps({'time_basis':'elapsed_s relative to first environment event; original UTC preserved','runs':[x.export() for x in runs]},ensure_ascii=False,indent=2),encoding='utf-8')
    write_csv(runs);draw_overview(runs);draw_cutover(runs);report(runs)
    print(json.dumps({r.version:r.details for r in runs},ensure_ascii=True))

if __name__=='__main__':main()
