from pathlib import Path
import re, sys
s=Path("i18n.js").read_text(encoding="utf-8")
h=Path("index.html").read_text(encoding="utf-8")
def keys_in_object(src, marker, lang, next_lang):
    pos=src.index(marker) if marker else 0
    start=src.index(lang+":{",pos)+len(lang)+2
    end=src.index(next_lang+":{",start) if next_lang else src.index("\n};",start)
    body=src[start:end]
    return set(re.findall(r"(?:^|[,\n])\s*([A-Za-z_][A-Za-z0-9_]*)\s*:",body))
base=keys_in_object(s,"const I18N=","ru","en")
for lang,nxt in (("en","pt"),("pt",None)):
    got=keys_in_object(s,"const I18N=",lang,nxt)
    if base-got:
        print(lang,"missing base keys:",sorted(base-got));sys.exit(1)
extra={lang:keys_in_object(s,"const EXTRA=",lang,nxt) for lang,nxt in (("ru","en"),("en","pt"),("pt",None))}
used=set(re.findall(r'data-i18n="([^"]+)"',h))
for lang in ("ru","en","pt"):
    missing=sorted(used-(base|extra[lang]))
    if missing:
        print(lang,"HTML keys absent from dictionary:",missing);sys.exit(1)
print(f"i18n OK: {len(base)} base keys + {len(extra['ru'])} added keys in RU/EN/PT-BR")
