"""ML research engine: repeated chronological retraining on new OHLCV bars."""
from __future__ import annotations
from typing import Any
import numpy as np
import pandas as pd

def _features(frame):
    d=frame.copy(); cols={str(c).lower():c for c in d.columns}
    for n in ("open","high","low","close","volume"):
        d[n]=pd.to_numeric(d[cols[n]],errors="coerce") if n in cols else np.nan
    c=d.close.replace(0,np.nan); r=c.pct_change(); x=pd.DataFrame(index=d.index)
    for lag in (1,2,3,5,10): x[f"return_{lag}"]=c.pct_change(lag)
    x["candle_body"]=(d.open-d.close)/c; x["high_low_range"]=(d.high-d.low)/c
    for w in (5,10,20):
        x[f"return_mean_{w}"]=r.rolling(w,min_periods=w).mean()
        x[f"return_volatility_{w}"]=r.rolling(w,min_periods=w).std()
        x[f"close_vs_mean_{w}"]=c/c.rolling(w,min_periods=w).mean()-1
    v=np.log1p(d.volume.clip(lower=0)); sd=v.rolling(20,min_periods=20).std().replace(0,np.nan)
    x["volume_change"]=v.diff(); x["volume_zscore_20"]=(v-v.rolling(20,min_periods=20).mean())/sd
    return x.replace([np.inf,-np.inf],np.nan)

