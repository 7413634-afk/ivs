"""Відтворення сценаріїв А–Е узгодженого розділу на актуальній фізичній моделі.
А — три труби в П9, П6, П3; Б — уставка 196 °C, труби в П1, П9, П8; В — труби в П2, П5, П4 і порівняння
однієї кривої без захисної смуги (поріг 190 °C) та з нею (192,1 / 187,9 °C); Г — неоднорідність поля α = 1 і α = 2;
Д — лист, труба, опора в П9; Е — повторне відкриття дверей на 90 с під час витримки.
Запуск: python scenarii.py. Усі дані є модельними, не виробничими вимірюваннями. Бюджет невизначеності
поширюється лише на базові умови; для Б, Г (α = 2) і Е оцінки витримки орієнтовні, підтвердження не виконується.
Канали Лист/Труба/Опора в CSV є ідентифікаторами; sample_types у JSON визначає фактичний тип зразка.
"""
import csv
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from analiz import analyze, load_csv, metal_estimates, classify
from doslidzhennia import regime_budget
from dzherela import SimSource
from kalibrovka import calibrate, correct
from konfig import AIR, PART_NAMES, PAINT, BASE, write_json
from oven import DEFAULTS
from zapys import Recorder, run_cycle

COLORS = ['#8656ff', '#eea000', '#0aa1a6']
OUT = Path(BASE)/'zvit'/'sim'/'scenarii_v19'
DATA = Path(BASE)/'data'/'sim'/'scenarii_v19'
ALL_TUBES = {n:'Труба' for n in PART_NAMES}

def scenario_params():
    p = dict(DEFAULTS, after_load_min=36, sample_types=ALL_TUBES)
    a = dict(p, Лист=9, Труба=6, Опора=3)
    return {'A':a, 'B':dict(p,setpoint=196,Лист=1,Труба=9,Опора=8),
            'V':dict(p,Лист=2,Труба=5,Опора=4),
            'G1':dict(DEFAULTS,empty=True,empty_min=90,field_factor=1),
            'G2':dict(DEFAULTS,empty=True,empty_min=90,field_factor=2),
            'D':dict(DEFAULTS,after_load_min=70,Лист=9,Труба=9,Опора=9),
            'E':dict(a,after_load_min=43,extra_doors=[(27*60,90)])}

