"""Відтворення сценаріїв А–Е узгодженого розділу на актуальній фізичній моделі.
Запуск: python scenarii.py. Усі дані є модельними, не виробничими вимірюваннями.
Канали Лист/Труба/Опора в CSV є ідентифікаторами; sample_types у JSON визначає фактичний тип зразка.
"""
import csv
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from analiz import analyze, load_csv
from doslidzhennia import regime_budget
from dzherela import SimSource
from kalibrovka import calibrate, correct
from konfig import AIR, PART_NAMES, BASE, write_json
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
        # Для Г бюджет повітря розраховуємо за відповідним порожнім циклом.
        budget_params=dict(p, after_load_min=max(p['after_load_min'],70))
        b,_=regime_budget(budget_params,cal)
        # У Г немає металу; його поріг не використовується.
        meta=dict(params=p, threshold=b['threshold'], U_air=b['air']['U'],U_metal=b['metal']['U'],seed=101)
        path=run_cycle(SimSource(p,seed=101),Recorder('sim',key,str(DATA),meta))
        results[key]=analyze(path); paths[key]=path
    plt.rcParams.update({'font.family':'Liberation Serif','font.size':12,'axes.titlesize':14,'axes.labelsize':13,'legend.fontsize':11})
    def curves(ax,key,labels):
        p=scenario_params()[key]; r=results[key]; d=load_csv(paths[key]); idx=[i for i,t in enumerate(d['t_s']) if t>=p['load_min']*60]
        x=[(d['t_s'][i]-p['load_min']*60)/60 for i in idx]
        for n,color,label in zip(PART_NAMES,COLORS,labels):
            ax.plot(x,[correct(n,d[n][i],cal) for i in idx],color=color,lw=1.8,label=label)
        ax.axhline(r['threshold'],color='#d9232d',ls=':',lw=1.3,label=f"Поріг {r['threshold']:.2f}".replace('.',','))
        ax.grid(alpha=.28); ax.set_ylim(120,206); ax.set_xlim(0,p['after_load_min']); ax.legend(loc='lower right',frameon=False,ncol=2)
    fig,axs=plt.subplots(2,2,figsize=(9,6.3),sharey=True,constrained_layout=True)
    for ax,key,title in zip(axs.flat,['A','B','V','E'],['А','Б','В','Е']):
        p=scenario_params()[key]; curves(ax,key,[f'П{p[n]}' for n in PART_NAMES]); ax.set_title('Сценарій '+title)
        if key=='E': ax.axvspan(27,28.5,color='#999999',alpha=.2)
    for ax in axs[:,0]: ax.set_ylabel('Метал, °C')
    for ax in axs[1,:]: ax.set_xlabel('Час після завантаження, хв')
    fig.savefig(OUT/'4_6_nagriv_scenarii.png',dpi=230); plt.close(fig)
    fig,axs=plt.subplots(1,2,figsize=(9,3.8),constrained_layout=True)
    curves(axs[0],'D',['лист','труба','опора']); axs[0].set_ylim(15,206); axs[0].set_title('а) сценарій Д, точка П9'); axs[0].set_ylabel('Метал, °C'); axs[0].set_xlabel('Час після завантаження, хв')
    ax=axs[1]; x=list(range(9)); w=.36
    for i,key,col in [(0,'G1','#464b9e'),(1,'G2','#9a2e4d')]:
        r=results[key]; ax.bar([j+(i-.5)*w for j in x],[r['points'][n]['mean'] for n in AIR],w,color=col,label=f'k = {i+1}')
    ax.axhline(results['G1']['air_limit'],color='#9236a3',ls=':',lw=1.3); ax.set_title('б) сценарій Г, середні температури'); ax.set_xticks(x,AIR); ax.set_ylabel('Повітря, °C'); ax.set_ylim(175,215); ax.grid(axis='y',alpha=.28); ax.legend(loc='upper left',frameon=False,ncol=2)
    fig.savefig(OUT/'4_7_masyvnist_pole.png',dpi=230); plt.close(fig)
    write_json(str(OUT/'results.json'),results)
    with (OUT/'metal.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f,delimiter=';'); w.writerow(['scenario','sample','point','threshold','reach_min','hold_min','above_min','Tmax','verdict'])
        for key,r in results.items():
            p=scenario_params()[key]
            for n,v in r['parts'].items(): w.writerow([key,p.get('sample_types',{}).get(n,n),p[n],r['threshold'],v['reach_min'],v['hold_min'],v['above_min'],v['Tmax'],v['verdict']])
    print('Сценарії:',OUT)
    return results

if __name__=='__main__': run()
