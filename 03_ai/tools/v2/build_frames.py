"""Stage 05b: build the v2 training/holdout frames from the raw simulator runs. Usage: python tools/v2/build_frames.py main|noirr|holdout_closed|holdout_noirr"""
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
WORK = ROOT / "work"
WORK.mkdir(exist_ok=True)
import sys, time, pandas as pd
from pathlib import Path
from irrigation_ai.dataset_v2 import build_frame, assign_roles
D=ROOT / 'data/datasets'; O=D/'v2'; O.mkdir(exist_ok=True)
jobs={'main':('raw-matrix2.1-2000exp-seed20260','fit',D/'dataset-1.0.0/splits.json'),
      'noirr':('raw-noirrigation-600exp-seed20261','fit',None),
      'holdout_closed':('raw-stage07-holdout-500exp-seed77070','holdout',None),
      'holdout_noirr':('raw-noirrigation-holdout-150exp-seed77071','holdout',None)}
which=sys.argv[1]
raw,kind,sp=jobs[which]; t=time.time()
df=assign_roles(build_frame(D/raw),D/raw,kind='holdout' if kind=='holdout' else 'train',splits_json=sp)
df.to_pickle(O/f'{which}.pkl.gz'); print(which,len(df),'eligible',int(df.t1_eligible.sum()),'t1 usable',int(df.tt_min.notna().sum()),'m30 valid',int(df.target_moisture_30m.notna().sum()),round(time.time()-t),'s',flush=True)
