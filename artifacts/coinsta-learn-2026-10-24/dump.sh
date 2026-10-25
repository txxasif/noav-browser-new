#!/bin/zsh
S=${1:-localhost:5564}
adb -s $S shell uiautomator dump /sdcard/ui.xml >/dev/null 2>&1
adb -s $S exec-out cat /sdcard/ui.xml 2>/dev/null > /tmp/opencode/ui.xml
python3 - <<'PY'
import re,xml.etree.ElementTree as ET
try: r=ET.parse('/tmp/opencode/ui.xml').getroot()
except Exception as e: print('PARSE FAIL',e); raise SystemExit
n=0
for e in r.iter('node'):
    a=e.attrib; t=a.get('text','');d=a.get('content-desc','');c=a.get('class','').split('.')[-1];b=a.get('bounds','')
    if t or d or a.get('clickable')=='true':
        m=re.match(r'\[(\d+),(\d+)\]\[(\d+),(\d+)\]',b)
        cx=cy=''
        if m:
            x1,y1,x2,y2=map(int,m.groups()); cx=(x1+x2)//2; cy=(y1+y2)//2
        print(f"{c:12s} t={t[:52]!r} d={d[:52]!r} clk={a.get('clickable')} @({cx},{cy})")
        n+=1
print('--- nodes:',n)
PY
