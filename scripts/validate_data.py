import json, re, sys
from pathlib import Path
p=Path(__file__).resolve().parents[1]/"data"/"data.json"
d=json.loads(p.read_text(encoding="utf-8"))
errors=[]
months=d.get("pf",{}).get("monthly",[])
periods=[str(x[0]) for x in months if isinstance(x,list) and len(x)==2]
if not months: errors.append("pf.monthly is empty")
if len(periods)!=len(set(periods)): errors.append("duplicate monthly periods")
if any(not re.fullmatch(r"20\d{2}-(0[1-9]|1[0-2])",x) for x in periods): errors.append("invalid monthly period")
if any(not isinstance(x[1],(int,float)) or x[1]<0 for x in months): errors.append("invalid monthly count")
latest=max(months,key=lambda x:x[0]) if months else None
if latest and d.get("pf",{}).get("latest_total")!=latest[1]: errors.append("latest_total does not match latest monthly value")
valid=set("AC AL AM AP BA CE DF ES GO MA MG MS MT PA PB PE PI PR RJ RN RO RR RS SC SE SP TO".split())
for uf,n in d.get("pf",{}).get("states",[]):
    if uf not in valid: errors.append(f"invalid UF: {uf}")
    if not isinstance(n,(int,float)) or n<0: errors.append(f"invalid state count: {uf}")
for section in ("unhcr","nat"):
    for y,n in d.get(section,{}).get("yearly",[]):
        if not isinstance(y,(int,float)) or not isinstance(n,(int,float)) or n<0: errors.append(f"invalid {section} yearly row")
if errors:
    print("DATA VALIDATION FAILED")
    print("\n".join("- "+e for e in errors));sys.exit(1)
print("DATA VALIDATION OK")
print(f"monthly periods: {len(months)}")
print(f"state counts: {len(d.get('pf',{}).get('states',[]))}")
print(f"UNHCR years: {len(d.get('unhcr',{}).get('yearly',[]))}")
print(f"naturalization years: {len(d.get('nat',{}).get('yearly',[]))}")
