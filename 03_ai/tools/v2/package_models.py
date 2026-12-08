"""Stage 06b: write the two versioned model artifacts with their feature contracts into models/."""
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
WORK = ROOT / "work"
WORK.mkdir(exist_ok=True)
import sys, json, joblib, platform, hashlib, shutil
import numpy as np, pandas as pd, sklearn, pandas as pd
from pathlib import Path
from irrigation_ai import CAP_MIN, DATA_SOURCE_NOTE, HORIZONS_MIN
from irrigation_ai.features import T1_FEATURES, MOISTURE_FEATURES
from irrigation_ai.modeling import QUANTILES, GBM
R=ROOT; O=R/'data/datasets/v2'
sha=lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
main=pd.read_pickle(O/'main.pkl.gz'); noirr=pd.read_pickle(O/'noirr.pkl.gz')
env={'python':platform.python_version(),'scikit_learn':sklearn.__version__,'numpy':np.__version__,'pandas':pd.__version__,'joblib':joblib.__version__}
def ranges(df,cols): return {c:[float(df[c].min()),float(df[c].max())] for c in cols if c not in('no_watering_in_history','pump_state_duration_censored','pump_state')}
def write(name,bundle,contract):
    d=R/'models'/name/'1.0.0'; d.mkdir(parents=True,exist_ok=True)
    joblib.dump(bundle,d/'model.joblib',compress=3)
    contract.update({'model_file':'model.joblib','model_sha256':sha(d/'model.joblib'),'model_version':'1.0.0','training_environment':env,
                     'data_source':DATA_SOURCE_NOTE,'cap_min':CAP_MIN,'horizons_min':list(HORIZONS_MIN)})
    (d/'feature_contract.json').write_text(json.dumps(contract,indent=1)+'\n'); print(d)
b=joblib.load(str(WORK / str(WORK / 't1_bundle.joblib')))
t1=main[(main.t1_eligible==1)&main.tt_min.notna()&(main.role=='fit')]; t1n=noirr[(noirr.t1_eligible==1)&noirr.tt_min.notna()&(noirr.role=='fit')]
fitrows=pd.concat([t1,t1n])
write('time_to_start',{'quantiles':b['quantiles'],'calibrators':b['calibrators']},
  {'task':'time_to_start_threshold','features':T1_FEATURES,'inputs':'base telemetry features + moisture_start_pct; margin_to_start_pct and trend_eta_min are derived',
   'quantile_levels':list(QUANTILES),'output':'minutes (P10/P50/P90) and calibrated P(reach within 15/30/60 min)','applicability':'pump OFF and soil_moisture_pct > moisture_start_pct',
   'training_ranges':ranges(fitrows,T1_FEATURES+['moisture_start_pct']) ,'hyperparameters':GBM,
   'training_data':{'raw_runs':['raw-matrix2.1-2000exp-seed20260 (train + stage-05 test split experiments)','raw-noirrigation-600exp-seed20261 (500 experiments)'],'row_stride':3,'rows':int(len(fitrows.iloc[::3])),
                    'calibration_data':'validation experiments only (300 closed-loop + 100 no_irrigation)'}})
mm=joblib.load(str(WORK / str(WORK / 'moisture_models.joblib')))
mfit=pd.concat([main,noirr]); mfit=mfit[(mfit.pump_state==0)&(mfit.role=='fit')]
write('moisture_forecast_no_irrigation',mm,{'task':'moisture_forecast_pump_stays_off','features':MOISTURE_FEATURES,'output':'moisture at +15/+30/+60 minutes assuming the pump stays OFF',
   'applicability':'pump OFF at prediction time','training_ranges':ranges(mfit,MOISTURE_FEATURES),'hyperparameters':GBM,
   'training_data':{'raw_runs':['raw-matrix2.1-2000exp-seed20260 (pump-OFF windows without a pump start)','raw-noirrigation-600exp-seed20261'],'row_stride':3}})