def compare_models(frame:pd.DataFrame,horizon:int=1)->dict[str,Any]:
    try:
        from sklearn.ensemble import AdaBoostClassifier,ExtraTreesClassifier,GradientBoostingClassifier,HistGradientBoostingClassifier,RandomForestClassifier
        from sklearn.discriminant_analysis import LinearDiscriminantAnalysis,QuadraticDiscriminantAnalysis
        from sklearn.linear_model import LogisticRegression,SGDClassifier
        from sklearn.metrics import accuracy_score,balanced_accuracy_score,brier_score_loss,f1_score,precision_score,recall_score,roc_auc_score,matthews_corrcoef
        from sklearn.naive_bayes import GaussianNB
        from sklearn.neighbors import KNeighborsClassifier
        from sklearn.neural_network import MLPClassifier
        from sklearn.pipeline import Pipeline
        from sklearn.preprocessing import StandardScaler
        from sklearn.svm import SVC
        from sklearn.tree import DecisionTreeClassifier
    except Exception as e:return {"error":f"scikit-learn unavailable: {e}"}
    h=max(1,int(horizon)); feat=_features(frame)
    cc=next((c for c in frame if str(c).lower()=="close"),None)
    if cc is None:return {"error":"Close column missing."}
    close=pd.to_numeric(frame[cc],errors="coerce"); fut=close.shift(-h); target=(fut>close).astype(float).where(fut.notna())
    latest=feat.dropna().tail(1); ds=feat.join(target.rename("y")).dropna()
    if len(ds)<100 or latest.empty:return {"error":f"Need 100 complete labeled bars; found {len(ds)}."}
    X=ds[feat.columns]; y=ds.y.astype(int); hold=max(20,int(len(ds)*.2)); split=len(ds)-hold; end=split-h
    if end<60:return {"error":"Insufficient history after purging forecast horizon."}
    xt,xv=X.iloc[:end],X.iloc[split:]; yt,yv=y.iloc[:end],y.iloc[split:]
    if yt.nunique()<2:return {"error":"Training data contains one outcome class."}
    k=max(3,min(15,(len(xt)//10)|1)); sc=lambda m:Pipeline([("scale",StandardScaler()),("model",m)])
    models={
      "Logistic Regression":sc(LogisticRegression(max_iter=1000,class_weight="balanced",random_state=42)),
      "K-Nearest Neighbors":sc(KNeighborsClassifier(n_neighbors=k,weights="distance")),
      "Support Vector Machine (RBF)":sc(SVC(kernel="rbf",probability=True,class_weight="balanced",random_state=42)),
      "Decision Tree":DecisionTreeClassifier(max_depth=5,min_samples_leaf=5,class_weight="balanced",random_state=42),
      "Random Forest":RandomForestClassifier(n_estimators=160,min_samples_leaf=3,class_weight="balanced_subsample",n_jobs=1,random_state=42),
      "Extra Trees":ExtraTreesClassifier(n_estimators=160,min_samples_leaf=3,class_weight="balanced",n_jobs=1,random_state=42),
      "Gradient Boosting":GradientBoostingClassifier(n_estimators=100,learning_rate=.04,max_depth=2,random_state=42),
      "Histogram Gradient Boosting":HistGradientBoostingClassifier(max_iter=120,learning_rate=.06,max_leaf_nodes=15,l2_regularization=1,random_state=42),
      "AdaBoost":AdaBoostClassifier(n_estimators=100,learning_rate=.04,random_state=42),
      "Gaussian Naive Bayes":GaussianNB(),
      "Linear Discriminant Analysis":sc(LinearDiscriminantAnalysis()),
      "Quadratic Discriminant Analysis":sc(QuadraticDiscriminantAnalysis(reg_param=.1)),
      "Neural Network (MLP)":sc(MLPClassifier(hidden_layer_sizes=(32,16),alpha=.01,max_iter=500,early_stopping=True,random_state=42)),
      "SGD (Modified Huber)":sc(SGDClassifier(loss="modified_huber",alpha=.001,class_weight="balanced",max_iter=1500,random_state=42))}
    rows=[]; failures=[]
    for name,m in models.items():
      try:
        m.fit(xt,yt); pred=m.predict(xv); p=m.predict_proba(xv)[:,list(m.classes_).index(1)]
        m.fit(X,y); pu=float(m.predict_proba(latest[feat.columns])[0][list(m.classes_).index(1)])
        rows.append({"method":name,"direction":"UP" if pu>=.5 else "DOWN","probability_up":pu,
          "accuracy":float(accuracy_score(yv,pred)),"balanced_accuracy":float(balanced_accuracy_score(yv,pred)),
          "precision":float(precision_score(yv,pred,zero_division=0)),"recall":float(recall_score(yv,pred,zero_division=0)),
          "f1":float(f1_score(yv,pred,zero_division=0)),"mcc":float(matthews_corrcoef(yv,pred)),
          "brier":float(brier_score_loss(yv,p)),"auc":float(roc_auc_score(yv,p)) if yv.nunique()==2 else None,
          "holdout_samples":len(yv),"p":p.tolist()})
      except Exception as e:failures.append(f"{name}: {e}")
    if not rows:return {"error":"All classifiers failed: "+"; ".join(failures)}
    rows.sort(key=lambda z:(z["balanced_accuracy"],z["accuracy"]),reverse=True)
    ep=np.median(np.asarray([r["p"] for r in rows]),axis=0); pred=(ep>=.5).astype(int)
    pu=float(np.median([r["probability_up"] for r in rows]))
    ens={"method":"Robust median ensemble","direction":"UP" if pu>=.5 else "DOWN","probability_up":pu,
      "accuracy":float(accuracy_score(yv,pred)),"balanced_accuracy":float(balanced_accuracy_score(yv,pred)),
      "precision":float(precision_score(yv,pred,zero_division=0)),"recall":float(recall_score(yv,pred,zero_division=0)),
      "f1":float(f1_score(yv,pred,zero_division=0)),"mcc":float(matthews_corrcoef(yv,pred)),
      "brier":float(brier_score_loss(yv,ep)),"auc":float(roc_auc_score(yv,ep)) if yv.nunique()==2 else None}
    return {"models":[ens]+rows,"samples":len(ds),"training_samples":len(yt),"holdout_samples":len(yv),
      "horizon":h,"validation":"Chronological holdout with a purged horizon gap; samples are not shuffled.","failures":failures}

def forecast_price_levels(frame:pd.DataFrame,horizon:int=1)->dict[str,Any]:
    try:
        from sklearn.ensemble import ExtraTreesRegressor,GradientBoostingRegressor,HistGradientBoostingRegressor,RandomForestRegressor
        from sklearn.linear_model import Ridge
        from sklearn.metrics import mean_absolute_error,mean_squared_error
        from sklearn.neighbors import KNeighborsRegressor
        from sklearn.pipeline import Pipeline
        from sklearn.preprocessing import StandardScaler
        from sklearn.base import clone
    except Exception as e:return {"error":f"scikit-learn unavailable: {e}"}
    h=max(1,int(horizon)); cols={str(c).lower():c for c in frame.columns}
    if not all(k in cols for k in ("high","low","close")):return {"error":"High, low and close columns required."}
    f=_features(frame); latest=f.dropna().tail(1); hi=pd.to_numeric(frame[cols["high"]],errors="coerce"); lo=pd.to_numeric(frame[cols["low"]],errors="coerce")
    yh=hi.shift(-1).iloc[::-1].rolling(h,min_periods=h).max().iloc[::-1]; yl=lo.shift(-1).iloc[::-1].rolling(h,min_periods=h).min().iloc[::-1]
    ds=f.join(yh.rename("yh")).join(yl.rename("yl")).dropna()
    if len(ds)<100 or latest.empty:return {"error":f"Need 100 complete forecast samples; found {len(ds)}."}
    X=ds[f.columns]; hold=max(20,int(len(ds)*.2)); split=len(ds)-hold; end=split-h
    if end<60:return {"error":"Insufficient history after horizon purge."}
    xt,xv=X.iloc[:end],X.iloc[split:]; models={
      "Random Forest":RandomForestRegressor(n_estimators=140,min_samples_leaf=3,n_jobs=1,random_state=42),
      "Extra Trees":ExtraTreesRegressor(n_estimators=140,min_samples_leaf=3,n_jobs=1,random_state=42),
      "Gradient Boosting":GradientBoostingRegressor(n_estimators=100,learning_rate=.04,max_depth=2,loss="huber",random_state=42),
      "Histogram Gradient Boosting":HistGradientBoostingRegressor(max_iter=120,learning_rate=.06,max_leaf_nodes=15,l2_regularization=1,random_state=42),
      "Ridge Regression":Pipeline([("scale",StandardScaler()),("model",Ridge(alpha=10))]),
      "K-Nearest Neighbors":Pipeline([("scale",StandardScaler()),("model",KNeighborsRegressor(n_neighbors=max(3,min(15,(len(xt)//10)|1)),weights="distance"))])}
    rows=[]; failures=[]
    for name,t in models.items():
      try:
        lm=clone(t); hm=clone(t); lm.fit(xt,ds.yl.iloc[:end]); hm.fit(xt,ds.yh.iloc[:end])
        lp=lm.predict(xv); hp=hm.predict(xv); la=ds.yl.iloc[split:].to_numpy(); ha=ds.yh.iloc[split:].to_numpy()
        lm.fit(X,ds.yl); hm.fit(X,ds.yh); pl=float(lm.predict(latest)[0]); ph=float(hm.predict(latest)[0])
        rows.append({"method":name,"low":pl,"high":ph,"low_mae":float(mean_absolute_error(la,lp)),
          "high_mae":float(mean_absolute_error(ha,hp)),"low_rmse":float(np.sqrt(mean_squared_error(la,lp))),
          "high_rmse":float(np.sqrt(mean_squared_error(ha,hp))),"low_buffer":float(np.quantile(np.abs(la-lp),.75)),
          "high_buffer":float(np.quantile(np.abs(ha-hp),.75))})
      except Exception as e:failures.append(f"{name}: {e}")
    if not rows:return {"error":"All regressors failed: "+"; ".join(failures)}
    low=float(np.median([r["low"] for r in rows])); high=float(np.median([r["high"] for r in rows]))
    lb=float(np.median([r["low_buffer"] for r in rows])); hb=float(np.median([r["high_buffer"] for r in rows]))
    return {"ensemble":{"forecast_low":min(low,high),"forecast_high":max(low,high),"long_entry":min(low,high),
      "long_stop":max(0,min(low,high)-lb),"long_target":max(low,high),"short_entry":max(low,high),
      "short_stop":max(low,high)+hb,"short_target":min(low,high),"low_mae":float(np.median([r["low_mae"] for r in rows])),
      "high_mae":float(np.median([r["high_mae"] for r in rows])),"low_rmse":float(np.median([r["low_rmse"] for r in rows])),
      "high_rmse":float(np.median([r["high_rmse"] for r in rows]))},"models":rows,"training_samples":len(xt),
      "holdout_samples":len(xv),"horizon":h,"failures":failures}