def run():
    DATA.mkdir(parents=True,exist_ok=True); OUT.mkdir(parents=True,exist_ok=True)
    cal=calibrate(mode='sim')
    results={}; paths={}
    for key,p in scenario_params().items():
        # Умови режиму для перевірки методичних похибок — за довшим циклом; у Г металу немає.
        budget_params=dict(p, after_load_min=max(p['after_load_min'],70))
        b,_=regime_budget(budget_params,cal)
        meta=dict(params=p, thresholds=b['thresholds'], threshold=b['threshold'], U_air=b['air']['U'],
                  U_metal=b['metal']['U'], budget_applicable=b['applicable'], scope_notes=b['scope_notes'],
                  cal_id=b['cal_id'], seed=101)
        path=run_cycle(SimSource(p,seed=101),Recorder('sim',key,str(DATA),meta))
        results[key]=analyze(path); paths[key]=path
    plt.rcParams.update({'font.family':'Liberation Serif','font.size':12,'axes.titlesize':14,'axes.labelsize':13,'legend.fontsize':11})
    def curves(ax,key,labels):
        p=scenario_params()[key]; r=results[key]; d=load_csv(paths[key]); idx=[i for i,t in enumerate(d['t_s']) if t>=p['load_min']*60]
        x=[(d['t_s'][i]-p['load_min']*60)/60 for i in idx]
        for n,color,label in zip(PART_NAMES,COLORS,labels):
            ax.plot(x,[correct(n,d[n][i],cal) for i in idx],color=color,lw=1.8,label=label)
        ax.axhline(r['threshold'],color='#d9232d',ls=':',lw=1.3,label=f"Поріг {r['threshold']:.1f}".replace('.',','))
        ax.axhline(r['thresholds']['upper'],color='#d9232d',ls='--',lw=0.9,alpha=.6)
        ax.grid(alpha=.28); ax.set_ylim(120,206); ax.set_xlim(0,p['after_load_min']); ax.legend(loc='lower right',frameon=False,ncol=2)
    fig,axs=plt.subplots(2,2,figsize=(9,6.3),sharey=True,constrained_layout=True)
    for ax,key,title in zip(axs.flat,['A','B','V','E'],['А','Б','В','Е']):
        p=scenario_params()[key]; curves(ax,key,[f'П{p[n]}' for n in PART_NAMES])
        ax.set_title('Сценарій '+title+('' if results[key]['budget_applicable'] else ' (орієнтовно)'))
        if key=='E': ax.axvspan(27,28.5,color='#999999',alpha=.2)
    for ax in axs[:,0]: ax.set_ylabel('Метал, °C')
    for ax in axs[1,:]: ax.set_xlabel('Час після завантаження, хв')
    fig.savefig(OUT/'4_6_nagriv_scenarii.png',dpi=230); plt.close(fig)
    fig,axs=plt.subplots(1,2,figsize=(9,3.8),constrained_layout=True)
    curves(axs[0],'D',['лист','труба','опора']); axs[0].set_ylim(15,206); axs[0].set_title('а) сценарій Д, точка П9'); axs[0].set_ylabel('Метал, °C'); axs[0].set_xlabel('Час після завантаження, хв')
    ax=axs[1]; x=list(range(9)); w=.36
    for i,key,col in [(0,'G1','#464b9e'),(1,'G2','#9a2e4d')]:
        r=results[key]; ax.bar([j+(i-.5)*w for j in x],[r['points'][n]['mean'] for n in AIR],w,color=col,label=f'α = {i+1}')
    ax.axhline(results['G1']['air_limit'],color='#9236a3',ls=':',lw=1.3); ax.set_title('б) сценарій Г, середні температури'); ax.set_xticks(x,AIR); ax.set_ylabel('Повітря, °C'); ax.set_ylim(175,215); ax.grid(axis='y',alpha=.28); ax.legend(loc='upper left',frameon=False,ncol=2)
    fig.savefig(OUT/'4_7_masyvnist_pole.png',dpi=230); plt.close(fig)
    # В: одна крива (труба в холодній зоні П2) без захисної смуги і з нею
    key='V'; p=scenario_params()[key]; d=load_csv(paths[key]); r=results[key]; t0=p['load_min']*60
    xs=[correct('Лист',v,cal) for v in d['Лист']]
    nom=metal_estimates(d['t_s'],xs,PAINT['T_metal'],PAINT['T_metal'],t0=t0)
    gb=metal_estimates(d['t_s'],xs,r['thresholds']['lower'],r['thresholds']['upper'],t0=t0)
    guard={'point':f"П{p['Лист']}",'without_band':{'threshold':PAINT['T_metal'],'hold_min':nom['lower_min'],
           'status':classify(nom['lower_min'],nom['lower_min'])},
           'with_band':{'lower':r['thresholds']['lower'],'upper':r['thresholds']['upper'],'lower_min':gb['lower_min'],
           'upper_min':gb['upper_min'],'status':classify(gb['lower_min'],gb['upper_min'])}}
    idx=[i for i,t in enumerate(d['t_s']) if t>=t0]; x=[(d['t_s'][i]-t0)/60 for i in idx]; y=[xs[i] for i in idx]
    fig,axs=plt.subplots(1,2,figsize=(9,3.8),sharey=True,constrained_layout=True)
    axs[0].plot(x,y,color=COLORS[1],lw=1.8); axs[0].axhline(PAINT['T_metal'],color='#d9232d',ls=':',lw=1.3)
    axs[0].set_title(f"а) без захисної смуги: {guard['without_band']['hold_min']:.1f} хв".replace('.',','))
    axs[1].plot(x,y,color=COLORS[1],lw=1.8)
    axs[1].axhspan(r['thresholds']['upper'],r['thresholds']['lower'],color='#d9232d',alpha=.12,label='захисна смуга ±U')
    axs[1].axhline(r['thresholds']['lower'],color='#d9232d',ls=':',lw=1.3); axs[1].axhline(r['thresholds']['upper'],color='#d9232d',ls='--',lw=0.9)
    axs[1].set_title(f"б) зі смугою: {gb['lower_min']:.1f}…{gb['upper_min']:.1f} хв".replace('.',','))
    for ax in axs: ax.grid(alpha=.28); ax.set_ylim(150,200); ax.set_xlim(0,p['after_load_min']); ax.set_xlabel('Час після завантаження, хв')
    axs[0].set_ylabel(f"Метал ({guard['point']}), °C"); axs[1].legend(loc='lower right',frameon=False)
    fig.savefig(OUT/'4_8_zakhysna_smuha.png',dpi=230); plt.close(fig)
    write_json(str(OUT/'results.json'),dict(scenarios=results,guard_band_V=guard,
               params={k:v for k,v in scenario_params().items()}))
    with (OUT/'metal.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f,delimiter=';')
        w.writerow(['scenario','sample','point','budget_applicable','preload_steady','thr_lower','thr_upper','reach_min',
                    'lower_min','upper_min','Tmax','complete','status'])
        for key,r in results.items():
            p=scenario_params()[key]; pre=r.get('preload_steady')
            for n,v in r['parts'].items():
                w.writerow([key,p.get('sample_types',{}).get(n,n),p[n],r['budget_applicable'],
                            '' if pre is None else pre['ok'],r['thresholds']['lower'],r['thresholds']['upper'],
                            v['reach_min'],v['lower_min'],v['upper_min'],v['Tmax'],v['complete'],v['status']])
    print('Сценарії:',OUT)
    return results

if __name__=='__main__': run()
