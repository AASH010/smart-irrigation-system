"""Stage 06b: fit the no-irrigation moisture forecast (writes work/moisture_models.joblib)."""
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
WORK = ROOT / "work"
WORK.mkdir(exist_ok=True)
import sys, time, joblib, numpy as np, pandas as pd
from irrigation_ai.features import MOISTURE_FEATURES
from irrigation_ai import modeling as M, HORIZONS_MIN
O=str(ROOT / 'data/datasets/v2') + '/'
df=pd.concat([pd.read_pickle(O+'main.pkl.gz'),pd.read_pickle(O+'noirr.pkl.gz')],ignore_index=True)
df=df[df.pump_state==0]
t=time.time(); models={}
for h in HORIZONS_MIN:
    fit=df[(df.role=='fit')&df[f'target_moisture_{h}m'].notna()].iloc[::3]
    models[h]=M.fit_moisture_model(fit[MOISTURE_FEATURES],fit.soil_moisture_pct.to_numpy(),fit[f'target_moisture_{h}m'].to_numpy())
    print(h,'fit rows',len(fit),flush=True)
print(round(time.time()-t),'s'); joblib.dump(models,str(WORK / 'moisture_models.joblib'))
for h in HORIZONS_MIN:
    for name,sub in (('noirr',df[df.scenario=='no_irrigation']),('closed',df[df.scenario!='no_irrigation'])):
        v=sub[(sub.role=='validation')&sub[f'target_moisture_{h}m'].notna()]
        p=np.clip(v.soil_moisture_pct+models[h].predict(v[MOISTURE_FEATURES]),0,100); a=v[f'target_moisture_{h}m']
        print(h,name,'model MAE',round(float((p-a).abs().mean()),3),'persistence',round(float((v.soil_moisture_pct-a).abs().mean()),3),'n',len(v))
